"""Read a simulated world without modifying it or calling models."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from worldstage.narrative.loss_arcs import edition, extract


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    # No output overwrite; the source world is opened read-only.
    args.out.mkdir(parents=True, exist_ok=False)
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        arcs = extract(conn)
        paragraphs = edition(conn, arcs)
    data = {"arcs": arcs, "paragraphs": paragraphs}
    (args.out / "loss_arcs.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.out / "story.md").write_text("\n\n".join(p["text"] for p in paragraphs) + "\n" if paragraphs
                                       else "未觀察到原主在所有權移轉後偷回該物的事件鏈。\n", encoding="utf-8")
    print("ownership transfers:", len({a["loss"]["id"] for a in arcs}),
          "return attempts:", sum(a["attempt"] is not None for a in arcs),
          "resolved:", sum(a["resolution"] is not None for a in arcs))


if __name__ == "__main__":
    main()
