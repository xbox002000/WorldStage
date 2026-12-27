"""Export a read-only author evidence packet and time-bounded prose requests.

Optional manual/injected writer candidate import, without network/provider calls.
"""
import argparse,json
from pathlib import Path
from contextlib import closing
from worldstage.world.reader import open_world_reader
from worldstage.narrative.novel_brief import build,request,validate_candidate
from worldstage.narrative.novel_scene import attach_plan

def _write(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,required=True)
    p.add_argument("--anchor",type=int,required=True)
    p.add_argument("--through",type=int)
    p.add_argument("--scene",action="append",default=[],help="pov:event")
    p.add_argument("--plan",type=Path,action="append",default=[],help="scene plan JSON, one per scene in order")
    p.add_argument("--draft",type=Path,action="append",default=[],help="candidate JSON, one per scene in order")
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    if a.plan and len(a.plan)!=len(a.scene):p.error("one plan per scene required")
    if a.draft and len(a.draft)!=len(a.scene):p.error("one draft per scene required")
    with closing(open_world_reader(a.db)) as c:
        b=build(c,a.anchor,a.through)
        entries=[]
        for i,scene in enumerate(a.scene):
            pov,eid=scene.rsplit(":",1)
            req=request(c,b,pov,int(eid))
            if a.plan:req=attach_plan(req,json.loads(a.plan[i].read_text()))
            candidate=json.loads(a.draft[i].read_text()) if a.draft else None
            audit=validate_candidate(req,candidate) if candidate is not None else None
            entries.append((req,candidate,audit))
    a.out.mkdir(parents=True,exist_ok=False)
    _write(a.out/"author-brief.json",b)
    for i,(req,candidate,audit) in enumerate(entries,1):
        _write(a.out/f"request-{i}.json",req)
        if candidate is not None:
            _write(a.out/f"candidate-{i}.json",candidate)
            _write(a.out/f"audit-{i}.json",audit)
    if a.draft:
        (a.out/"candidate.md").write_text("\n\n".join("\n\n".join(p["text"] for p in d["paragraphs"])
               for _,d,_ in entries)+"\n",encoding="utf-8")
if __name__=="__main__":main()
