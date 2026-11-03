// Private browser capabilities adapted from the user extension; public B contract stays unchanged.
(() => {
'use strict';
// GUI coordinates are bound to local visual evidence, not a page-wide DOM tick.
// Small raster/antialiasing noise is tolerated; actual target-area changes are not.
function patchDifference(before, after, width, height) {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 ||
      before?.length !== width * height * 4 || after?.length !== before.length) throw new Error('COORDINATE_UNVERIFIED: 局部截图数据无效');
  let changed = 0, centerChanged = 0, centerPixels = 0;
  const centerX = width / 2, centerY = height / 2;
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    const index = (y * width + x) * 4;
    const difference = [0, 1, 2].map(channel => Math.abs(before[index + channel] - after[index + channel]));
    const different = Math.max(...difference) > 30 && difference.reduce((sum, value) => sum + value, 0) > 45;
    if (different) changed++;
    if (Math.abs(x - centerX) < 8 && Math.abs(y - centerY) < 8) {
      centerPixels++; if (different) centerChanged++;
    }
  }
  const ratio = changed / (width * height), centerRatio = centerChanged / centerPixels;
  return {stable: ratio <= .02 && centerRatio <= .18, changed_ratio: ratio, center_changed_ratio: centerRatio};
}

async function compareCoordinatePatch(before, after, point, viewport, imageTools = globalThis) {
  const {width, height} = viewport;
  if (![width, height, point.x, point.y].every(Number.isFinite) || width < 1 || height < 1 ||
    point.x < 0 || point.y < 0 || point.x >= width || point.y >= height) throw new Error('COORDINATE_UNVERIFIED: 坐标视口无效');
  const decode = async source => {
    if (!/^data:image\/(?:png|jpeg);base64,[A-Za-z0-9+/]+={0,2}$/.test(source || '')) throw new Error('COORDINATE_UNVERIFIED: 缺少有效的定位截图');
    const bytes = Uint8Array.from(atob(source.split(',')[1]), char => char.charCodeAt(0));
    return imageTools.createImageBitmap(new Blob([bytes], {type: source.startsWith('data:image/png') ? 'image/png' : 'image/jpeg'}));
  };
  let previous, current;
  try {
    previous = await decode(before); current = await decode(after);
    if ([previous, current].some(bitmap => bitmap.width !== width || bitmap.height !== height)) {
      throw new Error('COORDINATE_UNVERIFIED: 定位截图与当前 CSS 视口尺寸不一致');
    }
    // Padding keeps the action point centered even at a viewport edge.
    const patchWidth = 96, patchHeight = 80, left = Math.floor(point.x) - 48, top = Math.floor(point.y) - 40;
    const canvas = new imageTools.OffscreenCanvas(patchWidth, patchHeight);
    const context = canvas.getContext('2d', {willReadFrequently: true});
    const pixels = bitmap => {
      context.clearRect(0, 0, patchWidth, patchHeight);
      context.drawImage(bitmap, -left, -top);
      return context.getImageData(0, 0, patchWidth, patchHeight).data;
    };
    return patchDifference(pixels(previous), pixels(current), patchWidth, patchHeight);
  } catch (error) {
    if (/^COORDINATE_UNVERIFIED:/.test(error.message || '')) throw error;
    throw new Error('COORDINATE_UNVERIFIED: 无法完成目标区域截图复核，请重新观察');
  } finally { previous?.close(); current?.close(); }
}

globalThis.BrowserAgentCoordinateGuard={patchDifference,compareCoordinatePatch};
})();
