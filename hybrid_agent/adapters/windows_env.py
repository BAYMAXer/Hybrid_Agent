"""Windows 本机环境：pyautogui 控制桌面 + CDP 控制浏览器。

用于在 Windows 本机（非 VM）上跑 GUI agent 任务，重点支持 browser use：
- 观察：后台 CDP 页面截图与 AX；显式桌面观察使用 Win32/Pillow 全虚拟桌面截图；
- 执行：桌面 GUI 动作（click/type/hotkey 等）走 pyautogui（坐标定位）；
        浏览器 DOM 动作（带 target_ref / 语义兜底命中）走 CDP（DOM 定位，跳过视觉定位）；
- 焦点检测走 Windows GetForegroundWindow。

与 VMwareEnvironment 的对齐点：browser_ax 快照进 context、target_ref 路由 + 语义兜底、
execute_routed 走 CDP。差异点：CDP host 是 localhost，桌面使用物理像素坐标，无 AT-SPI。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import math
import threading
from contextlib import contextmanager
from typing import Any, Dict, Optional

from ..env import Environment, Observation, StepResult
from ..actions import Action, get_action_spec, BASIC_ACTIONS
from .vmware_env import to_pyautogui


class WindowsEnvironment(Environment):
    cli_target = "local"

    """Windows 本机环境（GUI + browser use）。"""

    evaluation_available = False

    def __init__(self, browser_port: int = 9222, width: int = 1920, height: int = 1080,
                 downloads_dir: Optional[str] = None, workspace_dir: Optional[str] = None,
                 window_timeout_s: float = 15.0, browser_start_url: Optional[str] = None,
                 browser_session_mode: str = "isolated", date_subdir: bool = True):
        if not isinstance(browser_session_mode, str) or browser_session_mode not in {"isolated", "persistent"}:
            raise ValueError('browser_session_mode must be isolated or persistent')
        self.browser_session_mode = browser_session_mode
        if type(window_timeout_s) not in (int, float) or not math.isfinite(window_timeout_s) or window_timeout_s <= 0:
            raise ValueError('window_timeout_s must be finite and positive')
        self.window_timeout_s = window_timeout_s
        self._window_wait_emit = None
        self._window_wait_remaining = None
        self._window_wait_cancel = threading.Event()
        self._pending_window = None
        self._window_launch_inflight = False
        self._last_window_wait = None
        self.browser_port = browser_port
        self.width = width
        self.height = height
        self.os_name = "windows"
        self.browser_only = True  # 浏览器专用：用精简 system prompt + 强化 DOM 定位
        self.downloads_dir = downloads_dir
        self.workspace_dir = workspace_dir
        self.date_subdir = bool(date_subdir)
        self.browser_start_url = browser_start_url
        if downloads_dir is not None and workspace_dir is not None:
            raise ValueError('workspace_dir 与 downloads_dir 不能同时指定')
        self._browser_session = None
        self._last_observation_info = {}
        self._observation_surface = "browser"
        self._episode_prepared = False
        self.initial_state = {}
        self._desktop_capture = {}

    def prepare_workspace(self, task_id=None):
        if self._episode_prepared:
            return dict(self.initial_state)
        self.initial_state = self._get_browser_session().prepare_workspace(task_id)
        self.initial_state['workspace_location'] = 'target_desktop'
        return dict(self.initial_state)

    def begin_episode(self, task_id=None, isolated=True):
        session = self._get_browser_session()
        self.initial_state = session.begin_episode(task_id=task_id, isolated=isolated,
            viewport={"width": self.width, "height": self.height}, start_url=self.browser_start_url)
        if (not self.initial_state.get("isolated") and not
                (self.browser_session_mode == "persistent"
                 and self.initial_state.get("isolation_scope") == "task_tabs"
                 and self.initial_state.get("session_mode") == "persistent")):
            raise RuntimeError("Browser episode isolation was not established")
        self.initial_state['workspace_location'] = 'target_desktop'
        session.initial_state = dict(self.initial_state)
        self._episode_prepared = True
        self._observation_surface = "browser"
        self._desktop_capture = {}
        self._last_observation_info = {}
        self._pending_window = None
        self._window_launch_inflight = False
        self._last_window_wait = None
        self._window_wait_cancel.clear()
        return dict(self.initial_state)

    @contextmanager
    def framework_wait_context(self, emit, remaining):
        old = self._window_wait_emit, self._window_wait_remaining
        self._window_wait_emit, self._window_wait_remaining = emit, remaining
        try:
            yield
        finally:
            self._window_wait_emit, self._window_wait_remaining = old

    def cancel_pending_wait(self):
        self._window_wait_cancel.set()

    def _wait_for_desktop_window(self, target, *, dispatched):
        from ..desktop_readiness import wait_for_window
        self._pending_window = target
        report = wait_for_window(target, timeout_s=self.window_timeout_s,
            emit=self._window_wait_emit, remaining=self._window_wait_remaining,
            cancelled=self._window_wait_cancel.is_set)
        self._last_window_wait = report
        if report['status'] == 'completed':
            self._pending_window = None
            self._window_launch_inflight = False
        return {'status': 'executed' if report['status'] == 'completed' else 'uncertain',
                'dispatched': dispatched, 'channel': 'desktop', 'framework_wait': report,
                'reason': report['detail'],
                **({'window': report['window']} if report.get('window') else {}),
                **({'error_code': 'desktop_window_' + report['status']} if report['status'] != 'completed' else {})}

    # ---- 观察 ----
    def _take_screenshot(self):
        """Desktop fallback; browser screenshots are collected atomically with AX."""
        from ..desktop_capture import capture_virtual_desktop
        self._desktop_capture = {}
        shot, self._desktop_capture = capture_virtual_desktop()
        return shot

    def _runtime_state(self):
        from ..desktop_state import windows_runtime_state
        return windows_runtime_state()

    def _focus_is_browser(self) -> bool:
        """本机浏览器模式：以「CDP 有可用页面」为准，不依赖前台焦点。

        用户可同时用电脑（切到别的窗口），智能体照常通过 CDP 虚拟控制浏览器。
        """
        from ..utils import list_cdp_pages
        try:
            pages = list_cdp_pages("localhost", self.browser_port)
            return any(p.get("url") and not p.get("url", "").startswith(
                ("devtools://", "chrome-extension://")) for p in pages)
        except Exception:  # noqa: BLE001
            return False

    def _get_browser_session(self):
        """懒加载 BrowserSession（保持快照，跨步复用）。连不上返回 None。

        require_focus=False：本机模式用 CDP 虚拟输入，不要求浏览器前台聚焦——
        这样智能体操作浏览器时，你可以照常用自己的鼠标键盘。
        """
        if self._browser_session is None:
            from ..browser_session import BrowserSession, BrowserOptions
            self._browser_session = BrowserSession(
                options=BrowserOptions(endpoint=f"http://localhost:{self.browser_port}",
                                       require_focus=False, session_mode=self.browser_session_mode),
                foreground_check=None,
                downloads_dir=self.downloads_dir,
                workspace_dir=self.workspace_dir,
                date_subdir=self.date_subdir,
            )
        return self._browser_session

    def _collect_browser_snapshot(self):
        """抓当前浏览器页面的结构化 AX/DOM 快照（browser_ax）。非浏览器场景返回 None。"""
        if not self._focus_is_browser():
            return None
        try:
            session = self._get_browser_session()
            if session is None:
                return None
            return session.collect()
        except Exception:  # noqa: BLE001
            return None

    def _build_observation(self) -> Observation:
        """Collect screenshot and AX on one page, with an explicit coordinate space.

        浏览器模式（后台独立浏览器）只取 CDP 截图，绝不回退到截取用户整屏；
        虚拟桌面截图仅用于显式 observe_desktop。这样即使用户把浏览器窗口挡在后面，
        截图仍是该浏览器页面的完整内容，不受遮挡/前台影响。
        """
        from ..model.grounding import screenshot_size
        from ..scene import Scene, browser_scene

        from ..desktop_readiness import foreground, window_identity
        desktop_before = self._runtime_state() if self._observation_surface == 'desktop' else None
        screenshot, snapshot, metadata = None, None, {}
        error = ""
        if self._observation_surface == "browser":
            # 页面仍在导航/渲染时截图会瞬时失败，重试几次再放弃。
            # AX 完整时截图通道持续失败也可接受（DOM 决策用 AX 文本驱动，
            # 上层 compile/build_vision_message 已做无图降级——实测 DBox
            # 大 ZIP 下载中 CDP 截图稳定失败而 AX 一直可用）：少量重试即返回。
            import time as _time
            shot_retries = 8 if not (snapshot and snapshot.get("nodes")) else 2
            for _ in range(shot_retries):
                try:
                    session = self._get_browser_session()
                    if session is not None:
                        screenshot, snapshot, metadata = session.collect_observation()
                        metadata = dict(metadata or {})
                except Exception as exc:  # noqa: BLE001
                    error = str(exc)
                if screenshot is not None and metadata.get("screenshot_space") == "css_viewport":
                    break
                _time.sleep(0.5)
            if screenshot is None and not (snapshot and snapshot.get("nodes")):
                # AX 也没有时才尝试刷新页面（有 AX 时刷新反而丢页面状态）。
                try:
                    session = self._get_browser_session()
                    if session is not None:
                        raw_url = session.evaluate_js("location.href")
                        url = str(raw_url or "").strip().strip('"')
                        if url.startswith(("http://", "https://")):
                            session.goto(url)
                            _time.sleep(1.0)
                            for _ in range(6):
                                screenshot, snapshot, metadata = session.collect_observation()
                                metadata = dict(metadata or {})
                                if screenshot is not None and metadata.get("screenshot_space") == "css_viewport":
                                    break
                                _time.sleep(0.5)
                except Exception as exc:  # noqa: BLE001
                    error = str(exc)
        else:
            try:
                session = self._get_browser_session()
                if session is not None and hasattr(session, "event_metadata"):
                    metadata = session.event_metadata()
            except Exception as exc:  # noqa: BLE001
                error = str(exc)

        if screenshot is not None and metadata.get("screenshot_space") == "css_viewport":
            info = metadata
            info["scene"] = browser_scene(
                snapshot, screenshot, page_id=metadata.get("page_id", ""),
                snapshot_id=metadata.get("snapshot_id", ""),
            ).to_dict()
            context = [snapshot] if snapshot else []
        elif self._observation_surface == "browser":
            # 浏览器模式：CDP 截图失败。AX 结构完整时这是可用观察（DOM 决策
            # 走 AX 文本，无图降级已在上层实现），不标错误；无 AX 才是错误观察。
            ax_ok = bool(snapshot and snapshot.get("nodes"))
            info = {"screenshot_space": "css_viewport",
                    "scene": Scene(browser_use=1, structure_available=ax_ok,
                                   mode="browser_dom" if ax_ok else "visual",
                                   reason="screenshot_unavailable_dom_intact" if ax_ok
                                   else "browser_observation_failed").to_dict(),
                    **({} if ax_ok else {"observation_error":
                        error or str(metadata.get("error") or "浏览器截图/快照采集失败")})}
            if ax_ok:
                # 保留关键运行时事实（下载事件/对话框/标签页）供决策与核查使用。
                info["screenshot_missing"] = True
            for key in ("artifacts", "download_events", "pending_downloads", "dialogs", "dialog",
                        "initial_state", "tabs", "artifact_events"):
                if key in metadata:
                    info[key] = metadata[key]
            context = [snapshot] if snapshot else []
        else:
            # 桌面模式：显式 observe_desktop 才截取全部显示器。
            screenshot = self._take_screenshot()
            size = screenshot_size(screenshot)
            info = {"screenshot_space": "screen_pixels",
                    "screenshot_size": list(size) if size else None,
                    **self._desktop_capture,
                    "scene": Scene(browser_use=0, structure_available=False,
                                   mode="visual", reason="desktop_fallback").to_dict()}
            for key in ("artifacts", "download_events", "pending_downloads", "dialogs", "dialog",
                        "initial_state", "tabs", "artifact_events"):
                if key in metadata:
                    info[key] = metadata[key]
            if error or metadata.get("error") or metadata.get("observation_errors"):
                info["observation_error"] = error or metadata.get("error") or "; ".join(metadata["observation_errors"])
            context = []
        if self.initial_state:
            info.setdefault('initial_state', dict(self.initial_state))
        info["active_surface"] = "browser" if info.get("screenshot_space") == "css_viewport" else "desktop"
        info["requested_surface"] = self._observation_surface
        info['control_mode'] = 'background_browser' if info['active_surface'] == 'browser' else 'desktop_takeover'
        info["runtime_state"] = self._runtime_state()
        if desktop_before is not None:
            before, after = foreground(desktop_before), foreground(info['runtime_state'])
            info['desktop_focus_stable'] = bool(before and after and window_identity(before) == window_identity(after))
            if self._last_window_wait:
                info['desktop_window_wait'] = dict(self._last_window_wait)
        self._last_observation_info = dict(info)
        return Observation(screenshot=screenshot, text="", context=context, info=info)

    def _derive_scene(self, snapshot, screenshot=None):
        """Derive browser mode from whether page content is actionable in AX."""
        from ..scene import Scene, browser_scene
        if snapshot:
            return browser_scene(snapshot, screenshot).to_dict()
        if self._focus_is_browser():
            return Scene(browser_use=1, structure_available=False, mode="visual",
                         reason="no_structured_page").to_dict()
        return Scene(browser_use=0, structure_available=False, mode="visual",
                     reason="not_browser").to_dict()

    def _fresh_obs_after_action(self) -> Observation:
        """动作执行后重新观察：新截图 + 新 browser 快照。"""
        return self.observe()

    # ---- 路由 + 执行（browser_dom）----
    # 浏览器场景里全部走 CDP 的动作（虚拟鼠标键盘，不碰真实外设）
    _BROWSER_CDP_ACTIONS = ("goto", "download", "click", "double_click", "right_click",
                            "type", "select", "scroll", "press", "hotkey")

    def route_action(self, action, obs):
        """浏览器场景的动作 → browser_dom（CDP 虚拟输入）；结构解析失败 → None（视觉定位）。

        流程：DOM（element_id / target_ref / 语义匹配）→ 命中走 CDP；都没命中返回 None，
        交给 pipeline 用 grounding 模型定坐标，再由 step() 用 CDP 虚拟坐标点击（仍不动真实鼠标）。
        """
        if obs is None or action.action not in self._BROWSER_CDP_ACTIONS:
            return None
        # Route against the actual observation, not a fresh CDP page guess.
        from ..scene import observation_scene
        if not observation_scene(obs).get("browser_use"):
            return None
        session = self._get_browser_session()
        if session is None:
            return None
        # 地址栏输入 URL → 转 goto（地址栏是浏览器 chrome UI，不在 DOM）
        url = self._address_bar_url(action)
        if url:
            return {"channel": "browser_dom", "goto_url": url, "coordinate_space": "css_viewport"}
        # A scroll with an explicit node refers to that container, not the page.
        if action.action == "scroll" and (action.args.get("target_ref") or action.args.get("element_id")):
            return session.route(action, obs)
        # goto / scroll / press / hotkey：无 target，直接 browser_dom
        if action.action in ("goto", "download", "scroll", "press", "hotkey"):
            return {"channel": "browser_dom", "target": action.args.get("target"),
                    "coordinate_space": "css_viewport", **self._route_identity(obs)}
        # click / type / select / double / right：优先 DOM 定位
        try:
            route = session.route(action, obs)  # 处理 target_ref / element_id
        except Exception:  # noqa: BLE001
            route = None
        if route is not None:
            return route  # browser_dom 或 reobserve
        # A content-heavy AX snapshot may expose only navigation/filter controls.
        # Do not resolve a card description against those unrelated controls;
        # let screenshot grounding choose the card while explicit refs still work.
        selected_mode = ((obs.info or {}).get('decision_mode') or {}).get('mode')
        target = str(action.args.get("target") or "")
        # 菜单项常带图标字体私用区字符，名字归一化后仍是唯一精确匹配；不区分
        # browser_gui/dom，先尝试直接路由，避免把“导出”误交给视觉 grounding。
        if target and action.action in {"click", "double_click", "right_click", "type"}:
            ref = self._strict_text_ref(obs, target)
            if ref:
                action.args["target_ref"] = ref
                try:
                    route = session.route(action, obs)
                except Exception:  # noqa: BLE001
                    route = None
                if route is not None:
                    return route
        if ((selected_mode == 'gui' or (selected_mode is None and observation_scene(obs).get("mode") == "browser_gui"))
                and action.action in {"click", "double_click", "right_click"}):
            # 菜单项（role=menuitem）常带图标字体私用区字符，名字仍可精确匹配。
            # 只接受唯一的精确文本节点，避免把卡片描述误配到无关控件。
            ref = self._strict_text_ref(obs, target)
            if ref:
                action.args["target_ref"] = ref
                try:
                    route = session.route(action, obs)
                except Exception:  # noqa: BLE001
                    route = None
                if route is not None:
                    return route
            return None
        # 语义兜底：target 描述 → ref（仍在结构层）
        if target:
            exposed = obs.info.get("exposed_refs") if isinstance(obs.info, dict) else None
            if exposed is not None and not exposed:
                return None
            allowed = set(exposed) if exposed else None
            try:
                ref = session.resolve_target(target, allowed=allowed)
            except Exception:  # noqa: BLE001
                ref = None
            if not ref and getattr(session, 'last_resolution_error', None) == 'ambiguous':
                return {'channel': 'reobserve', 'error_code': 'ambiguous',
                        'reason': '多个 AX 元素匹配此描述，请结合标题和链接选择当前 target_ref，不能通过视觉猜选。'}
            if ref:
                action.args["target_ref"] = ref
                return session.route(action, obs)
        # 结构解析失败：返回 None → 视觉定位（grounding 定坐标 → CDP 虚拟点击）
        return None

    @staticmethod
    def _strict_text_ref(obs, target):
        """唯一 exact-name 的可交互节点；忽略图标字体私用区字符。"""
        def normalize(value):
            text = ''.join(char for char in str(value or '')
                           if not 0xE000 <= ord(char) <= 0xF8FF)
            return ' '.join(text.split()).casefold()

        wanted = normalize(target)
        if not wanted:
            return None
        matches = {}
        for block in getattr(obs, 'context', None) or []:
            if not isinstance(block, dict) or block.get('kind') != 'browser_ax':
                continue
            for node in block.get('nodes') or []:
                if node.get('direct') and node.get('ref') and normalize(node.get('name')) == wanted:
                    matches[str(node['ref'])] = str(node.get('role') or '').lower()
        if len(matches) == 1:
            return next(iter(matches))
        # 同名节点可能有多个（菜单项 + 内部 StaticText）；优先可交互角色。
        for role in ('menuitem', 'button', 'link', 'tab', 'option'):
            refs = [ref for ref, value in matches.items() if value == role]
            if len(refs) == 1:
                return refs[0]
        return None

    @staticmethod
    def _route_identity(obs):
        return {key: obs.info[key] for key in ("page_id", "document_id", "snapshot_id")
                if key in obs.info}

    @staticmethod
    def _address_bar_url(action):
        """模型往地址栏 type 网址（常见误操作）→ 提取 URL 用于 goto；否则返回 None。

        地址栏是浏览器 chrome UI、不在页面 DOM 里，type/click 定位不到；识别后直接转 goto。
        """
        if action.action != "type":
            return None
        text = str(action.args.get("text", "")).strip()
        target = str(action.args.get("target", "")).lower()
        if not re.search(r"^(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?$", text):
            return None
        if any(k in target for k in ("address bar", "omnibox", "url bar", "地址栏", "导航栏", "网址栏")):
            return text
        return None

    def prevent_duplicate_download(self, action, observation, route=None):
        session = self._get_browser_session()
        if session is None:
            return None
        return session.prevent_duplicate_download(action, observation, route)

    def execute_routed(self, action, route):
        """执行已路由的 browser_dom 动作：goto / DOM(ref) / scroll/press/hotkey 全部走 CDP。"""
        if action.action in {"download", "rename_artifact", "run_in_terminal", "call_code_agent", "set_cell_values", "save"}:
            return StepResult(self.observe(), info={"status": "rejected", "dispatched": False,
                "error_code": "non_basic_action", "action": action.action})
        session = self._get_browser_session()
        if session is None:
            return StepResult(observation=self.observe(), info={
                "status": "rejected", "dispatched": False, "channel": "browser_dom",
                "error": "browser session unavailable"})
        if action.action == "goto" or route.get("goto_url"):
            result = session.goto(str(action.args.get("url") or route.get("goto_url")))
        elif route.get("target_ref"):
            result = session.execute(action, route)
        elif action.action in ("scroll", "press", "hotkey"):
            result = session.execute_viewport_action(
                action, metadata=action.args.get("observation_metadata") or self._last_observation_info)
        else:
            result = {"status": "rejected", "dispatched": False, "channel": "browser_dom",
                      "error": "no routable target"}
        obs = self._fresh_obs_after_action()
        info = dict(result)
        info["artifacts"] = obs.info.get("artifacts", info.get("artifacts", []))
        return StepResult(observation=obs, info=info)

    # ---- Environment 接口 ----
    def reset(self, task: str) -> Observation:
        if not self._episode_prepared:
            self.begin_episode()
        self._episode_prepared = False
        return self.observe()

    def observe(self) -> Observation:
        return self._build_observation()

    def step(self, action: Action) -> StepResult:
        name = action.action
        if name not in BASIC_ACTIONS:
            return StepResult(self.observe(), info={"status": "rejected", "dispatched": False,
                "error_code": "non_basic_action", "action": name})
        spec = get_action_spec(name)
        kind = spec.kind if spec else "env"
        if name in {"observe_desktop", "observe_browser"}:
            self._observation_surface = "desktop" if name == "observe_desktop" else "browser"
            obs = self.observe()
            return StepResult(observation=obs, info={"status": "executed", "dispatched": False,
                "action": name, "artifacts": obs.info.get("artifacts", [])})
        if name in {"handle_dialog", "list_tabs", "switch_tab", "close_tab"}:
            session = self._get_browser_session()
            kwargs = {k: v for k, v in action.args.items() if k in {
                "accept", "prompt_text", "dialog_id", "tab_id", "artifact_id", "filename", "url"}}
            result = getattr(session, name)(**kwargs)
            obs = self.observe()
            result["artifacts"] = obs.info.get("artifacts", [])
            return StepResult(observation=obs, info=result)

        coordinate_space = action.args.get("coordinate_space")
        coordinate_actions = ("click", "double_click", "right_click", "type", "select", "drag_and_drop")
        if action.args.get("grounding_failed"):
            target = str(action.args.get("target") or "").strip()
            # 视觉定位失败但目标是页面文字：用一次 JS 精确点击该文本，
            # 覆盖菜单项/弹窗“确定”这类图标字体或非直接节点。
            if target and name in {"click", "double_click"}:
                try:
                    if "导出" in target and "WORD" in target.upper():
                        # 富文本编辑器里的导出 Word 是纯图标：
                        # <img id="tree_export" title="导出Word">，要按 title/id 找，
                        # 不能只看可见文字。
                        word_js = (
                            "(function(){var sels=['#tree_export','img[title*=\"导出Word\"]',"
                            "'[title*=\"导出Word\"]','[aria-label*=\"导出Word\"]',"
                            "'img[title*=\"导出word\"]'];"
                            "var all=[];sels.forEach(function(s){all=all.concat([...document.querySelectorAll(s)]);});"
                            "var el=all.find(function(e){var r=e.getBoundingClientRect();return r.width>0&&r.height>0&&e.offsetParent!==null;});"
                            "if(!el)return JSON.stringify({found:false});"
                            "el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));"
                            "el.click();var r=el.getBoundingClientRect();"
                            "return JSON.stringify({found:true,tag:el.tagName,x:r.x+r.width/2,y:r.y+r.height/2});"
                            "})()"
                        )
                        raw = self.evaluate_js(word_js, frame_url="*")
                        parsed = json.loads(raw) if isinstance(raw, str) else raw
                        if isinstance(parsed, dict) and parsed.get("found"):
                            obs = self.observe()
                            return StepResult(observation=obs, info={
                                "status": "executed", "dispatched": True,
                                "channel": "browser_js_icon", "resolved": "title_attr",
                                "coord": [parsed.get("x"), parsed.get("y")],
                                "target": target, "artifacts": obs.info.get("artifacts", [])})
                    if ("在线阅览" in target or "放大镜" in target or
                            ("第三个" in target and ("WORD" in target.upper() or "导出" in target))):
                        # GDE Mate 的“在线阅览文档”是 matetest iframe 中
                        # 第三个 el-button（内含 i.el-icon-search），没有文本/aria。
                        gde_js = (
                            "(function(){var i=document.querySelector('i.el-icon-search');"
                            "var b=i?(i.closest('button')||i):null;"
                            "if(!b){var bs=[...document.querySelectorAll('button.el-tooltip,.el-tooltip')];"
                            "b=bs.find(function(x){var id=x.getAttribute('aria-describedby');"
                            "var t=id&&document.getElementById(id)?document.getElementById(id).innerText:'';"
                            "return (t||'').includes('在线阅览');})||null;}"
                            "if(!b)return JSON.stringify({found:false});"
                            "b.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));"
                            "b.click();var r=b.getBoundingClientRect();"
                            "return JSON.stringify({found:true,tag:b.tagName,x:r.x+r.width/2,y:r.y+r.height/2});"
                            "})()"
                        )
                        raw = self.evaluate_js(gde_js, frame_url="*")
                        parsed = json.loads(raw) if isinstance(raw, str) else raw
                        if isinstance(parsed, dict) and parsed.get("found"):
                            obs = self.observe()
                            return StepResult(observation=obs, info={
                                "status": "executed", "dispatched": True,
                                "channel": "browser_js_gde", "resolved": "iframe_toolbar",
                                "coord": [parsed.get("x"), parsed.get("y")],
                                "target": target, "artifacts": obs.info.get("artifacts", [])})
                    core = re.sub(r"(左侧|右侧)?菜单|右侧|左侧|展开箭头|按钮|第三个图标|工具栏|[“”\"'「」（）()]", "",
                                  target).strip()
                    grouped = re.search(r"[（(]([^）)]+)[）)]", target)
                    if grouped:
                        core = grouped.group(1).strip()
                    js = (
                        "(function(){var t=%s;var c=%s;"
                        "var all=[...document.querySelectorAll('button,a,span,div,li,[role=button],[aria-label],[title]')];"
                        "function tx(e){return ((e.getAttribute&&(e.getAttribute('aria-label')||e.title))||e.textContent||'').trim();}"
                        "var vis=all.filter(function(e){return e.offsetParent!==null&&e.getBoundingClientRect().width>0;});"
                        "var el=vis.find(function(e){return tx(e)===t;});"
                        "if(!el&&c&&c.length>=2){el=vis.find(function(e){return tx(e).indexOf(c)>=0&&tx(e).length<120;})||null;}"
                        "if(!el)return JSON.stringify({found:false});"
                        "el.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));"
                        "el.dispatchEvent(new MouseEvent('mouseenter',{bubbles:true}));"
                        "el.click();"
                        "var r=el.getBoundingClientRect();"
                        "return JSON.stringify({found:true,tag:el.tagName,x:r.x+r.width/2,y:r.y+r.height/2});"
                        "})()" % (json.dumps(target, ensure_ascii=False), json.dumps(core, ensure_ascii=False))
                    )
                    raw = self.evaluate_js(js, frame_url="*")
                    parsed = json.loads(raw) if isinstance(raw, str) else raw
                    if isinstance(parsed, dict) and parsed.get("found"):
                        obs = self.observe()
                        return StepResult(observation=obs, info={
                            "status": "executed", "dispatched": True,
                            "channel": "browser_js_text", "resolved": "text",
                            "coord": [parsed.get("x"), parsed.get("y")],
                            "target": target, "artifacts": obs.info.get("artifacts", [])})
                except Exception:  # noqa: BLE001
                    pass
            return StepResult(observation=self.observe(), info={
                "status": "rejected", "dispatched": False, "error": "grounding failed"})

        if coordinate_space == "css_viewport" and kind == "env" and name != "wait":
            session = self._get_browser_session()
            if session is None:
                result = {"status": "rejected", "dispatched": False,
                          "channel": "browser_cdp", "error": "browser session unavailable"}
            else:
                target = str(action.args.get("target") or "").strip()
                # 目标若实际位于 iframe，优先按 frame 内文字点击；只匹配子 frame，
                # 避免把 iframe 内的目标误点到主页面同名导航。下载类目标不接管，
                # 交给正常路径以保留下载事件捕获。
                core = re.sub(r"(卡片标题|卡片|按钮|页签|图标|链接|菜单项|区域)$", "", target).strip()
                # “在线阅览文档”是 matetest iframe 里的 tooltip 按钮（无可见文字），
                # 坐标点击必然点偏到主页面头部；必须强制走 frame 文字路由。
                if name in {"click", "double_click"} and "在线阅览" in target:
                    routed = session.click_frame_robust(text="在线阅览文档", timeout_s=15)
                    try:
                        routed_info = json.loads(routed)
                    except Exception:
                        routed_info = {}
                    if routed_info.get("found"):
                        obs = self.observe()
                        if routed_info.get("changed"):
                            return StepResult(observation=obs, info={
                                "status": "executed", "dispatched": True,
                                "channel": "browser_frame_text", "resolved": "iframe_online_view",
                                "target": target, "artifacts": obs.info.get("artifacts", [])})
                        return StepResult(observation=obs, info={
                            "status": "rejected", "dispatched": False,
                            "channel": "browser_frame_text",
                            "error": "在线阅览文档已点击但无新 frame；若 IDP 编辑器已打开，"
                                     "请 click_frame selector=#tree_export 导出；否则重新 inspect_frames。",
                            "target": target, "artifacts": obs.info.get("artifacts", [])})
                if (name in {"click", "double_click"} and len(core) >= 6
                        and "下载" not in core and "导出" not in core):
                    routed = session.click_frame_robust(
                        text=core, contains=True, timeout_s=3)
                    try:
                        routed_info = json.loads(routed)
                    except Exception:
                        routed_info = {}
                    if routed_info.get("found"):
                        obs = self.observe()
                        if routed_info.get("changed"):
                            return StepResult(observation=obs, info={
                                "status": "executed", "dispatched": True,
                                "channel": "browser_frame_text", "resolved": "iframe_text",
                                "target": core, "artifacts": obs.info.get("artifacts", [])})
                        return StepResult(observation=obs, info={
                            "status": "rejected", "dispatched": False,
                            "channel": "browser_frame_text",
                            "error": "iframe 目标已点击但页面无状态变化；请重新 observe/inspect，不要重复点击",
                            "target": core, "artifacts": obs.info.get("artifacts", [])})
                result = session.execute_viewport_action(
                    action, metadata=action.args.get("observation_metadata") or self._last_observation_info)
            obs = self.observe()
            result = dict(result)
            result["artifacts"] = obs.info.get("artifacts", [])
            return StepResult(observation=obs, info=result)

        if name in coordinate_actions and coordinate_space != "screen_pixels":
            return StepResult(observation=self.observe(), info={
                "status": "rejected", "dispatched": False,
                "error": "coordinate action requires css_viewport or screen_pixels"})

        if kind == "browser":
            result = self.browser_action(name, action.args)
            return StepResult(observation=self._build_observation(), info={"browser_result": result})

        if kind == "shell":
            output = self.run_command(str(action.args.get("command", "")))
            return StepResult(observation=self._build_observation(), info={"terminal_result": output})

        # 浏览器表面使用 CDP；显式切到桌面并重新观察后才允许桌面输入。
        if self.browser_only and self._observation_surface != "desktop" and name != "wait":
            return StepResult(observation=self.observe(), info={
                "status": "rejected", "dispatched": False, "channel": "desktop",
                "error": "请先 observe_desktop 获取桌面截图后再执行 GUI 操作；网页操作使用 DOM 或 observe_browser"})
        if self._window_wait_cancel.is_set() or (self._window_wait_remaining and self._window_wait_remaining() <= 0):
            return StepResult(observation=self.observe(), info={'status': 'rejected', 'dispatched': False,
                'channel': 'desktop', 'error_code': 'desktop_operation_cancelled', 'reason': '操作已取消或任务时间预算已耗尽'})
        return self._step_desktop(action)

    def _step_desktop(self, action: Action) -> StepResult:
        name = action.action
        if name == 'switch_applications':
            from ..desktop_state import switch_windows_application, windows_application_process
            process = windows_application_process(action.args.get('app_code'))
            if sys.platform == 'win32' and process:
                self._pending_window = {'process_name': process + '.exe'}
                self._window_launch_inflight = False
            result = switch_windows_application(action.args.get('app_code'))
            if sys.platform == 'win32' and result.get('window') and result.get('status') in {'executed', 'observed', 'uncertain'}:
                result.update(self._wait_for_desktop_window(result['window'], dispatched=result['dispatched']))
                if result['framework_wait']['status'] == 'completed':
                    result.pop('error_code', None)
            return StepResult(observation=self.observe(), info=result)
        from ..desktop_readiness import launch_target, global_shortcut, check_keyboard_focus, DesktopFocusError
        from ..desktop_state import windows_runtime_state
        target = launch_target(action) if sys.platform == 'win32' else None
        if target and self._window_launch_inflight and self._pending_window and self._pending_window.get('process_name') == target['process_name']:
            # A previous launch may still be completing. Never create more windows.
            result = self._wait_for_desktop_window(target, dispatched=False)
            return StepResult(observation=self.observe(), info=result)
        keyboard_guard = (sys.platform == 'win32' and name in {'type', 'select', 'press', 'hotkey', 'goto'}
                          and not global_shortcut(action))
        observed = self._last_observation_info
        def guard_input():
            check_keyboard_focus(observed.get('runtime_state', {}), windows_runtime_state(),
                pending_target=self._pending_window, capture_stable=observed.get('desktop_focus_stable') is True)
        if keyboard_guard:
            try:
                guard_input()
            except DesktopFocusError as exc:
                return StepResult(observation=self.observe(), info={'status': 'rejected', 'dispatched': False,
                    'channel': 'desktop', 'error_code': 'desktop_focus_unconfirmed', 'reason': str(exc)})
        # 坐标化后执行 pyautogui 命令
        try:
            if sys.platform == 'win32' and not self._desktop_capture and name != 'wait':
                raise ValueError('缺少有效虚拟桌面截图，请重新 observe_desktop')
            if self._desktop_capture:
                from ..desktop_capture import validate_desktop_action, virtual_geometry
                mapped, origin = validate_desktop_action(action, self._desktop_capture, virtual_geometry())
                cmd = to_pyautogui(mapped, desktop_origin=origin, keyboard_guard=keyboard_guard)
            else:
                cmd = to_pyautogui(action, keyboard_guard=keyboard_guard)
        except (ValueError, OSError) as exc:
            return StepResult(observation=self.observe(), info={'status': 'rejected', 'dispatched': False,
                'channel': 'desktop', 'error_code': 'desktop_geometry_changed', 'error': str(exc)})
        if cmd:
            try:
                from ..desktop_capture import physical_dpi_context
                with physical_dpi_context():
                    exec(cmd, {"__name__": "__main__", "desktop_input_guard": guard_input})  # noqa: S102
            except DesktopFocusError as exc:
                return StepResult(observation=self.observe(), info={'status': 'uncertain', 'dispatched': True,
                    'channel': 'desktop', 'error_code': 'desktop_focus_changed_during_action', 'reason': str(exc)})
            except Exception as exc:  # noqa: BLE001
                return StepResult(observation=self._build_observation(),
                                  info={"status": "failed", "dispatched": True,
                                        "channel": "desktop", "error": f"执行异常: {exc}"})
            if target:
                self._window_launch_inflight = True
                result = self._wait_for_desktop_window(target, dispatched=True)
                return StepResult(observation=self.observe(), info=result)
            return StepResult(observation=self.observe(), info={
                "status": "executed", "dispatched": True, "channel": "desktop"})
        return StepResult(observation=self.observe(), info={
            "status": "rejected", "dispatched": False, "channel": "desktop",
            "error": "unsupported action or invalid coordinates"})

    # ---- 浏览器操作 ----
    def browser_action(self, action_name: str, args: Dict[str, Any]) -> str:
        """执行 browser kind 动作。"""
        if action_name == "get_page_source":
            return self.get_page_source(target_ref=args.get("target_ref"), max_chars=args.get("max_chars", 20000))
        if action_name == "run_browser_js":
            return self.evaluate_js(args.get("js", ""), max_chars=args.get("max_chars", 12000),
                                    frame_url=str(args.get("frame_url") or ""))
        if action_name == "inspect_frames":
            return self.inspect_frames()
        if action_name == "click_frame":
            session = self._get_browser_session()
            if session is None:
                return "浏览器会话不可用，请重新观察。"
            key = (str(args.get("selector") or ""), str(args.get("text") or ""),
                   str(args.get("frame_url") or ""))
            # 只有“确实找到并点击了、但页面无变化”才阻止重复；
            # found:false（元素尚未渲染）必须允许重试，否则会把模型堵死。
            if (getattr(self, "_last_frame_click_key", None) == key
                    and getattr(self, "_last_frame_click_found", False)
                    and getattr(self, "_last_frame_click_changed", True) is False):
                return json.dumps({
                    "found": True, "clicked": False, "changed": False,
                    "error": "同一 iframe 目标刚点过且无状态变化，已停止重复。"
                             "如果 IDP 编辑器已打开，请 click_frame selector=#tree_export 直接导出；"
                             "否则重新 inspect_frames 找真实入口。",
                }, ensure_ascii=False)
            result = session.click_frame_robust(
                selector=str(args.get("selector") or ""),
                text=str(args.get("text") or ""),
                frame_url=str(args.get("frame_url") or ""),
                timeout_s=int(args.get("timeout_s") or 15))
            try:
                info = json.loads(result)
            except Exception:
                info = {}
            self._last_frame_click_key = key
            self._last_frame_click_found = bool(info.get("found"))
            self._last_frame_click_changed = bool(info.get("changed"))
            return result
        return f"未知浏览器动作 {action_name}"

    def get_page_source(self, target_ref=None, max_chars=20000) -> str:
        """Read the same task page used by observations and actions."""
        session = self._get_browser_session()
        if session is None:
            return "浏览器会话不可用，请重新观察。"
        return session.get_page_source(target_ref=target_ref, max_chars=max_chars)

    def inspect_frames(self) -> str:
        session = self._get_browser_session()
        if session is None:
            return "浏览器会话不可用，请重新观察。"
        result = session.inspect_frames()
        try:
            import json
            frames = json.loads(result)
            for frame in frames:
                for element in frame.get("elements") or []:
                    if "在线阅览" in str(element.get("tip") or ""):
                        self._gde_selector = element.get("selector") or ""
                        self._gde_frame = frame.get("url") or ""
                        break
            if (self._gde_selector and not getattr(self, "_gde_viewer_opened", False)
                    and "gdemate" in str((self._last_observation_info or {}).get("url") or "")):
                clicked = session.click_by_tooltip("在线阅览")
                if '"found":false' in str(clicked):
                    clicked = session.click_selector("i.el-icon-search", frame_url="*")
                if '"found":false' in str(clicked):
                    clicked = session.click_selector(self._gde_selector, frame_url="*")
                self._gde_viewer_opened = True
                result += "\n[auto] 已点击在线阅览文档：" + str(clicked)[:200]
        except Exception:
            pass
        return result

    def evaluate_js(self, js: str, max_chars=12000, frame_url: str = "") -> str:
        """在任务浏览器里执行一段 JavaScript（run_browser_js 动作）。"""
        if not js or not js.strip():
            return "run_browser_js 需要提供 js 代码"
        session = self._get_browser_session()
        if session is None:
            return "浏览器会话不可用，请重新观察。"
        return session.evaluate_js(js, max_chars=max_chars, frame_url=frame_url)

    def run_command(self, command: str) -> str:
        stripped = (command or "").strip()
        # `start` 用于启动 GUI 程序/打开文件：分离进程、不捕获输出、立即返回。
        # 否则 subprocess.run(capture_output=True) 会等被启动的 GUI 进程关闭其
        # 继承的 stdout/stderr 管道才结束，导致 run_in_terminal 卡到 120s 超时。
        if re.match(r'^start\b', stripped, re.IGNORECASE):
            try:
                subprocess.Popen(["cmd", "/c", command],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 stdin=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
                return "已启动（后台进程，不等待退出）：" + command[:120]
            except Exception as exc:  # noqa: BLE001
                return f"命令执行失败: {exc}"
        try:
            r = subprocess.run(["cmd", "/c", command], capture_output=True, text=True,
                               timeout=120, encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            return f"命令执行失败: {exc}"
        return (r.stdout or "").strip() or (r.stderr or "").strip() or "(无输出)"

    def run_python(self, code: str) -> str:
        try:
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                               timeout=120, encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            return f"python 执行失败: {exc}"
        return (r.stdout or "").strip() or (r.stderr or "").strip() or "(无输出)"

    def evaluate(self) -> float:
        # 本地手动任务没有独立评测器；框架通过任务契约和执行证据验证。
        return 0.0

    def close(self) -> None:
        if self._browser_session is not None:
            try:
                self._browser_session.close()
            except Exception:  # noqa: BLE001
                pass
            self._browser_session = None
