"""Read-only personal stories and non-omniscient viewpoint switches."""
import argparse,json,sqlite3
from contextlib import closing
from pathlib import Path
from worldstage.narrative.pov_story import personal,explicit,auto,markdown

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    p.add_argument("--object",required=True);p.add_argument("--pov",action="append",required=True)
    p.add_argument("--end-event",type=int);p.add_argument("--limit",type=int,default=8)
    p.add_argument("--switch",action="append",help="person:event; explicit editorial sequence")
    a=p.parse_args();a.out.mkdir(parents=True,exist_ok=False)
    with closing(sqlite3.connect(a.db.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        ps=[personal(c,pid,a.object,a.end_event,a.limit) for pid in a.pov]
        if a.switch:
            seq=[(x.rsplit(":",1)[0],int(x.rsplit(":",1)[1])) for x in a.switch]
            cut={"scenes":explicit(c,a.object,seq,a.end_event),"diagnostic":None}
        else: cut=auto(c,a.object,a.pov,a.end_event)
        for story in ps:
            h=story["character"]
            (a.out/f"{h['id']}.md").write_text(f"# {h['name']}\n\n人物原有願望：{h['want'] or '未設定'}\n\n"+markdown(story),encoding="utf-8")
        (a.out/"crosscut.md").write_text(markdown(cut) if cut["scenes"] else cut["diagnostic"]+"\n",encoding="utf-8")
        (a.out/"stories.json").write_text(json.dumps({"personal":ps,"crosscut":cut},ensure_ascii=False,indent=2)+"\n")
if __name__=="__main__":main()
