import sys
from threading import Event
from time import monotonic
from pathlib import Path
from instrument import average, set_max_points, source_power
from concurrent.futures import ThreadPoolExecutor
from PySide6 import QtWidgets as W, QtCore as C
import pyqtgraph as pg
from instrument import ADDRESS, PARAMETERS, read_vna, export, configure, validate


HERE = Path(__file__).resolve().parent
DEFAULT_FOLDER = Path.home() / "Documents"


class Viewer(W.QWidget):
    def __init__(self):
        super().__init__()
        self.settings = C.QSettings(str(HERE / "viewer.ini"), C.QSettings.IniFormat)
        self.setWindowTitle("VNA | Anritsu 37369D")
        self.resize(1040, 735)
        self.pool = ThreadPoolExecutor(1)
        self.job = self.trace = None
        self.poll = C.QTimer(self, interval=75)
        self.poll.timeout.connect(self.finish)
        self.repeat = C.QTimer(self, singleShot=True, interval=2000)
        self.repeat.timeout.connect(self.capture)
        self.setStyleSheet("""
            QWidget { background:#101b2b; color:#e4ecf6; font: 10pt 'Segoe UI' }
            QLabel#title { font: 600 19pt 'Segoe UI' }
            QLabel#muted { color:#a9bfd7 }
            QPushButton,QComboBox,QLineEdit { background:#223754; border:1px solid #375371;
                padding:8px 16px; border-radius:5px }
            QPushButton:hover { background:#304e71 }
            QPushButton#read:enabled { background:#54ddc5; color:#082331; font-weight:bold }
            QPushButton:disabled,QComboBox:disabled { color:#8193a9 }
        """)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(13)
        title = W.QLabel("Anritsu 37369D   /   Vector network analyzer")
        title.setObjectName("title")
        layout.addWidget(title)
        self.device = W.QLabel(ADDRESS + "    •    Offline")
        self.device.setObjectName("muted")
        layout.addWidget(self.device)
        sweep = W.QHBoxLayout()
        layout.addLayout(sweep)
        self.fields = []
        for label, default in (("Start (GHz)", "0.04"), ("Stop (GHz)", "40")):
            sweep.addWidget(W.QLabel(label))
            field = W.QLineEdit(default)
            field.setMaximumWidth(155)
            sweep.addWidget(field)
            self.fields.append(field)
        sweep.addWidget(W.QLabel("40 MHz – 40 GHz"))
        sweep.addStretch()
        self.fetch = W.QPushButton("Read range")
        self.fetch.clicked.connect(lambda: self.start(None, "fetch"))
        self.apply = W.QPushButton("Apply range")
        self.apply.clicked.connect(self.set_range)
        sweep.addWidget(self.fetch)
        sweep.addWidget(self.apply)
        power = W.QHBoxLayout()
        layout.addLayout(power)
        self.power = W.QLineEdit()
        self.power.setMaximumWidth(120)
        self.power.setPlaceholderText("Relative")
        self.power_info = W.QLabel("Read power to check the source and port 1")
        self.read_power = W.QPushButton("Read power")
        self.read_power.clicked.connect(lambda: self.start(None, "power"))
        self.apply_power = W.QPushButton("Apply power")
        self.apply_power.clicked.connect(self.set_power)
        for item in (W.QLabel("Source level (dB)"), self.power, self.power_info):
            power.addWidget(item)
        power.addStretch()
        power.addWidget(self.read_power)
        power.addWidget(self.apply_power)
        bar = W.QHBoxLayout()
        layout.addLayout(bar)
        self.detect = W.QPushButton("Detect VNA")
        self.detect.clicked.connect(lambda: self.start(None))
        self.param = W.QComboBox()
        self.param.addItems(PARAMETERS)
        self.read = W.QPushButton("Read trace")
        self.read.setObjectName("read")
        self.read.clicked.connect(self.capture)
        self.live = W.QCheckBox("Repeat every 2 s")
        self.live.toggled.connect(self.toggle)
        self.save = W.QPushButton("Export CSV")
        self.save.clicked.connect(self.save_csv)
        self.save.setEnabled(False)
        for item in (self.detect, self.param, self.read, self.live):
            bar.addWidget(item)
        bar.addStretch()
        self.maximum = W.QPushButton("Set max points (1601)")
        self.maximum.setToolTip("Restarts the sweep if the point count changes")
        self.maximum.clicked.connect(lambda: self.start(None, "maximum"))
        bar.addWidget(self.maximum)
        fit = W.QPushButton('Fit plots')
        fit.clicked.connect(self.fit_plots)
        bar.addWidget(fit)
        bar.addWidget(self.save)
        avg = W.QHBoxLayout()
        layout.addLayout(avg)
        self.mode = W.QComboBox()
        self.mode.addItems(["Sweep count", "Duration (s)"])
        self.target = W.QSpinBox()
        self.target.setRange(1, 100000)
        self.target.setValue(10)
        self.delay = W.QDoubleSpinBox()
        self.delay.setRange(0, 3600)
        self.delay.setSingleStep(0.1)
        self.run = W.QPushButton("Start average")
        self.run.clicked.connect(lambda: self.start(self.param.currentText(), "average"))
        self.cancel = Event()
        self.stop = W.QPushButton("Stop")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(lambda: self.cancel.set())
        for item in (W.QLabel("Average by"), self.mode, self.target,
                     W.QLabel("Delay between sweeps (s)"), self.delay, self.run, self.stop):
            avg.addWidget(item)
        self.summary = W.QLabel("No trace yet. Select Read trace to identify the VNA and fetch data.")
        layout.addWidget(self.summary)
        self.plots = []
        self.lines = []
        for label, unit, color in (("Magnitude", "dB", "#54ddc5"), ("Phase", "°", "#ffbd70")):
            plot = pg.PlotWidget(background="#0a1321")
            plot.showGrid(x=True, y=True, alpha=0.23)
            plot.setLabel("left", label, units=unit)
            plot.getAxis("left").setWidth(85)
            plot.setMenuEnabled(False)
            plot.hideButtons()
            self.lines.append(plot.plot(pen=pg.mkPen(color, width=1.6)))
            self.plots.append(plot)
            layout.addWidget(plot, 1)
        self.plots[1].setXLink(self.plots[0])
        self.plots[1].setLabel("bottom", "Frequency (GHz)")
        self.status = W.QLabel("Start average triggers new sweeps. Select the parameter on the VNA and pause other instrument software first.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        footer = W.QLabel("Scroll to zoom   /   Drag to pan     •     Reads the current buffer without triggering a sweep.")
        footer.setObjectName("muted")
        layout.addWidget(footer)

    def fit_plots(self):
        for plot in self.plots:
            plot.enableAutoRange()

    def toggle(self, checked):
        if checked:
            self.capture()
        else:
            self.repeat.stop()

    def capture(self):
        self.start(self.param.currentText())

    def set_power(self):
        try:
            target = float(self.power.text())
            if not -20 <= target <= 0 or round(target, 2) != target:
                raise ValueError
        except ValueError:
            self.status.setText("Enter a relative level from −20 to 0 dB with up to two decimal places.")
            return
        self.start(target, "set_power")

    def set_range(self):
        try:
            bounds = tuple(float(field.text()) for field in self.fields)
            validate(*bounds)
        except ValueError:
            self.status.setText("Enter frequencies in GHz with 0.04 ≤ start < stop ≤ 40.")
            return
        self.start(bounds, "apply")

    def start(self, parameter, action="read"):
        if self.job is not None:
            return
        self.repeat.stop()
        self.action = action
        if action != "read":
            self.live.setChecked(False)
        if action in ("apply", "maximum", "set_power"):
            self.trace = None
            self.save.setEnabled(False)
            for line in self.lines:
                line.clear()
            self.fit_plots()
            self.summary.setText("Read a new trace after the sweep completes.")
        self.status.setText("Applying sweep range…" if action == "apply" else "Reading VNA…")
        self.controls = (self.detect, self.param, self.read, self.fetch, self.apply,
                         self.power, self.read_power, self.apply_power,
                         self.maximum, self.run, self.mode, self.target, self.delay, *self.fields)
        self.live.setEnabled(action == "read")
        for widget in self.controls:
            widget.setEnabled(False)
        if action in ("power", "set_power"):
            self.power_info.setText("Checking power…")
            self.job = self.pool.submit(source_power, parameter)
        elif action == "maximum":
            self.status.setText("Setting and checking 1601 points…")
            self.job = self.pool.submit(set_max_points)
        elif action == "average":
            self.cancel.clear()
            self.stop.setEnabled(True)
            self.started = monotonic()
            self.completed = 0
            count = self.target.value() if self.mode.currentIndex() == 0 else 0
            seconds = 0 if count else self.target.value()
            self.goal = f"{count} sweeps" if count else f"{seconds} s"
            self.job = self.pool.submit(average, parameter, count, seconds, self.delay.value(),
                                        self.cancel, self.progress)
        else:
            self.job = self.pool.submit(read_vna if action == "read" else configure, parameter)
        self.poll.start()

    def progress(self, n, elapsed):
        self.completed = n

    def finish(self):
        if not self.job.done():
            if self.action == "average":
                state = "Stopping after current operation" if self.cancel.is_set() else "Averaging"
                self.status.setText(f"{state}   •   {self.completed} complete   •   "
                                    f"{monotonic()-self.started:.1f} s elapsed   •   Target {self.goal}")
            return
        self.stop.setEnabled(False)
        self.poll.stop()
        job, self.job = self.job, None
        self.live.setEnabled(True)
        for widget in self.controls:
            widget.setEnabled(True)
        try:
            identity, trace = job.result()
            self.device.setText(f"{ADDRESS}    •    {identity}")
            if self.action in ("power", "set_power"):
                level, port, low, reset = trace
                self.power.setText(f"{level:g}")
                self.power_info.setText(f"Last read {level:g} dB   •   Port 1 ≈ {port:g} dBm   •   Range {low:g} to {reset:g} dB")
                self.status.setText("Source verified. Wait for a full sweep before reading a trace."
                                    if self.action == "set_power" else "Power read. Only Apply power changes the source level.")
                return
            if self.action == "maximum":
                self.status.setText(f"Verified 1601 points at {trace[0]:.11g} – {trace[1]:.11g} GHz. Wait for a complete sweep, then read the trace.")
                return
            if self.action in ("apply", "fetch"):
                for field, value in zip(self.fields, trace):
                    field.setText(f"{value:.11g}")
                self.status.setText(f"VNA range verified at {trace[0]:.11g} – {trace[1]:.11g} GHz. Wait for a complete sweep, then select Read trace.")
                return
            if self.action == "average" and trace is None:
                self.status.setText("Stopped. No new average saved. Any displayed trace is from an earlier read.")
                return
            if trace is not None:
                name, stamp, correction, data, *stats = trace
                if stats:
                    name += f" mean of {stats[0]} sweeps ({stats[1]:g} s)"
                x = data[:, 0] / 1e9
                for line, y in zip(self.lines, data[:, 3:].T):
                    line.setData(x, y)
                self.summary.setText(
                    f"{name}     |     {x.min():.11g} – {x.max():.11g} GHz     |     {len(x)} points"
                    f"     |     Error correction {correction.lower()}     |     Read {stamp:%H:%M:%S}")
                self.trace = identity, trace
                self.save.setEnabled(True)
                self.status.setText("Average complete. Export CSV saves the complex mean and sweep count." if stats
                                    else "Trace read. Verify the selected parameter is being measured on the VNA.")
            else:
                self.status.setText("VNA detected. Session closed.")
            if self.live.isChecked():
                self.repeat.start()
        except Exception as error:
            self.live.setChecked(False)
            if self.action in ("power", "set_power"):
                self.power_info.setText("Power unverified")
                self.status.setText(f"{error} Check the front panel and use Read power.")
                return
            if self.action == "maximum":
                self.status.setText(f"Maximum point count not verified. {error}")
                return
            if self.action == "average":
                self.status.setText(f"Average failed. {error} Check the VNA sweep state. Any displayed trace is older.")
                return
            if self.action == "apply":
                self.status.setText(f"Range not verified. {error} Settings may have partially changed. Use Read range.")
                return
            self.device.setText(ADDRESS + "    •    Read failed")
            self.status.setText(f"{error}   Check the cable and VISA access. Any displayed trace is from an earlier read.")

    def save_csv(self):
        identity, trace = self.trace
        name, stamp = trace[:2]
        folder = Path(self.settings.value("last_folder", str(DEFAULT_FOLDER)))
        if not folder.is_dir():
            folder = DEFAULT_FOLDER if DEFAULT_FOLDER.is_dir() else HERE
        path, _ = W.QFileDialog.getSaveFileName(
            self, "Export displayed trace", str(folder / f"{name}_{stamp:%Y%m%d_%H%M%S}.csv"), "CSV (*.csv)")
        if path:
            try:
                export(path, identity, trace)
                self.settings.setValue("last_folder", str(Path(path).resolve().parent))
                self.settings.sync()
                self.status.setText("Saved " + path)
                if self.settings.status() != C.QSettings.NoError:
                    self.status.setText("CSV saved, but the folder preference could not be stored.")
            except OSError as error:
                W.QMessageBox.warning(self, "Export failed", str(error))

    def closeEvent(self, event):
        self.cancel.set()
        self.repeat.stop()
        self.poll.stop()
        self.pool.shutdown(wait=False)
        event.accept()


if __name__ == "__main__":
    app = W.QApplication(sys.argv)
    window = Viewer()
    window.show()
    sys.exit(app.exec())


