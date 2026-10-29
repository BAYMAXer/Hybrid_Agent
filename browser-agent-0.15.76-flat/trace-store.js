/* Adapted from extension/trace-store.js; classic-worker namespace only. */
(()=>{
// Legacy IndexedDB reader for one-time migration. New history uses project-records.js;
// prepareImage is shared by the project-file writer and never opens IndexedDB.
const TRACE_LIMITS = Object.freeze({framesPerTask: 40, bytes: 24 * 1024 * 1024, longestSide: 960});
const DATABASE = 'yaero-local-traces-v1';
const FIELDS = ['id', 'task_id', 'observation_id', 'step', 'created_at', 'url', 'title', 'tab_id', 'width', 'height', 'byte_size'];
const metadata = record => Object.fromEntries(FIELDS.map(key => [key, record[key]]));
class TraceError extends Error {}
const storageError = () => new TraceError('TRACE_STORAGE: 本机截图记录保存或读取失败，请检查浏览器存储空间后重试');
const imageError = () => new TraceError('TRACE_IMAGE: 截图格式、尺寸或大小无效，未保存截图');
const identifier = value => typeof value === 'string' && value.length > 0 && value.length <= 200 && !/[\x00-\x1f]/.test(value);
const integer = value => Number.isInteger(value) && value >= 0;
const ordered = records => [...records].sort((a, b) => a._order - b._order || a.id.localeCompare(b.id));

function imageBytes(image) {
  if (typeof image !== 'string' || image.length > 16000000) throw imageError();
  const match = /^data:image\/(png|jpeg);base64,([A-Za-z0-9+/]+={0,2})$/.exec(image);
  if (!match || match[2].length % 4 !== 0) throw imageError();
  let decoded;
  try { decoded = atob(match[2]); } catch { throw imageError(); }
  const bytes = Uint8Array.from(decoded, character => character.charCodeAt(0));
  let width, height;
  if (match[1] === 'png') {
    if (bytes.length < 45 || ![137, 80, 78, 71, 13, 10, 26, 10].every((value, index) => bytes[index] === value) ||
        ![0, 0, 0, 13, 73, 72, 68, 82].every((value, index) => bytes[index + 8] === value) ||
        ![0, 0, 0, 0, 73, 69, 78, 68].every((value, index) => bytes[bytes.length - 12 + index] === value)) throw imageError();
    const view = new DataView(bytes.buffer);
    width = view.getUint32(16); height = view.getUint32(20);
  } else {
    if (bytes.length < 12 || bytes[0] !== 255 || bytes[1] !== 216 || bytes.at(-2) !== 255 || bytes.at(-1) !== 217) throw imageError();
    const startsOfFrame = new Set([192, 193, 194, 195, 197, 198, 199, 201, 202, 203, 205, 206, 207]);
    for (let offset = 2; offset < bytes.length - 2;) {
      if (bytes[offset++] !== 255) throw imageError();
      while (bytes[offset] === 255) offset++;
      const marker = bytes[offset++];
      if (marker === 218 || marker === 217) break;
      if (marker === 1 || (marker >= 208 && marker <= 215)) continue;
      if (offset + 2 > bytes.length) throw imageError();
      const length = bytes[offset] * 256 + bytes[offset + 1];
      if (length < 2 || offset + length > bytes.length) throw imageError();
      if (startsOfFrame.has(marker)) {
        if (length < 8) throw imageError();
        height = bytes[offset + 3] * 256 + bytes[offset + 4];
        width = bytes[offset + 5] * 256 + bytes[offset + 6];
        break;
      }
      offset += length;
    }
  }
  if (!integer(width) || !integer(height) || width < 1 || height < 1 || width > 32000 || height > 32000 || width * height > 64000000) throw imageError();
  return {bytes, width, height, mime: `image/${match[1]}`};
}

function dataUrl(bytes, mime) {
  let binary = '';
  for (let start = 0; start < bytes.length; start += 32768) binary += String.fromCharCode(...bytes.subarray(start, start + 32768));
  return `data:${mime};base64,${btoa(binary)}`;
}

async function prepareImage(image, tools) {
  const original = imageBytes(image);
  if (typeof tools.createImageBitmap !== 'function' || typeof tools.OffscreenCanvas !== 'function') {
    // Older non-Chrome environments may retain the original bounded PNG/JPEG.
    return {image, width: original.width, height: original.height};
  }
  let bitmap;
  try {
    bitmap = await tools.createImageBitmap.call(globalThis, new Blob([original.bytes], {type: original.mime}));
    if (!integer(bitmap.width) || !integer(bitmap.height) || bitmap.width < 1 || bitmap.height < 1 || bitmap.width * bitmap.height > 64000000) throw imageError();
    const scale = Math.min(1, TRACE_LIMITS.longestSide / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale)), height = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = new tools.OffscreenCanvas(width, height), context = canvas.getContext('2d');
    if (!context) throw imageError();
    context.drawImage(bitmap, 0, 0, width, height);
    const blob = await canvas.convertToBlob({type: 'image/jpeg', quality: .65});
    if (blob.type !== 'image/jpeg' || blob.size > 12000000) throw imageError();
    const result = dataUrl(new Uint8Array(await blob.arrayBuffer()), 'image/jpeg');
    const encoded = imageBytes(result);
    if (encoded.width !== width || encoded.height !== height) throw imageError();
    return {image: result, width, height};
  } catch { throw imageError(); }
  finally { bitmap?.close?.(); }
}

function pageUrl(value) {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) ? `${url.origin}${url.pathname}`.slice(0, 2000) : '';
  } catch { return ''; }
}

// The injectable adapter has readAll(), read(id), and mutate(plan). mutate calls
// the synchronous plan with metadata, then atomically applies its put/deleteIds.
class IndexedDBStorage {
  constructor(indexedDB) { this.indexedDB = indexedDB; }
  async open() {
    if (this.database) return this.database;
    if (this.opening) return this.opening;
    if (!this.indexedDB?.open) throw storageError();
    let failed = false;
    const pending = new Promise((resolve, reject) => {
      const request = this.indexedDB.open(DATABASE, 1);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains('frames')) {
          const frames = db.createObjectStore('frames', {keyPath: 'id'});
          frames.createIndex('task_observation', ['task_id', 'observation_id'], {unique: true});
        }
        if (!db.objectStoreNames.contains('images')) db.createObjectStore('images', {keyPath: 'id'});
      };
      request.onerror = request.onblocked = () => { failed = true; reject(storageError()); };
      request.onsuccess = () => {
        const db = request.result;
        if (failed) { db.close(); return; }
        db.onversionchange = () => { db.close(); if (this.database === db) this.database = undefined; };
        this.database = db;
        resolve(db);
      };
    });
    this.opening = pending;
    try { return await pending; }
    finally { if (this.opening === pending) this.opening = undefined; }
  }
  async transaction(mode, operation) {
    const database = await this.open();
    return new Promise((resolve, reject) => {
      let transaction, result;
      try { transaction = database.transaction(['frames', 'images'], mode); }
      catch { this.database = undefined; reject(storageError()); return; }
      transaction.oncomplete = () => resolve(result);
      transaction.onerror = transaction.onabort = () => reject(storageError());
      try { operation(transaction, value => { result = value; }); }
      catch { transaction.abort(); reject(storageError()); }
    });
  }
  readAll() {
    return this.transaction('readonly', (transaction, done) => {
      const request = transaction.objectStore('frames').getAll();
      request.onsuccess = () => done(request.result);
    });
  }
  read(id) {
    return this.transaction('readonly', (transaction, done) => {
      const meta = transaction.objectStore('frames').get(id), image = transaction.objectStore('images').get(id);
      let completed = 0;
      const received = () => { if (++completed === 2) done(meta.result && image.result ? {...meta.result, image: image.result.image} : null); };
      meta.onsuccess = image.onsuccess = received;
    });
  }
  mutate(plan) {
    return this.transaction('readwrite', (transaction, done) => {
      const frames = transaction.objectStore('frames'), images = transaction.objectStore('images');
      const request = frames.getAll();
      request.onsuccess = () => {
        try {
          const change = plan(request.result);
          for (const id of change.deleteIds || []) { frames.delete(id); images.delete(id); }
          if (change.put) {
            const {image, ...meta} = change.put;
            frames.put(meta); images.put({id: meta.id, image});
          }
          done(change.result);
        } catch { transaction.abort(); }
      };
    });
  }
}

class TraceStore {
  constructor({storage, indexedDB = globalThis.indexedDB, imageTools = globalThis,
    maxFramesPerTask = TRACE_LIMITS.framesPerTask, maxBytes = TRACE_LIMITS.bytes} = {}) {
    this.storage = storage || new IndexedDBStorage(indexedDB);
    this.imageTools = imageTools;
    this.maxFramesPerTask = Math.max(1, Math.min(TRACE_LIMITS.framesPerTask, Number.isInteger(maxFramesPerTask) ? maxFramesPerTask : TRACE_LIMITS.framesPerTask));
    this.maxBytes = Math.max(1, Math.min(TRACE_LIMITS.bytes, Number.isInteger(maxBytes) ? maxBytes : TRACE_LIMITS.bytes));
    this.queue = Promise.resolve();
  }
  serial(operation) {
    const pending = this.queue.catch(() => {}).then(operation).catch(error => { throw error instanceof TraceError ? error : storageError(); });
    this.queue = pending;
    return pending;
  }
  add(taskId, observation, {step} = {}) {
    // Capture only whitelisted fields at enqueue time. A later caller mutation
    // cannot change which observation or screenshot this queued write belongs to.
    const input = Object.fromEntries(['observation_id', 'screenshot', 'url', 'title', 'tab_id'].map(key => [key, observation?.[key]]));
    return this.serial(async () => {
      if (!identifier(taskId) || !identifier(input.observation_id)) throw new TraceError('TRACE_ID: 任务或观察标识无效');
      if (input.screenshot === undefined || input.screenshot === null) return null;
      const saved = (await this.storage.readAll()).find(record => record.task_id === taskId && record.observation_id === input.observation_id);
      if (saved) return metadata(saved);
      const prepared = await prepareImage(input.screenshot, this.imageTools);
      // ASCII data URLs have one byte per character, including base64 overhead.
      const byte_size = prepared.image.length;
      if (byte_size > this.maxBytes) throw new TraceError('TRACE_SIZE: 单张截图超过本机截图预算，未保存截图');
      const record = {id: crypto.randomUUID(), task_id: taskId, observation_id: input.observation_id,
        step: integer(step) ? step : null, created_at: new Date().toISOString(), url: pageUrl(input.url),
        title: typeof input.title === 'string' ? input.title.slice(0, 500) : '',
        tab_id: integer(input.tab_id) ? input.tab_id : null,
        width: prepared.width, height: prepared.height, byte_size, image: prepared.image};
      return this.storage.mutate(records => {
        const existing = records.find(item => item.task_id === taskId && item.observation_id === record.observation_id);
        if (existing) return {result: metadata(existing)};
        record._order = records.reduce((maximum, item) => Math.max(maximum, item._order || 0), 0) + 1;
        const remaining = ordered([...records, record]), deleteIds = [];
        const own = remaining.filter(item => item.task_id === taskId);
        for (const old of own.slice(0, Math.max(0, own.length - this.maxFramesPerTask))) deleteIds.push(old.id);
        let bytes = remaining.reduce((sum, item) => sum + (deleteIds.includes(item.id) ? 0 : item.byte_size), 0);
        for (const old of remaining) {
          if (bytes <= this.maxBytes) break;
          if (!deleteIds.includes(old.id)) { deleteIds.push(old.id); bytes -= old.byte_size; }
        }
        return {put: record, deleteIds, result: metadata(record)};
      });
    });
  }
  list(taskId) {
    return this.serial(async () => {
      if (!identifier(taskId)) throw new TraceError('TRACE_ID: 任务标识无效');
      return ordered((await this.storage.readAll()).filter(record => record.task_id === taskId)).map(metadata);
    });
  }
  get(taskId, frameId) {
    return this.serial(async () => {
      if (!identifier(taskId) || !identifier(frameId)) throw new TraceError('TRACE_ID: 任务或截图标识无效');
      const record = await this.storage.read(frameId);
      return record?.task_id === taskId ? {...metadata(record), image: record.image} : null;
    });
  }
  pruneTasks(taskIds) {
    return this.serial(async () => {
      if (!Array.isArray(taskIds) || taskIds.some(id => !identifier(id))) throw new TraceError('TRACE_ID: 本机任务列表无效');
      const keep = new Set([...new Set(taskIds)].slice(0, 20));
      return this.storage.mutate(records => {
        const deleteIds = records.filter(record => !keep.has(record.task_id)).map(record => record.id);
        return {deleteIds, result: deleteIds.length};
      });
    });
  }
}

globalThis.BrowserAgentTraces={TraceStore,TRACE_LIMITS,prepareImage};
})();
