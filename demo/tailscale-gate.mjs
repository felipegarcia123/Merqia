/** Private Tailscale Serve entry to the original application on localhost:3001. */
import { createServer, request as httpRequest } from 'node:http';
import { createHmac, randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';

const lines = readFileSync(new URL('../.env.original-local', import.meta.url), 'utf8').split(/\r?\n/);
function setting(name) { return lines.find(line => line.startsWith(`${name}=`))?.slice(name.length + 1).trim().replace(/^['"]|['"]$/g, '') ?? ''; }
const key = setting('ORIGINAL_EDGE_SECRET');
const allowedLogin = setting('ORIGINAL_ALLOWED_MAIL').toLowerCase();
if (key.length < 32 || !/^[^@\s,]+@[^@\s,]+\.[^@\s,]+$/.test(allowedLogin))
  throw new Error('Tailscale gateway configuration is incomplete');
const currentHostFile = new URL('./.runtime/original-tailnet-host.txt', import.meta.url);

function currentHost() {
  try {
    const host = readFileSync(currentHostFile, 'utf8').trim().toLowerCase();
    return /^[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net$/.test(host) ? host : null;
  } catch { return null; }
}
function loopback(address) {
  return address === '127.0.0.1' || address === '::1' || address === '::ffff:127.0.0.1';
}
function fromOwnTailnet(req) {
  return loopback(req.socket.remoteAddress)
    && req.headers.host === currentHost()
    && req.headers['x-forwarded-proto'] === 'https'
    && req.headers['tailscale-user-login']?.toLowerCase() === allowedLogin;
}
function send(res, status, body) {
  res.writeHead(status, {'Content-Type':'text/plain; charset=utf-8','Cache-Control':'no-store',
    'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'});
  res.end(body);
}
function proxy(req, res) {
  const host = req.headers.host;
  const stamp = String(Math.floor(Date.now()/1000));
  const nonce = randomBytes(16).toString('hex');
  const signature = createHmac('sha256', key).update(`${stamp}.${nonce}.${host}`).digest('hex');
  const headers = {...req.headers, host,
    'x-forwarded-host':host, 'x-forwarded-proto':'https',
    'x-original-edge-time':stamp, 'x-original-edge-nonce':nonce,
    'x-original-edge-signature':signature};
  for (const name of ['forwarded','x-forwarded-for','tailscale-user-login','tailscale-user-name',
    'tailscale-user-profile-pic','cf-connecting-ip','cf-ray','cf-visitor','cf-ipcountry',
    'true-client-ip','cf-access-jwt-assertion']) delete headers[name];
  const upstream = httpRequest({hostname:'127.0.0.1',port:3001,method:req.method,path:req.url,headers},upstreamRes => {
    res.writeHead(upstreamRes.statusCode ?? 502,upstreamRes.headers); upstreamRes.pipe(res);
  });
  upstream.on('error',() => { if (!res.headersSent) send(res,502,'Aplicación no disponible.'); });
  req.pipe(upstream);
}
createServer((req, res) => {
  if (req.url === '/_gateway-health' && req.headers.host === '127.0.0.1:3004'
      && loopback(req.socket.remoteAddress)) return send(res,200,'tailscale-ready');
  if (!fromOwnTailnet(req)) return send(res,403,'Acceso privado de Tailscale requerido.');
  if (new URL(req.url ?? '/','http://localhost').pathname === '/edge-access')
    return send(res,404,'No disponible.');
  return proxy(req,res);
}).listen(3004,'127.0.0.1',() => console.log('Tailscale gateway ready on 127.0.0.1:3004'));
