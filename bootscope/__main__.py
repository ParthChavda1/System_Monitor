import argparse
import asyncio
import json
import os
import socket
import time
from contextlib import closing
from pathlib import Path

from . import analysis, collector, demo, files, store


def request(stop=False):
    path = store.ROOT/"status.json"
    if not store.SOCK.exists() and path.exists():
        status = json.loads(path.read_text())
        if time.time()-status["updated"]>5:
            raise ConnectionError("Stale recorder")
        if stop:
            (store.ROOT/"stop").write_text(status["token"])
        status.pop("token")
        return status
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1)
        sock.connect(str(store.SOCK))
        sock.sendall(b'{"stop":true}\n' if stop else b'{}\n')
        return json.loads(sock.makefile().readline())


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="bootscope")
    commands = parser.add_subparsers(dest="cmd",required=True)
    for name in "doctor devices gui demo status stop".split():
        commands.add_parser(name)
    for name in ("capture","daemon"):
        sub = commands.add_parser(name)
        sub.add_argument("--serial")
        sub.add_argument("--boot",action="store_true",
                         help="Enable logcat and one-second system and process sampling")
        sub.add_argument("--foreground",action="store_true")
        if name=="capture":
            sub.add_argument("--reboot",action="store_true")
            sub.add_argument("--yes",action="store_true")
    commands.add_parser("sessions").add_argument("action",choices=["list"])
    commands.add_parser("import").add_argument("path",type=Path)
    commands.add_parser("analyze").add_argument("id")
    sub = commands.add_parser("export")
    sub.add_argument("id")
    sub.add_argument("--raw",action="store_true")
    sub.add_argument("--output",required=True,type=Path)
    sub = commands.add_parser("compare")
    sub.add_argument("--until",type=int,help="End of comparison window in kernel seconds")
    sub.add_argument("before")
    sub.add_argument("after")
    sub.add_argument("--output",type=Path)
    args = parser.parse_args()
    try:
        with closing(store.connect()) as db:
            run(db,args)
    except (OSError,ValueError,RuntimeError,ImportError,KeyError,TypeError,IndexError,files.zipfile.BadZipFile,store.sqlite3.Error) as exc:
        parser.exit(1,f"BootScope: {exc or 'timeout'}\n")


def run(db,a):
    opts = store.settings()
    match a.cmd:
        case "gui":
            from .gui import launch
            launch(request)
            return
        case "status"|"stop":
            result = request(a.cmd=="stop")
        case "doctor"|"devices":
            if a.cmd=="doctor":
                import importlib.util
                print(store.ROOT,store.SOCK)
                for mod in ("PySide6","pyqtgraph"):
                    print(mod, bool(importlib.util.find_spec(mod)))
                print(asyncio.run(collector.adb(opts,"version"))[0])
            result = asyncio.run(collector.devices(opts))
        case "capture"|"daemon":
            opts["serial"] = a.serial or opts["serial"]
            if a.boot:
                opts.update(boot_capture=True,capture_logs=True,interval=1,runtime=1,process_interval=1)
            reboot = getattr(a,"reboot",False)
            if reboot:
                if not a.serial:
                    raise ValueError("Provide --serial for reboot")
                if not a.yes and input(f"Reboot {a.serial}? Type YES: ")!="YES":
                    return
            asyncio.run(collector.serve(db,opts,reboot))
            return
        case "sessions":
            result = [dict(r) for r in db.execute("select * from sessions order by started desc")]
        case "demo":
            result = demo.demo(db)
        case "analyze":
            result = analysis.analyze(db,a.id)
        case "compare":
            if a.until:
                opts["until"] = a.until
            result = analysis.compare(db,a.before,a.after,opts)
            if a.output:
                files.report(db,result,a.output)
                return
        case "export":
            files.bundle(db,a.id,a.output,a.raw)
            return
        case "import":
            result = files.load(db,a.path)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
