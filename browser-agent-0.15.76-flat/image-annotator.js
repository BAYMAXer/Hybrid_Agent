/* 截图标注：给可交互元素画上它的 AX ref 编号，让决策模型把「图上区域」和「AX 列表里的 ref」直接对上。
   只做视觉辅助，不改变任何判定证据；失败时原样返回，绝不影响主流程。 */
(() => {
 'use strict';
 const MAX_MARKS = 140, CACHE_LIMIT = 8;
 const cache = new Map();

 function toBase64(bytes) {
  let out = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) out += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  return btoa(out);
 }

 function marksFor(nodes, viewport) {
  const list = [];
  for (const node of nodes || []) {
   const ref = node?.ref, rect = node?.rect;
   if (!ref || !rect) continue;
   if (!(rect.width > 3 && rect.height > 3)) continue;
   if (!(rect.x > -4000 && rect.y > -4000)) continue;
   if (viewport?.width && (rect.x > viewport.width + 200 || rect.y > viewport.height + 200)) continue;
   list.push({ ref: String(ref), rect });
   if (list.length >= MAX_MARKS) break;
  }
  return list;
 }

 async function annotate(dataUrl, nodes, viewport) {
  try {
   if (!dataUrl || typeof OffscreenCanvas !== 'function' || typeof createImageBitmap !== 'function') return dataUrl;
   const marks = marksFor(nodes, viewport);
   if (!marks.length) return dataUrl;
   const blob = await (await fetch(dataUrl)).blob();
   const bitmap = await createImageBitmap(blob);
   const scaleX = bitmap.width / (viewport?.width || bitmap.width), scaleY = bitmap.height / (viewport?.height || bitmap.height);
   const canvas = new OffscreenCanvas(bitmap.width, bitmap.height), ctx = canvas.getContext('2d');
   ctx.drawImage(bitmap, 0, 0);
   const fontPx = Math.max(12, Math.round(Math.min(bitmap.width, bitmap.height) / 55));
   ctx.font = `bold ${fontPx}px sans-serif`;
   ctx.textBaseline = 'top';
   ctx.lineWidth = Math.max(2, Math.round(bitmap.width / 800));
   for (const mark of marks) {
    // 只标注位于视口内的元素，避免把屏幕外的坐标画到图外
    const x = mark.rect.x * scaleX, y = mark.rect.y * scaleY;
    const w = mark.rect.width * scaleX, h = mark.rect.height * scaleY;
    if (w < 3 || h < 3) continue;
    if (x + w < 0 || y + h < 0 || x > bitmap.width || y > bitmap.height) continue;
    ctx.strokeStyle = 'rgba(230,0,0,0.9)';
    ctx.strokeRect(x, y, w, h);
    const label = mark.ref;
    const tw = ctx.measureText(label).width + 6, th = fontPx + 4;
    const lx = Math.max(0, Math.min(bitmap.width - tw, x)), ly = Math.max(0, y - th);
    ctx.fillStyle = 'rgba(230,0,0,0.92)';
    ctx.fillRect(lx, ly, tw, th);
    ctx.fillStyle = '#ffffff';
    ctx.fillText(label, lx + 3, ly + 2);
   }
   const out = await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.92 });
   const bytes = new Uint8Array(await out.arrayBuffer());
   return 'data:image/jpeg;base64,' + toBase64(bytes);
  } catch (_) { return dataUrl; }
 }

 // 轨迹用的缩略图：长边 720、JPEG 0.6。和模型输入同源，但只有几十 KB，
 // 否则一步两张原图会把 service worker 的消息通道堵住（getState 都超时）。
 async function thumbnail(dataUrl, max = 720, quality = 0.6) {
  try {
   if (!dataUrl || typeof OffscreenCanvas !== 'function' || typeof createImageBitmap !== 'function') return dataUrl;
   const blob = await (await fetch(dataUrl)).blob();
   const bitmap = await createImageBitmap(blob);
   const scale = Math.min(1, max / Math.max(bitmap.width, bitmap.height));
   if (scale >= 1 && blob.size < 120 * 1024) { bitmap.close(); return dataUrl; }
   const w = Math.max(1, Math.round(bitmap.width * scale)), h = Math.max(1, Math.round(bitmap.height * scale));
   const canvas = new OffscreenCanvas(w, h), ctx = canvas.getContext('2d');
   ctx.drawImage(bitmap, 0, 0, w, h);
   bitmap.close();
   const out = await canvas.convertToBlob({ type: 'image/jpeg', quality });
   const bytes = new Uint8Array(await out.arrayBuffer());
   return 'data:image/jpeg;base64,' + toBase64(bytes);
  } catch (_) { return dataUrl; }
 }

 function cached(key, build) {
  const hit = cache.get(key);
  if (hit) return hit;
  const promise = build().catch(() => null);
  cache.set(key, promise);
  while (cache.size > CACHE_LIMIT) cache.delete(cache.keys().next().value);
  return promise;
 }

 globalThis.BrowserAgentImageAnnotator = { annotate, cached, thumbnail };
})();
