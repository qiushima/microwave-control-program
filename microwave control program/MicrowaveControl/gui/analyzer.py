"""Spectrum analyzer controls and explicitly triggered trace acquisition."""
from PySide6 import QtCore as C, QtWidgets as W

from drivers import agilent_8565e as sa
from gui.controls import F, Quantity, box, button, combo
from gui.editor import Editor, Metrics, engineering, label, split_controls, target_list


def choices(*values):
    return dict(zip(values, values))


PAGES = {
    "Frequency": [
        ("center", "Center", "GHz"), ("span", "Span", "MHz"), ("step", "Step", "MHz"),
        ("rbw", "RBW", {v: engineering(v) for v in sorted(sa.RBW)}),
        ("vbw", "VBW", {v: engineering(v) for v in sorted(sa.VBW)}),
        ("duration", "Sweep time", "ms"),
    ],
    "Amplitude": [
        ("reference", "Reference", "dBm"),
        ("attenuation", "Input atten.", {v:f"{v} dB" for v in sa.CHOICES["attenuation"]}),
        ("db_per_div", "Scale", {0:"Linear", 1:"1 dB/div", 2:"2 dB/div", 5:"5 dB/div", 10:"10 dB/div"}),
        ("units", "Units", {"DBM":"dBm", "DBUV":"dBµV", "DBMV":"dBmV", "V":"Volts", "W":"Watts"}),
        ("format", "Transfer", {"P":"ASCII · P", "B":"Binary · B"}),
    ],
    "Sweep": [
        ("sweep_mode", "Panel sweep", {"SNGLS":"Single", "CONTS":"Continuous"}),
        ("trigger", "Trigger", {"FREE":"Free run", "LINE":"Line", "VID":"Video", "EXT":"External"}),
        ("polarity", "Trigger edge", {"POS":"Rising", "NEG":"Falling"}),
        ("detector", "Detector", {"POS":"Positive peak", "NEG":"Negative peak",
                                   "SMP":"Sample", "NRM":"Normal"}),
        ("delay", "Trigger delay", "ms"),
        ("video_level", "Video trigger", "dBm"),
        ("video_count", "Video averages", "count"),
        ("ref_clock", "Reference clock", {"INT":"Internal", "EXT":"External"}),
    ],
}


class Analyzer(W.QWidget):
    def __init__(self, conn):
        super().__init__()
        self.conn = conn
        self.session = self.baseline = self.running = None
        self.timer = C.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.next_trace)
        self.target = combo([])
        self.target.setMinimumWidth(185)
        self.target.currentIndexChanged.connect(self.select)
        self.read = button("Read Settings", self.request)
        self.apply = button("Apply Settings", self.commit)
        self.apply.setObjectName("run")
        self.status = label("", "notice", True)
        self.fields = Editor(PAGES, sa.COUPLED)
        self.inputs, self.modes, self.actual = self.fields.inputs, self.fields.modes, self.fields.actual
        self.fields.edited.connect(self.preview)
        self.start = Quantity(0, F, "GHz")
        self.end = Quantity(0, F, "GHz")
        self.start.n.setMinimum(-1e15)
        self.fields.extra("Frequency", box("Start", self.start))
        self.fields.extra("Frequency", box("Stop ", self.end))
        self.fields.extra("Frequency", box(button("Use edges", self.edges),
            button("Zero span", lambda: self.range_edit(None, 0)),
            button("Full range", lambda: self.range_edit((50e9+30)/2, 50e9-30))))
        self.fields.extra("Amplitude", label(
            "Reference level and attenuation can change mixer drive. Check the input path. "
            "Trace transfer needs dBm and either format P or logarithmic B.", wrap=True))
        self.fields.extra("Sweep", label(
            "Zero turns off averaging or trigger delay. Panel sweep controls the display. Run requests new "
            "single sweeps. External triggers must arrive before the VISA timeout.", wrap=True))
        self.copy_cw = button("Use generator CW", self.copy_carrier)
        self.copy_cw.setToolTip("Copy the last CW setting into Center for review. This sends no commands.")
        self.info = label("", "hint", True)
        self.review = label("", "reading", True)
        self.metrics = Metrics("Center", "Span", "RBW", "VBW", "Reference", "Sweep")
        self.channel = conn.channel
        self.hold = combo(["Clear write", "Max hold", "Min hold"])
        self.hold.currentIndexChanged.connect(lambda: conn.trace.holds.clear())
        self.hold.setToolTip("Software display only. Each raw trace remains unchanged.")
        self.capture = button("Snapshot", lambda: self.capture_trace(False))
        self.single = button("Single Sweep", lambda: self.capture_trace(True))
        self.run = button("Run", lambda: self.capture_trace(True, True))
        self.run.setObjectName("run")
        self.stop_button = button("Stop", self.stop)
        self.trace_status = label("No trace yet. Choose Snapshot for stored data or Single Sweep for a new measurement.", "hint", True)
        conn.trace.center = self.inputs["center"]
        self.discard = button("Discard edits", self.reset)
        left = box(self.fields, self.review, self.info, box(self.discard, self.apply), vertical=True)
        right = box(box("Trace", self.channel, self.hold, None, self.capture, self.single,
                        self.run, self.stop_button),
                    conn.trace, self.trace_status, vertical=True)
        right.layout().setStretch(1, 1)
        left.layout().setStretch(0, 1)
        layout = W.QVBoxLayout(self)
        top = box(label("HP 8565E", "model"), self.target, self.read, self.status, self.copy_cw)
        top.layout().setStretch(3, 1)
        layout.addWidget(top)
        layout.addWidget(self.metrics)
        layout.addWidget(split_controls(left, right), 1)
        self.select()

    def copy_carrier(self):
        panel = self.conn.main.generator
        data = panel.loaded
        if not data or data.get("mode") != "CW" or panel.session.address in self.conn.busy:
            self.status.setText("Read a CW generator on Microwave Generator first.")
            return
        if data.get("freq_offset_on") != "0" or data.get("multiplier") != "0":
            self.status.setText("Read full generator settings. Check frequency offset and multiplier.")
            return
        self.fields.setCurrentIndex(0)
        self.inputs["center"].setValue(data["cw_hz"])
        self.modes["center"].setCurrentIndex(1)
        self.status.setText(f"Center edit from {panel.session.address} last CW read. Check span and apply.")

    def range_edit(self, center, span):
        if center is not None:
            self.inputs["center"].setValue(center)
            self.modes["center"].setCurrentIndex(1)
        self.inputs["span"].setValue(span)
        self.modes["span"].setCurrentIndex(1)

    def edges(self):
        a, b = self.start.value(), self.end.value()
        if b < a:
            self.review.setText("Stop must be at or above start.")
            return
        self.range_edit((a+b)/2, b-a)

    def sync(self):
        target_list(self.target, [a for a, s in self.conn.sessions.items() if s.profile == "8565E"])
        self.select()

    def select(self, *_):
        s = self.conn.sessions.get(self.target.currentText())
        if self.session is not s or s is None:
            self.stop()
            self.session, self.baseline = s, None
            self.status.setText("Read Settings to load the analyzer." if s else
                                "Connect the 8565E in Instrument Connection.")
            self.info.clear()
            self.metrics.show_values()
            self.fields.populate({})
            for q in (self.start, self.end):
                q.n.clear()
        busy = bool(s and s.address in self.conn.busy) or self.running is not None
        self.target.setEnabled(not busy)
        self.copy_cw.setEnabled(bool(self.baseline) and not busy)
        for w in (self.read, self.capture, self.single, self.run, self.channel, self.hold):
            w.setEnabled(s is not None and not busy)
        editable = self.baseline is not None and not busy
        self.fields.access(editable, offline=s is None)
        self.discard.setEnabled(editable)
        self.stop_button.setEnabled(self.running is not None)
        self.preview()

    def reset(self):
        if self.baseline:
            self.fields.reset()
            self.start.setValue(self.baseline["start"])
            self.end.setValue(self.baseline["stop"])

    def changes(self):
        return self.fields.changes()

    def request(self):
        if self.session and self.conn.available():
            self.conn.call(self.session, "full")

    def populate(self, session, data, message=""):
        if session is not self.session:
            return
        self.baseline = data.copy()
        self.fields.populate(data)
        self.start.setValue(data["start"])
        self.end.setValue(data["stop"])
        self.metrics.show_values(*(self.actual[k].text() for k in
                                  ("center", "span", "rbw", "vbw", "reference", "duration")))
        self.info.setText(
            f"Last range   {engineering(data['start'])} – {engineering(data['stop'])}"
            f"    /    {data['attenuation']:g} dB attenuation    " + data.get("warning", ""))
        if "freq_offset" in data and (data["freq_offset"] or data["level_offset"]):
            self.info.setText(self.info.text() + f"   Offsets   {data['freq_offset']:g} Hz, {data['level_offset']:g} dB")
        self.status.setText(message or ("Last read " + self.conn.main.now()[11:19] if "detector" in data else
                                         "Basic read. Click Read Settings here for all fields."))
        self.select()

    def preview(self):
        self.apply.setEnabled(False)
        self.review.clear()
        if self.baseline is None:
            return
        changes = self.fields.changes()
        if not changes:
            return
        try:
            sa.commands(self.baseline, changes)
        except ValueError as exc:
            self.review.setText(str(exc))
            return
        description = self.fields.description(changes)
        if {"center", "span"} & changes.keys():
            target = self.baseline | changes
            c, h = target["center"], target["span"]/2
            description += f"\nRequested range   {engineering(c-h)} – {engineering(c+h)}"
        self.review.setText(description if len(changes) <= 5 else f"{len(changes)} edits · Review all values in Apply Settings.")
        self.review.setToolTip(description)
        self.apply.setEnabled(self.fields.isEnabled())

    def commit(self):
        s = self.session
        if not s or not self.apply.isEnabled() or not self.conn.available():
            return
        edits = self.baseline.copy(), self.fields.changes()
        text = f"HP 8565E   {s.address}\n\n{self.review.toolTip()}\n\n"
        if {"reference", "attenuation"} & edits[1].keys():
            text += "Input attenuation may decrease. Verify incident power and mixer limits.\n"
        text += "Coupled settings may change. Apply to this physical analyzer?"
        if W.QMessageBox.question(self, "Confirm analyzer settings", text,
                                  W.QMessageBox.Yes | W.QMessageBox.No,
                                  W.QMessageBox.No) == W.QMessageBox.Yes:
            if s is self.session and self.baseline == edits[0] and s.address not in self.conn.busy:
                self.conn.call(s, "apply", edits=edits)

    def capture_trace(self, fresh, repeat=False):
        if not self.session or not self.conn.available():
            return
        if not fresh:
            return self.conn.snapshot(self.session)
        channel = self.channel.currentText()
        action = "sweep_b" if channel == "B" else "sweep"
        detail = "Repeat until Stop." if repeat else "Acquire once."
        prompt = (f"{self.session.address}   •   {detail}\n\n"
                  f"Clear and overwrite trace {channel} with a new sweep. "
                  "Leave the analyzer in Single and View. Use the current physical settings. "
                  "Pending edits are excluded. Check trigger, dBm and timeout first.")
        if W.QMessageBox.question(self, "Acquire physical spectrum", prompt,
                                  W.QMessageBox.Yes | W.QMessageBox.No,
                                  W.QMessageBox.No) == W.QMessageBox.Yes:
            if repeat:
                self.conn.trace.holds.clear()
                self.running = (self.session, action)
            self.conn.call(self.session, action)

    def received(self, metadata):
        self.trace_status.setText(
            f"{metadata['channel']}   •   {metadata['address']}   •   {metadata['timestamp']}   •   "
            + ("New sweep" if metadata.get("sweep_confirmed") else "Stored trace · may be stale")
            + "   •   Verify amplitude against display")
        if metadata.get("sweep_confirmed"):
            if self.changes():
                self.status.setText("Sweep acquired. Read Settings again before applying pending edits.")
            else:
                keys = set(sa.COMMANDS) | {"start","stop","freq_offset","level_offset","warning"}
                readback = {k:v for k,v in metadata.items() if k in keys}
                if self.baseline != readback:
                    self.populate(self.session, readback)
                self.status.setText("Acquiring repeated sweeps" if self.running else
                                    "Single sweep complete · trace held in View")
        if self.running:
            self.timer.start(150)

    def next_trace(self):
        if self.running:
            s, action = self.running
            if s is self.session and self.conn.sessions.get(s.address) is s and s.address not in self.conn.busy:
                self.conn.call(s, action)
            else:
                self.stop()

    def stop(self):
        self.timer.stop()
        if self.running:
            self.running = None
            self.status.setText("Run stopped. Check the last trace timestamp.")
            self.conn.main.log("No further sweeps. An in-progress request may finish.")
            self.select()
