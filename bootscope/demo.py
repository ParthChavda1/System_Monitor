from . import store
from .metrics import sample


def demo(db):
    ids = []
    with db:
        for index,label in enumerate(("Baseline","Candidate")):
            sid = store.create(db,"synthetic",label,"Synthetic "+label,"demo",{})
            ids.append(sid)
            prev = None
            busy = idle = 0
            for t in range(5+index*3,46):
                if index and 17<=t<=20:
                    continue
                load = (70 if t<25+index*5 else 12)+t*7%17
                busy += load
                idle += 100-load
                avail = (2800-min(t,25)*30-index*160)*1024
                raw = "@@BS@@".join([str(t),f"cpu {busy} 0 0 {idle} 0",
                                      f"MemTotal: 4194304 kB\nMemAvailable: {avail} kB",
                                      str(int(t>=25+5*index)),"",str(t)])
                prev = sample(raw,prev,1,12)
                prev["processes"] = {
                    name:dict(cpu=prev["cpu"]*fraction if prev["cpu"] is not None else None,
                              rss=base+t*growth+index*15)
                    for name,fraction,base,growth in [
                        ("system_server",.32,350,4),("surfaceflinger",.13,125,1),
                        ("zygote64",.09,160,1),("dex2oat",.31 if t<24 else .02,90,2),
                        ("SystemUI",.11,210,2)]}
                store.add(db,sid,"sample",prev)
            items = [[1000+i,name,row["cpu"],row["rss"]]
                     for i,(name,row) in enumerate(prev["processes"].items())]
            store.add(db,sid,"process_list",dict(ms=prev["ms"],items=items))
            for tag,ms in [("start",3200),("pms_start",9000),("pms_ready",15000+index*4000),
                           ("enable_screen",23000+index*5000)]:
                store.add(db,sid,"log",dict(raw=f"I boot_progress_{tag}: {ms}",buffer="events"))
            if index:
                store.add(db,sid,"log",dict(raw="I dex2oat: synthetic activity",buffer="main"))
            store.state(db,sid,"SYNTHETIC")
    return ids
