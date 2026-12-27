"""Offline, paired scenario run. python -m scripts.jade --seed 701 --out out/jade701"""
import argparse
import json
from contextlib import closing
from pathlib import Path

from worldstage.agent.volition import VolitionDecider
from worldstage.narrative.jade import edition, markdown
from worldstage.producer.spine import SpineDirector
from worldstage.world.db import connect, init_db
from worldstage.world.mechanics.base import record_pack
from worldstage.world.mechanics.jade import PACK
from worldstage.world.seed import build_world
from worldstage.world.simulation import Simulation
from worldstage.world.snapshot import snapshot_manifest
from worldstage.world.state import audit


def run(path, seed, pledged):
    path.mkdir(parents=True, exist_ok=False)
    with closing(connect(str(path / "world.db"))) as conn:
        init_db(conn, seed)
        build_world(conn, seed, "jianghu_drama_v1")
        if pledged:
            record_pack(conn, PACK, 0)
        d = VolitionDecider(seed)
        Simulation(conn, d, d, set(), feed="synthetic_v1", producer=SpineDirector("greedy", seed)).run(10)
        problems = audit(conn)
        if problems:
            raise ValueError(problems)
        rows = []
        for r in conn.execute("SELECT event_id,timestamp,type,parent_event_id,truth FROM events ORDER BY event_id"):
            t = json.loads(r["truth"])
            if ((r["type"] == "goal_change" and t.get("kind") == "leave_job" and t.get("actor") == "jun")
                    or (r["type"] == "praise" and t.get("actor") == "jun")
                    or (r["type"] == "talk" and {t.get("actor"), t.get("target")} == {"jun", "ming"} and t.get("tone") == "warm")
                    or r["type"].startswith("jade_") or t.get("seat") == "chief_disciple" or t.get("kind") == "open_seat"
                    or t.get("object") == "watch_jun" or (r["type"] in ("lend", "repay") and {t["actor"], t["target"]} == {"jun", "ming"})):
                rows.append({**dict(r), "truth": t, "changes": [dict(x) for x in conn.execute(
                    "SELECT * FROM event_deltas WHERE event_id=? ORDER BY delta_id", (r["event_id"],))]})
        data = {"snapshot": snapshot_manifest(conn), "audit": [], "events": rows,
                "jade": dict(conn.execute("SELECT * FROM objects WHERE id='watch_jun'").fetchone()),
                "seat": dict(conn.execute("SELECT * FROM seats WHERE seat_id='chief_disciple'").fetchone()),
                "debt": conn.execute("SELECT debt_cents FROM relationships WHERE actor_id='jun' AND target_id='ming'").fetchone()[0]}
        data["paragraphs"] = edition(conn, rows)
        (path / "story.md").write_text(markdown(data["paragraphs"]), encoding="utf-8")
        (path / "events.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(seed, path.name, data["seat"]["holder_id"], data["jade"]["rightful_owner_id"], data["debt"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    for arm in ("original", "pledged"):
        run(args.out / arm, args.seed, arm == "pledged")


if __name__ == "__main__":
    main()
