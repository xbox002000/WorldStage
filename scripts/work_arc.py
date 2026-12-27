"""Export factual job offer and work-income trajectories from a read-only world."""
import argparse,json
from pathlib import Path
from contextlib import closing
from worldstage.world.reader import open_world_reader
from worldstage.narrative.work_arc import episodes
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,required=True)
    p.add_argument("--cutoff",type=int)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    with closing(open_world_reader(a.db)) as c: result=episodes(c,a.cutoff)
    with a.out.open("x",encoding="utf-8") as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write("\n")
if __name__=="__main__":main()
