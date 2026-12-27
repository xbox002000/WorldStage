import sqlite3,json,sys
from pathlib import Path
root=Path(__file__).resolve().parent
for f in sorted(root.glob('*-*.json')):
 if not f.stem.split('-')[0].isdigit(): continue
 obj=json.loads(f.read_text()); actor=f.stem.split('-')[1]; t=obj['original']['time']
 print('\n',f.stem, obj['original']['type'],t//1440+1)
 for mode in ('control','alternate'):
  c=sqlite3.connect(root/f'{f.stem}-{mode}.db');c.row_factory=sqlite3.Row
  print(mode)
  for e in c.execute("""select * from events where timestamp>=? and
  (type in ('praise','overtime','job_offer','resign','decline_offer','offer_lapsed','lend','repay','accuse','confront')
   or (type in ('talk','tell','speak_warm','speak_hostile','speak_cold') and (json_extract(truth,'$.actor')=? or json_extract(truth,'$.target')=?)))
   order by timestamp,event_id""",(t,actor,actor)):
   k=json.loads(e['truth']); print(e['event_id'],e['timestamp']//1440+1,e['timestamp']%1440,e['type'],e['location_id'],k.get('actor'),k.get('target'),k.get('worker'),k.get('tone'),k.get('text'),k.get('object'))
