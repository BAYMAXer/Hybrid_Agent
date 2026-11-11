// 项目日志落盘（替代原来的 Python native-host）。
// 扩展通过同一条 WebSocket 发 {type:'projectlog', id, command, ...args}，
// 本模块把记录写进日志目录，回 {type:'projectlog.result', ...}。
//
// 磁盘布局与旧 native-host 完全一致，历史记录可直接复用：
//   records/<task_id>.json            完整任务记录
//   frames/<task_id>/<frame_id>.json  帧元数据
//   frames/<task_id>/<frame_id>.png   帧图片（或 .jpg）
//   records/_host_lifecycle.log       连接/断开时间戳（判断"记录停在哪一刻"）
import { promises as fsp } from 'node:fs';
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, isAbsolute, resolve } from 'node:path';

export const PROJECT_LOG_PROTOCOL = 'yaero-project-logs.v1';
const CHUNK = 512 * 1024;              // getRecord / getFrame 每次返回的 base64 片段长度
const MAX_RECORD_BYTES = 32 * 1024 * 1024;
const MAX_IMAGE_BYTES = 24 * 1024 * 1024;
const MAX_ITEMS = 10000;

const safe = name => String(name).replace(/\\/g, '_').replace(/\//g, '_').replace(/\.\./g, '_');
const isText = value => typeof value === 'string' && value.trim().length > 0;
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);

function defaultDir() {
  const docs = join(homedir(), 'Documents');
  return join(existsSync(docs) ? docs : homedir(), 'browser-agent-logs');
}

export function createProjectLogStore(env = process.env) {
  const configPath = env.BAGENT_LOG_CONFIG || join(dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')), 'log-config.json');
  let cachedRoot = null;

  function readConfig() {
    try { const value = JSON.parse(readFileSync(configPath, 'utf8')); return record(value) ? value : {}; } catch { return {}; }
  }
  function saveConfig(value) {
    try { mkdirSync(dirname(configPath), { recursive: true }); writeFileSync(configPath, JSON.stringify(value, null, 2), 'utf8'); } catch { /* 配置写不了不影响当前进程 */ }
  }
  function logRoot() {
    if (cachedRoot) return cachedRoot;
    const fromEnv = isText(env.BAGENT_LOG_DIR) ? env.BAGENT_LOG_DIR.trim() : '';
    const fromFile = readConfig().logRoot;
    const value = fromEnv || (isText(fromFile) ? fromFile : defaultDir());
    cachedRoot = isAbsolute(value) ? value : resolve(value);
    try { mkdirSync(cachedRoot, { recursive: true }); } catch { /* 目录不可写时由具体命令报错 */ }
    return cachedRoot;
  }
  const recordsDir = () => join(logRoot(), 'records');
  const framesDir = () => join(logRoot(), 'frames');
  const recordPath = id => join(recordsDir(), safe(id) + '.json');

  async function ensureDirs() {
    await fsp.mkdir(recordsDir(), { recursive: true });
    await fsp.mkdir(framesDir(), { recursive: true });
  }

  async function lifecycle(event, detail = '') {
    try {
      await ensureDirs();
      const stamp = new Date().toISOString().replace('T', ' ').slice(0, 19);
      await fsp.appendFile(join(recordsDir(), '_host_lifecycle.log'),
        `${stamp} ${event} pid=${process.pid}${detail ? ' ' + detail : ''}\n`, 'utf8');
    } catch { /* 生命周期日志失败不影响协议 */ }
  }

  async function writeJson(path, value) {
    await fsp.mkdir(dirname(path), { recursive: true });
    const text = JSON.stringify(value);
    if (Buffer.byteLength(text) > MAX_RECORD_BYTES) throw new Error('record too large');
    await fsp.writeFile(path, text, 'utf8');
  }

  // ---- 命令实现：与 native-host/project_logs_host.py 一一对应 ----
  async function handle(msg) {
    const command = msg?.command;
    if (command === 'health') return { protocol: PROJECT_LOG_PROTOCOL, logRoot: logRoot(), hostDir: 'browser-agent-mcp' };

    if (command === 'setDirectory') {
      const directory = msg?.directory;
      if (!isText(directory)) throw new Error('invalid directory');
      const target = resolve(directory.trim().replace(/^~(?=$|[\\/])/, homedir()));
      await fsp.mkdir(target, { recursive: true });
      cachedRoot = target;
      saveConfig({ ...readConfig(), logRoot: target });
      return { status: 'ok', directory: target };
    }

    await ensureDirs();

    if (command === 'save' || command === 'import') {
      const value = msg?.record;
      if (!record(value) || !isText(String(value.id ?? ''))) throw new Error('invalid record');
      const path = recordPath(value.id);
      if (!isText(value.title)) {
        try { value.title = JSON.parse(await fsp.readFile(path, 'utf8'))?.title || ''; } catch { /* 没有旧记录 */ }
      }
      if (!isText(value.title)) {
        const instruction = String(value?.task?.instruction || '').trim();
        value.title = instruction.slice(0, 80) || '未命名任务';
      }
      await writeJson(path, value);
      return { status: 'ok' };
    }

    if (command === 'frame') {
      const taskId = msg?.taskId, frame = msg?.frame;
      if (!isText(String(taskId ?? '')) || !record(frame) || !isText(String(frame.id ?? ''))) throw new Error('invalid frame');
      const dir = join(framesDir(), safe(taskId));
      await fsp.mkdir(dir, { recursive: true });
      const { image, ...meta } = frame;
      await writeJson(join(dir, safe(frame.id) + '.json'), meta);
      if (isText(image) && image.startsWith('data:image/')) {
        const comma = image.indexOf(',');
        const mime = image.slice(5, comma).split(';')[0];
        const data = Buffer.from(image.slice(comma + 1), 'base64');
        if (data.length > MAX_IMAGE_BYTES) throw new Error('image too large');
        const ext = mime === 'image/png' ? 'png' : 'jpg';
        try { await fsp.writeFile(join(dir, safe(frame.id) + '.' + ext), data); } catch { /* 图片写失败不影响元数据 */ }
      }
      return { status: 'ok' };
    }

    if (command === 'list') {
      const offset = Math.max(0, Number(msg?.offset) || 0);
      const limit = Math.min(500, Math.max(1, Number(msg?.limit) || 100));
      let names = [];
      try { names = (await fsp.readdir(recordsDir())).filter(name => name.endsWith('.json') && !name.startsWith('_')); } catch { return { items: [], nextOffset: null }; }
      const items = [];
      for (const name of names) {
        try {
          const value = JSON.parse(await fsp.readFile(join(recordsDir(), name), 'utf8'));
          items.push(Object.fromEntries(['id', 'title', 'created_at', 'updated_at', 'state', 'pinned'].map(key => [key, value?.[key]])));
        } catch { /* 跳过损坏文件 */ }
      }
      items.sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
      const page = items.slice(offset, offset + limit);
      return { items: page.slice(0, MAX_ITEMS), nextOffset: offset + page.length < items.length ? offset + page.length : null };
    }

    if (command === 'getRecord') {
      let text;
      try { text = await fsp.readFile(recordPath(msg?.taskId), 'utf8'); } catch { return null; }
      const encoded = Buffer.from(text, 'utf8').toString('base64');
      const offset = Math.max(0, Number(msg?.offset) || 0);
      const chunk = encoded.slice(offset, offset + CHUNK);
      return { chunk, nextOffset: offset + chunk.length < encoded.length ? offset + chunk.length : null };
    }

    if (command === 'update') {
      const taskId = msg?.taskId;
      const patch = Object.fromEntries(Object.entries(msg || {}).filter(([key]) => !['command', 'id', 'taskId'].includes(key)));
      let value;
      try { value = JSON.parse(await fsp.readFile(recordPath(taskId), 'utf8')); } catch { throw new Error('record not found'); }
      await writeJson(recordPath(taskId), { ...value, ...patch });
      return { status: 'ok' };
    }

    if (command === 'remove') {
      const taskId = msg?.taskId;
      try { await fsp.unlink(recordPath(taskId)); } catch { /* 已不存在 */ }
      try { await fsp.rm(join(framesDir(), safe(taskId)), { recursive: true, force: true }); } catch { /* 忽略 */ }
      return { status: 'ok' };
    }

    if (command === 'getFrame') {
      const { taskId, frameId } = msg || {};
      const dir = join(framesDir(), safe(taskId));
      let meta;
      try { meta = JSON.parse(await fsp.readFile(join(dir, safe(frameId) + '.json'), 'utf8')); } catch { return null; }
      let mime = 'image/png', image = null;
      for (const candidate of [['png', 'image/png'], ['jpg', 'image/jpeg']]) {
        try { image = await fsp.readFile(join(dir, safe(frameId) + '.' + candidate[0])); mime = candidate[1]; break; } catch { /* 试下一种扩展名 */ }
      }
      if (!image) return null;
      const encoded = image.toString('base64');
      const offset = Math.max(0, Number(msg?.offset) || 0);
      const chunk = encoded.slice(offset, offset + CHUNK);
      return { frame: meta, mimeType: mime, chunk, nextOffset: offset + chunk.length < encoded.length ? offset + chunk.length : null };
    }

    throw new Error('unknown command: ' + String(command));
  }

  return { handle, lifecycle, logRoot, recordsDir, framesDir };
}
