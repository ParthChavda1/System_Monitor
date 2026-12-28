import asyncio
import contextlib
import fcntl
import json
import os
import signal
import time
import uuid

from . import store
from .metrics import sample

BATCH = "; echo @@BS@@; ".join(["cat /proc/uptime", "cat /proc/stat", "cat /proc/meminfo",
                                "getprop sys.boot_completed", "getprop init.svc.bootanim", "cat /proc/uptime"])


async def finish(proc):
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
    await proc.wait()


async def adb(opts, *args):
    proc = await asyncio.create_subprocess_exec(opts["adb"], *args, stdout=-1, stderr=-1)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), opts["timeout"])
        if proc.returncode:
            raise ConnectionError(err.decode(errors="replace")[:500] or "ADB command failed")
        return out.decode(errors="replace"), err.decode(errors="replace")[:500]
    finally:
        await finish(proc)


async def devices(opts):
    raw, _ = await adb(opts,"devices","-l")
    return {x[0]:x[1] for line in raw.splitlines()[1:] if len(x:=line.split())>=2}


async def logs(db, sid, opts, target):
    for flags in (["-b","all","-v","threadtime","-v","monotonic"], ["-v","threadtime"]):
        proc = await asyncio.create_subprocess_exec(opts["adb"], *target, "logcat", *flags,
                                                    stdout=-1, stderr=asyncio.subprocess.DEVNULL, limit=131072)
        batch = []
        buffer = "unknown"
        try:
            while True:
                try:
                    line = await asyncio.wait_for(proc.stdout.readline(), .25)
                except TimeoutError:
                    line = None
                if line:
                    raw = line.decode(errors="replace").rstrip("\r\n")
                    if raw.startswith(("--------- beginning of ","--------- switch to ")):
                        buffer = raw.split()[-1]
                    batch.append(dict(raw=raw,buffer=buffer,format=" ".join(flags),received=store.now()))
                if len(batch)>=128 or not line:
                    with db:
                        for record in batch:
                            store.add(db,sid,"log",record)
                    batch.clear()
                    await asyncio.sleep(0)
                if line == b"":
                    break
        finally:
            await finish(proc)
            with db:
                for record in batch:
                    store.add(db,sid,"log",record)
                store.add(db,sid,"gap",dict(reason="logcat stopped or unsupported",flags=flags))
    raise ConnectionError("Logcat unavailable")


async def capture(db, opts, status, stop, reboot=False):
    serial = opts["serial"]
    delay = 1
    sid = None
    intent = None
    while not stop.is_set():
        stream = None
        try:
            found = await devices(opts)
            if not serial and len(found)==1:
                serial = next(iter(found))
            if not serial or found.get(serial)!="device":
                raise ConnectionError(f"Waiting for selected authorized device: {found}")
            status.update(serial=serial,state="PROBING")
            target = ["-s",serial]

            async def shell(command):
                return (await adb(opts,*target,"shell",command))[0].strip()

            try:
                boot = str(uuid.UUID(await shell("cat /proc/sys/kernel/random/boot_id")))
            except (ValueError,ConnectionError):
                boot = "uncertain-"+str(uuid.uuid4())
            if reboot:
                reboot = False
                if boot.startswith("uncertain"):
                    raise ValueError("Cannot verify reboot without boot ID")
                intent = dict(previous=boot,requested=store.now())
                (store.ROOT/"last-request.json").write_text(json.dumps(intent))
                await adb(opts,*target,"reboot")
            if intent and boot==intent["previous"]:
                raise ConnectionError("Waiting for a different kernel boot ID")
            old = db.execute("select id from sessions where serial=? and boot=? and mode='adb'",(serial,boot)).fetchone()
            with db:
                if old:
                    sid = old[0]
                    store.add(db,sid,"gap",dict(reason="Reattached; log backfill may overlap"))
                else:
                    build = await shell("getprop ro.build.fingerprint")
                    sid = store.create(db,serial,boot,build,"adb",opts)
                if intent:
                    store.add(db,sid,"reboot",intent)
                    intent = None
                store.add(db,sid,"attach",dict(identity=boot))
            status.update(session=sid,error="")
            stream = asyncio.create_task(logs(db,sid,opts,target))
            prev = None
            deadline = time.monotonic()
            done = None
            last_error = ""
            while not stop.is_set():
                if sum(p.stat().st_size for p in store.ROOT.glob("history.db*") if p.exists()) >= opts["quota_mb"]*1e6:
                    raise RuntimeError("Storage limit reached. Archive history before restarting.")
                if stream and stream.done():
                    status["logs"] = str(stream.exception())
                    stream = None
                cadence = opts["runtime"] if done is not None and prev["ms"]>=done+opts["post"]*1000 else opts["interval"]
                start = time.monotonic()
                raw, err = await adb(opts,*target,"shell",BATCH)
                try:
                    point = sample(raw,prev,cadence,round((time.monotonic()-start)*1000))
                except (ValueError,IndexError) as exc:
                    raise ConnectionError(err or "Uptime or batch unavailable") from exc
                ms = point["ms"]
                if prev and ms < prev["ms"]:
                    raise ConnectionError("Uptime reset")
                if point["completed"]=="1":
                    if done is None:
                        done = ms if prev else ms-opts["post"]*1000
                    phase = "POST_BOOT_CAPTURE" if ms < done+opts["post"]*1000 else "RUNTIME_MONITORING"
                    if not prev:
                        phase = "ATTACHED_RUNNING"
                else:
                    done = None
                    phase = "BOOT_TIMEOUT" if ms>=opts["boot_timeout"]*1000 else "CAPTURING_BOOT"
                with db:
                    if err and err!=last_error:
                        store.add(db,sid,"gap",dict(reason=err))
                    last_error = err
                    store.add(db,sid,"sample",dict(point,phase=phase))
                    store.state(db,sid,phase)
                status.update(state=phase,warning=err)
                prev = point
                delay = 1
                deadline += cadence
                while deadline < time.monotonic():
                    deadline += cadence
                await asyncio.sleep(deadline-time.monotonic())
        except (ConnectionError,TimeoutError) as exc:
            msg = str(exc) or "ADB timeout"
            status.update(state="DISCONNECTED_RETRY",error=msg)
            if sid:
                with db:
                    store.add(db,sid,"gap",dict(reason=msg))
                    store.state(db,sid,"DISCONNECTED_RETRY")
                sid = None
            print(msg,flush=True)
        finally:
            if stream:
                stream.cancel()
                await asyncio.gather(stream,return_exceptions=True)
        await asyncio.sleep(delay)
        delay = min(delay*2,10)


async def file_control(status, stop):
    path = store.ROOT/"status.json"
    token = str(uuid.uuid4())
    command = store.ROOT/"stop"
    try:
        while True:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(status, token=token, updated=time.time())))
            tmp.replace(path)
            if command.exists() and command.read_text()==token:
                command.unlink()
                stop.set()
                return
            await asyncio.sleep(.25)
    finally:
        path.unlink(missing_ok=True)


async def serve(db, opts, reboot=False):
    lock = (store.ROOT/"collector.lock").open("a")
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("Collector already running")
    stop = asyncio.Event()
    status = dict(version=1,state="WAITING_DEVICE")
    for sig in (signal.SIGTERM,signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig,stop.set)

    async def handle(reader,writer):
        try:
            if await asyncio.wait_for(reader.readline(),2)==b'{"stop":true}\n':
                stop.set()
            writer.write(json.dumps(status).encode()+b"\n")
            await writer.drain()
        finally:
            writer.close()

    store.SOCK.unlink(missing_ok=True)
    server = control = None
    try:
        server = await asyncio.start_unix_server(handle,store.SOCK,limit=4096)
        os.chmod(store.SOCK,0o600)
    except PermissionError:
        control = asyncio.create_task(file_control(status,stop))
    task = asyncio.create_task(capture(db,opts,status,stop,reboot))
    waiter = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait([task,waiter],return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            task.result()
    finally:
        if server:
            server.close()
        if control:
            control.cancel()
            await asyncio.gather(control,return_exceptions=True)
        task.cancel()
        waiter.cancel()
        await asyncio.gather(task,waiter,return_exceptions=True)
        store.SOCK.unlink(missing_ok=True)
        if status.get("session"):
            with db:
                store.state(db,status["session"],"STOPPED")
        lock.close()
