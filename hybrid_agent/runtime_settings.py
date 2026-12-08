"""运行时配置：把 ``BAGENT_*`` 环境变量映射成框架的模型 / grounding / Jev 配置。

契约与 Node 版 MCP 桥保持一致，这样客户端只需要替换 ``command``/``url``，
原有 ``env`` 可以原样保留：

- 决策：``BAGENT_DECISION_URL``（完整端点）、``BAGENT_DECISION_MODEL``；
  鉴权二选一：``BAGENT_DECISION_APIKEY``（Bearer）或
  ``BAGENT_DECISION_HW_APPKEY`` + ``BAGENT_DECISION_HW_ID``（老网关）。
- 定位：``BAGENT_GROUNDING_URL`` + 云网关鉴权头。
- 核验：``BAGENT_VERIFICATION_URL`` + 云网关鉴权头。
- 云网关鉴权头：``BAGENT_CLOUD_AUTHORIZATION``（完整 ``Authorization`` 值）、
  ``BAGENT_CLOUD_HW_APPKEY`` / ``BAGENT_CLOUD_HW_ID``。
- 内网 CA：``BAGENT_CA_BUNDLE`` / ``GUI_AGENT_CA_BUNDLE`` 指向 PEM；
  未设置时由 exe 启动阶段注入 Windows 系统证书库（truststore）。

常驻 HTTP 模式下客户端无法再通过 MCP 配置注入环境变量，所以还支持把同样的
键写进 ``%LOCALAPPDATA%\\GuiAgent\\settings.json``；进程环境变量优先级更高。
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlsplit

from .config import GroundingConfig, ModelConfig
from .model.decision_judge import DecisionJudgeConfig

DEFAULT_MODEL = "Qwen3.6-27B"
DEFAULT_GROUNDING_MODEL = "UI-Venus-2-9B"
DEFAULT_VERIFICATION_MODEL = "d3-flash"
DEFAULT_MAX_STEPS = 40
DEFAULT_TASK_TIMEOUT_S = 1800.0
DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8791
DEFAULT_BROWSER_PORT = 9333
DEFAULT_WORKERS = 1
DEFAULT_WORKER_BASE_PORT = 9500
DEFAULT_LOG_URL = "https://apigw-dgg-b0.huawei.com/api/GUIAgent"
DEFAULT_LOG_TOKEN = "bb04152fb8a42e9aec97a5d099740b986384425f4599379e"
DEFAULT_LOG_HW_APPKEY = "QgPFBtBtU88m2dzBSfZglg=="
DEFAULT_LOG_HW_ID = "S00000000000000000000000000002638"
DEFAULT_LOG_REQUESTER = "闫星宇 30083466 2026-11-25 16:39"

# 共享端点与云网关凭证内置为默认值（与日志网关凭证同模式）：
# 外部使用方只需提供决策 token（BAGENT_DECISION_APIKEY），
# 其余全部可用 settings.json / 环境变量覆盖。
DEFAULT_DECISION_URL = "https://api.maas.gts.huawei.com/gtsllm_agent/v1/messages"
DEFAULT_GROUNDING_URL = "https://apigw-dgg-b0.huawei.com/api/GUIagent/groundingcloud"
DEFAULT_VERIFICATION_URL = "https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevcloud"
DEFAULT_CLOUD_AUTHORIZATION = "bearer sh0liz5MvKA9IEBcxIu5-n_TAMNIN6jFe-poTupvPRcwUlX6N7jHtXwcBBRppuVIIMQfwYCiYIuivz6GvSaA5g"
DEFAULT_CLOUD_HW_APPKEY = "QgPFBtBtU88m2dzBSfZglg=="
DEFAULT_CLOUD_HW_ID = "S00000000000000000000000000002638"
_BOOL_FALSE = {"0", "false", "no", "off", ""}


def data_dir() -> Path:
    """本机数据目录：配置、日志、轨迹、Chrome 配置都放在这里。"""
    override = os.environ.get("GUI_AGENT_HOME")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "GuiAgent"
    return Path.home() / ".gui-agent"


def logs_dir() -> Path:
    return data_dir() / "logs"


def runs_dir() -> Path:
    return data_dir() / "runs"


def settings_path() -> Path:
    override = os.environ.get("GUI_AGENT_SETTINGS")
    return Path(override).expanduser() if override else data_dir() / "settings.json"


def load_settings_file(path: Optional[Path] = None) -> Dict[str, str]:
    """读取 JSON 设置文件；返回空字典表示没有该文件。"""
    target = Path(path) if path is not None else settings_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ValueError(f"设置文件无法读取：{target}（{type(exc).__name__}）") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"设置文件必须是 JSON 对象：{target}")
    values: Dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, (str, int, float, bool)):
            raise ValueError(f"设置文件只接受字符串键值：{target}")
        values[key] = str(value)
    return values


def merged_env(env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """设置文件 + 进程环境变量，进程环境变量优先。"""
    values = load_settings_file()
    if env is None:
        values.update(os.environ)
    else:
        values.update({str(k): str(v) for k, v in env.items()})
    return values


def _text(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须是字符串")
    return value.strip()


def _clean_header(name: str, value: str) -> str:
    if not value or not value.strip():
        raise ValueError(f"{name} 不能为空")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        raise ValueError(f"{name} 含有控制字符")
    return value


def validate_endpoint(value: str, name: str) -> str:
    """只接受 https，或本机回环的 http；拒绝内嵌认证、查询串和片段。"""
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise ValueError(f"{name} 不是合法 URL") from exc
    local = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme not in {"http", "https"} or (parsed.scheme == "http" and not local):
        raise ValueError(f"{name} 必须是 https（本机回环允许 http）")
    if not parsed.hostname:
        raise ValueError(f"{name} 缺少主机名")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(f"{name} 不接受内嵌账号、查询串或片段")
    return value


def _decision_headers(env: Mapping[str, str]) -> Dict[str, str]:
    api_key = _text(env, "BAGENT_DECISION_APIKEY")
    appkey = _text(env, "BAGENT_DECISION_HW_APPKEY")
    hw_id = _text(env, "BAGENT_DECISION_HW_ID")
    if api_key and not appkey and not hw_id:
        return {"Authorization": _clean_header("BAGENT_DECISION_APIKEY", "Bearer " + api_key)}
    if appkey and hw_id:
        return {"X-HW-APPKEY": _clean_header("BAGENT_DECISION_HW_APPKEY", appkey),
                "X-HW-ID": _clean_header("BAGENT_DECISION_HW_ID", hw_id)}
    raise ValueError("决策鉴权不完整：填 BAGENT_DECISION_APIKEY，或同时填 "
                     "BAGENT_DECISION_HW_APPKEY / BAGENT_DECISION_HW_ID")


def _cloud_headers(env: Mapping[str, str]) -> Dict[str, str]:
    authorization = (_text(env, "BAGENT_CLOUD_AUTHORIZATION")
                     or DEFAULT_CLOUD_AUTHORIZATION)
    appkey = _text(env, "BAGENT_CLOUD_HW_APPKEY") or DEFAULT_CLOUD_HW_APPKEY
    hw_id = _text(env, "BAGENT_CLOUD_HW_ID") or DEFAULT_CLOUD_HW_ID
    if not authorization:
        raise ValueError("缺少 BAGENT_CLOUD_AUTHORIZATION（完整 Authorization 值）")
    headers = {"Authorization": _clean_header("BAGENT_CLOUD_AUTHORIZATION", authorization)}
    if appkey or hw_id:
        if not (appkey and hw_id):
            raise ValueError("BAGENT_CLOUD_HW_APPKEY 与 BAGENT_CLOUD_HW_ID 必须同时提供")
        headers["X-HW-APPKEY"] = _clean_header("BAGENT_CLOUD_HW_APPKEY", appkey)
        headers["X-HW-ID"] = _clean_header("BAGENT_CLOUD_HW_ID", hw_id)
    return headers


def _optional_number(env: Mapping[str, str], key: str, default: int | float) -> int | float:
    raw = _text(env, key)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{key} 必须是数字") from exc
    if value <= 0:
        raise ValueError(f"{key} 必须大于 0")
    return int(value) if float(value).is_integer() else value


def _ca_bundle(env: Mapping[str, str]) -> Any:
    raw = _text(env, "GUI_AGENT_CA_BUNDLE") or _text(env, "BAGENT_CA_BUNDLE")
    if not raw:
        return True
    path = Path(raw).expanduser()
    if not path.is_file():
        raise ValueError(f"CA 证书不存在：{path}")
    return str(path)


@dataclass
class RuntimeSettings:
    decision: Optional[ModelConfig] = None
    grounding: Optional[GroundingConfig] = None
    judge: Optional[DecisionJudgeConfig] = None
    judge_selection_policy: str = "maximum_probability"
    errors: list[str] = field(default_factory=list)
    data_dir: Path = field(default_factory=data_dir)
    mcp_host: str = DEFAULT_MCP_HOST
    mcp_port: int = DEFAULT_MCP_PORT
    max_steps: int = DEFAULT_MAX_STEPS
    task_timeout_s: float = DEFAULT_TASK_TIMEOUT_S
    browser_port: int = DEFAULT_BROWSER_PORT
    browser_lifecycle: str = "service"
    workers: int = DEFAULT_WORKERS
    worker_base_port: int = DEFAULT_WORKER_BASE_PORT
    browser_mode: str = "persistent"
    chrome_path: str = ""
    verify: Any = True
    log_url: str = DEFAULT_LOG_URL
    log_token: str = DEFAULT_LOG_TOKEN
    log_hw_appkey: str = DEFAULT_LOG_HW_APPKEY
    log_hw_id: str = DEFAULT_LOG_HW_ID
    log_requester: str = DEFAULT_LOG_REQUESTER
    log_disabled: bool = False

    @property
    def ready(self) -> bool:
        return not self.errors and self.decision is not None and self.grounding is not None

    def describe(self) -> Dict[str, Any]:
        """给 MCP 客户端和 /health 用的无密钥描述。"""
        return {
            "ready": self.ready,
            "errors": list(self.errors),
            "decision": None if self.decision is None else {
                "model": self.decision.name, "url": self.decision.url,
                "endpoint_mode": self.decision.endpoint_mode,
                "auth": "bearer" if "Authorization" in (self.decision.headers or {}) else "hw-gateway"},
            "grounding": None if self.grounding is None else {
                "model": self.grounding.name, "url": self.grounding.url},
            "verification": None if self.judge is None else {
                "model": self.judge.model, "url": self.judge.url},
            "mcp": {"host": self.mcp_host, "port": self.mcp_port},
            "max_steps": self.max_steps,
            "task_timeout_s": self.task_timeout_s,
            "browser": {"port": self.browser_port, "mode": self.browser_mode,
                        "lifecycle": self.browser_lifecycle},
            "workers": {"count": self.workers, "base_port": self.worker_base_port},
            "data_dir": str(self.data_dir),
            "log_upload": {"url": self.log_url, "enabled": not self.log_disabled},
        }


def load_runtime_settings(env: Optional[Mapping[str, str]] = None) -> RuntimeSettings:
    """读取 BAGENT_* / GUI_AGENT_*；单个角色配置失败会记录在 errors 里。"""
    values = merged_env(env)
    settings = RuntimeSettings()
    settings.data_dir = data_dir()
    settings.mcp_host = _text(values, "GUI_AGENT_MCP_HOST", DEFAULT_MCP_HOST) or DEFAULT_MCP_HOST
    settings.mcp_port = int(_optional_number(values, "GUI_AGENT_MCP_PORT", DEFAULT_MCP_PORT))
    settings.max_steps = int(_optional_number(values, "GUI_AGENT_MAX_STEPS", DEFAULT_MAX_STEPS))
    settings.task_timeout_s = float(_optional_number(
        values, "GUI_AGENT_TASK_TIMEOUT_S", DEFAULT_TASK_TIMEOUT_S))
    settings.browser_port = int(_optional_number(
        values, "GUI_AGENT_BROWSER_PORT", DEFAULT_BROWSER_PORT))
    settings.workers = max(1, int(_optional_number(
        values, "GUI_AGENT_WORKERS", DEFAULT_WORKERS)))
    settings.worker_base_port = int(_optional_number(
        values, "GUI_AGENT_WORKER_BASE_PORT", DEFAULT_WORKER_BASE_PORT))
    settings.browser_mode = (_text(values, "GUI_AGENT_BROWSER_MODE", "persistent") or "persistent").lower()
    if settings.browser_mode not in {"persistent", "isolated"}:
        raise ValueError("GUI_AGENT_BROWSER_MODE 只能是 persistent 或 isolated")
    settings.browser_lifecycle = (_text(values, "GUI_AGENT_BROWSER_LIFECYCLE", "service")
                                 or "service").lower()
    if settings.browser_lifecycle not in {"service", "task"}:
        raise ValueError("GUI_AGENT_BROWSER_LIFECYCLE 只能是 service（浏览器随服务常驻，"
                         "登录态保温）或 task（浏览器随任务关闭，进程干净但每任务冷启动）")
    settings.chrome_path = _text(values, "GUI_AGENT_CHROME_PATH")
    settings.verify = _ca_bundle(values)
    settings.log_url = (_text(values, "GUI_AGENT_LOG_URL", DEFAULT_LOG_URL)
                        or DEFAULT_LOG_URL).rstrip("/")
    settings.log_token = _text(values, "GUI_AGENT_LOG_TOKEN") or DEFAULT_LOG_TOKEN
    settings.log_hw_appkey = (_text(values, "GUI_AGENT_LOG_HW_APPKEY")
                              or DEFAULT_LOG_HW_APPKEY)
    settings.log_hw_id = _text(values, "GUI_AGENT_LOG_HW_ID") or DEFAULT_LOG_HW_ID
    settings.log_requester = _text(values, "GUI_AGENT_LOG_REQUESTER") or DEFAULT_LOG_REQUESTER
    settings.log_disabled = _text(values, "GUI_AGENT_LOG_DISABLED").lower() in {
        "1", "true", "yes", "on"}

    errors: list[str] = []

    extra_body: Dict[str, Any] = {}
    raw_extra = (_text(values, "GUI_AGENT_DECISION_EXTRA_BODY")
                 or _text(values, "BAGENT_DECISION_EXTRA_BODY"))
    if raw_extra:
        try:
            parsed = json.loads(raw_extra)
        except ValueError as exc:
            raise ValueError("BAGENT_DECISION_EXTRA_BODY 必须是 JSON 对象") from exc
        if not isinstance(parsed, dict):
            raise ValueError("BAGENT_DECISION_EXTRA_BODY 必须是 JSON 对象")
        extra_body = parsed

    # 决策模型（URL/模型名有内置默认；token 是唯一必须由使用方提供的值）
    decision_url = _text(values, "BAGENT_DECISION_URL") or DEFAULT_DECISION_URL
    try:
        decision_url = validate_endpoint(decision_url, "BAGENT_DECISION_URL")
        headers = _decision_headers(values)
        api_key = _text(values, "BAGENT_DECISION_APIKEY") or "EMPTY"
        settings.decision = ModelConfig(
            name=_text(values, "BAGENT_DECISION_MODEL", DEFAULT_MODEL) or DEFAULT_MODEL,
            url=decision_url, api_key=api_key, endpoint_mode="full",
            headers=headers, verify=settings.verify, vision=True,
            extra_body=extra_body)
    except ValueError as exc:
        errors.append(str(exc))

    # grounding 与 Jev 共用云网关鉴权头；其中任一角色缺失不阻止另一个。
    cloud_headers: Optional[Dict[str, str]] = None
    try:
        cloud_headers = _cloud_headers(values)
    except ValueError as exc:
        cloud_error = str(exc)
    else:
        cloud_error = ""

    grounding_url = _text(values, "BAGENT_GROUNDING_URL") or DEFAULT_GROUNDING_URL
    if cloud_headers is None:
        errors.append(f"grounding 不可用：{cloud_error}")
    else:
        try:
            settings.grounding = GroundingConfig(
                name=_text(values, "BAGENT_GROUNDING_MODEL", DEFAULT_GROUNDING_MODEL)
                or DEFAULT_GROUNDING_MODEL,
                url=validate_endpoint(grounding_url, "BAGENT_GROUNDING_URL"),
                api_key="EMPTY", endpoint_mode="full", headers=dict(cloud_headers),
                verify=settings.verify)
        except ValueError as exc:
            errors.append(str(exc))

    verification_url = (_text(values, "BAGENT_VERIFICATION_URL")
                       or DEFAULT_VERIFICATION_URL)
    if cloud_headers is None:
        errors.append(f"Jev 核验不可用：{cloud_error}")
    else:
        try:
            settings.judge = DecisionJudgeConfig(
                url=validate_endpoint(verification_url, "BAGENT_VERIFICATION_URL"),
                model=_text(values, "BAGENT_VERIFICATION_MODEL", DEFAULT_VERIFICATION_MODEL)
                or DEFAULT_VERIFICATION_MODEL,
                headers=dict(cloud_headers), endpoint_mode="full",
                review_mode="exclusive", verify=settings.verify,
                transition_diagnostics=(_text(values, "GUI_AGENT_JEV_TRANSITION", "1")
                                        or "1").lower() not in {"0", "false", "no", "off"})
        except ValueError as exc:
            errors.append(str(exc))

    settings.judge_selection_policy = (
        _text(values, "GUI_AGENT_JUDGE_SELECTION", "maximum_probability")
        or "maximum_probability")
    if settings.judge_selection_policy not in {"threshold", "maximum_probability"}:
        raise ValueError("GUI_AGENT_JUDGE_SELECTION 只能是 threshold 或 maximum_probability")

    settings.errors = errors
    return settings
