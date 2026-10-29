// probe-dl-urls.mjs — 探测可用的直链下载 URL
const cands = [
  'https://www.iana.org/img/rir-map.svg',
  'https://www.iana.org/_css/2021/iana.css',
  'https://example.com/index.html',
  'https://www.w3.org/Icons/w3c_home',
  'https://www.w3.org/2008/site/images/logo-w3c-screen-lg',
];
for (const u of cands) {
  try {
    const r = await fetch(u, { method: 'HEAD', signal: AbortSignal.timeout(10000), redirect: 'follow' });
    console.log(r.status, (r.headers.get('content-type') || '').slice(0, 40), u);
  } catch (e) { console.log('ERR', e.message.slice(0, 50), u); }
}
