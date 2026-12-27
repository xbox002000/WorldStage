"""Read-only cuts. Follow custody, evidence, replies and goal slots, not cast overlap."""
import json
from worldstage.world.mechanics.gifts import known_gifts


class Gap(Exception):
    pass


class History:
    def __init__(self, c):
        self.c = c
        self.names = dict(c.execute("SELECT id,name FROM people UNION ALL SELECT id,name FROM objects "
                                    "UNION ALL SELECT id,name FROM locations"))
        self.events = {i:dict(id=i,time=t,place=l,parent=p,type=k,data=json.loads(v))
                       for i,t,l,p,k,v in c.execute("SELECT event_id,timestamp,location_id,parent_event_id,type,truth "
                                                   "FROM events ORDER BY event_id")}
        for i,p,mid in c.execute("""SELECT m.event_id,m.observer_id,m.memory_id FROM memories m
            JOIN events e ON m.event_id=e.event_id WHERE m.source_type='direct_observation'
            AND m.created_at=e.timestamp AND m.about_event_id=e.event_id AND m.confidence>=0.8 ORDER BY m.memory_id"""):
            self.events[i].setdefault("direct",{})[p] = mid
        for i,k,p,f,x,y in c.execute("SELECT event_id,entity_type,entity_id,field,old_value,new_value FROM event_deltas ORDER BY delta_id"):
            if i in self.events and x != y:
                self.events[i].setdefault("changes",[]).append([k,p,f,x,y])

    def get(self, typ, why, *, after=0, before=None, parent=None, seen=(), check=None, **fields):
        for i,e in self.events.items():
            if i<=after or (before and i>=before) or e["type"]!=typ:
                continue
            if parent and e["parent"]!=parent or not set(seen)<=e.get("direct",{}).keys():
                continue
            if all(e["data"].get(k)==v for k,v in fields.items()) and (not check or check(e)):
                return i
        raise Gap(why)

    def d(self,i):
        return self.events[i]["data"]

    def scene(self,i):
        e = self.events[i]
        return f'第{1+e["time"]//1440}日' + ("・"+self.names[e["place"]] if e["place"] else "")

    def changed(self,i,k,entity,field):
        return any(x[:3]==[k,entity,field] for x in self.events[i].get("changes",[]))

    def moved(self,i,obj,a,b,field="owner_person_id"):
        if ["object",obj,field,a,b] not in self.events[i].get("changes",[]):
            raise Gap(f"#{i} 缺少同物移轉")


def episode(h, plain, edit):
    out={}
    for key,rows in (("sequence",plain),("cut",edit)):
        start=0
        out[key]=[]
        for end,text,*refs in rows:
            if not refs or not start<end or not set(refs)<=h.events.keys():
                raise ValueError("bad scene")
            out[key].append(dict(start=start,end=end,text=text,sources=refs))
            start=end
    ids=lambda k:sorted({i for x in out[k] for i in x["sources"]})
    if ids("cut")!=ids("sequence") or plain[-1][0]!=edit[-1][0] or not 45<=start<=90:
        raise ValueError("edits must cover the same events in the same duration")
    out["through"]=max(ids("cut"))
    return out


def follow(h,i):
    """Require a specific response to this exact demand and the resulting goal change."""
    t=h.d(i)
    a,b,o=t["victim"],t["actor"],t["object"]
    if not t["owner_noticed"] or not {a,b}<=h.events[i].get("direct",{}).keys():
        raise Gap("失主未親見或缺當事人直接記憶")
    h.moved(i,o,a,b)
    g=h.get("goal_change","未形成對人對物的追索",parent=i,seen=[a],actor=a,target=b,object=o,
            cause_event=i,kind="recover",to="formed")
    pair=[a,b]
    q=next((j for j,e in h.events.items() if e["parent"]==i and e["data"].get("reclaim",{}).get("goal")==g),None)
    if not q:
        raise Gap("有追索目標，未留下同次索還")
    r=next((j for j,e in h.events.items() if e["parent"]==q and "reclaim" in e["data"]),None)
    if not r:
        raise Gap("要求之後未見實際答覆")
    for j,who,other,stage,source in ((q,a,b,"request",i),(r,b,a,"reply",q)):
        e=h.events[j]
        v=e["data"]
        m=v["reclaim"]
        if (v.get("actor"),v.get("target"),v.get("object"),m["stage"],m["theft"],m["goal"])!=(who,other,o,stage,i,g) or \
           m["heard"]!=h.events[source].get("direct",{}).get(who) or not set(pair)<=e.get("direct",{}).keys() or \
           e["time"]!=h.events[i]["time"] or e["place"]!=h.events[i]["place"]:
            raise Gap("當事人、物品、親知或時地不一致")
    u=h.d(q)["reclaim"]["choice"]
    v=h.d(r)["reclaim"]["choice"]
    done=v=="give"
    if done:
        h.moved(r,o,b,a)
    elif not h.changed(r,"relationship",a+":"+b,"trust"):
        raise Gap("回話未改變持有或信任")
    result=h.get("goal_change","回應後沒有同一追索的結果",parent=r,seen=[a],actor=a,target=b,
                 object=o,goal=h.d(g)["goal"],cause_event=r,kind="recover",
                 check=lambda e:e["data"]["to"]=="completed" if done else
                 h.changed(e["id"],"goal",h.d(g)["goal"],"setbacks"))
    A,B,O=map(h.names.get,(a,b,o))
    demand={"demand":"還給我。","public":"你偷了我的"+O+"。還來！","negotiate":"把"+O+"還我。條件可以談。"}[u]
    answer={"give":f"{B}把{O}交回{A}手裡。","refuse":f"{B}「不還。」",
            "bargain":f"{B}「先談條件。」"}[v]
    try:
        if done and u=="demand":
            return serial(h,i,g,q,r,result,a,b,o,demand,answer)
    except Gap:
        pass  # an unverified backstory cannot enter the short cut
    place=h.scene(i)
    status="物歸原主，追索結束。" if done else "東西還在對方手裡，索還受挫。"
    return [episode(h,[
        (10,f"{place}。近景。{B}從{A}那裡偷走{O}。",i),
        (19,f"切到{A}。他親眼看見，想把{O}追回來。",i,g),
        (28,f"兩人同框。{A}「{demand}」",q),
        (37,f"切近景。{answer}",r),
        (45,f"定格在{O}。字幕「{status}」",r,result)],[
        (3,f"{A}「{demand}」",q),
        (14,f"{place}。倒回剛才。特寫，{B}偷走了{A}的{O}。",i),
        (24,f"反打，{A}看見了。心聲「我要拿回來。」",i,g),
        (34,f"回到兩人之間。近景。{answer}",q,r),
        (45,f"定格在{O}。字幕「{status}」黑。",r,result)])]


def serial(h,i,g,q,r,z,a,b,o,demand,answer):
    """A gift and a rejected bid lead into the incident. A witness may recur later."""
    pair=[a,b]
    loss=h.get("jade_settled","缺少抵債移轉",before=i,actor=b,owner=a,object=o,seen=pair)
    h.moved(loss,o,b,a,"rightful_owner_id")
    debt=h.d(loss)["balance"]
    if ["relationship",b+":"+a,"debt_cents",debt,0] not in h.events[loss].get("changes",[]):
        raise Gap("未清償")
    bid=h.get("loss_decision","沒有同物賒回遭拒",after=loss,before=i,actor=b,target=a,object=o,loss=loss,
              selected="offer",outcome="refused",seen=pair,check=lambda e:e["data"]["context"]["down"]==0)
    if (h.d(i).get("influences",{}).get("loss_choice",{}).get("refused") or {}).get("event")!=bid:
        raise Gap("偷竊沒有引用拒絕紀錄")
    price=h.d(bid)["context"]["credit"]
    gift=h.get("backstory","沒有贈禮",before=loss,actor=a,target=b,object=o,kind="gift",seen=pair)
    for who in pair:
        if not any(j==gift for j,_,_ in known_gifts(h.c,who,loss,h.events[loss]["time"])):
            raise Gap("贈與不可核")
    w=h.get("talk","沒有目擊者後續",after=z,target=b,topic="@"+a,topic_effect="backbiting_refused",
            check=lambda e:e["data"]["actor"] in h.events[i]["direct"] and e["data"]["actor"] not in pair
            and e["data"].get("tone")=="warm" and {b,e["data"]["actor"]}<=e.get("direct",{}).keys())
    witness=h.d(w)["actor"]
    stopped=h.get("loss_decision","沒有放下",after=w,actor=b,object=o,loss=loss,outcome="abandon",seen=[b])
    canvass=h.get("campaign","沒有求票",after=stopped,actor=a,target=witness,endorsed=False,seen=[a,witness])
    vote=h.get("campaign","沒有實際票約",after=canvass,actor=witness,target=b,endorsed=True,
               seat=h.d(canvass)["seat"],seen=[b,witness],check=lambda e:h.changed(e["id"],"var","vote."+b,"value"))
    if h.d(vote)["seat"]!="chief_disciple":
        raise Gap("席位名稱無法核對")
    A,B,O,W=map(h.names.get,(a,b,o,witness))
    return [episode(h,[
        (7,f"{h.scene(gift)}。近景，{A}將{O}送給{B}。{A}「這是給你的。」",gift),
        (15,f"{h.scene(loss)}。字幕「餘債 {debt:,}，以{O}抵清」。特寫，{O}歸了{A}。",loss),
        (25,f"{B}「我要買回來。{price:,}，全記成新債。」{A}「不賣。」",bid),
        (34,f"{h.scene(i)}。近鏡，{B}從{A}身上偷走{O}。{W}看見了。",i),
        (42,f"鏡頭轉到失主{A}的臉。他也親眼看見。{A}（心聲）「我要拿回來。」",i,g),
        (49,f"{A}冷冷地對{B}說「{O}，{demand}」切黑。",q)],[
        (3,f"{B}「再欠你一次。」",bid),
        (11,f"倒回{h.scene(loss)}。特寫，{O}。字幕「抵清餘債 {debt:,}。{O}歸{A}」。",loss),
        (20,f"接開價。{B}「{price:,}。全記我帳上，把它賣回給我。」{A}「不賣。」",bid),
        (27,f"特寫{O}。切回最早那次。{A}「給你。」他把{O}送給{B}。",gift),
        (36,f"{h.scene(i)}。同一雙手。這回是{B}偷走了{O}。切目擊者{W}。",i),
        (44,f"再反打。{A}也看見了。{A}（心聲）「我要拿回來。」",i,g),
        (49,f"疊回那聲「給你」。{A}的冷聲蓋過去。「{demand}」黑。",gift,q)]),
        episode(h,[
        (6,f"接上段。{A}「{demand}」{answer}",q,r),
        (13,f"{A}找回了{O}。回放偷竊。{W}當時也在場，親眼看見。",z,r,i),
        (22,f"{W}對{B}說起{A}的壞話。{W}「{A}這人，真是……」{B}沒有附和。",w),
        (29,f"{h.scene(stopped)}。{B}放棄追求{O}。",stopped),
        (39,f"{h.scene(canvass)}。{A}「我要爭首席，你肯支持我嗎？」{W}沒有給承諾。",canvass),
        (50,f"切到另一場拉票。{W}「{B}，我也爭首席。你支持我嗎？」{B}「我答應你。」切黑。",vote)],[
        (5,f"{A}「{demand}」極近景。{answer}",q,r),
        (12,f"定格。{O}回到失主手裡。倒回偷走那一刻，畫面停在看見這一幕的{W}。",r,z,i),
        (21,f"切回歸還之後。{W}（語氣親熱）「要說那個{A}，哼……」{B}沒附和。",w),
        (28,f"{h.scene(stopped)}。{B}（心聲）「{O}，我不要了。」",stopped),
        (38,f"{h.scene(canvass)}。{A}「首席那一票，給我？」{W}沒答應。",canvass),
        (46,f"切另場。{W}「{B}。首席這一票，能不能給我？」",vote),
        (50,f"切回{B}交還{O}的手。接他的聲音。「給你。」黑。",r,vote)])]


def witness_cut(h,i):
    t=h.d(i)
    a,b,o=t["victim"],t["actor"],t["object"]
    h.moved(i,o,a,b)
    tell=h.get("tell","沒有直接目擊者本人向失主傳達",after=i,target=a,incident=i,mode="truth",
               misremembered=False,trust_flipped=False,check=lambda e:e["data"]["actor"] in h.events[i].get("direct",{})
               and e["data"]["actor"] not in (a,b) and {a,e["data"]["actor"]}<=e.get("direct",{}).keys()
               and e["data"]["asserted_claim"]==dict(subject=b,object=o,act="steal",polarity="affirm"))
    w=h.d(tell)["actor"]
    pair=[a,w]
    if a in h.events[i].get("direct",{}):
        raise Gap("失主已知真相，不採錯認剪法")
    n=h.get("notice_missing","沒有同物錯認證人",after=tell,actor=a,loss_event=i,object=o,suspect=w,suspect_guilty=False,seen=[a])
    charge=h.get("accuse","沒有以該錯認當面指控",after=n,actor=a,target=w,object=o,
                 outcome="false",seen=[a,w,b],check=lambda e:n in e["data"]["depends_on"])
    goal=h.get("goal_change","未形成報復目標",parent=charge,actor=w,target=a,to="formed",kind="revenge",seen=[w])
    retort=h.get("talk","沒有獨立反駁或關係後果",after=charge,actor=w,target=a,tone="hostile",seen=pair,
                 reason="reply:retort",check=lambda e:e["data"].get("influences",{}).get("situation",{}).get("to")==charge
                 and h.changed(e["id"],"relationship",a+":"+w,"trust"))
    if not h.changed(retort,"person",w,"emotion") or ["person",w,"emotion","hurt","angry"] not in h.events[retort]["changes"]:
        raise Gap("沒有受傷轉憤怒的情緒證據")
    denial=h.get("tell","沒有向證人親口說出否定說法",after=retort,actor=a,target=w,incident=charge,seen=pair,
                 asserted_claim=dict(subject=w,act="steal",polarity="deny",object=o))
    q=h.get("accuse","未以先前證詞轉向持有人",after=denial,actor=a,target=b,object=o,seen=[a,b,w],
            check=lambda e:tell in e["data"]["depends_on"])
    last=h.get("talk","沒有同一目標引發的後續質問",after=q,actor=w,target=a,tone="hostile",
               reason="goal:"+h.d(goal)["goal"],seen=pair,
               check=lambda e:h.changed(e["id"],"relationship",a+":"+w,"trust"))
    if not h.c.execute("""SELECT 1 FROM memories WHERE observer_id=? AND event_id=? AND about_event_id=?
        AND source_type='told_by' AND source_id=? AND memory_id=?""",(a,tell,i,w,h.d(q)["memory_id"])).fetchone():
        raise Gap("轉述來源無法核對")
    A,B,O,W=map(h.names.get,(a,b,o,w))
    if h.d(q).get("outcome")=="denied":
        # In older worlds the resolution also recorded a denial. Keep that fact.
        if not h.c.execute("SELECT 1 FROM memories WHERE event_id=? AND observer_id=? AND source_id=? AND source_type='told_by'",(q,a,b)).fetchone():
            raise Gap("指控結果缺直接轉述")
    ask = "還我。" if h.d(q).get("reclaim",{}).get("choice")=="report" else ""
    response = f"{B}否認。" if h.d(q).get("outcome")=="denied" else ""
    return [episode(h,[
        (8,f"{h.scene(i)}。{B}偷走了{A}的{O}。{W}親眼看見。鏡頭停在失物上。",i),
        (15,f"{h.scene(tell)}。{W}「{A}，是{B}偷了你的{O}。」",tell),
        (22,f"{A}發現{O}不見，懷疑起傳話給他的{W}。",n,tell),
        (32,f"{h.scene(charge)}。{A}對{W}說「拿走{O}的人就是你。」切到也聽見這番指控的{B}。",charge),
        (42,f"{W}從受傷轉為憤怒，想要報復。他當面反擊「我告訴你是誰拿的，你卻說是我？」",goal,retort,tell,charge),
        (49,f"{h.scene(denial)}。{A}對{W}說「{O}不是你偷的。」",denial),
        (57,f"{h.scene(q)}。{W}聽見{A}指控{B}。「是你偷了{O}。{ask}」{response}",q),
        (65,f"{W}又質問{A}「我當初跟你說的是誰？{B}！」切黑。",last,tell)],[
        (3,f"{A}「拿走{O}的是你。」",charge),
        (9,f"反打，{W}。再切聽見這句話的{B}。",charge),
        (17,f"倒回{h.scene(i)}。同一張臉。是{B}偷走了{A}的{O}。{W}看見了。",i),
        (25,f"{h.scene(tell)}。{W}「{A}，你的{O}。偷它的人，叫{B}。」",i,tell),
        (32,f"{A}發覺失物，疑心的卻是{W}。接回開頭。「是你。」",n,charge),
        (41,f"{W}（怒）「我來告訴你誰偷的。你倒說是我？」心聲「這筆帳，我要討。」",tell,charge,retort,goal),
        (48,f"{h.scene(denial)}。{A}對{W}「不是你偷的。」停一拍。",denial),
        (56,f"{h.scene(q)}。{A}「{B}！你偷了{O}。{ask}」{response}反打，{W}聽見了。",q),
        (65,f"{W}（怒）「{A}。我那天跟你說的，是哪個名字？」回切那一聲「{B}。」黑。",last,tell)])]


def select(c):
    h=History(c)
    gaps=[]
    for selector in (follow,witness_cut):
        for i,e in h.events.items():
            if e["type"]!="steal":
                continue
            try:
                episodes=selector(h,i)
            except Gap as exc:
                gaps.append(f"#{i}　{exc}")
                continue
            used=sorted({j for ep in episodes for shot in ep["cut"] for j in shot["sources"]})
            return dict(dramatized=True,route=selector.__name__,episodes=episodes,
                        evidence={str(j):h.events[j] for j in used},gaps=gaps)
    return dict(rejected=gaps or ["沒有偷竊事件。遺失、拾取與回購不能視為偷竊。"])


def render(episode,version):
    return "戲劇化演繹（dramatized）｜鏡位、台詞與心聲為改編，時間為估計。\n\n"+"\n\n".join(
        f'{s["start"]:02}–{s["end"]:02} 秒　{s["text"]}' for s in episode[version])+"\n"
