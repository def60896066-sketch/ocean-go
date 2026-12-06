const fs=require('fs'), path=require('path'), zlib=require('zlib');
const root=process.cwd(), read=p=>fs.readFileSync(path.join(root,p));
const pages = { '/about': 'showcase/index.html' };
const files = Object.fromEntries(Object.entries(pages).map(([url, file]) => [url, [file, 'text/html; charset=utf-8']]));
Object.assign(files, {
  '/style.css': ['showcase/style.css', 'text/css; charset=utf-8'],
  '/app.js': ['showcase/app.js', 'application/javascript; charset=utf-8'],
});
// The workbench is a shell plus the kernel (ocean.js) and one file per capability (cap/); nothing is built or bundled.
const capability = fs.readdirSync(path.join(root,'app/static/cap')).filter(name=>name.endsWith('.js')).sort().map(name=>'cap/'+name);
// 页头主视图：每一步一张底图
const heroDir=path.join(root,'app/static/hero');
const hero = fs.existsSync(heroDir) ? fs.readdirSync(heroDir).filter(name=>name.endsWith('.webp')).sort().map(name=>'hero/'+name) : [];
for(const n of ['app.js','ocean.js','assistant.js','assistant.css','zhihu_account.js','style.css','capabilities.json',...capability,...hero]) {
  const type=n.endsWith('.webp')?'image/webp':n.endsWith('.css')?'text/css; charset=utf-8':n.endsWith('.js')?'application/javascript; charset=utf-8':n.endsWith('.json')?'application/json; charset=utf-8':'application/octet-stream';
  files['/static/'+n]=['app/static/'+n,type];
}
files['/static/demo.js']=['showcase/workbench/demo.js','application/javascript; charset=utf-8'];
const manifestPath=path.join(root,'showcase/workbench/plus-manifest.json');
const plus=fs.existsSync(manifestPath)?JSON.parse(fs.readFileSync(manifestPath,'utf8')).research:[];
for(const n of ['health','catalog','scenarios','loop','insight','compare','distribution','traces','research','research-trade','research-kindle','checklists','launch',
                ...(plus.length?['plus-manifest','followups',...plus]:[])]) files['/demo/'+n+'.json']=['showcase/workbench/'+n+'.json','application/json; charset=utf-8'];
const bundle={}; for(const [url,[file,type]] of Object.entries(files)) bundle[url]={type,body:read(file).toString('base64')};
const workbench=read('app/static/index.html').toString('utf8').replace('</head>', '  <script src="/static/demo.js"></script>\n</head>');
for(const url of ['/','/index.html','/workbench','/workbench/','/workbench/details']) {
  bundle[url]={type:'text/html; charset=utf-8',body:Buffer.from(workbench).toString('base64')};
}
const payload=zlib.gzipSync(Buffer.from(JSON.stringify(bundle)),{level:9}).toString('base64');
const source=`const packed=${JSON.stringify(payload)};
const decode = value => Uint8Array.from(atob(value), char => char.charCodeAt(0));
const parse = item => JSON.parse(new TextDecoder().decode(decode(item.body)));
let loaded;
async function assets() {
  loaded ??= await new Response(new Blob([decode(packed)]).stream().pipeThrough(new DecompressionStream('gzip'))).json();
  return loaded;
}
const authMethods = {
  '/auth/zhihu/login': 'GET',
  '/auth/zhihu/callback': 'GET',
  '/auth/zhihu/session': 'GET',
  '/auth/zhihu/logout': 'POST',
};
async function zhihuAuth(request, url, backend) {
  const headers = { 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer' };
  const path = url.pathname;
  if (request.method !== authMethods[path]) return new Response(null, { status: 405, headers });
  if (backend) {
    try {
      const target = new URL(path + url.search, backend);
      const forwarded = new Headers();
      const cookies = (request.headers.get('Cookie') || '').split(';').map(value => value.trim())
        .filter(value => value.startsWith('ocean_zhihu_login=') || value.startsWith('ocean_zhihu_session='));
      if (cookies.length) forwarded.set('Cookie', cookies.join('; '));
      const action = request.headers.get('X-Ocean-Auth');
      if (action) forwarded.set('X-Ocean-Auth', action);
      // Return the redirect to the browser. OAuth cookies must never follow it to an external site.
      const response = await fetch(target, { method: request.method, headers: forwarded, redirect: 'manual', cache: 'no-store' });
      if (response.status < 500) return response;
    } catch { /* The full workbench may be offline. */ }
  }
  if (path === '/auth/zhihu/session') return Response.json({ enabled: false, user: null }, { headers });
  if (path === '/auth/zhihu/logout') return new Response(null, { status: 503, headers });
  return new Response(null, { status: 303, headers: { ...headers, Location: '/?zhihu_login=unavailable' } });
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const { pathname } = url;
    let liveUrl;
    try {
      const target = new URL(env?.WORKBENCH_LIVE_URL);
      if (target.protocol === 'https:' && target.origin !== url.origin && !target.username && !target.password) liveUrl = target.href;
    } catch { /* The full workbench is optional on a replay-only deployment. */ }
    if (pathname === '/workbench/live' && request.method === 'GET') {
      return Response.redirect(liveUrl || 'http://127.0.0.1:8180/', 302);
    }
    if (Object.hasOwn(authMethods, pathname)) return zhihuAuth(request, url, liveUrl);
    const all = await assets();
    const item = all[pathname];
    const match = pathname.match(/^\\/api\\/agent\\/runs\\/([a-zA-Z0-9_-]+)$/);
    if (request.method === 'GET' && match) {
      const traces = Object.values(parse(all['/demo/traces.json']));
      traces.push(...['research','research-trade','research-kindle','launch',...${JSON.stringify(plus)}].map(name => parse(all['/demo/'+name+'.json']).trace));
      const trace = traces.find(row => row.run_id === match[1]);
      if (trace) return Response.json(trace);
    }
    if (!item) return new Response('Not found', { status: 404 });
    const headers = { 'Content-Type': item.type, 'Cache-Control':'no-cache', 'X-Content-Type-Options':'nosniff' };
    return new Response(decode(item.body), { headers });
  }
};`;
fs.writeFileSync('showcase/workbench/worker.js',source); console.log(JSON.stringify({sourceBytes:Buffer.byteLength(source), assets:Object.keys(bundle).length}));
