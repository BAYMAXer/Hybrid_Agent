#!/usr/bin/env node
/*
 * browser-agent-mcp.mjs — Browser Agent stdio MCP 服务 + WebSocket 桥（零 npm 依赖）
 *
 * 架构（对应 browser-agent-integration-v1.md）：
 *   主 Agent / DSH ── stdio(MCP) ──▶ 本进程 ── WebSocket ──▶ Chrome 插件(command-bridge.js)
 * 本进程同时是：
 *   1) stdio MCP 服务端（stdin/stdout，newline-delimited JSON-RPC 2.0）
 *   2) WebSocket 服务端（127.0.0.1:<BAGENT_WS_PORT>/ws，默认 17902），插件主动连入
 *
 * 插件侧协议（与 command-bridge.js 配套）：
 *   插件 → 桥：{"type":"hello",...,"capabilities":["model-rpc-v1"]}
 *   桥  → 插件：{"type":"cmd","id","action","payload"}
 *   插件 → 桥：{"type":"result","id","ok","data","error"} / {"type":"event","event","data"}
 *   插件 → 桥：model.request/cancel；桥 → 插件：model.ready/result（模型代理，凭证不出本进程）
 *
 * 环境变量：
 *   BAGENT_WS_HOST         默认 127.0.0.1
 *   BAGENT_WS_PORT         默认 17902
 *   AUTO_LAUNCH_CHROME     插件未连接时自动打开浏览器（默认开启；0/false/no 关闭）
 *   CHROME_PATH            浏览器可执行文件路径（缺省自动探测 Chrome/Edge）
 *   BAGENT_DECISION_URL / BAGENT_DECISION_MODEL / BAGENT_DECISION_HW_APPKEY / BAGENT_DECISION_HW_ID
 *   BAGENT_DECISION_APIKEY 决策角色改用 API Key（HW_APPKEY/HW_ID 都为空时生效；
 *                          回包是 Anthropic Messages 形状时自动归一化，请求仍按 OpenAI 形状发）
 *   BAGENT_GROUNDING_URL / BAGENT_VERIFICATION_URL
 *   BAGENT_CLOUD_AUTHORIZATION / BAGENT_CLOUD_HW_APPKEY / BAGENT_CLOUD_HW_ID
 *                          三个模型角色的端点与网关鉴权（详见 model-proxy.mjs；
 *                          由 MCP 客户端配置传入，扩展内不再写死任何凭证）
 *
 * 注意：stdout 只输出 MCP 协议 JSON；所有日志走 stderr。
 */
import { createServer, request as httpRequest } from 'node:http';
import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createModelProxy, MAX_MODEL_MESSAGE_BYTES } from './model-proxy.mjs';
import { createProjectLogStore } from './log-store.mjs';

// ---------------------------------------------------------------------------
// 配置与日志
// ---------------------------------------------------------------------------
const WS_HOST = process.env.BAGENT_WS_HOST || '127.0.0.1';
// 主端口 + 兼容端口：插件存储可能残留旧 daemon 时代的端口（如 17901），
// 同时监听两个端口，插件无论配的哪个都能连上（可用 BAGENT_WS_PORTS 覆盖，逗号分隔）。
const WS_PORT = Number(process.env.BAGENT_WS_PORT || 17902);
const FALLBACK_PORTS = (process.env.BAGENT_WS_PORTS || '17901')
  .split(',').map((s) => Number(s.trim())).filter((n) => Number.isInteger(n) && n > 0 && n !== WS_PORT);
const WS_PATH = '/ws';
const WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';
const SERVER_INFO = { name: 'browser-agent', version: '0.2.0' };
// 客户端会把这段文字并进系统提示（dsh-mcp-client：server instructions join the system
// prompt），因此它比任何技能描述都早、都稳——放不住"必须先读技能"这类硬约束，只放
// 调用协议本身。
const SERVER_INSTRUCTIONS = [
  '本服务把网页任务交给用户真实 Chrome 里已登录的扩展执行。调用协议：',
  '1) start_browser_flow 的 raw_user_message 逐字复制用户本轮原话，禁止润色/缩写/翻译/手工换算相对时间；用户给了链接就原样放进 source_urls，原话里也保留。',
  '2) 返回 kind=pending 后继续调 wait_browser_flow（默认 240s，大文件下载可多轮等待）。',
  '3) kind=needs_user_input 时把 waiting 原因转述给用户，用户回复后用 continue_browser_flow 传其原话恢复。',
  '4) kind=complete_text 时把 answer 原样转达，不要删掉末尾的「文件已保存到：<路径>」。',
  '详细判定规则见技能 browser-web-tasks；任务是一次完整的网页操作就一次 start，不要拆成多次调用。',
].join('\n');
const STARTED_AT = Date.now();
// 插件未连接时是否自动打开浏览器（默认开启；设 AUTO_LAUNCH_CHROME=0/false/no 可关）
const AUTO_LAUNCH_CHROME = !['0', 'false', 'no'].includes(String(process.env.AUTO_LAUNCH_CHROME || '').toLowerCase());
// 显式指定浏览器可执行文件路径（缺省自动探测 Chrome / Edge）
const CHROME_PATH = process.env.CHROME_PATH || '';
// Browser Agent 扩展目录（用于 --load-extension 兜底；默认相对本脚本定位，随仓库走）
const HERE = dirname(fileURLToPath(import.meta.url)); // …/browser-agent-mcp
const EXT_DIR = process.env.BROWSER_AGENT_EXT_DIR || join(HERE, '..', 'browser-agent-flat');

// ── CRX 分发（企业策略装机）───────────────────────────────────────────────
// Chrome 的 ExtensionInstallForcelist 策略把更新源指向本端口（公司自管扩展
// 同样走 127.0.0.1 更新源，本机 Chrome 已验证该模式）：浏览器从这里拉
// update.xml 和 .crx，实现「注册表装机、免商店、免拖拽」。
// dist/ 在仓库根（本脚本上级），CRX 由 package-crx.py 生成。
const DIST_DIR = join(HERE, '..', 'dist');
// 交付包布局里 CRX 直接放在包根（与本目录平级），因此按顺序搜多个候选目录。
// （注意声明顺序：CRX_DIRS 引用 DIST_DIR，必须放在其后——写反了是 TDZ 运行时崩溃，
//  node --check 查不出来，新起的桥进程会秒崩，GTS 表现为「连不上」。）
const CRX_DIRS = [DIST_DIR, join(HERE, '..'), HERE];
// 扩展 ID 由打包私钥钉死（见 package-crx.py），与 manifest "key" 一致，永不变化
const EXTENSION_ID = 'cmipmgkpmmdgipefgnhjcjgihblipfhg';

// 模型代理：插件把 model.request 发到本进程，由这里按 BAGENT_* 环境变量配置的
// 端点/凭证转发——凭证只存在于 MCP 进程环境（MCP 客户端私有配置），扩展拿不到。
const modelProxy = createModelProxy();

// 项目日志落盘：扩展经同一条 WebSocket 发 projectlog 消息，本进程直接写盘，
// 不再需要单独的 Python native-host 进程。目录由 BAGENT_LOG_DIR 或 log-config.json 决定。
const projectLog = createProjectLogStore();

function latestCrx() {
  // 各候选目录里所有 browser-agent-<版本>.crx 中挑版本号最大的一个
  let best = null;
  let bestKey = null;
  for (const dir of CRX_DIRS) {
    let names;
    try { names = readdirSync(dir); } catch { continue; }
    for (const f of names) {
      if (!/^browser-agent-[\d.]+\.crx$/.test(f)) continue;
      const key = f.replace(/^browser-agent-|\.crx$/g, '').split('.').map(Number);
      let newer = bestKey === null;
      if (!newer) {
        for (let i = 0; i < Math.max(key.length, bestKey.length); i++) {
          const d = (key[i] || 0) - (bestKey[i] || 0);
          if (d) { newer = d > 0; break; }
        }
      }
      if (newer) { best = { name: f, dir, version: key.join('.') }; bestKey = key; }
    }
  }
  return best;
}

function crxFilePath(name) {
  for (const dir of CRX_DIRS) {
    const p = join(dir, name);
    if (existsSync(p)) return p;
  }
  return null;
}

function extensionUpdateXml() {
  const latest = latestCrx();
  if (!latest) return null;
  const codebase = `http://127.0.0.1:${WS_PORT}/extension/${latest.name}`;
  return '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<gupdate xmlns="http://www.google.com/update2/response" protocol="2.0">\n' +
    `  <app appid="${EXTENSION_ID}">\n` +
    `    <updatecheck codebase="${codebase}" version="${latest.version}" />\n` +
    '  </app>\n</gupdate>\n';
}
// 接入令牌：跨机部署时必须设置（插件侧「命令桥地址/令牌」填同样的值）
const WS_TOKEN = String(process.env.BAGENT_WS_TOKEN || '');
// 观测模式：auto=每步截图后选 GUI/DOM；dom=只用 DOM（后台标签页更稳）；gui=必须截图
// 留空时：current 作用域用 auto，new_tab（后台标签）用 dom
const OBSERVATION_MODE = String(process.env.BAGENT_OBSERVATION_MODE || '').toLowerCase();

function log(...args) {
  process.stderr.write('[browser-agent-mcp] ' + args.map((a) => (typeof a === 'string' ? a : JSON.stringify(a))).join(' ') + '\n');
}

// 稳定性兜底：任何未捕获异常都不能让 MCP 进程直接退出（退出会导致主 Agent 丢连接）
process.on('uncaughtException', (e) => {
  log('未捕获异常（已忽略，服务继续）：', (e && e.stack) || String(e));
});
process.on('unhandledRejection', (e) => {
  log('未处理的 Promise 拒绝（已忽略，服务继续）：', (e && e.stack) || String(e));
});

// ---------------------------------------------------------------------------
// WebSocket 服务端（RFC 6455，最小实现：握手 + 文本帧 + ping/pong + close）
// ---------------------------------------------------------------------------
class WsConnection {
  constructor(socket) {
    this.socket = socket;
    this.buf = Buffer.alloc(0);
    this.frame = null;
    this.closed = false;
    this.onFrame = null; // (fin, opcode, payloadBuffer) => void
    this.textParts = null;
    this.textBytes = 0;
  }

  _writeFrame(opcode, payloadBuf) {
    if (this.closed) return;
    const len = payloadBuf.length;
    let header;
    if (len < 126) {
      header = Buffer.from([0x80 | opcode, len]);
    } else if (len < 65536) {
      header = Buffer.alloc(4);
      header[0] = 0x80 | opcode;
      header[1] = 126;
      header.writeUInt16BE(len, 2);
    } else {
      header = Buffer.alloc(10);
      header[0] = 0x80 | opcode;
      header[1] = 127;
      header.writeBigUInt64BE(BigInt(len), 2);
    }
    try { this.socket.write(Buffer.concat([header, payloadBuf])); } catch (_) {}
  }

  sendText(str) { this._writeFrame(0x1, Buffer.from(str, 'utf8')); }
  sendPing() { this._writeFrame(0x9, Buffer.alloc(0)); }
  sendClose(code = 1000) { const p = Buffer.alloc(2); p.writeUInt16BE(code, 0); this._writeFrame(0x8, p); }

  // 流式帧解析：跨 TCP 分片重组 + continuation 帧拼接 + 严格协议校验。
  // 模型消息（含 base64 截图）可达数十 MB，必须有 MAX_MODEL_MESSAGE_BYTES 上限（1009）
  // 与非法帧拒绝（1002），否则坏帧/超大帧会拖垮桥进程。
  feed(chunk) {
    if (this.closed) return;
    if (this.buf.length) { chunk = Buffer.concat([this.buf, chunk]); this.buf = Buffer.alloc(0); }
    while (chunk.length && !this.closed) {
      if (!this.frame) {
        if (chunk.length < 2) { this.buf = chunk; return; }
        const b0 = chunk[0], b1 = chunk[1], opcode = b0 & 15, fin = !!(b0 & 128);
        const code = b1 & 127, lengthBytes = code === 126 ? 2 : code === 127 ? 8 : 0;
        const start = 2 + lengthBytes, headerSize = start + 4;
        if (!(b1 & 128) || (b0 & 112) || ![0, 1, 8, 9, 10].includes(opcode)) return this.rejectFrame(1002);
        if (chunk.length < headerSize) { this.buf = chunk; return; }
        const length = code === 127 ? Number(chunk.readBigUInt64BE(2)) : code === 126 ? chunk.readUInt16BE(2) : code;
        if (opcode >= 8 && (!fin || length > 125)) return this.rejectFrame(1002);
        if (opcode === 0 && !this.textParts || opcode === 1 && this.textParts) return this.rejectFrame(1002);
        if (length > MAX_MODEL_MESSAGE_BYTES || opcode === 0 && this.textBytes + length > MAX_MODEL_MESSAGE_BYTES) return this.rejectFrame(1009);
        this.frame = { fin, opcode, mask: Buffer.from(chunk.subarray(start, headerSize)), length, remaining: length, parts: [] };
        chunk = chunk.subarray(headerSize);
      }
      const f = this.frame;
      const take = Math.min(f.remaining, chunk.length);
      if (take) f.parts.push(chunk.subarray(0, take));
      f.remaining -= take;
      chunk = chunk.subarray(take);
      if (f.remaining) return;
      this.frame = null;
      const payload = Buffer.concat(f.parts, f.length);
      for (let i = 0; i < payload.length; i++) payload[i] ^= f.mask[i & 3];
      this._dispatch(f.fin, f.opcode, payload);
    }
  }

  rejectFrame(code) {
    this.sendClose(code);
    this.closed = true;
    this.socket.destroy();
  }

  _dispatch(fin, opcode, payload) {
    if (opcode === 0x8) { // close
      try { this.sendClose(); } catch (_) {}
      this.closed = true;
      try { this.socket.end(); } catch (_) {}
      return;
    }
    if (opcode === 0x9) { // ping -> pong
      try { this._writeFrame(0xa, payload); } catch (_) {}
      return;
    }
    if (opcode === 0xa) return; // pong
    if (opcode === 0x1 && fin) { this.onFrame?.(payload.toString('utf8')); return; }
    if (opcode === 0x1) { this.textParts = []; this.textBytes = 0; }
    if (payload.length) this.textParts.push(payload);
    this.textBytes += payload.length;
    if (fin) {
      const text = Buffer.concat(this.textParts, this.textBytes).toString('utf8');
      this.textParts = null;
      this.textBytes = 0;
      this.onFrame?.(text);
    }
  }
}

// ---------------------------------------------------------------------------
// 插件连接：多会话注册表（同一台或多台机器上的浏览器都可接入）
// ---------------------------------------------------------------------------
const sessions = new Map(); // sid -> {sid, conn, label, ua, version, remote, since, lastSeen}
let activeSid = null;       // 未指定 target 时的默认会话
let pluginKeepalive = null;
const pending = new Map(); // cmd_id -> {resolve, reject, timer}
let seq = 0;

function labelOf(ua) {
  const u = String(ua || '');
  const m = /Chrome\/([\d.]+)/.exec(u);
  const os = /Windows NT 10/.test(u) ? 'Windows' : /Windows/.test(u) ? 'Windows(旧)' : /Mac OS X/.test(u) ? 'macOS' : /Linux/.test(u) ? 'Linux' : '未知系统';
  return (m ? 'Chrome ' + m[1].split('.')[0] : 'Chrome') + ' · ' + os;
}

function liveSessions() {
  const out = [];
  for (const s of sessions.values()) if (!s.conn.closed) out.push(s);
  return out;
}
function countSessions() { return liveSessions().length; }

function getSession(target) {
  const live = liveSessions();
  if (!live.length) return null;
  if (!target) {
    const a = activeSid && live.find((s) => s.sid === activeSid);
    return a || live[0];
  }
  const key = String(target).trim();
  const exact = live.find((s) => s.sid === key);
  if (exact) return exact;
  const lower = key.toLowerCase();
  return live.find((s) => (s.label || '').toLowerCase().includes(lower) || (s.remote || '').toLowerCase().includes(lower)) || null;
}

function sessionList() {
  return liveSessions().map((s) => ({
    sid: s.sid,
    label: s.label,
    version: s.version,
    remote: s.remote,
    connected_since: s.since,
    last_seen: s.lastSeen,
    active: s.sid === activeSid,
  }));
}

function failAllPending(reason, sid = null, conn = null) {
  // sid=null：清理全部（进程退出等全局场景）；指定 sid：只清发往该会话的等待项，
  // 不影响其他浏览器会话上仍在等的命令（多机部署时 A 断线不能连累 B）；
  // 指定 conn：同一 sid 重连后，旧连接的迟到 result 不得误清新连接的等待项
  for (const [id, p] of pending) {
    if ((sid !== null && p.sid !== sid) || (conn && p.conn !== conn)) continue;
    clearTimeout(p.timer);
    pending.delete(id);
    p.reject(new Error(reason));
  }
}

function startKeepalive() {
  if (pluginKeepalive) return;
  pluginKeepalive = setInterval(() => {
    for (const s of liveSessions()) { try { s.conn.sendPing(); } catch (_) {} }
  }, 20000);
  if (pluginKeepalive.unref) pluginKeepalive.unref();
}

function attachPlugin(socket, ctx = {}) {
  const conn = new WsConnection(socket);
  // 模型代理会话：trusted 由 upgrade 时的 Origin 校验决定（trustedModelOrigin）。
  // 凭证与端点都在本进程，插件只拿到 model.ready/result 的净荷。
  const inference = modelProxy.openSession({ trusted: !!ctx.modelTrusted, send: msg => conn.sendText(JSON.stringify(msg)) });
  const sid = String(ctx.sid || '').trim() || ('s-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8));
  // 同一个 sid 重连：替换旧连接（同一浏览器的断线重连）
  const old = sessions.get(sid);
  if (old && old.conn !== conn) { try { old.conn.closed = true; old.conn.socket.destroy(); } catch (_) {} }
  const remote = String(socket.remoteAddress || '').replace(/^::ffff:/, '') + ':' + (socket.remotePort || '');
  const s = { sid, conn, label: '', ua: '', version: '', remote, since: Date.now(), lastSeen: Date.now() };
  sessions.set(sid, s);
  if (!activeSid || !getSession(activeSid)) activeSid = sid;
  ensured.clear(); // 新连接：旧锚点标签可能已失效，下次调用重新引导
  log('插件已接入 sid=' + sid + ' 来自 ' + remote + '（在线会话 ' + countSessions() + '）');
  void projectLog.lifecycle('connect', 'sid=' + sid);

  conn.onFrame = (text) => {
    let msg;
    try { msg = JSON.parse(text); } catch (_) { return; }
    if (!msg || typeof msg !== 'object') return;
    s.lastSeen = Date.now();
    if (msg.type === 'hello') {
      s.version = String(msg.version || '');
      s.ua = String(msg.ua || '');
      s.label = labelOf(s.ua);
      log('插件握手 sid=' + sid + ' ' + String(msg.agent || '') + ' v' + s.version + '（' + s.label + '）');
      // 插件声明支持 model-rpc-v1 时通告模型服务状态（roles 或错误码）
      if (Array.isArray(msg.capabilities) && msg.capabilities.includes('model-rpc-v1')) inference.hello();
      return;
    }
    // 项目日志落盘：扩展发来 {type:'projectlog', id, command, ...args}，由本进程直接写盘。
    // （替代原来的 Python native-host；磁盘布局与协议保持不变。）
    if (msg.type === 'projectlog') {
      const logId = String(msg.id || '');
      if (!logId) return;
      const startedAt = Date.now();
      projectLog.handle(msg).then(
        result => {
          log('projectlog ' + String(msg.command) + ' ok ' + (Date.now() - startedAt) + 'ms');
          conn.sendText(JSON.stringify({ type: 'projectlog.result', id: logId, ok: true, result: result === undefined ? null : result }));
        },
        error => {
          log('projectlog ' + String(msg.command) + ' 失败：' + String(error?.message || error).slice(0, 200));
          conn.sendText(JSON.stringify({
            type: 'projectlog.result', id: logId, ok: false,
            error: { code: 'PROJECT_LOG_WRITE_FAILED', message: String(error?.message || error).slice(0, 500) },
          }));
        },
      );
      return;
    }
    // 模型请求/取消优先路由给代理会话；不是模型消息则落回命令通道
    if (inference.handle(msg)) return;
    if (msg.type === 'result') {
      const p = pending.get(String(msg.id));
      if (p && p.conn === conn) { clearTimeout(p.timer); pending.delete(String(msg.id)); p.resolve(msg); }
      return;
    }
    if (msg.type === 'event') {
      const ev = String(msg.event || ''), data = msg.data || {};
      if (ev === 'state') {
        const st = data.state || 'unknown';
        log('[' + sid + '] 状态事件：', st, data.task_id ? 'task=' + data.task_id : '');
      } else if (ev === 'log') {
        log('[' + sid + '] 插件日志：', data.kind || 'info', String(data.message || '').slice(0, 300));
      }
    }
  };

  socket.on('data', (c) => conn.feed(c));
  socket.on('error', () => {});
  socket.on('close', () => {
    conn.closed = true;
    inference.close();
    void projectLog.lifecycle('disconnect', 'sid=' + sid);
    if (sessions.get(sid) === s) sessions.delete(sid);
    if (activeSid === sid) {
      const rest = liveSessions();
      activeSid = rest.length ? rest[0].sid : null;
    }
    ensured.delete(sid);
    failAllPending('插件连接已断开（sid=' + sid + '）', sid, conn);
    log('插件断开 sid=' + sid + '（剩余在线 ' + countSessions() + '）');
  });

  startKeepalive();
}

// ---------------------------------------------------------------------------
// 自动打开浏览器：插件未连接时，尝试拉起 Chrome/Edge，等其扩展连上本桥
// ---------------------------------------------------------------------------
function detectBrowserPath() {
  if (CHROME_PATH && existsSync(CHROME_PATH)) return CHROME_PATH;
  const la = process.env.LOCALAPPDATA || '';
  const pf = process.env.PROGRAMFILES || '';
  const pfx = process.env['PROGRAMFILES(X86)'] || '';
  const candidates = [
    la && `${la}\\Google\\Chrome\\Application\\chrome.exe`,
    pf && `${pf}\\Google\\Chrome\\Application\\chrome.exe`,
    pfx && `${pfx}\\Google\\Chrome\\Application\\chrome.exe`,
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    // Edge 兜底（同为 Chromium，可加载同一扩展）
    pf && `${pf}\\Microsoft\\Edge\\Application\\msedge.exe`,
    pfx && `${pfx}\\Microsoft\\Edge\\Application\\msedge.exe`,
  ].filter(Boolean);
  for (const c of candidates) { if (existsSync(c)) return c; }
  return null;
}

let lastLaunchAt = 0;
// newWindow=true 强制开新窗口；withExtension=true 额外带 --load-extension 强制加载扩展
function launchBrowser(newWindow = false, withExtension = false) {
  const p = detectBrowserPath();
  if (!p) { log('未找到 Chrome/Edge 可执行文件，无法自动打开浏览器（可用 CHROME_PATH 指定路径）'); return false; }
  const args = [];
  if (newWindow) args.push('--new-window');
  if (withExtension) {
    if (existsSync(EXT_DIR + '\\manifest.json')) {
      args.push('--load-extension=' + EXT_DIR);
      log('附带 --load-extension 强制加载扩展：', EXT_DIR);
    } else {
      log('扩展目录无效，跳过 --load-extension：', EXT_DIR);
    }
  }
  args.push('about:blank');
  lastLaunchAt = Date.now();
  log(newWindow ? '浏览器无窗口，正在新开窗口：' + p : '插件未连接，自动打开浏览器：' + p);
  try {
    // 剥掉 BAGENT_* 环境变量再拉浏览器：模型凭证只允许留在本进程，
    // 不能跟着环境进入 Chrome（任何扩展/页面都可能读进程环境的话就是泄漏面）。
    const childEnv = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^BAGENT_/i.test(name)));
    const child = spawn(p, args, { detached: true, stdio: 'ignore', env: childEnv });
    child.unref();
    return true;
  } catch (e) {
    log('自动打开浏览器失败：', e && e.message);
    return false;
  }
}

let ensuringPlugin = null;
async function ensurePluginConnected(timeoutMs = 40000) {
  if (countSessions() > 0) return true;
  if (!AUTO_LAUNCH_CHROME) return false;
  // 并发去重：多个命令同时等待时只跑一份，避免重复拉起浏览器
  if (ensuringPlugin) return ensuringPlugin;
  ensuringPlugin = (async () => {
    const started = Date.now();
    if (Date.now() - lastLaunchAt > 30000) launchBrowser(false);
    const deadline = started + timeoutMs;
    let escalated = false;
    while (Date.now() < deadline) {
      if (countSessions() > 0) return true;
      // 12s 还没连上：可能扩展没在当前 profile 启用，用 --load-extension 兜底一次
      if (!escalated && Date.now() - started > 12000) {
        escalated = true;
        log('12s 未见插件接入，尝试 --load-extension 强制加载扩展');
        launchBrowser(false, true);
      }
      await new Promise((r) => setTimeout(r, 1000));
    }
    return countSessions() > 0;
  })();
  try { return await ensuringPlugin; } finally { ensuringPlugin = null; }
}

// Chrome 进程在跑但没有窗口时，插件会抛 "No current window"（tabs.create 无窗口可挂）。
// 这时补一个新窗口并重试一次。
const NO_WINDOW_RE = /no current window|no window|tabs cannot be created/i;
async function withWindowRecovery(fn) {
  try {
    return await fn();
  } catch (e) {
    const msg = String((e && e.message) || '');
    if (!AUTO_LAUNCH_CHROME || !NO_WINDOW_RE.test(msg)) throw e;
    log('检测到浏览器无窗口（', msg, '），新开窗口后重试一次');
    launchBrowser(true);
    await new Promise((r) => setTimeout(r, 4000));
    await ensurePluginConnected(20000);
    return await fn();
  }
}

async function sendCommand(action, payload = {}, timeoutMs = 30000, target = null) {
  let s = getSession(target);
  if (!s) {
    // 只有「没指定目标」时才尝试自动拉起本机浏览器；远程浏览器我们拉不起来
    if (!target) {
      await ensurePluginConnected();
      s = getSession(null);
    }
    if (!s) {
      const msg = target
        ? '未找到目标浏览器会话：' + target + '（用 browser_list_connections 查看在线浏览器）'
        : (AUTO_LAUNCH_CHROME
          ? '插件未连接（已尝试自动打开浏览器仍无连接，请确认 Chrome 已启动且插件已加载/已重载）'
          : '插件未连接（请确认 Chrome 已启动且插件已加载/已重载）');
      throw new Error(msg);
    }
  }
  if (!target && activeSid !== s.sid) activeSid = s.sid;
  return new Promise((resolve, reject) => {
    const id = 'mcp-' + (++seq);
    const timer = setTimeout(() => { pending.delete(id); reject(new Error('插件响应超时(' + timeoutMs + 'ms)：' + action)); }, timeoutMs);
    pending.set(id, { resolve, reject, timer, sid: s.sid, conn: s.conn });
    try {
      s.conn.sendText(JSON.stringify({ type: 'cmd', id, action, payload }));
    } catch (e) {
      clearTimeout(timer);
      pending.delete(id);
      reject(e);
    }
  });
}

function stateFrom(result) {
  const data = result && typeof result === 'object' ? (result.data || {}) : {};
  return data.state || {};
}

// ---------------------------------------------------------------------------
// 业务状态 → 契约结果（browser-agent/v1）
// ---------------------------------------------------------------------------
const TERMINAL = new Set(['completed', 'failed', 'cancelled']);

function referencesOf(task) {
  const src = task && task.sources;
  if (!Array.isArray(src)) return [];
  return src.map((s) => ({ title: s.title || s.url || '', url: s.url || '' })).filter((r) => r.url);
}

function mapState(ps) {
  const state = ps && ps.state ? ps.state : 'unknown';
  const task = (ps && ps.task) || {};
  const taskId = task.task_id || null;
  // 附上插件记录的最近下载，便于核实「说下载成功但文件在哪」
  const downloads = Array.isArray(ps && ps.downloads) ? ps.downloads.slice(-5) : [];
  const base = { contract_version: 'browser-agent/v1', state, task_id: taskId, downloads };
  // 落盘路径回执：插件只负责下载到 Chrome 默认下载目录，不负责移动到用户指定目录。
  // 这里把真实 file_path 单列出来，调用方（GTS 智能体）据此自行移动文件。
  const downloadPaths = downloads
    .filter((d) => d && typeof d === 'object' && d.file_path)
    .map((d) => ({ filename: String(d.filename || ''), path: String(d.file_path), bytes: Number(d.bytes_received) || 0, state: String(d.state || '') }));
  if (downloadPaths.length) {
    base.download_paths = downloadPaths;
    base.download_note = '上述 path 是浏览器实际落盘位置；插件不会把文件移动到用户指定目录，需要时请调用方（GTS 智能体）自行移动。';
  }
  // 基线评测诊断字段：模型调用总次数（按 role/purpose 聚合）与最近调用明细
  const allCalls = Array.isArray(task.model_calls || task.calls) ? (task.model_calls || task.calls) : [];
  base.step = task.step || 0;
  base.model_call_count = allCalls.length;
  if (allCalls.length) {
    const agg = {};
    for (const c of allCalls) { const k = c.role + '/' + (c.purpose || ''); agg[k] = agg[k] || { role: c.role, purpose: c.purpose || '', count: 0, total_ms: 0 }; agg[k].count++; agg[k].total_ms += c.elapsed_ms || 0; }
    base.model_calls_summary = Object.values(agg).sort((a, b) => b.count - a.count);
    base.last_model_calls = allCalls.slice(-12);
  }
  // 诊断信息：waiting_user / failed 时把核验结论与最近模型调用带上，便于定位是哪一层不给过
  if (state === 'waiting_user' || state === 'failed') {
    const fr = task.finish_result || task.finishResult;
    if (fr) base.finish_result = { status: fr.status, reason: (fr.reason || '').slice(0, 300), checks: Array.isArray(fr.checks) ? fr.checks.slice(-3) : [] };
    const reviews = task.reviews || [];
    if (reviews.length) base.recent_reviews = reviews.slice(-3).map((r) => ({ status: r.status, scope: r.scope || '', reason: String(r.reason || '').slice(0, 200) }));
    if (task.waiting_reason) base.waiting_reason = String(task.waiting_reason).slice(0, 300);
    if (task.judge_state_preview) base.judge_state_preview = String(task.judge_state_preview).slice(0, 2000);
    if (task.outcome && task.outcome.answer) base.proposed_answer = String(task.outcome.answer).slice(0, 500);
  }

  if (state === 'completed') {
    const dl = task.outcome && Array.isArray(task.outcome.downloaded_files) ? task.outcome.downloaded_files : [];
    return {
      ...base,
      kind: 'complete_text',
      answer: task.outcome && typeof task.outcome.answer === 'string' ? task.outcome.answer : '',
      verification_status: task.outcome && task.outcome.verification_status ? task.outcome.verification_status : null,
      references: referencesOf(task),
      step: task.step || 0,
      ...(dl.length ? { downloaded_files: dl } : {}),
    };
  }
  if (state === 'failed' || state === 'cancelled') {
    return {
      ...base,
      kind: 'failed',
      error: {
        code: state === 'cancelled' ? 'CANCELED' : (ps.errorCode || 'EXECUTION_FAILED'),
        message: ps.error || ps.waitingMessage || (state === 'cancelled' ? '任务已取消' : '任务执行失败'),
        retryable: false,
      },
    };
  }
  if (state === 'waiting_user') {
    return {
      ...base,
      kind: 'needs_user_input',
      prompt: task.waiting_reason || ps.waitingMessage || '任务需要用户补充信息/确认。',
      choices: [],
    };
  }
  if (state === 'paused') {
    return {
      ...base,
      kind: 'needs_user_input',
      prompt: ps.error || '任务已暂停，需要 continue_browser_flow 恢复或 browser_cancel 取消。',
      choices: [],
    };
  }
  // starting / running / observing / action_required / pending_confirmation / connected / authorized / recovering ...
  return {
    ...base,
    kind: 'pending',
    step: task.step || 0,
    label: (ps.progress && ps.progress.label) || '',
    has_active_task: !!(task.task_id && !TERMINAL.has(task.state)),
  };
}

// ---------------------------------------------------------------------------
// 引导 + 工具实现
// ---------------------------------------------------------------------------
// 发命令 + ok:false 转异常，并把「无窗口」恢复包在里面（否则 ok:false 在包装外抛，恢复不生效）
async function commandOrThrow(action, payload, timeoutMs, label, target) {
  return withWindowRecovery(async () => {
    const result = await sendCommand(action, payload || {}, timeoutMs, target);
    if (result && result.ok === false) throw new Error(result.error || (label + ' 失败'));
    return result;
  });
}

// 引导缓存按会话隔离：每个浏览器各自锚定自己的标签
const ensured = new Map(); // sid -> Promise
async function ensureReadyOnce(target) {
  let s = getSession(target);
  if (!s && !target) { await ensurePluginConnected(); s = getSession(null); }
  const key = s ? s.sid : '__none__';
  if (ensured.has(key)) return ensured.get(key);
  const p = commandOrThrow('ensureReady', {}, 60000, '引导', key === '__none__' ? null : key);
  ensured.set(key, p);
  try { return await p; } catch (e) { ensured.delete(key); throw e; }
}

async function getState(target, timeoutMs = 60000) {
  // 注意：后台 commandImpl 的 switch 只有 case 'getState'，直接发 getState 最稳。
  // 超时给足 60s：重 SPA 页面里 SW 可能被长时间占用，30s 太紧。
  const result = await sendCommand('getState', {}, timeoutMs, target);
  if (result && result.ok === false) throw new Error(result.error || '查询状态失败');
  return stateFrom(result);
}

// 判断是不是「临时性」错误（可继续轮询）而非「真的断了」
function isTransient(e) {
  const m = String((e && e.message) || '');
  return /响应超时|timeout|ETIMEDOUT|socket hang up/i.test(m);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const IDLE_STATES = new Set(['idle', 'completed', 'failed', 'cancelled', 'unknown', 'authorized', 'connected', '']);

// 记录最近一次下发，供 wait 阶段自愈重投使用
let lastStart = null;              // 最近一次 start 的参数（自愈重投用）；单 target 场景
let lastStartByTarget = new Map(); // 按 target（浏览器会话）隔离的 start 记录：多机并发时 A 的自愈不读走 B 的参数
function getLastStart(target) {
  const key = target || '';
  return lastStartByTarget.has(key) ? lastStartByTarget.get(key) : lastStart;
}
function setLastStart(rec) {
  lastStart = rec;
  lastStartByTarget.set(rec.target || '', rec);
}

// 真正下发一次任务。opts: {instruction, scope, url, target, mode}
async function dispatchStart(opts) {
  const { instruction, scope, url, target, mode } = opts;
  await ensureReadyOnce(target);

  // 上一个任务若还在（running/paused），会占着 busy：先 cancel，否则 setObservationMode 会 TASK_BUSY、start 也会卡
  try {
    const ps = await getState(target, 20000);
    const st = String((ps && ps.state) || '');
    if (!IDLE_STATES.has(st)) {
      log('检测到上一个任务仍在（' + st + '），先取消');
      await sendCommand('cancel', {}, 20000, target);
      await sleep(1500);
    }
  } catch (e) {
    log('检查/清理残留任务失败（继续）：', e && e.message);
  }

  if (mode) {
    for (let i = 0; i < 4; i++) {
      try {
        await sendCommand('setObservationMode', { mode }, 15000, target);
        log('观测模式已设为 ' + mode);
        break;
      } catch (e) {
        if (i === 3) { log('设置观测模式最终失败（继续执行）：' + (e && e.message)); break; }
        await sleep(1200);
      }
    }
  }

  const payload = { instruction: instruction.slice(0, 10000), scope };
  if (url) payload.url = url;
  const result = await commandOrThrow('start', payload, 60000, 'start', target);
  const mapped = mapState(stateFrom(result));
  setLastStart({ instruction, scope, url, target, mode, taskId: mapped.task_id || null });
  return mapped;
}

async function toolStart(args) {
  const instruction = String(args.raw_user_message || args.instruction || '').trim();
  if (!instruction) throw new Error('raw_user_message 不能为空');
  const target = args.target ? String(args.target) : null;
  const scope = args.scope === 'current' ? 'current' : 'new_tab';
  let mode = String(args.observation_mode || '').toLowerCase();
  if (!['auto', 'dom', 'gui'].includes(mode)) {
    mode = ['auto', 'dom', 'gui'].includes(OBSERVATION_MODE) ? OBSERVATION_MODE : (scope === 'new_tab' ? 'dom' : 'auto');
  }
  let url = '';
  if (Array.isArray(args.source_urls) && args.source_urls.length) {
    const u = String(args.source_urls[0]).trim();
    if (u) url = u;
  }
  return dispatchStart({ instruction, scope, url, target, mode });
}

async function toolContinue(args) {
  const message = String(args.raw_user_message || '').trim();
  const target = args.target ? String(args.target) : null;
  let ps = null;
  try { ps = await getState(target); } catch (_) { ps = null; }
  const hasActive = ps && ps.task && ps.task.task_id && !TERMINAL.has(ps.task.state);
  const isHalted = ps && (ps.state === 'paused' || ps.state === 'waiting_user');
  if (hasActive || isHalted) {
    const result = await commandOrThrow('resume', {}, 60000, 'resume', target);
    return mapState(stateFrom(result));
  }
  if (!message) throw new Error('没有可继续的任务，且未提供 raw_user_message');
  await ensureReadyOnce(target);
  // 兜底新任务与 toolStart 走同一路径：统一观测模式与 lastStart 记录（自愈重投依赖它）
  return dispatchStart({ instruction: message, scope: 'new_tab', url: null, target, mode: '' });
}

async function toolWait(args) {
  const waitSeconds = Math.max(0, Math.min(240, Number(args.wait_seconds ?? 240) || 0));
  const target = args.target ? String(args.target) : null;
  const expectTaskId = args.task_id ? String(args.task_id) : null;
  const deadline = Date.now() + waitSeconds * 1000;
  let captureRetried = false;
  let resumeAttempts = 0;
  const myStart = () => getLastStart(target);
  while (true) {
    let ps;
    try {
      ps = await getState(target);
    } catch (e) {
      // 单次查询超时不算任务失败：重页面里 SW 可能短暂被占用，继续等到 deadline
      if (isTransient(e) && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 3000));
        continue;
      }
      throw e;
    }
    const mapped = mapState(ps);
    const currentTaskId = mapped.task_id || null;
    // task_id 归属校验：等待期间任务被替换（别的调用方 start 了新任务）时，
    // 不能把别人的任务结果当成本次等待的结果返回。
    // 例外：本服务自己的自愈重投（capture_failed → 前台重投）会主动更新 lastStart.taskId，
    // 更新后的 ID 视为合法 successor。
    if (expectTaskId && currentTaskId && currentTaskId !== expectTaskId
        && !(myStart() && myStart().taskId === currentTaskId)) {
      return {
        contract_version: 'browser-agent/v1',
        state: mapped.state,
        task_id: currentTaskId,
        downloads: [],
        kind: 'failed',
        error: {
          code: 'TASK_SUPERSEDED',
          message: '等待期间任务已被替换：期望 ' + expectTaskId + '，当前为 ' + currentTaskId + '（可能有其他调用方提交了新任务）。原任务结果未知，请用 browser_status 核实。',
          retryable: false,
        },
      };
    }
    // 自愈 1：截图类暂停（视口抖动/瞬时不一致）→ resume 续跑，保留已派发动作与表单进度
    if (mapped.kind === 'needs_user_input'
        && /capture_failed|截图|页面状态检查失败|画面/i.test(String(mapped.prompt || ''))
        && Date.now() < deadline && resumeAttempts < 6) {
      resumeAttempts++;
      log('检测到截图类暂停，resume 续跑（第 ' + resumeAttempts + ' 次）');
      try {
        await sendCommand('resume', {}, 60000, target);
      } catch (e) {
        log('resume 失败：' + (e && e.message));
      }
      await sleep(2000);
      continue;
    }
    // 自愈 2：后台标签页截不到图会让任务停在 capture_failed，自动改用前台标签重投一次
    if (!captureRetried && mapped.kind === 'needs_user_input'
        && /capture_failed/i.test(String(mapped.prompt || ''))
        && myStart() && myStart().scope === 'new_tab' && Date.now() < deadline) {
      captureRetried = true;
      const rec = myStart();
      log('检测到截图失败（后台标签页），自动改用前台标签重投一次');
      try {
        const r = await dispatchStart({ instruction: rec.instruction, scope: 'current', url: rec.url, target: rec.target, mode: 'auto' });
        log('重投完成：kind=' + r.kind + ' state=' + (r.state || '') + ' 新任务=' + (r.task_id || ''));
      } catch (e) {
        log('重投失败：' + (e && e.message));
      }
      await sleep(1500);
      continue;
    }
    if (mapped.kind !== 'pending') return mapped;
    if (Date.now() >= deadline) return mapped;
    await new Promise((r) => setTimeout(r, 2500));
  }
}

async function toolStatus(args) {
  const target = args && args.target ? String(args.target) : null;
  try {
    return mapState(await getState(target));
  } catch (e) {
    // 超时重试一次，仍失败才抛
    if (isTransient(e)) return mapState(await getState(target));
    throw e;
  }
}

// 诊断工具：只读桥自身状态，不触发任何浏览器操作
async function toolBridgeStatus() {
  const h = healthPayload();
  return {
    contract_version: 'browser-agent/v1',
    kind: 'bridge_status',
    healthy: h.ws_bound,
    plugin_connected: h.plugin_connected,
    state: h.plugin_connected ? 'connected' : 'disconnected',
    version: h.version,
    pid: h.pid,
    uptime_s: h.uptime_s,
    ws_url: h.ws_url,
    token_required: h.token_required,
    sessions: h.sessions,
    ext_dir: h.ext_dir,
    ext_dir_ok: h.ext_dir_ok,
    browser_path: h.browser_path,
    error: h.plugin_connected ? null : {
      code: 'PLUGIN_DISCONNECTED',
      message: '插件未连接：服务会自动尝试打开浏览器；若仍失败，请确认 Chrome 已装并启用 browser-agent 扩展。',
      retryable: true,
    },
  };
}

// 列出在线浏览器会话（多机/多浏览器时用来选 target）
async function toolListConnections() {
  return {
    contract_version: 'browser-agent/v1',
    kind: 'connections',
    count: countSessions(),
    active_sid: activeSid,
    connections: sessionList(),
  };
}

async function toolCancel(args) {
  const target = args && args.target ? String(args.target) : null;
  const result = await sendCommand('cancel', {}, 15000, target);
  if (result && result.ok === false) throw new Error(result.error || 'cancel 失败');
  return mapState(stateFrom(result));
}
async function toolPause(args) {
  const target = args && args.target ? String(args.target) : null;
  const result = await sendCommand('pause', {}, 15000, target);
  if (result && result.ok === false) throw new Error(result.error || 'pause 失败');
  return mapState(stateFrom(result));
}
async function toolResume(args) {
  const target = args && args.target ? String(args.target) : null;
  const result = await commandOrThrow('resume', {}, 60000, 'resume', target);
  return mapState(stateFrom(result));
}

// 触发扩展自重载（command-bridge.js 白名单里的 reloadExtension 动作）
async function toolReloadExtension(args) {
  const target = args && args.target ? String(args.target) : null;
  const s = getSession(target);
  if (!s) throw new Error('插件未连接，无法重载扩展');
  const result = await sendCommand('reloadExtension', {}, 15000, target);
  return { contract_version: 'browser-agent/v1', kind: 'bridge_status', reloaded: !!(result && result.ok !== false), note: '扩展正在重载，约 1-3 秒后自动重连本桥' };
}

// ---------------------------------------------------------------------------
// 工具定义
// ---------------------------------------------------------------------------
const TARGET_PROP = { type: 'string', description: '目标浏览器会话 sid 或 label 片段（多台电脑/多个浏览器时指定；省略则用当前活跃会话）。先用 browser_list_connections 查看。' };

const TOOLS = [
  {
    name: 'start_browser_flow',
    description: '向浏览器 Agent 提交一个自然语言任务，由用户 Chrome 里已登录的扩展去执行（后台新标签或当前页）。' +
      '调用后通常返回 kind=pending，需要继续调用 wait_browser_flow 等待结果。' +
      'raw_user_message 必须是用户原话，不要替换成你自己归纳的任务描述。',
    inputSchema: {
      type: 'object',
      properties: {
        raw_user_message: { type: 'string', description: '用户本轮的完整原话（1~10000 字）。逐字复制：不改写、不缩写、不翻译、不把「明天下午两点」换算成日期，也不要去掉其中的链接。' },
        source_urls: { type: 'array', items: { type: 'string' }, description: '用户消息里出现的 http(s) 链接，原样收录（起点取第一个）。用户给了链接就必须传，且原话里同样保留。' },
        scope: { type: 'string', enum: ['new_tab', 'current'], description: 'new_tab=后台新标签执行（默认，不打扰当前浏览）；current=在当前授权页执行。' },
        observation_mode: { type: 'string', enum: ['auto', 'dom', 'gui'], description: '观测模式：dom=只用 DOM（后台标签页默认，最稳）；auto=每步截图后选取；gui=强制截图（要求页面可见）。' },
        target: TARGET_PROP,
      },
      required: ['raw_user_message'],
    },
  },
  {
    name: 'continue_browser_flow',
    description: '继续/恢复：若存在运行中或暂停/等待输入的任务则 resume 恢复；否则若给了 raw_user_message 则作为新任务 start。' +
      '用于用户补充后恢复，或复合任务的下一步（下一步通常直接用 start_browser_flow 更清晰）。',
    inputSchema: {
      type: 'object',
      properties: {
        raw_user_message: { type: 'string', description: '本轮补充信息/新要求（可选；为空则仅恢复当前暂停任务）。' },
        target: TARGET_PROP,
      },
    },
  },
  {
    name: 'wait_browser_flow',
    description: '等待浏览器任务执行：轮询状态直到终态（完成/失败/取消）或需要用户输入，最长 wait_seconds（默认 240）。' +
      '返回 kind=complete_text / needs_user_input / failed / pending（超时仍在执行）。',
    inputSchema: {
      type: 'object',
      properties: {
        task_id: { type: 'string', description: 'pending 返回的 task_id（可省略，省略则等待当前任务）。' },
        wait_seconds: { type: 'integer', description: '0~240，默认 240；0 表示只查询一次当前状态。' },
        target: TARGET_PROP,
      },
    },
  },
  {
    name: 'browser_status',
    description: '查询浏览器 Agent 当前状态（不等待），返回当前 state / task_id / 进度。',
    inputSchema: { type: 'object', properties: { target: TARGET_PROP } },
  },
  {
    name: 'browser_list_connections',
    description: '列出当前接入本桥的所有浏览器会话（sid / 浏览器版本 / 来源 IP / 是否活跃）。' +
      '多台电脑或同一台机器多个浏览器时，用它选好 target 再下任务。',
    inputSchema: { type: 'object', properties: {} },
  },
  {
    name: 'browser_bridge_status',
    description: '诊断用：返回 MCP 桥自身状态（端口是否绑定、有几个插件连接、版本、扩展目录是否有效、浏览器路径）。' +
      '不操作网页，任何调用失败后可先调它判断是「插件没连上」还是「任务本身失败」。',
    inputSchema: { type: 'object', properties: {} },
  },
  {
    name: 'browser_cancel',
    description: '取消当前浏览器任务。',
    inputSchema: { type: 'object', properties: { target: TARGET_PROP } },
  },
  {
    name: 'browser_pause',
    description: '暂停当前浏览器任务。',
    inputSchema: { type: 'object', properties: { target: TARGET_PROP } },
  },
  {
    name: 'browser_resume',
    description: '恢复当前暂停/等待的浏览器任务。',
    inputSchema: { type: 'object', properties: { target: TARGET_PROP } },
  },
  {
    name: 'browser_reload_extension',
    description: '让浏览器扩展自重载（chrome.runtime.reload）。修改扩展目录代码后调用一次即可加载新代码，无需手动去 chrome://extensions 点刷新。',
    inputSchema: { type: 'object', properties: { target: TARGET_PROP } },
  },
];

const TOOL_IMPL = {
  start_browser_flow: toolStart,
  continue_browser_flow: toolContinue,
  wait_browser_flow: toolWait,
  browser_status: toolStatus,
  browser_list_connections: toolListConnections,
  browser_bridge_status: toolBridgeStatus,
  browser_cancel: toolCancel,
  browser_pause: toolPause,
  browser_resume: toolResume,
  browser_reload_extension: toolReloadExtension,
};

function formatText(mapped) {
  switch (mapped.kind) {
    case 'pending':
      return `[pending] 任务执行中${mapped.task_id ? ' task_id=' + mapped.task_id : ''}${mapped.label ? ' · ' + mapped.label : ''}。请继续调用 wait_browser_flow 等待。`;
    case 'complete_text':
      return `[complete_text] 任务完成：\n${mapped.answer || '(无文本结果)'}`;
    case 'needs_user_input':
      return `[needs_user_input] ${mapped.prompt}`;
    case 'failed':
      return `[failed] ${(mapped.error && mapped.error.message) || '任务失败'}`;
    case 'bridge_status':
      return mapped.reloaded ? '[bridge_status] 扩展重载指令已下发，插件将在数秒内重连。' : JSON.stringify(mapped);
    default:
      return JSON.stringify(mapped);
  }
}

// ---------------------------------------------------------------------------
// MCP stdio 协议
// ---------------------------------------------------------------------------
function writeJson(obj) { process.stdout.write(JSON.stringify(obj) + '\n'); }

async function dispatch(method, params) {
  switch (method) {
    case 'initialize':
      return { protocolVersion: params && params.protocolVersion ? params.protocolVersion : '2024-11-05', capabilities: { tools: {} }, serverInfo: SERVER_INFO, instructions: SERVER_INSTRUCTIONS };
    case 'tools/list':
      return { tools: TOOLS };
    case 'tools/call': {
      const name = params && params.name;
      const args = (params && params.arguments) || {};
      const impl = TOOL_IMPL[name];
      if (!impl) { const e = new Error('未知工具：' + name); e.code = -32602; throw e; }
      let mapped;
      try {
        mapped = await impl(args);
      } catch (err) {
        mapped = { contract_version: 'browser-agent/v1', kind: 'failed', error: { code: 'MCP_BRIDGE_ERROR', message: err.message || String(err), retryable: false } };
      }
      const isError = mapped.kind === 'failed';
      return { content: [{ type: 'text', text: formatText(mapped) }], structuredContent: mapped, isError };
    }
    case 'ping':
      return {};
    default: {
      const e = new Error('方法不存在：' + method);
      e.code = -32601;
      throw e;
    }
  }
}

let stdinBuf = '';
// MCP 客户端为了列工具会拉起一个"探测实例"，读完就关 stdin（进程随之退出）。
// 这种短命实例绝不能去夺端口，否则会把正在服务的那份踢掉、自己也退出（= 服务起不来）。
const PROBE_GRACE_MS = Number(process.env.BAGENT_PROBE_GRACE_MS || 2000);
let stdinClosed = false;
process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  stdinBuf += chunk;
  let idx;
  while ((idx = stdinBuf.indexOf('\n')) >= 0) {
    const line = stdinBuf.slice(0, idx).replace(/\r$/, '');
    stdinBuf = stdinBuf.slice(idx + 1);
    if (!line.trim()) continue;
    handleLine(line);
  }
});
process.stdin.on('end', () => { stdinClosed = true; log('stdin 关闭，退出'); process.exit(0); });
process.stdin.on('error', () => {});

function handleLine(line) {
  let msg;
  try { msg = JSON.parse(line); } catch (_) { return; }
  if (!msg || typeof msg !== 'object') return;
  const id = msg.id;
  // 通知（无 id）：不回复
  if (typeof msg.method !== 'string') return;
  if (msg.method.indexOf('notifications/') === 0) return;
  Promise.resolve()
    .then(() => dispatch(msg.method, msg.params))
    .then((result) => { if (id !== undefined && id !== null) writeJson({ jsonrpc: '2.0', id, result }); })
    .catch((err) => {
      if (id !== undefined && id !== null) {
        writeJson({ jsonrpc: '2.0', id, error: { code: err && err.code ? err.code : -32000, message: err && err.message ? err.message : String(err) } });
      }
    });
}

// ---------------------------------------------------------------------------
// 启动：绑定 WebSocket 服务端，MCP stdio 直接开始
// ---------------------------------------------------------------------------
function healthPayload() {
  return {
    ok: true,
    name: SERVER_INFO.name,
    version: SERVER_INFO.version,
    pid: process.pid,
    uptime_s: Math.round((Date.now() - STARTED_AT) / 1000),
    ws_bound: wsBound,
    ws_ports: [...wsServers.keys()],
    ws_url: 'ws://' + WS_HOST + ':' + WS_PORT + WS_PATH,
    token_required: !!WS_TOKEN,
    plugin_connected: countSessions() > 0,
    session_count: countSessions(),
    active_sid: activeSid,
    sessions: sessionList(),
    auto_launch_chrome: AUTO_LAUNCH_CHROME,
    ext_dir: EXT_DIR,
    ext_dir_ok: existsSync(EXT_DIR + '\\manifest.json'),
    browser_path: detectBrowserPath(),
    pending_commands: pending.size,
  };
}

function isLoopback(addr) {
  const a = String(addr || '').replace(/^::ffff:/, '');
  return a === '127.0.0.1' || a === '::1' || a === 'localhost';
}

function httpHandler(req, res) {
  // 管理接口只对本机开放：绑 0.0.0.0 时不能让同网段的人读到/关掉服务
  const loop = isLoopback(req.socket && req.socket.remoteAddress) || process.env.BAGENT_ALLOW_REMOTE_HTTP === '1';
  const url = req.url || '';
  if (!loop) {
    res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('管理接口仅限本机访问');
    return;
  }
  // 接管握手：新实例发现端口被同类实例占用时，请旧实例退出（只在本机回环可达）
  if (url.startsWith('/health') || url.startsWith('/__agent_mcp_health')) {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(healthPayload()));
    return;
  }
  if (url.startsWith('/__agent_mcp_whoami')) {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: true, name: 'browser-agent-mcp', version: SERVER_INFO.version, pid: process.pid, plugin: countSessions() > 0, sessions: countSessions() }));
    return;
  }
  if (url.startsWith('/__agent_mcp_shutdown')) {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: true, bye: true }));
    log('收到新实例接管请求，旧实例退出（PID ' + process.pid + '）');
    setTimeout(() => process.exit(0), 50);
    return;
  }
  // ── 扩展分发：企业策略（ExtensionInstallForcelist）装机入口 ──
  // 浏览器更新器请求会带 ?prodversion=... 等查询参数，路由匹配一律剥掉 query。
  const extPath = url.split('?')[0];
  if (extPath === '/extension/update.xml') {
    const xml = extensionUpdateXml();
    if (!xml) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('没有可用的 .crx（仓库布局：先跑 python package-crx.py；交付包：确认 CRX 在包根）');
      return;
    }
    res.writeHead(200, { 'Content-Type': 'application/xml; charset=utf-8' });
    res.end(xml);
    return;
  }
  if (extPath.startsWith('/extension/') && extPath.endsWith('.crx')) {
    // 只放行 browser-agent-<版本>.crx（在候选目录里找），杜绝路径穿越
    const name = extPath.slice('/extension/'.length);
    const file = crxFilePath(name);
    if (!/^browser-agent-[\d.]+\.crx$/.test(name) || !file) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('not found');
      return;
    }
    const buf = readFileSync(file);
    res.writeHead(200, { 'Content-Type': 'application/octet-stream', 'Content-Length': buf.length });
    res.end(buf);
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
  res.end('browser-agent-mcp ok');
}

// 模型 RPC 信任判定：哪些扩展 Origin 允许使用模型代理（凭证在本进程，这是最后一道门）。
// CRX/策略装机：扩展 ID 由打包私钥钉死（EXTENSION_ID），ID 本身就是信任锚，直接放行；
// 解压加载（仓库模式）：ID 随目录路径变化，按 Chrome Preferences 里记录的安装路径匹配 EXT_DIR；
// 显式 BAGENT_EXTENSION_ID 可覆盖。无 Origin 的本地进程可用命令通道，但永远不给模型 RPC。
function trustedModelOrigin(remote, origin) {
  if (!isLoopback(remote)) return false;
  const match = /^chrome-extension:\/\/([a-p]{32})$/.exec(origin || '');
  if (!match) return false;
  if (match[1] === EXTENSION_ID) return true; // CRX 固定 ID（策略装机/拖装/商店同 ID）
  if (process.env.BAGENT_EXTENSION_ID) return match[1] === process.env.BAGENT_EXTENSION_ID.trim();
  const local = process.env.LOCALAPPDATA;
  if (!local) return false;
  const expected = normalize(EXT_DIR).replace(/[\\/]+$/, '').toLowerCase();
  for (const browser of ['Google/Chrome', 'Microsoft/Edge']) {
    const root = join(local, browser, 'User Data');
    let dirs;
    try { dirs = readdirSync(root, { withFileTypes: true }); } catch { continue; }
    for (const dir of dirs) {
      if (!dir.isDirectory() || !/^(Default|Profile \d+)$/.test(dir.name)) continue;
      for (const file of ['Secure Preferences', 'Preferences']) {
        try {
          const prefs = JSON.parse(readFileSync(join(root, dir.name, file), 'utf8'));
          const path = prefs.extensions?.settings?.[match[1]]?.path;
          if (typeof path === 'string' && normalize(path).replace(/[\\/]+$/, '').toLowerCase() === expected) return true;
        } catch { /* Missing or rotating preference file. */ }
      }
    }
  }
  return false;
}

function upgradeHandler(req, socket, head) {
  let parsed = null;
  try { parsed = new URL(req.url, `http://${WS_HOST}:${WS_PORT}`); } catch (_) {}
  const pathname = parsed ? parsed.pathname : req.url;
  if (pathname !== WS_PATH) {
    socket.write('HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n');
    socket.destroy();
    return;
  }
  // 令牌鉴权：本机回环连接免令牌（保持零配置）；来自其它机器的连接必须带正确令牌。
  const remote = String(socket.remoteAddress || '').replace(/^::ffff:/, '');
  const token = parsed ? (parsed.searchParams.get('token') || '') : '';
  if (WS_TOKEN && !isLoopback(remote) && token !== WS_TOKEN) {
    log('拒绝未授权连接（令牌不匹配）来自 ' + remote);
    socket.write('HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n');
    socket.destroy();
    return;
  }
  // 回环 Origin 校验：浏览器页面发起的 WS 会带 http(s) Origin，恶意网页可直接连
  // 127.0.0.1 冒充插件。只放行扩展（chrome-extension://）、无 Origin 的本地进程
  // （Node/测试脚本）以及配置的额外白名单（跨机中继等场景）。
  if (isLoopback(remote)) {
    const origin = String(req.headers.origin || '').trim();
    const ua = String(req.headers['user-agent'] || '');
    const allowedPatterns = String(process.env.BAGENT_WS_ALLOWED_ORIGINS || '').split(',').map((s) => s.trim()).filter(Boolean);
    const isExtension = /^chrome-extension:\/\//i.test(origin) || /^moz-extension:\/\//i.test(origin) || /Chrome\/\d+\..*Extension/i.test(ua);
    const isLocalProcess = !origin;
    const isAllowlisted = allowedPatterns.some((p) => origin.toLowerCase() === p.toLowerCase() || (p.endsWith('*') && origin.toLowerCase().startsWith(p.slice(0, -1).toLowerCase())));
    if (!isExtension && !isLocalProcess && !isAllowlisted) {
      log('拒绝回环连接：Origin=' + origin + ' UA=' + ua.slice(0, 60) + '（网页不能冒充插件；如需放行请设 BAGENT_WS_ALLOWED_ORIGINS）');
      socket.write('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      socket.destroy();
      return;
    }
  }
  const key = req.headers['sec-websocket-key'];
  if (!key) {
    socket.write('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n');
    socket.destroy();
    return;
  }
  const accept = createHash('sha1').update(key + WS_GUID).digest('base64');
  socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n');
  attachPlugin(socket, { sid: parsed ? (parsed.searchParams.get('sid') || '') : '', modelTrusted: trustedModelOrigin(remote, req.headers.origin) });
  if (head?.length) socket.emit('data', head);
}

// 端口被占用时：先确认占用者是不是「同类新版本实例」，是才请它退出；否则只重试，不误杀
let takeoverAttempts = 0;

// ---------------------------------------------------------------------------
// 多端口绑定：主端口必须绑上；兼容端口尽力绑（被占就跳过，不影响主端口）
// 每个端口一个 httpServer 实例，共用同一组 handler 与插件会话注册表
// ---------------------------------------------------------------------------
const wsServers = new Map(); // port -> httpServer
let wsBound = false;         // 主端口是否已绑定（健康检查用）

function httpGetJson(port, path, timeoutMs = 1500) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    try {
      const req = httpRequest({ host: WS_HOST, port, path, method: 'GET', timeout: timeoutMs }, (res) => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', (c) => { body += c; });
        res.on('end', () => {
          try { finish({ status: res.statusCode, json: JSON.parse(body) }); }
          catch (_) { finish({ status: res.statusCode, json: null, body: body.slice(0, 80) }); }
        });
      });
      req.on('error', () => finish(null));
      req.on('timeout', () => { try { req.destroy(); } catch (_) {} finish(null); });
      req.end();
    } catch (_) { finish(null); }
  });
}

// 只有 whoami 返回本项目标识（新版本才有该接口）才认为可接管
async function tryTakeOver(port) {
  const who = await httpGetJson(port, '/__agent_mcp_whoami');
  if (!who || who.status !== 200 || !who.json || who.json.name !== 'browser-agent-mcp') return false;
  const r = await httpGetJson(port, '/__agent_mcp_shutdown');
  return !!(r && r.status === 200 && r.json && r.json.ok);
}

// 绑定单个端口。primary=true 时是主端口（绑定失败要重试/接管）；
// 兼容端口尽力而为：被占且不可接管就放弃该端口，不影响主端口。
function bindPort(port, primary) {
  if (wsServers.has(port)) return;
  const srv = createServer(httpHandler);
  srv.on('upgrade', upgradeHandler);
  wsServers.set(port, srv);
  let attempts = 0;
  let retryDelay = 2000; // 指数退避：2s → 4s → 8s → … 封顶 60s，避免无限高频重试
  const tryListen = async () => {
    srv.once('listening', () => {
      if (primary) { wsBound = true; takeoverAttempts = 0; }
      log('WebSocket 监听 ws://' + WS_HOST + ':' + port + WS_PATH + (primary ? '（主端口）' : '（兼容端口）') + '，等待插件接入');
    });
    srv.once('error', async (err) => {
      srv.removeAllListeners('listening');
      if (err && err.code === 'EADDRINUSE') {
        // 探测实例（MCP 客户端只为列工具临时拉起、随后关 stdin）不能夺端口，
        // 否则会把正在服务的实例踢掉，自己也随即退出 → 表现为"MCP 服务起不来"。
        const age = Date.now() - STARTED_AT;
        if (!stdinClosed && age < PROBE_GRACE_MS) {
          log('端口 ' + port + ' 被占用：本实例仅启动 ' + age + 'ms，先不接管（探测实例保护）');
          setTimeout(tryListen, 400);
          return;
        }
        if (stdinClosed) return;
        attempts++;
        if (attempts <= 3) {
          log('端口 ' + port + ' 被占用，尝试接管（第 ' + attempts + ' 次）…');
          const ok = await tryTakeOver(port);
          if (ok) {
            log('端口 ' + port + ' 上的同类旧实例已退出，重新绑定');
            srv.once('close', () => setTimeout(tryListen, 300));
            try { srv.close(); } catch (_) { setTimeout(tryListen, 300); }
            return;
          }
          if (!primary) {
            log('兼容端口 ' + port + ' 被其它程序占用且不可接管，放弃该端口（主端口不受影响）');
            wsServers.delete(port);
            return;
          }
          log('占用者不可接管（旧版实例或其它程序，如 bagent_daemon.py）');
        }
        if (attempts > 6) {
          log('端口 ' + port + ' 持续被占（已尝试 ' + attempts + ' 次），降频重试：每 ' + Math.min(60000, retryDelay) + 'ms 一次');
        }
        const delay = retryDelay;
        retryDelay = Math.min(60000, retryDelay * 2);
        setTimeout(tryListen, delay);
        return;
      }
      log('端口 ' + port + ' 绑定失败：' + err.message + ' —— 2 秒后重试');
      setTimeout(tryListen, 2000);
    });
    srv.listen(port, WS_HOST);
  };
  tryListen();
}

bindPort(WS_PORT, true);
for (const p of FALLBACK_PORTS) bindPort(p, false);
if (WS_HOST !== '127.0.0.1' && WS_HOST !== 'localhost' && !WS_TOKEN) {
  log('⚠️ 监听 ' + WS_HOST + ' 但未设置 BAGENT_WS_TOKEN：同网段任何人都能操控接入的浏览器，强烈建议设置令牌。');
}
log('MCP stdio 就绪，工具数：', TOOLS.length);

function shutdown() {
  log('收到退出信号，清理…');
  try { clearInterval(pluginKeepalive); } catch (_) {}
  try { for (const s of liveSessions()) { s.conn.closed = true; s.conn.socket.destroy(); } } catch (_) {}
  for (const srv of wsServers.values()) { try { srv.close(); } catch (_) {} }
  process.exit(0);
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
