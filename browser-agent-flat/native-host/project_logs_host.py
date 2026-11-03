#!/usr/bin/env python3
"""Native messaging host: com.yaero.project_logs (protocol yaero-project-logs.v1).

Chrome launches this program for the extension. It reads length-prefixed JSON
messages from stdin and writes length-prefixed JSON responses to stdout.

Storage layout under the configured log directory:
  records/<task_id>.json             full task record (JSON)
  frames/<task_id>/<frame_id>.json   frame metadata (no image)
  frames/<task_id>/<frame_id>.png    frame image (or .jpg)

The default log directory is <project>/browser-agent-logs where <project> is the
parent of this script's directory. It can be changed at runtime via the
`setDirectory` command, persisted in config.json next to this script.
"""
import sys
import os
import json
import struct
import base64
import shutil
import time

HOST_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HOST_DIR, 'config.json')
PROTOCOL = 'yaero-project-logs.v1'
CHUNK = 512 * 1024  # base64 chars per chunk for getRecord / getFrame


# --------------------------------------------------------------------------
# Native messaging framing (4-byte little-endian length + UTF-8 JSON)
# --------------------------------------------------------------------------
def read_message():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    length = struct.unpack('<I', raw)[0]
    if length == 0 or length > 64 * 1024 * 1024:
        return None
    payload = sys.stdin.buffer.read(length)
    if len(payload) != length:
        return None
    return json.loads(payload.decode('utf-8'))


def write_message(obj):
    data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
    sys.stdout.buffer.write(struct.pack('<I', len(data)))
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


# --------------------------------------------------------------------------
# Config / directory helpers
# --------------------------------------------------------------------------
def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                value = json.load(f)
                if isinstance(value, dict):
                    return value
        except Exception:
            pass
    return {}


def save_config(cfg):
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def default_dir():
    # 默认日志目录：当前用户"文档"目录下的 browser-agent-logs
    home = os.path.expanduser('~')
    docs = os.path.join(home, 'Documents')
    return os.path.join(docs, 'browser-agent-logs')


def get_logroot():
    cfg = load_config()
    value = cfg.get('logRoot')
    directory = value if isinstance(value, str) and value.strip() else default_dir()
    os.makedirs(directory, exist_ok=True)  # 首次自动创建，避免启动失败
    return directory


def lifecycle_log(event):
    """把宿主进程的连接/断开写进 records/_host_lifecycle.log。

    Chrome 回收扩展 service worker 时，native messaging 端口随之关闭，本进程退出。
    所以这个文件是判断「后台何时被回收」的唯一外部时钟：记录停在哪一刻、是被回收还是卡住，
    对一下时间就清楚。写失败一律忽略，不能影响协议本身。
    """
    try:
        path = os.path.join(records_dir(), '_host_lifecycle.log')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = '%s %s pid=%d ppid=%d' % (time.strftime('%Y-%m-%dT%H:%M:%S'), event, os.getpid(), os.getppid())
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def _safe(name):
    return str(name).replace('\\', '_').replace('/', '_').replace('..', '_')


def records_dir():
    return os.path.join(get_logroot(), 'records')


def frames_dir():
    return os.path.join(get_logroot(), 'frames')


def ensure_dirs():
    os.makedirs(records_dir(), exist_ok=True)
    os.makedirs(frames_dir(), exist_ok=True)


def record_path(task_id):
    return os.path.join(records_dir(), _safe(task_id) + '.json')


# --------------------------------------------------------------------------
# Command handlers
# --------------------------------------------------------------------------
def handle(msg):
    cmd = msg.get('command')

    if cmd == 'health':
        return {'protocol': PROTOCOL, 'logRoot': get_logroot(), 'hostDir': HOST_DIR}

    if cmd == 'setDirectory':
        directory = msg.get('directory')
        if not isinstance(directory, str) or not directory.strip():
            raise ValueError('invalid directory')
        directory = os.path.abspath(os.path.expanduser(directory.strip()))
        os.makedirs(directory, exist_ok=True)
        save_config({'logRoot': directory})
        return {'status': 'ok', 'directory': directory}

    ensure_dirs()

    if cmd in ('save', 'import'):
        record = msg.get('record')
        if not isinstance(record, dict) or not record.get('id'):
            raise ValueError('invalid record')
        # 标题：优先保留已有标题（含用户在面板里改的名），否则用任务描述作默认
        if not record.get('title'):
            p = record_path(record['id'])
            if os.path.exists(p):
                try:
                    with open(p, 'r', encoding='utf-8') as f:
                        record['title'] = (json.load(f) or {}).get('title') or ''
                except Exception:
                    pass
        if not record.get('title'):
            instruction = (record.get('task') or {}).get('instruction') or ''
            record['title'] = instruction.strip()[:80] or '未命名任务'
        with open(record_path(record['id']), 'w', encoding='utf-8') as f:
            json.dump(record, f, ensure_ascii=False)
        return {'status': 'ok'}

    if cmd == 'frame':
        task_id = msg.get('taskId')
        frame = msg.get('frame')
        if not task_id or not isinstance(frame, dict) or not frame.get('id'):
            raise ValueError('invalid frame')
        fdir = os.path.join(frames_dir(), _safe(task_id))
        os.makedirs(fdir, exist_ok=True)
        image = frame.get('image')
        meta = {k: v for k, v in frame.items() if k != 'image'}
        with open(os.path.join(fdir, _safe(frame['id']) + '.json'), 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False)
        if isinstance(image, str) and image.startswith('data:image/'):
            header, b64 = image.split(',', 1)
            mime = header[5:].split(';')[0]
            ext = 'png' if mime == 'image/png' else 'jpg'
            try:
                with open(os.path.join(fdir, _safe(frame['id']) + '.' + ext), 'wb') as f:
                    f.write(base64.b64decode(b64))
            except Exception:
                pass
        return {'status': 'ok'}

    if cmd == 'list':
        offset = int(msg.get('offset', 0) or 0)
        limit = int(msg.get('limit', 100) or 100)
        items = []
        rdir = records_dir()
        for name in os.listdir(rdir):
            if not name.endswith('.json'):
                continue
            try:
                with open(os.path.join(rdir, name), 'r', encoding='utf-8') as f:
                    rec = json.load(f)
            except Exception:
                continue
            items.append({k: rec.get(k) for k in ('id', 'title', 'created_at', 'updated_at', 'state', 'pinned')})
        items.sort(key=lambda x: str(x.get('updated_at') or ''), reverse=True)
        page = items[offset:offset + limit]
        next_offset = offset + len(page) if offset + len(page) < len(items) else None
        return {'items': page, 'nextOffset': next_offset}

    if cmd == 'getRecord':
        task_id = msg.get('taskId')
        offset = int(msg.get('offset', 0) or 0)
        p = record_path(task_id)
        if not os.path.exists(p):
            return None
        with open(p, 'r', encoding='utf-8') as f:
            content = f.read()
        b64 = base64.b64encode(content.encode('utf-8')).decode('ascii')
        chunk = b64[offset:offset + CHUNK]
        next_offset = offset + len(chunk) if offset + len(chunk) < len(b64) else None
        return {'chunk': chunk, 'nextOffset': next_offset}

    if cmd == 'update':
        task_id = msg.get('taskId')
        patch = {k: v for k, v in msg.items() if k not in ('command', 'id', 'taskId')}
        p = record_path(task_id)
        if not os.path.exists(p):
            raise ValueError('record not found')
        with open(p, 'r', encoding='utf-8') as f:
            rec = json.load(f)
        rec.update(patch)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(rec, f, ensure_ascii=False)
        return {'status': 'ok'}

    if cmd == 'remove':
        task_id = msg.get('taskId')
        p = record_path(task_id)
        if os.path.exists(p):
            os.remove(p)
        fdir = os.path.join(frames_dir(), _safe(task_id))
        if os.path.isdir(fdir):
            shutil.rmtree(fdir, ignore_errors=True)
        return {'status': 'ok'}

    if cmd == 'getFrame':
        task_id = msg.get('taskId')
        frame_id = msg.get('frameId')
        offset = int(msg.get('offset', 0) or 0)
        fdir = os.path.join(frames_dir(), _safe(task_id))
        mp = os.path.join(fdir, _safe(frame_id) + '.json')
        if not os.path.exists(mp):
            return None
        with open(mp, 'r', encoding='utf-8') as f:
            meta = json.load(f)
        ip = os.path.join(fdir, _safe(frame_id) + '.png')
        mime = 'image/png'
        if not os.path.exists(ip):
            ip = os.path.join(fdir, _safe(frame_id) + '.jpg')
            mime = 'image/jpeg'
        if not os.path.exists(ip):
            return None
        with open(ip, 'rb') as f:
            b64 = base64.b64encode(f.read()).decode('ascii')
        chunk = b64[offset:offset + CHUNK]
        next_offset = offset + len(chunk) if offset + len(chunk) < len(b64) else None
        return {'frame': meta, 'mimeType': mime, 'chunk': chunk, 'nextOffset': next_offset}

    raise ValueError('unknown command: ' + str(cmd))


def main():
    lifecycle_log('connect')
    try:
        run()
    finally:
        lifecycle_log('disconnect')


def run():
    while True:
        msg = read_message()
        if msg is None:
            break
        msg_id = msg.get('id')
        try:
            result = handle(msg)
            write_message({'id': msg_id, 'ok': True, 'result': result})
        except Exception as exc:  # noqa: BLE001 - never let the host crash the loop
            write_message({'id': msg_id, 'ok': False,
                           'error': {'code': 'PROJECT_LOG_WRITE_FAILED', 'message': str(exc)[:500]}})


if __name__ == '__main__':
    main()
