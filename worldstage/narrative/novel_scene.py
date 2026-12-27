"""Scene contract that separates chapter intent from factual authority."""
from __future__ import annotations
from copy import deepcopy

def attach_plan(req, plan):
    """Validate a writer's proposed scene plan against its own time-bounded POV.

    Labels are creative direction, not known motives. References are checked
    structurally; the labels themselves still need editorial semantic review.
    """
    if not isinstance(plan,dict) or set(plan)!={"dramatic_question","pressure","turn","hook"}:
        raise ValueError("invalid scene plan fields")
    for k in ("dramatic_question","hook"):
        if not isinstance(plan[k],str) or not plan[k].strip():
            raise ValueError("empty scene plan label")
    memories={m["memory"]:m for m in req["memories"]}
    for k in ("pressure","turn"):
        v=plan[k]
        if not isinstance(v,dict) or set(v)!={"label","memory_ids"} or not isinstance(v["label"],str) or not v["label"].strip():
            raise ValueError("invalid scene plan beat")
        mids=v["memory_ids"]
        if not isinstance(mids,list) or not mids or any(type(i) is not int or i not in memories for i in mids):
            raise ValueError("scene plan cites unavailable source")
        evs=[memories[i]["event"] for i in mids]
        if k=="pressure" and not any(e<req["cutoff"] for e in evs):
            raise ValueError("pressure must have an earlier setup")
        if k=="turn" and req["cutoff"] not in evs:
            raise ValueError("turn must cite the focal event")
    req=deepcopy(req)
    req["scene_plan_proposal"]=deepcopy(plan)
    req["instructions"]+= [
        "scene_plan_proposal 是作者希望讀者感受到的壓力／轉折，不是人物已知的客觀真相。若記憶不能支持它，寫入 gaps 或 proposals，不能硬寫入正文。",
        "第一段把讀者帶進此刻的處境，後續聚焦壓力、選擇、結果；只使用 scene_plan 尚未預設的合理反應。結尾的 hook 可以是問題，不可斷言尚未發生的事件。",
        "避免重播上段已揭露內容作為主要新資訊；在新場景中只重提理解後果所需要的片段。",
    ]
    return req
