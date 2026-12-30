import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from bootscope import analysis, demo, files, metrics, store


class Monitor(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        changes = patch.multiple(store,ROOT=self.root/"bootscope",CONFIG=self.root/"bootscope/config.toml")
        changes.start()
        self.addCleanup(changes.stop)
        self.db = store.connect()
        self.addCleanup(self.db.close)

    def test_cpu(self):
        self.assertEqual(metrics.cpu([0]*10,[2,0,0,1,1,0,0,0,30,50]),(50,25))
        self.assertEqual(metrics.cpu([0]*4,[0,0,0,4]),(0,0))
        for prev in ([],[1]*4,[2]*4):
            self.assertEqual(metrics.cpu(prev,[1]*4),(None,None))

    def test_ram(self):
        self.assertIsNone(metrics.memory("MemTotal: 1024 kB")["used"])
        self.assertEqual(metrics.memory("MemTotal: 2048 kB\nMemAvailable: 1024 kB")["used"],1)

    def test_compare(self):
        a,b = demo.demo(self.db)
        report = analysis.compare(self.db,a,b,store.settings())
        self.assertEqual(report["metrics"]["package_manager ms"][-1],"regression")
        self.assertEqual(report["window_ms"],[8000,45000])
        self.assertLess(report["metrics"]["CPU coverage %"][1],100)
        self.assertEqual(report["after"]["completion_upper_ms"],30000)
        store.add(self.db,b,"log",dict(raw="I boot_progress_pms_ready: 20000",buffer="events"))
        self.assertIsNone(analysis.analyze(self.db,b)["intervals_ms"]["package_manager"])

    def test_archive(self):
        a,b = demo.demo(self.db)
        path = self.root/"data.zip"
        files.bundle(self.db,a,path,True)
        sid = files.load(self.db,path)
        self.assertEqual(analysis.analyze(self.db,sid)["intervals_ms"]["package_manager"],6000)
        with zipfile.ZipFile(path,"a") as z:
            z.writestr("../unsafe","")
        with self.assertRaises(ValueError):
            files.load(self.db,path)

    def test_live_analysis(self):
        sid,second = demo.demo(self.db)
        cache = {}
        partial = analysis.analyze(self.db,sid,cache,1)
        self.assertGreater(partial["logs_pending"],0)
        first = analysis.analyze(self.db,sid,cache)
        self.assertEqual(first["logs_pending"],0)
        self.assertEqual(first,analysis.analyze(self.db,sid,cache))
        store.add(self.db,sid,"log",dict(raw="I boot_progress_pms_ready: 20000",buffer="events"))
        current = analysis.analyze(self.db,sid,cache)
        self.assertEqual(current,analysis.analyze(self.db,sid))
        self.assertNotEqual(first["evidence"],current["evidence"])
        self.assertEqual(analysis.analyze(self.db,second,cache),analysis.analyze(self.db,second))

    def test_boot_capture(self):
        env = dict(os.environ,XDG_DATA_HOME=str(self.root),XDG_RUNTIME_DIR=str(self.root),XDG_CONFIG_HOME=str(self.root))
        fake = Path(__file__).with_name("fake_adb").resolve()
        store.CONFIG.write_text(f'adb="{fake}"\n')
        state,boot = self.root/"state",self.root/"boot"
        state.write_text("device")
        boot.write_text("00000000-0000-0000-0000-000000000001")
        proc = subprocess.Popen([sys.executable,"-m","bootscope","capture","--serial","fake",
                                 "--boot","--reboot","--yes"],env=env)
        try:
            for _ in range(60):
                if (self.root/"wait-called").exists():
                    break
                time.sleep(.05)
            self.assertTrue((self.root/"wait-called").exists())
            for identity in ("invalid","00000000-0000-0000-0000-000000000001"):
                boot.write_text(identity)
                state.write_text("device")
                time.sleep(.4)
                self.assertFalse(self.db.execute("select id from sessions").fetchall())
            boot.write_text("00000000-0000-0000-0000-000000000002")
            for _ in range(80):
                if self.db.execute("select count(*) from records where kind='sample'").fetchone()[0]>=2:
                    break
                time.sleep(.05)
            self.assertTrue((self.root/"logcat-called").exists())
            sid = self.db.execute("select id from sessions").fetchone()[0]
            self.assertEqual(len(store.rows(self.db,sid,"reboot")),1)
            self.assertEqual(store.rows(self.db,sid,"sample")[1]["processes"]["fake app"]["cpu"],50)
        finally:
            proc.terminate()
            proc.wait(timeout=4)

    def test_shell_only(self):
        self.run_capture(False)

    def test_with_boot_logs(self):
        self.run_capture(True)

    def run_capture(self, logs):
        env = dict(os.environ,XDG_DATA_HOME=str(self.root),XDG_RUNTIME_DIR=str(self.root),XDG_CONFIG_HOME=str(self.root))
        fake = Path(__file__).with_name("fake_adb").resolve()
        store.CONFIG.write_text(f'adb="{fake}"\ninterval=0.5\nprocess_interval=0.5\n')
        if logs:
            with store.CONFIG.open("a") as config:
                config.write("capture_logs = true\n")
        (self.root/"state").write_text("device")
        (self.root/"boot").write_text("00000000-0000-0000-0000-000000000001")
        cmd = [sys.executable,"-m","bootscope"]
        proc = subprocess.Popen(cmd+["daemon","--serial","fake"],env=env)
        try:
            for _ in range(60):
                if self.db.execute("select count(*) from records where kind='sample'").fetchone()[0]>=2:
                    break
                time.sleep(.1)
            for new_boot in (False,True):
                (self.root/"state").write_text("offline")
                for _ in range(40):
                    if self.db.execute("select state from sessions order by started desc").fetchone()[0]=="DISCONNECTED_RETRY":
                        break
                    time.sleep(.1)
                else:
                    self.fail("Disconnect undetected")
                if new_boot:
                    (self.root/"boot").write_text("00000000-0000-0000-0000-000000000002")
                (self.root/"state").write_text("device")
                for _ in range(60):
                    if self.db.execute("select state from sessions order by started desc").fetchone()[0] in ("ATTACHED_RUNNING","RUNTIME_MONITORING"):
                        break
                    time.sleep(.1)
                else:
                    self.fail("Reconnect undetected")
                self.assertEqual(self.db.execute("select count(*) from sessions").fetchone()[0],1+new_boot)
            subprocess.run(cmd+["stop"],env=env,check=True)
            self.assertEqual(proc.wait(timeout=4),0)
            sid = self.db.execute("select id from sessions order by started").fetchone()[0]
            self.assertEqual(store.rows(self.db,sid,"sample")[1]["cpu"],50)
            self.assertEqual(store.rows(self.db,sid,"sample")[1]["processes"]["fake app"],dict(cpu=50,rss=1))
            self.assertEqual((self.root/"logcat-called").exists(),logs)
            self.assertEqual(analysis.analyze(self.db,sid)["framework_uptime_ms"]["boot_progress_start"],
                             3000 if logs else None)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
