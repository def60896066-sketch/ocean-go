(() => {
 const nativeFetch = window.fetch.bind(window);
 const cache = new Map();
 const data = name => {
  if (!cache.has(name)) cache.set(name, nativeFetch('/demo/'+name+'.json').then(r => {
   if (!r.ok) throw Error('演示数据暂不可用');
   return r.json();
  }).catch(error => { cache.delete(name); throw error; }));
  return cache.get(name);
 };
 const json = (obj,status=200) => new Response(JSON.stringify(obj),{status,headers:{'Content-Type':'application/json; charset=utf-8'}});
 const unavailable = () => json({detail:'展示模式中没有这组输入的录制结果，请使用已填好的任务。'},403);
 const researchFile = line => ({ trade: 'research-trade', kindle: 'research-kindle', open: 'research-open', compare: 'research-compare' })[line] || 'research';
 const manifest = () => data('plus-manifest').catch(() => ({}));
 const plusNames = async () => (await manifest()).research || [];
 const streamOf = (events, pause) => { let i=0; const encoder=new TextEncoder();
  return new Response(new ReadableStream({async pull(controller){
   if(i>=events.length){controller.close();return;}
   const event=events[i++];
   await new Promise(resolve=>setTimeout(resolve,pause(event)));
   controller.enqueue(encoder.encode(JSON.stringify(event)+'\n'));
  }}),{headers:{'Content-Type':'application/x-ndjson'}}); };
 const equivalent = (expected, actual, keys) => keys.every(key => (expected[key] ?? '') === (actual[key] ?? ''));
 const marketsKey = row => (row.markets || []).slice().sort().join(',');
 const matchResearch = (preset, body) => equivalent(preset, body, [
  'scenario', 'category', 'research_goal', 'product_text', 'inquiry', 'question', 'product_facts', 'unit_cost', 'weight_kg',
 ]) && (body.research_goal === 'market_select' ? marketsKey(preset) === marketsKey(body) : preset.market === body.market);
 window.researchDemo = async line => (await data(researchFile(line))).preset;
 window.researchDemoFollowups = async runId => (await manifest()).defaults?.[runId] || [];
 const savedRuns = async () => {
  const [retail, trade, kindle, original] = await Promise.all([data('research'), data('research-trade'), data('research-kindle'), data('traces')]);
  const plus = await Promise.all((await plusNames()).map(name => data(name).catch(() => null)));
  return [retail.trace, trade.trace, kindle.trace, ...plus.filter(Boolean).map(row => row.trace), ...Object.values(original)];
 };
 window.fetch = async (input, options={}) => {
   const u=new URL(typeof input==='string'?input:input.url,location.href); if(u.origin!==location.origin || !u.pathname.startsWith('/api/')) return nativeFetch(input,options);
   const path=u.pathname, method=(options.method||'GET').toUpperCase();
   if(method==='POST' && path==='/api/agent/stream') {
    const body=JSON.parse(options.body||'{}');
    let trace;
    if(body.research_goal) {
     const primary = body.research_goal === 'qualification' ? 'research-trade'
      : body.research_goal === 'market_select' ? 'research-compare'
      : body.market === 'KR' ? 'research-open'
      : body.product_text?.includes('Kindle') ? 'research-kindle' : 'research';
     let example = await data(primary);
     if (!matchResearch(example.preset, body) && body.research_goal !== 'qualification') {
      const reruns = (await plusNames()).filter(name => name.startsWith('research-rerun-'));
      example = (await Promise.all(reruns.map(data))).find(row => matchResearch(row.preset, body));
     }
     if (example && !matchResearch(example.preset, body)) return unavailable();
     if (!example) return unavailable();
     trace = example.trace;
    } else {
     const traces = await data('traces');
     trace = Object.hasOwn(traces, body.scenario) ? traces[body.scenario] : null;
     const supplied = ['task', 'product_text', 'inquiry', 'product_facts', 'question', 'market', 'category'].filter(key => body[key]);
     if(!trace || body.task!==trace.task.task || !equivalent(trace.task, body, supplied)) return unavailable();
    }
    const final={type:'final',run_id:trace.run_id,report:trace.report,validation:trace.validation,evidence:trace.evidence||[],stats:trace.stats,seconds:trace.seconds,views:trace.views||{},task:trace.task};
    return streamOf([...trace.events, final], event => event.type === 'tool_end' ? 240 : 45);
   }
   if (method==='POST' && path==='/api/agent/followup') {
    const body=JSON.parse(options.body||'{}');
    const recorded=await data('followups').catch(() => ({}));
    const events=Object.hasOwn(recorded, body.run_id) && Object.hasOwn(recorded[body.run_id], body.text) ? recorded[body.run_id][body.text] : null;
    if(!events) return unavailable();
    return streamOf(events, event => event.type === 'tool_end' ? 200 : 60);
   }
   if (method==='POST' && path==='/api/content/generate') {
    const body=JSON.parse(options.body||'{}'), trace=(await data('traces')).ecommerce;
    if (!equivalent(trace.task, body, ['market', 'category', 'product_text']) || !trace.views.content) return unavailable();
    return json({...trace.views.content, seconds: trace.steps.find(step=>step.tool==='localize_copy')?.seconds ?? trace.seconds});
   }
   if (method==='POST' && path==='/api/distribution/package') {
    const body=JSON.parse(options.body||'{}'), example=await data('research');
    const packageData=Object.hasOwn(example.packages, body.insight_id) && example.packages[body.insight_id];
    if (body.run_id!==example.trace.run_id || body.facts!==example.facts || !packageData) return unavailable();
    return json(body.channel === 'amazon_listing'
     ? {...packageData, channels: packageData.channels.filter(channel => channel.id === 'amazon_listing')} : packageData);
   }
   if (method==='POST' && path.endsWith('/research-feedback') && path.startsWith('/api/agent/runs/')) {
    const body=JSON.parse(options.body||'{}'), example=await data('research');
    if (path !== `/api/agent/runs/${example.trace.run_id}/research-feedback` || !Object.hasOwn(example.followups, body.outcome)) return unavailable();
    const result=example.followups[body.outcome];
    return result.aspect === body.aspect ? json(result) : unavailable();
   }
   if (method==='POST' && path==='/api/preflight') {
    const body=JSON.parse(options.body||'{}');
    if (body.scenario === 'foreign_trade') {
     const example=await data('research-trade');
     if(equivalent(example.preset, body, ['market', 'category', 'inquiry']) && body.source_text===example.preset.product_text &&
        JSON.stringify(body.draft)===JSON.stringify(example.trace.views.research.reply)) return json(example.checklist);
    }
    const [traces, checks]=await Promise.all([data('traces'), data('checklists')]);
    if (!Object.hasOwn(traces, body.scenario)) return unavailable();
    const trace=traces[body.scenario], content=trace.views.content || {};
    if(!equivalent(trace.task, body, ['market', 'category', 'inquiry']) || body.source_text!==(trace.task.product_text ?? '') ||
       JSON.stringify(body.draft)!==JSON.stringify(content.draft || content.wording?.draft || null)) return unavailable();
    return json(checks[body.scenario]);
   }
   if(method!=='GET') return unavailable();
   if(path==='/api/scenarios') {
    const [{scenarios}, traces] = await Promise.all([data('scenarios'), data('traces')]);
    return json({scenarios:scenarios.map(s=>({...s,examples:s.examples.map(e=>({...e,recorded:traces[s.id].task}))}))});
   }
   const basic={'/api/health':'health','/api/catalog':'catalog','/api/loop':'loop'};
   if(basic[path]) return json(await data(basic[path]));
   if(path==='/api/agent/runs') {const all=await savedRuns(); return json({runs:all.map(t=>({run_id:t.run_id,started_at:t.started_at,scenario:t.task.scenario_name,market:t.task.market_name,category:t.task.category_name,task:t.task.task,writer:t.report.writer,ok:t.validation.ok,seconds:t.seconds}))});}
   if(path.startsWith('/api/agent/runs/')) {const all=await savedRuns(), t=all.find(t=>t.run_id===decodeURIComponent(path.split('/').pop())); return t?json(t):unavailable();}
   if(path==='/api/insights' && u.searchParams.get('market')==='JP' && u.searchParams.get('category')==='beauty') return json(await data('insight'));
   if(path==='/api/compare' && u.searchParams.get('category')==='beauty') return json(await data('compare'));
   if(path==='/api/distribution' && u.searchParams.get('market')==='JP' && u.searchParams.get('category')==='beauty') return json(await data('distribution'));
   return unavailable();
 };
 document.addEventListener('DOMContentLoaded',()=>{
  const tools = document.querySelector('.chrome-tools');
  if (tools) {
   const about = document.createElement('a');
   about.href = '/about';
   about.className = 'pill-btn';
   about.textContent = '产品介绍';
   tools.prepend(about);
  }
  for(const id of ['agent-task','agent-copy','agent-inquiry','agent-question','agent-facts','product-text','zhihu-q']) {const e=document.getElementById(id); if(e){e.readOnly=true;e.title='线上演示回放录制好的运行，改输入需本地完整版';}}
  for(const id of ['agent-market','agent-category','agent-llm','market','category','domestic','zhihu-search','zhihu-quota']) {const e=document.getElementById(id);if(e){e.disabled=true;e.title='展示模式，使用已填写的信息';}}
  const zhihu = document.getElementById('zhihu-body');
  if(zhihu) zhihu.textContent='线上演示不开放实时知乎查询（Access Secret 只放在服务端）。报告里的知乎原文来自录制时的真实调用，可逐条点开。';
  const ownCopy=document.querySelector('[data-launch="own"]');
  if(ownCopy) ownCopy.textContent='查看预填原文';
 });
})();
