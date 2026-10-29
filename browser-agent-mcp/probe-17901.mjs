// 临时探针：监听 127.0.0.1:17901/ws，确认插件是否主动连到 17901（验证端口不匹配假设）
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';

const server = createServer((req, res) => {
  console.log('[probe] HTTP request:', req.url);
  res.writeHead(200, { 'Content-Type': 'text/plain' });
  res.end('probe');
});

server.on('upgrade', (req, socket) => {
  console.log('[probe] WS upgrade from', socket.remoteAddress, req.url);
  const key = req.headers['sec-websocket-key'];
  const accept = createHash('sha1').update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
  socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n');
  // 收到任何帧都打印（hello 应该是文本帧）
  socket.on('data', (buf) => {
    console.log('[probe] frame bytes:', buf.toString('hex').slice(0, 120));
    // 简单解一下未掩码/掩码文本帧的前几个字节
    try {
      const b1 = buf[1] & 0x7f;
      let off = 2, mask = null;
      if (b1 === 126) { off = 4; } 
      const payload = buf.subarray(off + (buf[1] & 0x80 ? 4 : 0));
      console.log('[probe] raw tail:', payload.toString('utf8').slice(0, 200));
    } catch (_) {}
  });
  // 挂着不主动断，观察插件行为
});

server.listen(17901, '127.0.0.1', () => {
  console.log('[probe] listening on 127.0.0.1:17901 — waiting up to 45s for extension...');
});
setTimeout(() => { console.log('[probe] 45s done, exiting'); process.exit(0); }, 45000);
