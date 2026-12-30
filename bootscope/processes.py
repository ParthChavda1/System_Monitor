"""Process snapshots from Android /proc. All CPU shares use device-wide ticks."""
from collections import defaultdict
from .metrics import cpu

# One device shell invocation. Never interpolate a process name into a command.
PROBE = r"""echo @@PROC@@
getconf PAGESIZE 2>/dev/null || getconf PAGE_SIZE 2>/dev/null
echo @@PS@@
ps -A -o PID,RSS,NAME 2>/dev/null ||
    ps -A -o PID,RSS,COMM 2>/dev/null ||
    ps -A 2>/dev/null || ps
echo @@STAT@@
# Read in bulk. A PID can disappear or be inaccessible between ps and cat.
cat /proc/[0-9]*/stat 2>/dev/null || true"""
PALETTE = ("#31d4bd","#ffa653","#829dff","#f56e98","#bedb59","#ce8aff","#55cef9","#ffe283")
OTHER = "Other readable"
GREY = "#8293aa"


def parse_ps(listing):
    lines = listing.strip().splitlines()
    if not lines:
        return {}
    header = lines[0].upper().split()
    if "PID" not in header:
        return {}
    pid_col = header.index("PID")
    name_col = next((header.index(k) for k in ("NAME","COMM","CMD","COMMAND","CMDLINE") if k in header),-1)
    rss_col = header.index("RSS") if "RSS" in header else None
    result = {}
    for line in lines[1:]:
        fields = line.split(None,len(header)-1)
        if len(fields)<len(header) or not fields[pid_col].isdigit():
            continue
        pid = fields[pid_col]
        rss = fields[rss_col] if rss_col is not None else ""
        result[pid] = (fields[name_col],int(rss)/1024 if rss.isdigit() else None)
    return result


def parse(raw):
    page_text, marker, body = raw.partition("@@PS@@")
    listing, _, stats = body.partition("@@STAT@@")
    listed = parse_ps(listing)
    lines = page_text.strip().splitlines()
    page = int(lines[0]) if lines and lines[0].isdigit() else None
    result = {}
    for line in (stats if marker else raw).splitlines():
        pid, _, rest = line.partition(" (")
        name, _, tail = rest.rpartition(") ")
        fields = tail.split()
        if not pid.isdigit() or len(fields)<22:
            continue
        try:
            ticks = int(fields[11])+int(fields[12])
            start = int(fields[19])
            pages = int(fields[21])
        except ValueError:
            continue
        rss = pages*page/1048576 if page in (4096,16384,65536) and pages>=0 else None
        if marker:
            if pid not in listed:
                continue
            name, ps_rss = listed.pop(pid)
            if rss is None:
                rss = ps_rss
        result[pid,start] = (name,ticks,rss)
    # Missing stat (permission denied or process exited): retain ps evidence.
    for pid,(name,rss) in listed.items():
        result[pid,None] = (name,None,rss)
    return result


def aggregate(point, raw, previous, cadence, details=None):
    current = parse(raw)
    counters = point["ticks"].get("cpu",[])
    total = 0
    if previous:
        last, before, old = previous
        if (0 < point["ms"]-last <= 2*cadence*1000 and
                cpu(before,counters)[0] is not None):
            total = sum(counters[:8])-sum(before[:8])
    groups = {}
    for identity,(name,ticks,rss) in current.items():
        row = groups.setdefault(name,{"cpu":None,"rss":None})
        if rss is not None:
            row["rss"] = (row["rss"] or 0)+rss
        share = None
        if total and ticks is not None and identity in old and old[identity][0]==name:
            delta = ticks-old[identity][1]
            if 0<=delta<=total:
                share = 100*delta/total
                row["cpu"] = (row["cpu"] or 0)+share
        if details is not None:
            details.append([int(identity[0]),name,share,rss])
    point["listed"] = len(current)
    point["readable"] = sum(start is not None for pid,start in current)
    point["processes"] = compact(groups,12)
    return point["ms"],counters,current


def leaders(groups,n=4):
    names = []
    for key in ("cpu","rss"):
        weights = defaultdict(float)
        for group in groups:
            for name,row in group.items():
                if name!=OTHER and row[key]:
                    weights[name] += row[key]
        names.extend(sorted(weights,key=weights.get,reverse=True)[:n])
    return list(dict.fromkeys(names))


def compact(group,n):
    keep = leaders([group],n)
    output = {k:group[k] for k in keep}
    for name,row in group.items():
        if name in keep:
            continue
        rest = output.setdefault(OTHER,{"cpu":None,"rss":None})
        for key,value in row.items():
            if value is not None:
                rest[key] = (rest[key] or 0)+value
    return output


def stacks(series):
    groups = [[p for p in points if p.get("processes")] for points in series]
    names = leaders([p["processes"] for points in groups for p in points])
    colors = dict(zip(names,PALETTE))
    colors[OTHER] = GREY
    bars = []
    for side,points in enumerate(groups):
        for p in points:
            values = {name:[0.,0.] for name in colors}
            for name,row in p["processes"].items():
                pair = values.get(name,values[OTHER])
                for i,key in enumerate(("cpu","rss")):
                    pair[i] += row[key] or 0
            bars.append((side,p["ms"]/1000,values))
    return colors,bars
