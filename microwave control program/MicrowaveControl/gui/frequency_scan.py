"""Dedicated, operator-confirmed generator × analyzer scan."""
from pathlib import Path
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from acquisition.frequency_grid import INTERVALS, MAX_SEGMENTS
from acquisition.frequency_scan import FrequencyPlan, FrequencyRun
from drivers import agilent_8565e as sa
from gui.controls import CompactSpin, box, button, combo, number, scroll
from gui.editor import card, engineering, label, split_controls
from gui.frequency_map import FrequencyMap
from storage.data_manager import ROOT, folder
from storage.frequency_map import load_map


def field(value, suffix, decimals=9):
    spin = CompactSpin()
    spin.setDecimals(decimals)
    spin.setRange(0, 1e6)
    spin.setSingleStep(0.1 if suffix == "GHz" else 1)
    spin.setSuffix(" " + suffix)
    spin.setValue(value)
    spin.setKeyboardTracking(False)
    spin.setMinimumWidth(108)
    spin.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    return spin


def bandwidth(values):
    w = W.QComboBox()
    w.addItem("Auto", "AUTO")
    for v in sorted(values):
        w.addItem(engineering(v), v)
    w.setCurrentIndex(w.findData(1000000))
    return w


def compact_hz(value):
    amount, unit = engineering(value).split()
    return f"{float(amount):.7g} {unit}"


def controls(title, badge, rows, footer=None):
    content = W.QWidget()
    grid = W.QGridLayout(content)
    grid.setContentsMargins(0,0,0,0)
    grid.setVerticalSpacing(4)
    for i, row in enumerate(rows):
        for j, (caption, widget) in enumerate(row):
            grid.addWidget(label(caption,"caption"),i,2*j)
            grid.addWidget(widget,i,2*j+1)
            grid.setColumnStretch(2*j+1,1)
    group = card(box(label(title,"scanHeading"), None, badge), content)
    group.layout().setContentsMargins(11,6,11,6)
    group.layout().setSpacing(5)
    if footer:
        group.layout().addWidget(footer)
    return group


class FrequencyScan(W.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main, self.conn = main, main.conn
        self.active = None
        self.output = ROOT
        self.directory = None
        self.rf = "UNKNOWN"
        self.identity = None
        self.reading = False
        self.off_busy = False
        self.outcome = None
        self.devices = label("", "hint", True)
        self.read = button("Read both", self.read_both)
        self.load = button("Open map", self.open_map)
        self.browse = button("Save to…", self.choose_directory)
        self.open_dir = button("Open folder", self.open_directory)
        self.open_dir.setEnabled(False)
        self.first, self.last = field(6,"GHz"), field(7,"GHz")
        self.step, self.settle = field(100,"MHz",6), field(250,"ms",3)
        self.low, self.high = field(5,"GHz"), field(7,"GHz")
        self.segments = number(1, 1, MAX_SEGMENTS, 0)
        self.segments.setToolTip("One sweep per segment. Each adds 600 intervals. Shared endpoints count once.")
        self.spacing = label("—", "stepSize")
        self.spacing.setAlignment(C.Qt.AlignCenter)
        self.spacing.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.drives = label("", "reading")
        self.bins = label("", "reading")
        self.details = button("View steps", self.show_steps)
        self.details.setToolTip("Review each frequency window and the number of sweeps. No instrument access.")
        self.rbw, self.vbw = bandwidth(sa.RBW), bandwidth(sa.VBW)
        self.duration = field(100,"ms",3)
        self.auto = W.QCheckBox("Auto")
        self.auto.setChecked(True)
        self.duration.setEnabled(False)
        self.auto.toggled.connect(self.duration.setDisabled)
        self.channel = combo(["A","B"])
        self.settle.setToolTip("Delay after RF turns on, repeated for every analyzer segment.")
        self.step.setToolTip("Program one CW frequency per row, including both endpoints.")
        self.duration.setMinimumWidth(86)
        self.channel.setFixedWidth(60)
        timing = box("Sweep",self.auto,self.duration,"Trace",self.channel)
        timing.layout().setStretch(2,1)
        source = controls("Y    Generator", self.drives, [
            (("Start",self.first),("Stop",self.last)),
            (("Step",self.step),("Settle",self.settle))])
        analyzer = controls("X    Analyzer", self.bins, [
            (("Start",self.low),("Stop",self.high)),
            (("Segments",self.segments),("Step size",self.spacing)),
            (("RBW",self.rbw),("VBW",self.vbw))],
            timing)
        self.summary = label("", "reading", True)
        self.path = label("", "hint", True)
        self.check = W.QCheckBox("I verified the RF path and limits across the full scan.")
        self.check.toggled.connect(self.check_start)
        form = box(source,analyzer,None,vertical=True)
        form.setObjectName("scanForm")
        self.form = scroll(form)
        self.start = button("Start 2D Scan", self.confirm)
        self.start.setObjectName("run")
        self.pause = button("Pause", self.toggle_pause)
        self.stop = button("Stop", self.halt)
        self.stop.setObjectName("stopRF")
        self.graph = FrequencyMap()
        self.preview_plan = None
        self.status = label("CSV + HDF5", "notice", True)
        self.status.setMinimumWidth(175)
        self.progress = W.QProgressBar()
        self.progress.setRange(0,100)
        self.progress.setValue(0)
        self.progress.hide()
        self.progress.setFixedHeight(18)
        self.destination = label("", "hint")
        self.destination.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.show_directory(self.output)
        summary_bar = box(self.summary,self.details)
        summary_bar.layout().setStretch(0,1)
        left = box(self.form, summary_bar, self.path, self.check,
                   box(self.start,self.pause,self.stop), vertical=True)
        left.layout().setSpacing(4)
        left.layout().setStretch(0,1)
        layout = W.QVBoxLayout(self)
        layout.setSpacing(5)
        layout.setContentsMargins(8,6,8,4)
        header = box(label("2D Frequency Scan","model"),self.read,self.devices,self.load)
        header.layout().setStretch(2,1)
        layout.addWidget(header)
        layout.addWidget(split_controls(left,self.graph,440),1)
        layout.addWidget(self.progress)
        bottom = box(self.status,self.destination,self.browse,self.open_dir)
        bottom.layout().setStretch(1,1)
        layout.addWidget(bottom)
        for w in (self.first,self.last,self.step,self.low,self.high,self.duration,self.settle,self.segments):
            w.setKeyboardTracking(True)
            w.valueChanged.connect(self.changed)
        for w in (self.channel,self.rbw,self.vbw):
            w.currentIndexChanged.connect(self.changed)
        self.auto.toggled.connect(self.changed)
        for k in ("max_dbm","gain_db","loss_db","input_limit_dbm","enbw_factor"):
            main.config[k].valueChanged.connect(self.changed)
        main.analyzer.fields.edited.connect(self.changed)
        main.generator.fields.edited.connect(self.changed)
        main.generator.target.currentIndexChanged.connect(self.changed)
        main.analyzer.target.currentIndexChanged.connect(self.changed)
        self.sync()

    def show_directory(self, path):
        self.destination.setText("  •  " + str(path))
        self.destination.setToolTip(str(path))

    def choose_directory(self):
        target = W.QFileDialog.getExistingDirectory(self,"Parent folder for new scans",str(self.output))
        if target:
            self.output = Path(target)
            self.show_directory(self.output)
            self.check.setChecked(False)

    def open_directory(self):
        if self.directory:
            G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(self.directory)))

    def open_map(self):
        name, _ = W.QFileDialog.getOpenFileName(self, "Open a saved frequency map",
                                               str(self.output),"HDF5 map (map.h5 *.h5)")
        if not name:
            return
        try:
            x, y, z, status = load_map(name)
            self.graph.prepare(x,y,z)
            self.preview_plan = None
        except Exception as exc:
            self.status.setText("Could not open map • " + str(exc))
            return
        self.directory = Path(name).parent
        self.show_directory(self.directory)
        self.open_dir.setEnabled(True)
        self.status.setText(f"Saved map • {status} • X step {compact_hz((x[-1]-x[0])/(len(x)-1))}"
                            f" • Y step {compact_hz(y[1]-y[0])}")
        self.status.setToolTip(f"Analyzer step {engineering((x[-1]-x[0])/(len(x)-1))}   •   "
                               f"Generator step {engineering(y[1]-y[0])}")
        self.progress.setFormat("%v / %m spectra")
        self.progress.setRange(0,len(y))
        self.progress.setValue(len(z))
        self.progress.show()
        self.check.setChecked(False)

    def sessions(self):
        return self.main.generator.selected(), self.main.analyzer.session

    def plan(self):
        return FrequencyPlan(self.first.value()*1e9,self.last.value()*1e9,self.step.value()*1e6,
                             self.low.value()*1e9,self.high.value()*1e9,self.rbw.currentData(),
                             self.vbw.currentData(),"AUTO" if self.auto.isChecked() else self.duration.value()/1000,
                             self.settle.value()/1000,self.channel.currentText(),self.segments.value())

    def show_steps(self):
        plan = self.plan()
        try:
            carriers = plan.frequencies()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        grid = plan.grid
        dialog = W.QDialog(self)
        dialog.setWindowTitle("2D scan plan")
        dialog.resize(790, 550)
        layout = W.QVBoxLayout(dialog)
        layout.addWidget(label(f"{len(carriers):,} rows × {grid.points:,} points    •    "
                               f"{len(carriers)*grid.segments:,} sweeps", "model"))
        layout.addWidget(label(f"Generator    {engineering(carriers[0])} to {engineering(carriers[-1])}"
                               f"    •    {engineering(plan.step)} per row", "reading"))
        layout.addWidget(label(f"Analyzer    {INTERVALS} intervals × {grid.segments} segments + 1 endpoint"
                               f"    •    {engineering(grid.spacing)} nominal step", "reading"))
        table = W.QTableWidget(grid.segments, 5)
        table.setHorizontalHeaderLabels(["Segment", "Start (GHz)", "Stop (GHz)", "Span", "Point spacing"])
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(26)
        table.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(0,W.QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(4,W.QHeaderView.ResizeToContents)
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        for i in range(grid.segments):
            lo, hi = grid.bounds(i)
            values = [str(i+1),f"{lo/1e9:.9f}",f"{hi/1e9:.9f}",compact_hz(hi-lo),f"{(hi-lo)/INTERVALS:,.6f} Hz"]
            for j,v in enumerate(values):
                item = W.QTableWidgetItem(v)
                item.setToolTip(v)
                item.setTextAlignment(C.Qt.AlignCenter)
                table.setItem(i,j,item)
        layout.addWidget(table)
        total = len(carriers)*grid.segments
        timing = (f"{total*plan.settle:g} s settling plus automatic sweep time" if plan.duration=="AUTO"
                  else f"{total*(plan.settle+plan.duration):g} s of settling and sweeping")
        layout.addWidget(label(f"{timing}. Instrument setup, transfers and saving add time.", "hint", True))
        layout.addWidget(label("Each segment uses a separate RF cycle. Shared edges use the first reading. "
                               "Point spacing sets the frequency grid. RBW controls filter bandwidth.", "hint", True))
        layout.addWidget(box(None,button("Close",dialog.accept)))
        dialog.exec()
        dialog.deleteLater()

    def changed(self, *_):
        self.check.setChecked(False)
        self.sync()

    def check_start(self, *_):
        self.start.setEnabled(self.active is None and self.check.isEnabled() and self.check.isChecked())

    def ready(self):
        g, a = self.sessions()
        return (g is not None and a is not None and self.conn.idle_confirmed.isChecked()
                and not self.conn.busy and not self.main.analyzer.running and not self.conn.scanning
                and self.conn.sessions.get(g.address) is g and self.conn.sessions.get(a.address) is a)

    def read_both(self):
        if self.ready() and self.conn.available():
            if self.main.generator.fields.changes() or self.main.analyzer.changes():
                self.status.setText("Apply or discard pending instrument edits before reading both.")
                return
            g, a = self.sessions()
            self.check.setChecked(False)
            self.status.setText("Reading instruments…")
            self.reading = True
            self.conn.call(g,"full")
            self.conn.call(a,"full")

    def review(self):
        if not self.ready():
            raise ValueError("Connect both instruments and stop any active Run first.")
        if self.main.generator.fields.changes() or self.main.analyzer.changes():
            raise ValueError("Apply or discard pending instrument edits before scanning.")
        g, a = self.sessions()
        data, settings = self.main.generator.loaded, self.main.analyzer.baseline
        if not data or "power_mode" not in data or not settings or "detector" not in settings:
            raise ValueError("Switch RF OFF and click Read both to verify the current setup.")
        plan, limits = self.plan(), self.main.limits()
        estimate = plan.validate(data, settings, limits)
        if plan.duration != "AUTO" and plan.duration*1000 >= a.timeout:
            raise ValueError("Set a longer VISA timeout in Settings and reconnect the analyzer.")
        return plan,g,a,data.copy(),settings.copy(),limits,self.main.sample(),estimate

    def sync(self):
        idle = self.active is None
        self.form.setEnabled(idle)
        self.load.setEnabled(idle)
        self.browse.setEnabled(idle)
        self.read.setEnabled(idle and self.ready())
        if idle and self.main.analyzer.running:
            self.read.setToolTip("Stop Run on Spectrum Analyzer first.")
        else:
            self.read.setToolTip("Read current settings for both selected instruments.")
        self.stop.setEnabled(not idle and not self.active.cancel.is_set())
        self.pause.setEnabled(self.stop.isEnabled())
        if not idle:
            self.start.setEnabled(False)
            self.check.setEnabled(False)
            self.details.setEnabled(False)
            return
        self.pause.setText("Pause")
        if self.reading and not self.conn.busy:
            self.reading = False
            self.status.setText("Settings read" if self.ready() else "Read failed • check log")
        g, a = self.sessions()
        identity = (g, a, id(self.main.generator.loaded), id(self.main.analyzer.baseline))
        if self.identity != identity:
            self.identity = identity
            self.check.setChecked(False)
        self.devices.setText(f"83650B   {g.address if g else 'offline'}     /     8565E   {a.address if a else 'offline'}")
        self.summary.clear()
        self.details.setEnabled(False)
        self.drives.clear()
        self.bins.clear()
        self.spacing.setText("—")
        self.spacing.setToolTip("")
        self.check.setEnabled(False)
        try:
            plan = self.plan()
            grid = plan.grid
            self.spacing.setText(compact_hz(grid.spacing))
            self.spacing.setToolTip(f"{engineering(grid.span)} ÷ ({INTERVALS} × {grid.segments})"
                                    f" = {engineering(grid.spacing)} nominal. See View steps for exact windows.")
            self.bins.setText(f"{grid.points:,} points   •   {compact_hz(grid.span/grid.segments)} / segment")
            carriers = plan.frequencies()
            self.drives.setText(f"{len(carriers):,} rows   •   {compact_hz(plan.step)} step")
            self.summary.setText(f"{len(carriers):,} × {grid.points:,} points    •    "
                                 f"{len(carriers)*grid.segments:,} sweeps")
            self.details.setEnabled(True)
            if not self.graph.count and self.preview_plan != plan:
                self.graph.prepare(grid.axis(),carriers)
                self.preview_plan = plan
            _,g,a,d,s,limits,_,estimate = self.review()
        except ValueError as exc:
            self.check.setChecked(False)
            self.path.setText(str(exc))
        else:
            self.path.setText(f"RF OFF   •   Source {d['power_setting']:g} dBm   •   Estimated input {estimate:g} dBm\n"
                              f"Gain {limits['gain_db']:g} dB   /   Loss {limits['loss_db']:g} dB   /   Limit {limits['input_limit_dbm']:g} dBm")
            self.check.setEnabled(True)
        self.check_start()

    def confirm(self):
        if not self.start.isEnabled() or not self.conn.available():
            return
        try:
            reviewed = self.review()
            plan,g,a,data,settings,limits,sample,estimate = reviewed
            hz = plan.frequencies()
            def bw(v):
                return "Auto" if v == "AUTO" else engineering(v)
            duration = "Auto" if plan.duration == "AUTO" else f"{plan.duration*1000:g} ms"
            pulse = "OFF" if data["pulse_enabled"] == "0" else "ON / " + data["pulse_source"]
            prompt = (
                f"83650B   {g.address}    •    {len(hz)} CW frequencies\n"
                f"{engineering(hz[0])} to {engineering(hz[-1])} in {engineering(plan.step)} steps\n"
                f"Fixed level {data['power_setting']:g} dBm   •   Pulse {pulse}   •   Settle {plan.settle:g} s\n"
                f"Gain {limits['gain_db']:g} dB   /   Loss {limits['loss_db']:g} dB   /   Estimated input {estimate:g} dBm\n"
                "Confirm actual gain and loss at every frequency. The default 20 dB loss is an assumption.\n"
                f"Limits   source {limits['max_dbm']:g} dBm   /   input {limits['input_limit_dbm']:g} dBm\n\n"
                f"8565E   {a.address}    •    {engineering(plan.low)} to {engineering(plan.high)}\n"
                f"{plan.segments} × {INTERVALS} intervals + 1 = {plan.grid.points:,} points per row\n"
                f"{engineering(plan.grid.spacing)} nominal step   •   {plan.segments*len(hz):,} sweeps and RF cycles\n"
                f"RBW {bw(plan.rbw)}   /   VBW {bw(plan.vbw)}   /   Sweep {duration}\n"
                f"Reference {settings['reference']:g} dBm   /   Attenuation {settings['attenuation']:g} dB\n\n"
                f"Enable physical RF for each segment and overwrite trace {plan.channel}? "
                "RF turns on and settles for each sweep. RF OFF is requested before retuning or pausing. "
                "The last carrier and analyzer settings remain, including Single and View. "
                "Check the physical RF switch after any communication error.\n\n"
                f"Save CSV and HDF5 under {self.output}")
            answer = W.QMessageBox.warning(self,"Confirm 2D scan and RF output",prompt,
                                           W.QMessageBox.Yes|W.QMessageBox.No,W.QMessageBox.No)
            if answer != W.QMessageBox.Yes:
                self.check.setChecked(False)
                return
            if not self.start.isEnabled() or reviewed != self.review():
                raise ValueError("Settings changed. Review the scan again.")
            directory = folder(sample.get("Sample") or "scan","frequency_map",root=self.output)
            run = FrequencyRun(plan,g,a,data,settings,limits,sample,directory)
            self.begin(run,hz)
        except Exception as exc:
            self.check.setChecked(False)
            self.status.setText("Cannot start • " + str(exc))

    def begin(self, run, carriers):
        self.check.setChecked(False)
        self.status.setToolTip("")
        self.directory = run.directory
        self.show_directory(run.directory)
        self.open_dir.setEnabled(True)
        self.graph.prepare(run.plan.grid.axis(),carriers)
        self.preview_plan = run.plan
        self.progress.setRange(0,len(carriers)*run.plan.segments)
        self.progress.setValue(0)
        self.progress.setFormat("%v / %m sweeps")
        self.progress.show()
        self.active = run
        self.outcome = None
        self.off_result = None
        self.total_seconds = 0
        self.rf = "PENDING"
        run.cancel.clear()
        self.conn.busy.update((run.source.address,run.analyzer.address))
        self.conn.rf.setText("2D scan active • Check the RF indicator above.")
        self.main.settings.setEnabled(False)
        self.main.refresh()
        self.main.log(f"Starting {len(carriers)} spectra • {run.directory}")

        def work(job):
            try:
                run.run(job.result.emit)
            except InterruptedError:
                result = "Stopped"
            except Exception as exc:
                result = f"Failed • {exc}"
            else:
                result = "Completed"
            job.result.emit(("end", result))

        self.main.background(work, self.event_from_worker,
                             lambda msg:self.event_from_worker(("end", "Failed • "+msg)))

    def event_from_worker(self, event):
        kind, value = event
        run = self.active
        if run is None:
            return
        if kind == "end":
            self.outcome = value
            self.finish()
        elif kind == "stage" and not run.cancel.is_set():
            stage, self.rf = value
            self.status.setText(stage)
            self.path.setText(f"{stage}    •    RF {self.rf}")
            self.main.update_rf()
        elif kind == "segment" and not run.cancel.is_set():
            row, index, x, y = value
            done = row*run.plan.segments+index+1
            total = self.progress.maximum()
            self.progress.setValue(done)
            self.progress.setFormat(f"Row {row+1}   •   Segment {index+1} / {run.plan.segments}"
                                    f"   •   {done:,} / {total:,} sweeps")
            try:
                self.graph.preview(row,index,x,y)
            except Exception as exc:
                self.main.log(f"Segment plot error • {exc}")
                self.halt()
        elif kind == "row":
            x,y,meta,seconds = value
            self.total_seconds += seconds
            n = meta["index"]+1
            total = self.progress.maximum()//run.plan.segments
            self.progress.setValue(n*run.plan.segments)
            self.progress.setFormat(f"{n} / {total} spectra   •   ~{(total-n)*self.total_seconds/n:.0f} s remaining")
            try:
                self.graph.append(x,y,meta)
            except Exception as exc:
                self.main.log(f"Plot error • {exc}")
                self.halt()

    def toggle_pause(self):
        run = self.active
        if run is None or run.cancel.is_set():
            return
        if run.pause.is_set():
            run.pause.clear()
            self.pause.setText("Pause")
        else:
            run.pause.set()
            self.pause.setText("Resume")
            self.status.setText("Pausing after this sweep")

    def halt(self):
        run = self.active
        if run is None or run.cancel.is_set():
            return
        run.cancel.set()
        self.off_busy = True
        self.status.setText("Stopping • verify RF OFF locally")
        self.rf = "PENDING"
        self.path.setText("Requesting RF OFF. Check the front panel.")
        self.main.refresh()
        # A blocked analyzer read must not make shutdown wait for the next row.
        def off_done(result):
            self.off_busy = False
            self.off_result = result
            self.rf = "OFF" if result else "UNKNOWN"
            self.main.update_rf()
            self.finish()

        def failed(msg):
            self.main.log("RF UNKNOWN • Use the front panel immediately. " + msg)
            off_done(False)

        self.main.background(lambda job:job.result.emit(run.source.execute("off")),
                             lambda _:off_done(True),failed)

    def finish(self):
        if self.outcome is None or self.off_busy:
            return
        run = self.active
        g, a = run.source, run.analyzer
        confirmed = (self.off_result if self.off_result is not None else run.verified_off) and g.io is not None
        self.rf = "OFF" if confirmed else "UNKNOWN • Check generator immediately"
        self.graph.clear_preview()
        self.active = None
        self.main.settings.setEnabled(True)
        for s in (g,a):
            self.conn.busy.discard(s.address)
            if s.io is None:
                self.conn.sessions.pop(s.address,None)
                self.conn.row(s.address, "Unknown",self.conn.history.get(s.address))
        if not self.conn.sessions and not self.conn.busy:
            self.conn.idle_confirmed.setEnabled(True)
            self.conn.idle_confirmed.setChecked(False)
        self.main.generator.last.pop(g,None)
        self.main.analyzer.session = None
        self.main.analyzer.trace_status.setText("Previous single trace. See 2D Frequency Scan for the map.")
        if confirmed:
            self.main.generator.record(g,{"rf":"OFF"},"Scan ended. Read Settings before enabling.")
        self.conn.rf.setText(f"{g.address}   •   RF {self.rf}")
        self.conn.details.setPlainText(f"2D scan • {self.outcome} • {run.count} spectra saved to {run.directory}")
        self.progress.setRange(0,len(self.graph.y))
        self.progress.setValue(run.count)
        self.progress.setFormat(f"{run.count} / {self.progress.maximum()} spectra saved")
        self.status.setText(f"{self.outcome}   •   RF {self.rf}")
        self.status.setToolTip(self.status.text())
        self.main.log(f"2D scan • {self.status.text()} • {run.count} rows • {run.directory}")
        self.main.refresh()
