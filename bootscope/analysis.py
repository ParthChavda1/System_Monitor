import json
import re
import tomllib
from importlib.resources import files

from . import store

RULES = tomllib.loads(files("bootscope").joinpath("rules.toml").read_text())
EVENT = re.compile(r"\b(boot_progress_\w+)\s*:\s*(\d+)\s*$")
PATTERNS = {k:re.compile(v,re.I) for k,v in RULES["findings"].items()}


def analyze(db, sid, cache=None, log_limit=-1):
    meta = store.session(db,sid)
    points = store.rows(db,sid,"sample")
    # Logs are append-only. Each live window tracks one session independently.
    if cache is None:
        cache = {}
    if cache.get("sid") != sid:
        cache.clear()
        cache.update(sid=sid,last=0,processed=0,events={tag:set() for tag in RULES["tags"]},
                     evidence={tag:[] for tag in RULES["tags"]},findings={})
    events,evidence,findings = cache["events"],cache["evidence"],cache["findings"]
    logs = db.execute("select seq,payload from records where sid=? and kind='log' and seq>? order by seq limit ?",
                      (sid,cache["last"],log_limit))
    for ref,payload in logs:
        row = json.loads(payload)
        line = row["raw"]
        match = EVENT.search(line)
        if match and match[1] in events and len(match[2])<=12 and row.get("buffer") in ("events","unknown"):
            events[match[1]].add(int(match[2]))
            evidence[match[1]].append(ref)
        for key,pattern in PATTERNS.items():
            if pattern.search(line):
                findings.setdefault(key,[]).append(ref)
        cache["last"] = ref
        cache["processed"] += 1
    times = {k:next(iter(v)) if len(v)==1 else None for k,v in events.items()}
    durations = {}
    for name,(a,b) in RULES["pairs"].items():
        lo,hi = times[a],times[b]
        durations[name] = hi-lo if None not in (lo,hi) and hi>=lo else None
    bound = next((b["bounds"][1] for a,b in zip(points,points[1:])
                  if a["completed"]=="0" and b["completed"]=="1" and b["since"]==a["ms"]),None)
    counts = dict(db.execute("select kind,count(*) from records where sid=? group by kind",(sid,)))
    return dict(session=meta, logs_pending=max(0,counts.get("log",0)-cache["processed"]), rules=RULES["version"], counts=counts,
                coverage_ms=[points[0]["ms"],points[-1]["ms"]] if points else None,
                completion_upper_ms=bound, framework_uptime_ms=times, intervals_ms=durations,
                evidence={k:v.copy() for k,v in evidence.items()}, findings={k:v.copy() for k,v in findings.items()}, gaps=store.rows(db,sid,"gap",100))


def stats(points, lo, hi):
    weighted = span = 0
    peaks = []
    memory = []
    for p in points:
        if lo<=p["ms"]<=hi and p["used"] is not None:
            memory.append(p["used"])
        if p["since"] is None or p["cpu"] is None:
            continue
        overlap = min(hi,p["ms"])-max(lo,p["since"])
        if overlap>0:
            weighted += overlap*p["cpu"]
            span += overlap
            peaks.append(p["cpu"])
    return {"CPU mean %":weighted/span if span else None, "CPU peak %":max(peaks,default=None),
            "Used peak MiB":max(memory,default=None),"RAM samples":len(memory),
            "CPU coverage %":100*span/(hi-lo)}


def difference(a,b,opts,kind):
    delta = pct = None
    label = "inconclusive"
    if a is not None and b is not None:
        delta = b-a
        if a>0 and kind!="points":
            pct = 100*delta/a
        label = "descriptive"
        if kind=="time" and pct is not None:
            label = "unchanged"
            if abs(delta)>opts["threshold_ms"] and abs(pct)>opts["threshold_pct"]:
                label = "regression" if delta>0 else "improvement"
    return [a,b,delta,pct,label]


def compare(db, left, right, opts):
    before,after = [analyze(db,x) for x in (left,right)]
    result = {}
    warnings = ["Single runs. Check boot type, cache state and temperature.",
                "Log counts include retained history and possible replay. Verify framework payload semantics on this build."]
    for field in ("serial","build","mode","settings"):
        if before["session"][field]!=after["session"][field]:
            warnings.append("Different "+field)
    for group in ("framework_uptime_ms","intervals_ms"):
        for key,a in before[group].items():
            result[key+" ms"] = difference(a,after[group][key],opts,"time")
    result["Completion upper bound ms"] = difference(before["completion_upper_ms"],after["completion_upper_ms"],opts,"bound")
    for key in sorted(before["findings"].keys() | after["findings"].keys()):
        result["Log matches "+key] = difference(len(before["findings"].get(key,[])),len(after["findings"].get(key,[])),opts,"count")
    window = None
    if before["coverage_ms"] and after["coverage_ms"]:
        lo = max(before["coverage_ms"][0],after["coverage_ms"][0])
        hi = min(before["coverage_ms"][1],after["coverage_ms"][1],opts.get("until",300)*1000)
        if hi>lo:
            window = [lo,hi]
            a,b = [stats(store.rows(db,x,"sample"),lo,hi) for x in (left,right)]
            for key in a:
                result[key] = difference(a[key],b[key],opts,"points" if "%" in key else "resource")
                if min(a["CPU coverage %"],b["CPU coverage %"])<100*opts["coverage"]:
                    result[key][-1] = "inconclusive"
    if not window:
        warnings.append("No overlapping resource telemetry")
    return dict(before=before,after=after,window_ms=window,warnings=warnings,metrics=result,
                thresholds={k:opts[k] for k in ("threshold_pct","threshold_ms","coverage")})
