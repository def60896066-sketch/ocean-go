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
  const [retail, trade, kindle, original, launchData] = await Promise.all([data('research'), data('research-trade'), data('research-kindle'), data('traces'), data('launch').catch(() => null)]);
  const plus = await Promise.all((await plusNames()).map(name => data(name).catch(() => null)));
  return [retail.trace, trade.trace, kindle.trace, ...(launchData ? [launchData.trace] : []), ...plus.filter(Boolean).map(row => row.trace), ...Object.values(original)];
 };
 // 上新任务：回放 prepare-launch.py 录下的同一条任务。只接受预置输入，每一步返回录制时的任务快照。
 const launchState = { current: null, steps: [] };
 const launchReplay = async (path, method, body) => {
  const rec = await data('launch');
  const snap = rec.snapshots;
  const keep = (project, kind) => { launchState.current = project; launchState.steps.push({ at: project.updated_at, kind, payload: {} }); return json(project); };
  if (method === 'GET' && path === '/api/launch/roles') {
   return json({ ...rec.meta, demo_preset: rec.preset, demo_experiment: snap.started.experiment, demo_observation: rec.observation });
  }
  if (method === 'GET' && path === '/api/launch/projects') return json({ projects: launchState.current ? [launchState.current] : [] });
  if (method === 'POST' && path === '/api/launch/projects') {
   return equivalent(rec.preset, body, ['product_text', 'market', 'category', 'question', 'product_facts', 'current_lead']) ? keep(snap.created, 'create') : unavailable();
  }
  const match = path.match(/^\/api\/launch\/projects\/([\w-]+)(?:\/(\w+))?$/);
  const p = launchState.current;
  if (!match || !p || match[1] !== p.id) return unavailable();
  const action = match[2];
  if (method === 'GET' && !action) return json({ ...p, history: launchState.steps });
  if (method === 'GET' && action === 'share') {
   const decision = p.decisions?.[p.decisions.length - 1]?.decision;
   return decision ? json(rec.shares[decision]) : unavailable();
  }
  if (method !== 'POST') return unavailable();
  if (action === 'research') {
   launchState.current = snap.researched;
   launchState.steps.push({ at: snap.researched.updated_at, kind: 'research', payload: {} });
   return streamOf([...rec.stream, { type: 'project', project: snap.researched }], event => event.type === 'tool_end' ? 650 : 120);
  }
  if (action === 'choose') return body.aspect === snap.chosen.hypothesis.aspect ? keep(snap.chosen, 'choose') : unavailable();
  if (action === 'approve') return body.approved && body.revision === snap.chosen.revisions.at(-1).id ? keep(snap.approved, 'approve') : unavailable();
  if (action === 'experiment') return keep(snap.started, 'experiment');
  if (action === 'observations') {
   const keys = Object.keys(rec.observation).filter(key => ['number', 'string'].includes(typeof rec.observation[key]));
   return equivalent(rec.observation, body, keys) ? keep(snap.observed, 'observe') : unavailable();
  }
  if (action === 'decision') return Object.hasOwn(rec.decisions, body.decision) ? keep(rec.decisions[body.decision], 'decide') : unavailable();
  return unavailable();
 };
 window.fetch = async (input, options={}) => {
   const u=new URL(typeof input==='string'?input:input.url,location.href); if(u.origin!==location.origin || !u.pathname.startsWith('/api/')) return nativeFetch(input,options);
   const path=u.pathname, method=(options.method||'GET').toUpperCase();
   if(path.startsWith('/api/launch/')) return launchReplay(path, method, JSON.parse(options.body||'{}'));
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
   if(path==='/api/agent/runs') {const all=await savedRuns(); return json({runs:all.map(t=>({run_id:t.run_id,started_at:t.started_at,scenario:t.task.scenario_name,scenario_id:t.task.scenario,goal:t.views?.research?.goal,market:t.task.market_name,category:t.task.category_name,task:t.task.task,writer:t.report.writer,ok:t.validation.ok,seconds:t.seconds}))});}
   if(path.startsWith('/api/agent/runs/')) {const all=await savedRuns(), t=all.find(t=>t.run_id===decodeURIComponent(path.split('/').pop())); return t?json(t):unavailable();}
   if(path==='/api/insights' && u.searchParams.get('market')==='JP' && u.searchParams.get('category')==='beauty') return json(await data('insight'));
   if(path==='/api/compare' && u.searchParams.get('category')==='beauty') return json(await data('compare'));
   if(path==='/api/distribution' && u.searchParams.get('market')==='JP' && u.searchParams.get('category')==='beauty') return json(await data('distribution'));
   return unavailable();
 };
 // The page is drawn by the kernel after its data arrives (Ocean.start), so anything added to the chrome from here has to sit
 // outside the top bar: a link back to the introduction lives in the footer.
 document.addEventListener('DOMContentLoaded',()=>{
  document.querySelector('.foot')?.insertAdjacentHTML('afterbegin','<a href="/about">← 介绍页</a>');
 });
})();
