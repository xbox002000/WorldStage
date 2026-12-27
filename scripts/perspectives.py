"""Historical viewpoint exports; all writers are read-only."""
import argparse,json,sqlite3
from pathlib import Path
from contextlib import closing
from worldstage.narrative.perspective import available,display,heading,validate

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    p.add_argument("--object");p.add_argument("--pov",action="append",required=True)
    p.add_argument("--end-event",type=int)
    a=p.parse_args()
    a.out.mkdir(parents=True,exist_ok=False)
    with closing(sqlite3.connect(a.db.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        views=[]
        for pid in a.pov:
            h=heading(c,pid); rows=available(c,pid,a.end_event,a.object)
            assert not validate(c,pid,rows,a.end_event,a.object)
            views.append({"character":h,"memories":rows})
            text=[f"# {h['name']} 視角"]
            if h["want"]: text.append("人物原有願望："+h["want"])
            text.extend(display(r,h["name"]) for r in rows)
            if not rows:text.append("沒有符合這個主題的自身記憶。")
            (a.out/f"{pid}.md").write_text("\n\n".join(text)+"\n",encoding="utf-8")
        (a.out/"perspectives.json").write_text(json.dumps(views,ensure_ascii=False,indent=2)+"\n")
if __name__=="__main__":main()
