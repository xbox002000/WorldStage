"""Offline one-decision counterfactual. No world rules modified."""
import json,sys
from pathlib import Path
from worldstage.agent.volition import VolitionDecider
from worldstage.world.db import connect, init_db, save_to
from worldstage.world.seed import build_world
from worldstage.world.simulation import Simulation
from worldstage.world.snapshot import snapshot_hash, history_hash, world_revision
from worldstage.world.intent import Intent, validate
from worldstage.world.state import audit

root=Path(__file__).resolve().parent
seed=int(sys.argv[1])
actor=sys.argv[2]
try:
    (root/f'{seed}-{actor}.lock').mkdir()
except FileExistsError:
    sys.exit(0)
src=connect(root.parent/f'r24fix-{seed}/world.db')
row=src.execute("select * from events where type in ('resign','decline_offer') and json_extract(truth,'$.actor')=? order by event_id limit 1",(actor,)).fetchone()
target=row['timestamp']; orig='accept_offer' if row['type']=='resign' else 'decline_offer'
alt='decline_offer' if orig=='accept_offer' else 'accept_offer'
src_hash=snapshot_hash(src)
class Probe:
    def __init__(self,choice=None):
        self.delegate=VolitionDecider(seed);self.choice=choice;self.record=None
    def decide(self,c,p,now):
        it=self.delegate.decide(c,p,now)
        if (p,now)==(actor,target):
            assert self.record is None and it.action==orig
            alternative=Intent(p,alt,reason='externally selected counterfactual',source='R25 experiment')
            validate(c,alternative)
            self.record={'state':snapshot_hash(c),'revision':world_revision(c),'history':history_hash(c,world_revision(c)), 'actual':it.action,'alternate':alt}
            if self.choice=='alternate': return alternative
        return it
out={}
for mode in ('control','alternate'):
    c=connect();init_db(c,seed);build_world(c,seed,'town_life_v1')
    d=Probe(mode);Simulation(c,d,d,set(),feed='synthetic_v1').run(30)
    assert d.record is not None
    assert not audit(c)
    assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
    rev=d.record['revision']; assert history_hash(c,rev)==d.record['history']
    out[mode]={'prefix':d.record,'end':snapshot_hash(c)}
    save_to(c,root/f'{seed}-{actor}-{mode}.db');c.close()
assert out['control']['prefix']==out['alternate']['prefix']
assert out['control']['end']==src_hash
out['original']={'event_id':row['event_id'],'time':target,'type':row['type'],'end':src_hash}
assert snapshot_hash(src)==src_hash
(root/f'{seed}-{actor}.json').write_text(json.dumps(out,indent=2))
print(seed,actor,'same prefix & control identical',flush=True)
