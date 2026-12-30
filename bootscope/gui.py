import time
import html
import statistics
import zipimport
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pyqtgraph as pg
from PySide6 import QtGui as G, QtCore as C, QtWidgets as W

from . import analysis, files, store, processes


def snapshot(request, selections, comparison, cache=None):
    try:
        status = request()
    except OSError:
        status = {"state":"Recorder offline"}
    with closing(store.connect()) as db:
        db.execute("BEGIN")
        history = [(r[0],f"{r[1][:19]}  {r[2]}  {r[0][:8]}") for r in
                   db.execute("select id,started,build from sessions order by started desc")]
        ids = [x or status.get("session") or (history[0][0] if history else None) for x in selections]
        if not all(ids):
            return history,status,[],{},[]
        if cache is not None and not comparison:
            revision = db.execute("select max(seq) from records").fetchone()[0]
            key = (ids[0],revision)
            if cache.get("key")==key:
                return history,status,*cache["snapshot"]
        series = [store.rows(db,x,"sample",10000) for x in ids]
        for sid,points in zip(ids,series):
            latest = store.rows(db,sid,"process_list",1)
            if latest:
                for point in reversed(points):
                    if point["ms"]==latest[0]["ms"] and "processes" in point:
                        point["_pids"] = latest[0]["items"]
                        break
        details = analysis.compare(db,*ids,store.settings()) if comparison else analysis.analyze(db,ids[0],cache,4000 if cache is not None else -1)
        logs = store.rows(db,ids[0],"log",500)
        if cache is not None and not comparison:
            cache.update(key=None if details["logs_pending"] else key,snapshot=(series,details,logs))
        return history,status,series,details,logs


class MetricCell(W.QTableWidgetItem):
    def __lt__(self, other):
        a,b = self.data(C.Qt.DisplayRole),other.data(C.Qt.DisplayRole)
        return (-1 if a=="N/A" else a) < (-1 if b=="N/A" else b)


class Window(W.QWidget):
    def __init__(self,request,comparison=False):
        super().__init__()
        self.process_colors = {}
        self.request = request
        self.comparison = comparison
        self.setWindowTitle("BootScope  /  "+("Compare boots" if comparison else "Monitor"))
        self.resize(1080,820)
        self.pool = ThreadPoolExecutor(1)
        self.pending = None
        layout = W.QVBoxLayout(self)
        bar = W.QHBoxLayout()
        layout.addLayout(bar)
        self.choices = []
        for title in (["Before","After"] if comparison else ["Session"]):
            bar.addWidget(W.QLabel(title))
            box = W.QComboBox()
            box.setMinimumContentsLength(22)
            box.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            bar.addWidget(box,1)
            self.choices.append(box)
        self.pause = W.QCheckBox("Pause view")
        bar.addWidget(self.pause)
        if not comparison:
            self.serial = W.QLineEdit(store.settings()["serial"])
            self.serial.setPlaceholderText("ADB serial")
            bar.addWidget(self.serial)
            for label,callback in [("Start",self.start),("Stop",lambda:self.pool.submit(request,True)),
                                   ("Compare",self.open_compare)]:
                button = W.QPushButton(label)
                button.clicked.connect(callback)
                bar.addWidget(button)
            self.restart = W.QPushButton("Restart recorder")
            self.restart.clicked.connect(self.restart_recorder)
            self.restart.hide()
            bar.addWidget(self.restart)
        self.status = W.QLabel()
        self.status.setTextFormat(C.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        strip = W.QHBoxLayout()
        layout.addLayout(strip)
        self.mode = W.QComboBox()
        self.mode.addItems(["Process stacks","System totals"])
        strip.addWidget(self.mode)
        self.key = W.QLabel()
        self.key.setTextFormat(C.Qt.RichText)
        self.key.setWordWrap(True)
        self.key.setStyleSheet("background:#102338;color:#e4edf7;padding:8px;border-radius:5px")
        strip.addWidget(self.key,1)
        self.plots = []
        for title in ("CPU %","Memory MiB"):
            plot = pg.PlotWidget(background="#102338")
            plot.setLabel("left",title)
            plot.setLabel("bottom","Kernel elapsed","s")
            plot.showGrid(x=True,y=True,alpha=.2)
            plot.addLegend()
            layout.addWidget(plot,1)
            self.plots.append(plot)
        self.plots[0].setYRange(0,100)
        self.plots[1].setXLink(self.plots[0])
        tabs = W.QTabWidget()
        layout.addWidget(tabs,1)
        panel = W.QWidget()
        stack = W.QVBoxLayout(panel)
        stack.setContentsMargins(0,4,0,0)
        tools = W.QHBoxLayout()
        self.process_search = W.QLineEdit()
        self.process_search.setPlaceholderText("Filter by process or PID")
        self.process_search.textChanged.connect(self.filter_processes)
        tools.addWidget(self.process_search)
        self.process_info = W.QLabel()
        tools.addWidget(self.process_info)
        stack.addLayout(tools)
        headers = ["Process","PID","CPU %","RSS (MiB)"] + (["Run"] if comparison else [])
        self.process_table = W.QTableWidget(0,len(headers))
        table = self.process_table
        table.setHorizontalHeaderLabels(headers)
        table.horizontalHeader().setSectionResizeMode(0,W.QHeaderView.Stretch)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(24)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        table.setSortingEnabled(True)
        table.sortItems(2,C.Qt.DescendingOrder)
        stack.addWidget(table)
        tabs.addTab(panel,"Processes")
        self.table = W.QTableWidget()
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        tabs.addTab(self.table,"Comparison" if comparison else "Boot milestones")
        self.details = W.QPlainTextEdit()
        self.details.setReadOnly(True)
        tabs.addTab(self.details,"Evidence & coverage")
        panel = W.QWidget()
        stack = W.QVBoxLayout(panel)
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("Filter last 500 log lines")
        self.logs = W.QPlainTextEdit()
        self.logs.setReadOnly(True)
        stack.addWidget(self.search)
        stack.addWidget(self.logs)
        tabs.addTab(panel,"Before logs" if comparison else "Logs")
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.analysis_cache = {}
        self.timer.start(300 if not comparison else 1200)
        self.refresh()

    def restart_recorder(self):
        self.restart.setEnabled(False)
        self.choices[0].setCurrentIndex(0)
        self.restarting = self.pool.submit(self.replace_recorder)

    def replace_recorder(self):
        serial = self.request(True).get("serial","")
        for _ in range(80):
            time.sleep(.1)
            try:
                self.request()
            except OSError:
                time.sleep(.2)
                self.spawn(serial)
                return
        raise RuntimeError("Recorder did not stop. Check the service before restarting.")

    def start(self):
        self.choices[0].setCurrentIndex(0)
        self.spawn(self.serial.text())

    @staticmethod
    def spawn(serial):
        entry = [__loader__.archive] if isinstance(__loader__, zipimport.zipimporter) else ["-m", "bootscope"]
        subprocess.Popen([sys.executable,*entry,"daemon","--serial",serial],
                         start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)

    def open_compare(self):
        self.other = Window(self.request,True)
        self.other.show()

    def refresh(self):
        if getattr(self,"restarting",None):
            if not self.restarting.done():
                return
            error = self.restarting.exception()
            self.restarting = None
            self.restart.setEnabled(True)
            if error:
                W.QMessageBox.warning(self,"Restart failed",str(error))
        if self.pause.isChecked():
            return
        if self.pending:
            if not self.pending.done():
                return
            try:
                result = self.pending.result()
                view = (result[1],self.mode.currentIndex(),self.search.text(),result[0])
                if result[3] is not getattr(self,"last_data",None) or view != getattr(self,"last_view",None):
                    self.draw(*result)
                    self.last_data,self.last_view = result[3],view
            except Exception as exc:
                self.status.setText(str(exc))
        self.pending = self.pool.submit(snapshot,self.request,[b.currentData() for b in self.choices],self.comparison,self.analysis_cache)

    def update_process_list(self,series):
        probes = [next((p.get("ref") for p in reversed(points) if "processes" in p),None)
                  for points in series]
        if probes == getattr(self,"last_probes",None):
            return
        self.last_probes = probes
        rows = []
        stamps = []
        for i,points in enumerate(series):
            sample = next((p for p in reversed(points) if "processes" in p),None)
            if sample is None:
                continue
            side = ("Before" if i==0 else "After") if self.comparison else ""
            stamps.append(f'{side} {sample["ms"]/1000:.1f} s')
            items = sample.get("_pids")
            if items is None:
                items = [[None,name,row["cpu"],row["rss"]] for name,row in sample["processes"].items()]
                stamps[-1] += " (grouped)"
            for pid,name,cpu,rss in items:
                rows.append([name,pid,cpu,rss,side])
        self.process_info.setText(f'{len(rows)} entries   ·   '+ "   /   ".join(stamps) if rows else "No readable process snapshot")
        table = self.process_table
        table.setSortingEnabled(False)
        table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            for j,value in enumerate(row[:table.columnCount()]):
                cell = MetricCell() if j in (1,2,3) else W.QTableWidgetItem()
                if isinstance(value,float):
                    value = round(value,3 if j==2 else 2)
                cell.setData(C.Qt.DisplayRole,"N/A" if value is None else value)
                if j==0:
                    cell.setData(C.Qt.DecorationRole,G.QColor(self.process_colors.get(value,processes.GREY)))
                elif j<4:
                    cell.setTextAlignment(C.Qt.AlignRight | C.Qt.AlignVCenter)
                table.setItem(i,j,cell)
        table.setSortingEnabled(True)
        self.filter_processes()

    def filter_processes(self):
        query = self.process_search.text().casefold()
        table = self.process_table
        for i in range(table.rowCount()):
            text = " ".join(table.item(i,j).text() for j in (0,1))
            table.setRowHidden(i,query not in text.casefold())

    def draw_processes(self,series):
        colors,bars = processes.stacks(series)
        # Keep visible names on their previous color as live rankings change.
        carried = {name:self.process_colors[name] for name in colors if name in self.process_colors}
        unused = iter(c for c in processes.PALETTE if c not in carried.values())
        for name in colors:
            if name != processes.OTHER:
                colors[name] = carried[name] if name in carried else next(unused)
        self.process_colors = colors
        self.update_process_list(series)
        active = any(any(pair) for _,_,values in bars for pair in values.values())
        stacked = active and self.mode.currentIndex()==0
        self.plots[0].setLabel("left","Device CPU %")
        self.plots[1].setLabel("left","Process RSS MiB" if stacked else "Memory MiB")
        if not stacked:
            if self.mode.currentIndex()==1:
                self.key.setText("System totals")
                return False
            self.plots[1].setLabel("left","Process RSS MiB")
            self.key.setText(self.missing)
            return True
        times = sorted(set(t for side,t,v in bars if side==0))
        spacing = min(5,statistics.median(b-a for a,b in zip(times,times[1:]))) if len(times)>1 else 1
        width = spacing*(.38 if self.comparison else .8)
        legend = []
        for name,color in colors.items():
            if any(any(v[name]) for _,_,v in bars):
                legend.append(f'<span style="color:{color}">■</span> {html.escape(name)}')
        hint = "Before left · After right &nbsp; | &nbsp; " if self.comparison else ""
        self.key.setText(hint+" &nbsp; &nbsp; ".join(legend))
        if not any(pair[0] for _,_,values in bars for pair in values.values()):
            self.key.setText(self.key.text()+" &nbsp; · CPU pending or unavailable")
        for index,plot in enumerate(self.plots):
            bottoms = [0.]*len(bars)
            for name,color in colors.items():
                xs,ys,heights = [],[],[]
                for j,(side,t,values) in enumerate(bars):
                    h = values[name][index]
                    if not h:
                        continue
                    xs.append(t+((side-.5)*width*1.1 if self.comparison else 0))
                    ys.append(bottoms[j])
                    heights.append(h)
                    bottoms[j] += h
                if xs:
                    bar = pg.BarGraphItem(x=xs,y0=ys,height=heights,width=width,
                                          brush=color,pen=pg.mkPen("#102338",width=.6))
                    bar.setToolTip(html.escape(name))
                    plot.addItem(bar)
        return True

    def draw(self,history,status,series,data,logs):
        for i,box in enumerate(self.choices):
            old = box.currentData()
            if box.property("latest")!=(history[0][0] if history else "-"):
                box.clear()
                if not self.comparison:
                    box.addItem("Follow recorder / latest",None)
                for sid,title in history:
                    box.addItem(title,sid)
                box.setCurrentIndex(max(0,box.findData(old)) if old else int(self.comparison and i==0 and len(history)>1))
                box.setProperty("latest",history[0][0] if history else "-")
        self.status.setText("  ·  ".join(str(status.get(k)) for k in ("serial","state","error","warning") if status.get(k)))
        legacy = bool(status.get("session") and not status.get("bulk_stat"))
        if "listed_processes" in status:
            self.status.setText(self.status.text()+f'  ·  ps: {status["listed_processes"]} PIDs, {status["readable_processes"]} readable stat files')
        if data.get("logs_pending"):
            self.status.setText(self.status.text()+f'  ·  Processing {data["logs_pending"]:,} remaining log lines')
        if status.get("boot_capture"):
            self.status.setText(self.status.text()+"  ·  Boot capture (logcat enabled)")
        self.missing = "No process samples here. Select System totals for aggregate readings."
        if not self.comparison:
            self.restart.setVisible(legacy)
            if legacy:
                self.missing = "Click Restart recorder to enable faster process sampling."
            elif status.get("process_interval")==0:
                self.missing = "Process sampling disabled. Set process_interval to 5 and restart."
            elif status.get("listed_processes")==0:
                self.missing = "No PIDs returned by adb shell ps. Check device access."
            elif status.get("readable_processes")==0:
                self.missing = "ADB could not read process counters. Check device permissions."
            elif status.get("session") and self.choices[0].currentData() is None:
                self.missing = "Waiting for process counters. CPU needs two snapshots."
        if not data:
            return
        for plot in self.plots:
            plot.clear()
        for i,points in enumerate([] if self.draw_processes(series) else series):
            name = ("Before" if i==0 else "After") if self.comparison else "Device"
            for key,index in [("cpu",0),("used",1),("available",1)]:
                if self.comparison and key=="available":
                    continue
                x,y = [],[]
                for p in points:
                    if p["since"] is None:
                        x.append(p["ms"]/1000)
                        y.append(float("nan"))
                    x.append(p["ms"]/1000)
                    y.append(p[key] if p[key] is not None else float("nan"))
                color = "#b399ff" if key=="available" else ["#54d8cc","#ffb35e"][i]
                self.plots[index].plot(x,y,connect="finite",pen=pg.mkPen(color,width=2),name=name+" "+key)
        if self.comparison:
            headers = files.HEAD
            rows = [[k,*v] for k,v in data["metrics"].items()]
        else:
            headers = ["Framework uptime / interval","ms","Log references"]
            rows = [[k,v,str(data["evidence"].get(k,[])[:10])] for k,v in
                    (data["framework_uptime_ms"]|data["intervals_ms"]).items()]
            rows.insert(0,["Completion upper bound (elapsed)",data["completion_upper_ms"],"sys.boot_completed"])
            if series[0]:
                p = series[0][-1]
                self.status.setText(self.status.text()+f'   ·   {p["ms"]/1000:.1f} s   ·   CPU {files.fmt(p["cpu"])}%   ·   '
                                    f'Used {files.fmt(p["used"])} MiB   ·   Available {files.fmt(p["available"])} MiB')
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(rows))
        for i,row in enumerate(rows):
            for j,value in enumerate(row):
                self.table.setItem(i,j,W.QTableWidgetItem(files.fmt(value)))
        self.table.resizeColumnsToContents()
        self.details.setPlainText(json.dumps(data,indent=2)[:100000])
        self.logs.setPlainText("\n".join(f'{r["ref"]} {r["raw"]}' for r in logs if self.search.text().lower() in r["raw"].lower()))

    def closeEvent(self,event):
        self.timer.stop()
        self.pool.shutdown(wait=False)
        event.accept()


def launch(request):
    app = W.QApplication([])
    window = Window(request)
    window.show()
    app.exec()
