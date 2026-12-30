import csv
import html
import io
import json
import math
import re
import zipfile
from pathlib import Path

from . import store
from .analysis import analyze

LIMIT = 32*1024*1024
HEAD = ["Metric","Before","After","Delta (pp for %)","Change %","Assessment"]


def fmt(value):
    if value is None:
        return "N/A"
    return f"{value:.2f}" if isinstance(value,float) else str(value)


def chart(series, key):
    values = [p[key] for group in series for p in group if p[key] is not None]
    if not values:
        return ""
    end = max(group[-1]["ms"] for group in series if group) or 1
    top = 100 if key=="cpu" else max(values) or 1
    parts = [f'<h3>{key} (0–{fmt(top)} {"%" if key=="cpu" else "MiB"}) · kernel elapsed 0–{end/1000:g} s</h3>',
             '<svg viewBox="0 0 960 170" style="background:#14263a;width:100%">']
    for group,color in zip(series,["#54d8cc","#ffb35e"]):
        path = ""
        prev = None
        for p in group:
            if p[key] is None:
                prev = None
                continue
            cmd = "L" if prev is not None and p["since"]==prev else "M"
            path += f'{cmd}{950*p["ms"]/end+5:.2f},{165-160*p[key]/top:.2f} '
            prev = p["ms"]
        parts.append(f'<path d="{path}" stroke="{color}" fill="none" stroke-width="2"/>')
    return "".join(parts)+"</svg>"


def report(db, data, path):
    rows = [HEAD]+[[k,*v] for k,v in data["metrics"].items()]
    if path.suffix==".csv":
        with path.open("w",newline="") as out:
            csv.writer(out).writerows(rows)
        return
    encoded = json.dumps(data,indent=2)
    if path.suffix==".json":
        path.write_text(encoded)
        return
    series = [store.rows(db,data[k]["session"]["id"],"sample") for k in ("before","after")]
    page = """<!doctype html><meta charset=utf-8><title>BootScope comparison</title>
    <style>body{max-width:960px;margin:auto;padding:32px;font:16px system-ui;color:#14263a}
    table{width:100%;border-collapse:collapse}td{padding:9px;border-bottom:1px solid #ddd}
    tr:first-child{background:#eaf1f5;font-weight:bold}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>
    <h1>BootScope / comparison</h1><b>Before · teal &nbsp; After · orange</b>"""
    for side in ("before","after"):
        meta = data[side]["session"]
        page += "<p>"+html.escape(f'{side} — {meta["build"]} · {meta["mode"]} · {meta["started"]}')+"</p>"
    page += f'<p>Resource overlap (ms) {data["window_ms"]}</p>'+html.escape(" ".join(data["warnings"]))
    page += process_charts(series)+"<h2>System totals</h2>"+chart(series,"cpu")+chart(series,"used")+"<table>"
    for row in rows:
        page += "<tr>"+"".join("<td>"+html.escape(fmt(x))+"</td>" for x in row)+"</tr>"
    path.write_text(page+"</table><details><summary>Evidence and settings</summary><pre>"+html.escape(encoded)+"</pre></details>")


def bundle(db,sid,path,raw):
    info = analyze(db,sid)
    meta = info["session"]
    points = store.rows(db,sid,"sample")
    if len(points)!=info["counts"].get("sample",0) or raw and info["counts"].get("log",0)>100000:
        raise ValueError("Session exceeds export row limit")
    logs = store.rows(db,sid,"log") if raw else []
    content = dict(version=1,build=meta["build"],origin=meta["mode"],samples=points,logs=logs)
    buf = io.StringIO()
    fields = ["ms","since","cpu","iowait","used","available","swap"]
    writer = csv.DictWriter(buf,fields,extrasaction="ignore")
    writer.writeheader()
    writer.writerows(points)
    files = {"manifest.json":json.dumps(content),"telemetry.csv":buf.getvalue(),
             "events.json":json.dumps(info["framework_uptime_ms"]),"findings.json":json.dumps(info["findings"])}
    if sum(len(x.encode()) for x in files.values())>LIMIT:
        raise ValueError("Bundle exceeds 32 MiB")
    with zipfile.ZipFile(path,"w",zipfile.ZIP_DEFLATED) as z:
        for name,value in files.items():
            z.writestr(name,value)


def validate(points):
    last = None
    if not isinstance(points,list) or len(points)>100000:
        raise ValueError("Invalid samples")
    for p in points:
        if not isinstance(p,dict) or not isinstance(p["completed"],str):
            raise ValueError("Invalid sample")
        group = p.get("processes",{})
        if not isinstance(group,dict) or len(group)>64:
            raise ValueError("Invalid process data")
        for name,row in group.items():
            if len(name)>256 or not isinstance(row,dict) or set(row)!={"cpu","rss"}:
                raise ValueError("Invalid process fields")
            for value in row.values():
                if value is not None and (type(value) not in (float,int) or not 0<=value<=1e9):
                    raise ValueError("Invalid process value")
        for k in ("ms","since","cpu","iowait","used","available","total","swap","cached","free","percent","rtt"):
            v = p[k]
            if v is not None and (type(v) not in (int,float) or not 0<=v<=1e12):
                raise ValueError("Invalid "+k)
        if (type(p["ms"])!=int or last is not None and p["ms"]<=last or
            p["since"] not in (None,last) or not isinstance(p["bounds"],list) or
            len(p["bounds"])!=2 or not all(type(v)==int for v in p["bounds"]) or
            not 0<=p["bounds"][0]<=p["ms"]<=p["bounds"][1]<=1e12 or
            p["cpu"] is not None and (p["since"] is None or p["cpu"]>100)):
            raise ValueError("Invalid interval")
        last = p["ms"]


def load(db,path):
    if path.stat().st_size>LIMIT+65536:
        raise ValueError("Import exceeds limit")
    if path.suffix==".zip":
        with zipfile.ZipFile(path) as z:
            if sorted(z.namelist())!=["events.json","findings.json","manifest.json","telemetry.csv"] or sum(x.file_size for x in z.infolist())>LIMIT:
                raise ValueError("Invalid archive")
            data = json.loads(z.read("manifest.json"))
        if data["version"]!=1 or not isinstance(data["build"],str):
            raise ValueError("Invalid manifest")
        points,logs,build = data["samples"],data["logs"],data["build"]
        validate(points)
    else:
        points,build = [],"Saved log"
        logs = [dict(raw=line,buffer="unknown") for line in path.read_text(errors="replace").splitlines()]
    if not isinstance(logs,list) or len(logs)>100000:
        raise ValueError("Invalid log count")
    with db:
        sid = store.create(db,"offline","unknown",build,"import",{})
        for p in points:
            store.add(db,sid,"sample",p)
        for row in logs:
            if not isinstance(row,dict) or not isinstance(row["raw"],str) or len(row["raw"])>131072:
                raise ValueError("Invalid log")
            store.add(db,sid,"log",row)
        store.state(db,sid,"OFFLINE")
    return sid


def process_charts(series):
    from .processes import stacks
    from statistics import median
    colors,bars = stacks(series)
    if not bars:
        return ""
    end = max(t for _,t,_ in bars) or 1
    scale = 894/end
    times = sorted({t for side,t,_ in bars if not side})
    width = min(14,scale*.38*(median(b-a for a,b in zip(times,times[1:])) if len(times)>1 else 1))
    parts = ["<h2>Readable processes</h2><p>Before on left · After on right · RSS includes shared pages</p>",
             '<div style="background:#102338;color:white;padding:12px">']
    for name,color in colors.items():
        if any(any(v[name]) for _,_,v in bars):
            parts.append(f'<span style="color:{color}">■</span> {html.escape(name)} &nbsp; ')
    for i,title in enumerate(("CPU share of device (%)","Resident memory (MiB)")):
        top = 100 if not i else max(sum(pair[i] for pair in v.values()) for _,_,v in bars)
        if not top:
            continue
        parts.append(f'<h3>{title}</h3><svg viewBox="0 0 960 210" width="100%" fill="#cee0ed" font-size="12">')
        for tick in range(5):
            y = 176-40*tick
            parts.append(f'<text x="0" y="{y}">{top*tick/4:.0f}</text><path d="M44 {y}H945" stroke="#31465b"/>')
            parts.append(f'<text x="{44+220*tick}" y="198">{end*tick/4:g}s</text>')
        for side,t,v in bars:
            y = 176.
            x = 44+scale*t+(side-1)*width
            for name,color in colors.items():
                h = v[name][i]*160/top
                if h:
                    y -= h
                    label = f'{"After" if side else "Before"} · {t:g}s · {html.escape(name)} · {v[name][i]:.2f}'
                    parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{width*.92:.2f}" height="{h:.2f}" fill="{color}"><title>{label}</title></rect>')
        parts.append("</svg>")
    return "".join(parts)+"</div>"
