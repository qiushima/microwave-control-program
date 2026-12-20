import json
import time
from pathlib import Path

from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from acquisition.worker import Job
from gui.connection import Connections
from gui.analyzer import Analyzer
from gui.generator import Generator
from gui.frequency_scan import FrequencyScan
from gui.controls import box, button, number, scroll
from gui.plots import Trace
from gui.icons import icon
from gui.editor import label as text_label
from gui.scans import Mapping
from storage.data_manager import ROOT, now

CONFIG = ROOT.parent / "config" / "settings.json"


class MainWindow(W.QMainWindow):
    now = staticmethod(now)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Microwave Spectroscopy Control")
        self.resize(1470, 910)
        self.setStyleSheet(Path(__file__).with_name("theme.qss").read_text())
        self.jobs = {}
        self.console = W.QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(500)
        self.console.setObjectName("console")
        self.console.setMaximumHeight(240)
        self.tabs = W.QTabWidget()
        self.tabs.setObjectName("nav")
        self.tabs.setUsesScrollButtons(True)
        self.config = {}
        self.sample_fields = {}
        self.settings = self.settings_panel()
        self.conn = Connections(self)
        self.tabs.addTab(self.conn, "Instrument Connection")
        self.analyzer = Analyzer(self.conn)
        self.tabs.addTab(self.analyzer, "Spectrum Analyzer")
        self.generator = Generator(self.conn)
        self.tabs.addTab(self.generator, "Microwave Generator")
        for key in ("max_dbm", "input_limit_dbm", "gain_db", "loss_db"):
            self.config[key].valueChanged.connect(self.generator.invalidate)
        self.scan2d = FrequencyScan(self)
        self.tabs.addTab(self.scan2d, "2D Frequency Scan")
        self.mapping = Mapping()
        self.tabs.addTab(self.mapping, "Snapshot Map")
        self.analysis = Trace(self.log)
        self.tabs.addTab(
            box(
                box(
                    button("Open HDF5", self.analysis.load),
                    button("Use last 8565E trace", self.copy_trace),
                    None,
                    "Cyan  Raw / processed     Gray  Raw     Amber  Reference     Green  Fit",
                ),
                self.analysis,
                vertical=True,
            ),
            "Data Analysis",
        )
        self.tabs.addTab(self.settings, "Settings")
        for i, name in enumerate(("bench", "spectrum", "source", "scan", "map", "analysis", "settings")):
            self.tabs.setTabIcon(i, icon(name, 18))
        self.tabs.setIconSize(C.QSize(18,18))
        self.mode = W.QLabel()
        self.mode.setObjectName("mode")
        self.state = W.QLabel()
        emergency = button("Emergency RF OFF", self.emergency)
        emergency.setObjectName("stopRF")
        emergency.setToolTip("Requests RF OFF on connected 83650B generators only. Verify locally.")
        self.state.setObjectName("notice")
        self.state.setWordWrap(True)
        self.state.setAlignment(C.Qt.AlignRight | C.Qt.AlignVCenter)
        self.setWindowIcon(icon("scope", 44, tile=True))
        logo = W.QLabel()
        logo.setPixmap(self.windowIcon().pixmap(35,35))
        top = box(logo, text_label("Microwave Spectroscopy", "brand"), self.mode, None, self.state, emergency)
        top.layout().setSpacing(14)
        top.layout().setStretch(4, 1)
        top.layout().setStretch(3, 0)
        bottom = self.console
        split = W.QSplitter(C.Qt.Vertical)
        split.addWidget(self.tabs)
        split.addWidget(bottom)
        # A single log line leaves the scan controls visible on short displays.
        self.console.setMinimumHeight(34)
        self.main_split = split
        self.initial_layout = True
        split.setSizes([750, 76])
        split.setCollapsible(0, False)
        split.setStretchFactor(0, 1)
        layout = W.QVBoxLayout()
        layout.setContentsMargins(16, 11, 16, 10)
        layout.setSpacing(10)
        layout.addWidget(top)
        layout.addWidget(split)
        center = W.QWidget()
        center.setLayout(layout)
        self.setCentralWidget(center)
        self.tabs.currentChanged.connect(self.refresh)
        self.refresh()
        self.log("Offline startup • No VISA queries sent. RF status unknown.")

    def showEvent(self, event):
        super().showEvent(event)
        if self.initial_layout:
            self.initial_layout = False
            available = self.screen().availableGeometry().height()
            if min(self.height(), available-30) < 710:
                self.main_split.setSizes([750, 34])

    def refresh(self, *_):
        self.conn.sync()
        self.analyzer.sync()
        self.generator.sync()
        self.scan2d.sync()
        count = len(self.conn.sessions)
        if count:
            mode = f"VISA   /   {count} CONNECTED"
        elif self.conn.idle_confirmed.isChecked():
            mode = "VISA   /   NO CONNECTION"
        else:
            mode = "OFFLINE"
        self.mode.setText(mode)
        self.update_rf()

    def update_rf(self):
        states = []
        for s in self.conn.sessions.values():
            if s.profile == "83650B":
                if self.scan2d.active and self.scan2d.active.source is s:
                    states.append(f"2D scan   •   {s.address}    RF {self.scan2d.rf}")
                    continue
                rf = "PENDING" if s.address in self.conn.busy else self.generator.last.get(s, ({"rf":"UNKNOWN"},))[0]["rf"]
                states.append(f"{s.address}    RF {rf} (last read)")
        text = "    /    ".join(states)
        self.state.setText(text or "RF unknown")
        self.state.setStyleSheet("color:#ff939a;font-weight:600" if "RF ON" in text else "")

    def copy_trace(self):
        if self.conn.trace.data is None:
            return self.log("No analyzer snapshot available.")
        self.analysis.freeze.setChecked(False)
        self.analysis.put(self.conn.trace.data)

    def emergency(self):
        self.analyzer.stop()
        self.conn.shutdown()

    def log(self, msg):
        self.console.appendPlainText(time.strftime("%H:%M:%S") + "    " + str(msg))

    def settings_panel(self):
        config = json.loads(CONFIG.read_text())
        a = W.QGroupBox("Signal path and communication")
        b = W.QGroupBox("Measurement metadata")
        left = W.QFormLayout(a)
        right = W.QFormLayout(b)
        for k, label in [
            ("max_dbm", "Maximum source (dBm)"),
            ("gain_db", "Amplifier gain (dB)"),
            ("loss_db", "Path loss (dB)"),
            ("input_limit_dbm", "Maximum input (dBm)"),
            ("enbw_factor", "ENBW / RBW"),
            ("timeout_ms", "VISA timeout (ms)"),
            ("backend", "VISA backend"),
        ]:
            v = config[k]
            w = (
                W.QLineEdit(v)
                if k == "backend"
                else number(v, 250, 120000, 0)
                if k == "timeout_ms"
                else number(
                    v,
                    0.01
                    if k == "enbw_factor"
                    else 0
                    if k in ("gain_db", "loss_db")
                    else -150,
                    200,
                    3,
                )
            )
            self.config[k] = w
            left.addRow(label, w)
        left.addRow(button("Save defaults", self.save_config))
        for label in ("Sample", "Experiment", "Temperature (K)", "Field (T)", "Notes"):
            w = W.QLineEdit()
            self.sample_fields[label] = w
            right.addRow(label, w)
        note = W.QLabel(
            "RF ON checks the programmed source level plus gain minus loss against the input limit. "
            "Verify all values for the real path. Defaults are assumptions. Backend and timeout changes "
            "apply on reconnect. Saving changes only this project’s settings."
        )
        note.setWordWrap(True)
        return scroll(box(box(a, b), note, None, vertical=True))

    def sample(self):
        return {k: w.text() for k, w in self.sample_fields.items()}

    def limits(self):
        return {
            k: w.text() if k == "backend" else w.value() for k, w in self.config.items()
        }

    def save_config(self):
        try:
            tmp = CONFIG.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.limits(), indent=2))
            tmp.replace(CONFIG)
            self.log("Settings saved")
        except Exception as e:
            self.log(e)

    def background(self, fn, done, error=None):
        job = Job(fn)
        self.jobs[job] = (done, error or self.log)
        job.result.connect(self.job_result, C.Qt.QueuedConnection)
        job.error.connect(self.job_error, C.Qt.QueuedConnection)
        job.finished.connect(self.job_finished, C.Qt.QueuedConnection)
        job.start()

    @C.Slot(object)
    def job_result(self, value):
        try:
            self.jobs[self.sender()][0](value)
        except Exception as e:
            self.log(e)

    @C.Slot(str)
    def job_error(self, msg):
        self.jobs[self.sender()][1](msg)

    @C.Slot()
    def job_finished(self):
        j = self.sender()
        self.jobs.pop(j, None)
        j.deleteLater()

    def closeEvent(self, event):
        self.analyzer.stop()
        self.scan2d.halt()
        for s in self.conn.sessions.values():
            s.cancel_on.set()
        if self.jobs:
            event.ignore()
            C.QTimer.singleShot(200, self.close)
            return
        if self.conn.sessions:
            for s in list(self.conn.sessions.values()):
                self.conn.call(s, "close")
            event.ignore()
            C.QTimer.singleShot(200, self.close)
            return
        event.accept()
