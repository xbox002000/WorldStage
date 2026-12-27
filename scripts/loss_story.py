"""Generate a readable and source-linked version of recorded loss choices."""
import argparse,json,sqlite3
from pathlib import Path
from contextlib import closing
from worldstage.narrative.loss_choices import edition

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();a.out.mkdir(parents=True,exist_ok=False)
    with closing(sqlite3.connect(a.db.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        stories=edition(c)
    if stories and "opening" in stories[0]:
        (a.out/"opening.md").write_text("\n\n".join(p["text"] for p in stories[0]["opening"])+"\n", encoding="utf-8")
    (a.out/"story.json").write_text(json.dumps(stories,ensure_ascii=False,indent=2)+"\n")
    (a.out/"story.md").write_text("\n\n---\n\n".join("\n\n".join(p["text"] for p in s["paragraphs"]) for s in stories)+"\n" if stories
                                 else "未出現可讀的已知失物決策。\n",encoding="utf-8")
if __name__=="__main__":main()
