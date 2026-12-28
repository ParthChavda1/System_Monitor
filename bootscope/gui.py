import zipimport
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pyqtgraph as pg
from PySide6 import QtCore as C, QtWidgets as W

from . import analysis, files, store


def snapshot(request, selections, comparison):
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
        series = [store.rows(db,x,"sample",10000) for x in ids]
        details = analysis.compare(db,*ids,store.settings()) if comparison else analysis.analyze(db,ids[0])
        logs = store.rows(db,ids[0],"log",500)
        return history,status,series,details,logs


class Window(W.QWidget):
    def __init__(self,request,comparison=False):
        super().__init__()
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
        self.status = W.QLabel()
        self.status.setTextFormat(C.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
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
        self.timer.start(1200)
        self.refresh()

    def start(self):
        entry = [__loader__.archive] if isinstance(__loader__, zipimport.zipimporter) else ["-m", "bootscope"]
        subprocess.Popen([sys.executable,*entry,"daemon","--serial",self.serial.text()],
                         start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)

    def open_compare(self):
        self.other = Window(self.request,True)
        self.other.show()

    def refresh(self):
        if self.pause.isChecked():
            return
        if self.pending:
            if not self.pending.done():
                return
            try:
                self.draw(*self.pending.result())
            except Exception as exc:
                self.status.setText(str(exc))
        self.pending = self.pool.submit(snapshot,self.request,[b.currentData() for b in self.choices],self.comparison)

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
        self.status.setText(json.dumps(status))
        if not data:
            return
        for plot in self.plots:
            plot.clear()
        for i,points in enumerate(series):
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
                self.status.setText(self.status.text()+"\nLast sample  "+"   ".join(f"{k} {files.fmt(p[k])}" for k in
                                    ("ms","cpu","iowait","used","available","free","cached","swap")))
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
