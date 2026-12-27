"""Read one completed Jianghu gift world. A rejection produces trace.json only."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from worldstage.narrative.encounter import render, select


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro", uri=True)) as conn:
        result = select(conn)
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out/"trace.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    if "rejected" in result:
        print("不出片", "、".join(result["rejected"]))
        return
    for i, ep in enumerate(result["episodes"], 1):
        for edit in ("sequence", "cut"):
            (args.out/(f"{i}-{edit}.md")).write_text(render(ep,edit), encoding="utf8")
    print(result["route"], len(result["episodes"]))


if __name__ == "__main__":
    main()
