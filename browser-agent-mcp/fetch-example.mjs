// fetch-example.mjs — 拉取 example.com 首页 HTML，看 h1 结构
const r = await fetch('https://example.com/', { signal: AbortSignal.timeout(15000) });
const html = await r.text();
const h1 = html.match(/<h1[^>]*>([\s\S]*?)<\/h1>/);
const title = html.match(/<title>([\s\S]*?)<\/title>/);
console.log('title:', title && title[1].trim());
console.log('h1:', h1 && h1[1].trim());
console.log('first 500 chars:', html.slice(0, 500));
