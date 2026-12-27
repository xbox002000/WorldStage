"""Check artifacts without mutating the source timelines."""
import json, sqlite3, hashlib
from pathlib import Path
from worldstage.world.snapshot import snapshot_hash,history_hash
root=Path(__file__).parent
def open_db(path):
 c=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True);c.row_factory=sqlite3.Row;return c
results=[]
for f in sorted(root.glob('*-*.json')):
 if not f.name[0].isdigit():continue
 j=json.loads(f.read_text()); a,b=j['control'],j['alternate']
 assert a['prefix']==b['prefix'] and a['end']==j['original']['end']
 for mode,k in [('control',a),('alternate',b)]:
  c=open_db(root/f'{f.stem}-{mode}.db')
  assert history_hash(c,k['prefix']['revision'])==k['prefix']['history']
  assert snapshot_hash(c)==k['end']
  assert c.execute("select count(*) from events where type='day_end'").fetchone()[0]==30
  c.close()
 results.append(f.stem)
assert len(results)==6
c=open_db(root/'55-ming-control.db');b=open_db(root/'55-ming-alternate.db')
def event(c,i,kind):
 r=c.execute('select * from events where event_id=?',(i,)).fetchone()
 assert r['type']==kind
 return r,json.loads(r['truth'])
r,j=event(b,2602,'resign');assert j['source']=='R25 experiment'
assert b.execute("select count(*) from events where json_extract(truth,'$.source')='R25 experiment'").fetchone()[0]==1
m,mt=event(c,2897,'move');assert mt['actor']=='ming' and mt['to']=='office'
x,xt=event(c,2918,'talk');y,yt=event(b,2893,'take');assert x['timestamp']==y['timestamp'] and x['location_id']=='office' and y['location_id']=='cafe' and yt['object']=='package'
g,gt=event(b,2921,'give');assert gt['target']=='jun' and gt['actor']=='ming'
k,kt=event(b,2922,'goal_change');assert kt['cause_event']==2921 and kt['to']=='completed'
assert b.execute("select old_value,new_value from event_deltas where event_id=2921 and entity_id='jun:ming' and field='trust'").fetchone() is not None
_,j=event(c,3301,'decline_offer');_,l=event(b,3196,'resign');assert j['actor']==l['actor']=='jun' and l['source']==''
wage="select coalesce(sum(delta_value),0) from event_deltas d join events e using(event_id) where d.entity_id='jun' and d.field='money_cents' and e.type='work' and e.timestamp>=30240 and e.timestamp<34560"
assert c.execute(wage).fetchone()[0]==4500 and b.execute(wage).fetchone()[0]==0
print('Verified 6 paired histories, 12 snapshot hashes, 30 days per world, direct location→take→give→goal chain, autonomous downstream decision and wage consequence.')
