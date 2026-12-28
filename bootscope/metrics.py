import re


def cpu(previous: list[int], current: list[int]):
    if len(previous) != len(current) or len(current) < 4:
        return None, None
    delta = [b-a for a,b in zip(previous[:8], current[:8])]
    total = sum(delta)
    if min(delta) < 0 or not total:
        return None, None
    wait = delta[4] if len(delta)>4 else 0
    return 100*(total-delta[3]-wait)/total, 100*wait/total


def memory(raw: str):
    fields = {k:int(v)/1024 for k,v in re.findall(r"^(\w+):\s*(\d+) kB", raw, re.M)}
    total, avail = fields.get("MemTotal"), fields.get("MemAvailable")
    used = total-avail if total and avail is not None and avail <= total else None
    swap = fields["SwapTotal"]-fields["SwapFree"] if {"SwapTotal","SwapFree"} <= fields.keys() else None
    return dict(total=total, available=avail, used=used, free=fields.get("MemFree"),
                cached=fields.get("Cached"), swap=swap, percent=100*used/total if used is not None else None)


def sample(raw, prev, cadence, rtt):
    start, stat, mem, complete, anim, end = raw.split("@@BS@@")
    lo, hi = [round(float(x.split()[0])*1000) for x in (start,end)]
    if not 0 <= lo <= hi:
        raise ValueError("Invalid uptime")
    ms = (lo+hi)//2
    ticks = {k:list(map(int,v.split()))[:8] for k,v in re.findall(r"^(cpu\d*) +([0-9 ]+)$",stat,re.M)}
    valid = prev and 0 < ms-prev["ms"] <= cadence*2000 and rtt <= cadence*1000 and prev["rtt"] <= cadence*1000
    before = prev["ticks"] if valid else {}
    load, wait = cpu(before.get("cpu",[]),ticks.get("cpu",[]))
    return dict(ms=ms, bounds=[lo,hi], since=prev["ms"] if valid else None,
                cpu=load, iowait=wait, ticks=ticks, rtt=rtt, bytes=len(raw.encode()),
                cores={k:cpu(before.get(k,[]),v)[0] for k,v in ticks.items() if k!="cpu"},
                completed=complete.strip(), animation=anim.strip(), **memory(mem))
