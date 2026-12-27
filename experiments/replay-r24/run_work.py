import argparse
from pathlib import Path
from worldstage.agent.volition import VolitionDecider
from worldstage.world.db import connect,init_db
from worldstage.world.seed import build_world
from worldstage.world.simulation import Simulation
from worldstage.world.state import audit
p=argparse.ArgumentParser();p.add_argument('--seed',type=int,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--days',type=int,default=30);a=p.parse_args()
a.out.parent.mkdir(parents=True,exist_ok=True)
assert not a.out.exists()
c=connect(str(a.out));init_db(c,a.seed);build_world(c,a.seed,'town_life_v1');d=VolitionDecider(a.seed)
Simulation(c,d,d,set(),feed='synthetic_v1').run(a.days)
assert not audit(c)
c.close()
