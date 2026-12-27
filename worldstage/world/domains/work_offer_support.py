"""Read-only support for job offer identity and public departure witnesses."""
from worldstage.world.attention import QUIET

def active_offer_event(conn,pid,day):
    if day<0:return None
    row=conn.execute("SELECT event_id FROM events WHERE type='job_offer' AND json_extract(truth,'$.actor')=? "
                     "AND timestamp>=? AND timestamp<? ORDER BY event_id DESC LIMIT 1",
                     (pid,int(day)*1440,(int(day)+1)*1440)).fetchone()
    return row[0] if row else None

def departure_witnesses(conn,here,workplace,now,actor,colleagues,noticers):
    """Only a colleague noticing the departure at the workplace can know directly.

    Do not expose either a private offer or the actor's private motives.
    """
    if here!=workplace:return []
    seen=set(noticers(conn,here,now,f"resign:{actor}",QUIET,actor))
    return sorted(p for p in colleagues if p in seen)
