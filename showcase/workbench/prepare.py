import json, pathlib, sys
from app.store import Store
from app.config import Settings
from app import compare, distribution
p=pathlib.Path('showcase/workbench')
s=Store(Settings.from_env())
files={'ecommerce':'20261202-174828-11ac27.json','foreign_trade':'20261202-111936-0ee428.json','gba_life':'20261202-112857-690632.json'}
# ecommerce also offers US and KR: the open-market example and the reruns its follow-ups recorded
traces={k:json.loads((pathlib.Path('build/agent_runs')/v).read_text(encoding='utf8')) for k,v in files.items()}
scenarios=[]
for k,t in traces.items():
 x=s.scenarios[k].public(); x['examples']=[{'label':{'ecommerce':'日本美妆','foreign_trade':'德国询盘','gba_life':'深圳牙科'}[k], 'task':t['task']['task']}]; x['markets']=[m for m in x['markets'] if m['id']==t['task']['market'] or (k=='ecommerce' and m['id'] in ('US','KR'))]
 subject_ids = {t['task']['category']}
 if k == 'ecommerce':
  subject_ids.add('wireless')
 x['subjects'] = [subject for subject in x['subjects'] if subject['id'] in subject_ids]
 scenarios.append(x)
def put(n,d): (p/n).write_text(json.dumps(d,ensure_ascii=False,separators=(',',':')),encoding='utf8')
put('traces.json',traces)
put('scenarios.json',{'scenarios':scenarios})
put('loop.json',s.loop)
print('basic done',flush=True)
insight=s.insight('JP','beauty',domestic='amazon_cn'); put('insight.json',insight)
rows=insight['overview']['rows_consumer']
put('catalog.json',{'markets':[{'market':'JP','rows':rows}], 'categories':[{'category':'beauty','rows':rows}]})
from app.agent.tools import TOOLS
from datetime import datetime
st=s.settings
# Public replay: what the recorded runs used (model name, Zhihu on/off), never a key; demo.js keeps inputs read-only.
recorded=sorted([t['started_at'] for t in traces.values()]+[json.loads((p/n).read_text(encoding='utf8'))['trace']['started_at'] for n in ('research.json','research-trade.json') if (p/n).exists()])
put('health.json',{'built':True,'voice_rows':rows,'sentiment_models':{},'llm':{k:st.llm_public()[k] for k in ('configured','provider','model')},'zhihu':{'configured':st.zhihu_configured},
                   'agent':{'tools':len(TOOLS),'brain':'llm' if st.llm_configured else 'rules'},
                   'replay':{'recorded_from':recorded[0][:10],'recorded_to':recorded[-1][:10],'prepared_at':datetime.now().isoformat(timespec='minutes'),
                             'llm':bool(st.llm_configured),'zhihu':bool(st.zhihu_configured)}})
print('insight done',flush=True)
put('compare.json',compare.build(s,'beauty',['JP','DE','CN']))
print('compare done',flush=True)
put('distribution.json',distribution.plan(s,'JP','beauty'))
print('distribution done',flush=True)
