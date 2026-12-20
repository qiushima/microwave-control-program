"""83650B settings, independent RF controls and last confirmed readback."""
from PySide6 import QtWidgets as W

from drivers import agilent_83650b as gen
from gui.connection import readout
from gui.controls import F, T, Quantity, box, button, combo, number, scroll
from gui.editor import Editor, Metrics, card, engineering, label, split_controls, target_list

SWITCH = {"0": "Off", "1": "On"}
SOURCE = {"INT": "Internal", "EXT": "External"}
SHAPE = dict(zip(gen.SHAPES, ["Sine", "Square", "Triangle", "Ramp", "Noise"]))
PAGES = {
    "Carrier": [
        ("cw_hz", "CW frequency", "GHz"),
        ("power_setting", "RF power", "dBm"),
        ("mode", "Frequency mode", {"CW":"CW", "SWE":"Sweep"}),
        ("freq_step", "Frequency step", "MHz"),
        ("power_step", "Power step", "dB"),
        ("power_mode", "Power mode", {"FIX":"Fixed"}),
        ("alc", "Level control", {"1":"Enable ALC"}),
        ("cw_coupling", "Link CW / center", SWITCH),
    ],
    "Sweep": [
        ("sweep_start", "Start", "GHz"),
        ("sweep_stop", "Stop", "GHz"),
        ("sweep_time", "Sweep time", "ms"),
        ("sweep_kind", "Generation", {"ANAL":"Analog", "STEP":"Stepped"}),
        ("sweep_points", "Points", "count"),
        ("continuous", "Initiation", {"0":"Single", "1":"Continuous"}),
        ("sweep_trigger", "Trigger", {"IMM":"Immediate", "EXT":"External", "BUS":"Bus"}),
        ("step_trigger", "Step trigger", {"IMM":"Immediate", "EXT":"External", "BUS":"Bus"}),
        ("sweep_control", "Control", {"AUTO":"Automatic", "MAN":"Manual"}),
    ],
    "Pulse": [
        ("pulse_enabled", "Pulse modulation", SWITCH),
        ("pulse_source", "Pulse source", SOURCE),
        ("internal_period_s", "Internal period", "µs"),
        ("internal_width_s", "Internal width", "ns"),
        ("pulse_trigger", "Trigger", SOURCE),
        ("pulse_gate", "Gate", SWITCH),
        ("external_delay", "External delay", "ns"),
        ("external_polarity", "External edge", {"NORM":"Rising", "INV":"Falling"}),
    ],
    "AM": [
        ("am_enabled", "AM", SWITCH), ("am_source", "Source", SOURCE),
        ("am_depth", "Depth", "%"), ("am_frequency", "Modulation rate", "kHz"),
        ("am_wave", "Waveform", SHAPE),
        ("am_type", "Response", {"LIN":"Linear", "EXP":"Exponential"}),
        ("am_mode", "Depth range", {"NORM":"Normal", "DEEP":"Deep"}),
    ],
    "FM": [
        ("fm_enabled", "FM", SWITCH), ("fm_source", "Source", SOURCE),
        ("fm_deviation", "Deviation", "kHz"), ("fm_frequency", "Modulation rate", "kHz"),
        ("fm_filter", "AC high-pass", {20:"20 Hz", 100000:"100 kHz"}),
        ("fm_wave", "Waveform", SHAPE), ("fm_coupling", "Coupling", {"AC":"AC", "DC":"DC"}),
    ],
    "Clock": [
        ("reference_clock", "10 MHz source", SOURCE),
    ],
}


class Generator(W.QWidget):
    def __init__(self, conn):
        super().__init__()
        self.conn = conn
        self.last = {}
        self.loaded = self.session = None
        self.target = combo([])
        self.target.setMinimumWidth(185)
        self.read = button("Read Settings", self.request)
        self.on = button("RF ON", self.enable)
        self.off = button("RF OFF", self.disable)
        self.off.setObjectName("stopRF")
        self.on.setObjectName("enableRF")
        self.summary = label("", "reading", True)
        self.status = label("", "notice", True)
        self.path = label("", "hint", True)
        self.checked = W.QCheckBox("I verified the physical RF path, gain, loss and input limits.")
        self.metrics = Metrics("RF output", "CW setting", "Power setting", "Mode", "Pulse", "Reference")
        self.fields = Editor(PAGES, gen.AUTO)
        self.inputs, self.modes, self.actual = self.fields.inputs, self.fields.modes, self.fields.actual
        self.fields.extra("Carrier", label(
            "Changing CW frequency selects CW mode. Power is the programmed level while RF is on. "
            "CW / center coupling may also move the sweep. Power mode can be restored to fixed and ALC enabled.", wrap=True))
        self.center = Quantity(0, F, "GHz")
        self.span = Quantity(0, F, "MHz")
        self.fields.extra("Sweep", box("Center", self.center))
        self.fields.extra("Sweep", box("Span   ", self.span))
        self.fields.extra("Sweep", button("Use center and span", self.set_edges))
        self.fields.extra("Sweep", label(
            "Choose Sweep on the Carrier tab to change mode. Sweep and AM/FM setup require RF OFF. "
            "RF ON from this app requires CW with AM and FM off.", wrap=True))
        self.prf = Quantity(0, F, "kHz")
        self.duty = number(0, 0, 100, 5)
        self.duty.setSuffix(" %")
        self.timing = label("", "reading", True)
        self.convert = box(box("PRF ", self.prf, button("Set period", self.set_period)),
                           box("Duty", self.duty, button("Set width", self.set_width)),
                           self.timing, vertical=True)
        self.fields.extra("Pulse", self.convert)
        self.fields.extra("Pulse", label(
            "Option 002 internal timing uses 25 ns steps. PRF and duty conversions round to the nearest step. "
            "With external triggering the repetition rate depends on the input.", wrap=True))
        self.diagnostics = label("", "reading", True)
        self.fields.extra("Clock", self.diagnostics)
        self.fields.extra("Clock", label(
            "Check the front panel for UNLOCK, UNLVLED and errors. The condition register is raw. "
            "The error queue is left intact.", wrap=True))
        for page in ("AM","FM"):
            self.fields.extra(page, label(
                "Internal modulation requires Option 002. RF ON from this app requires AM and FM off.",
                wrap=True))
        self.review = label("", "reading", True)
        self.apply = button("Apply Settings", self.commit)
        self.apply.setObjectName("run")
        self.discard = button("Discard edits", self.reset)
        left = box(self.fields, self.review, box(self.discard, self.apply), vertical=True)
        left.layout().setStretch(0, 1)
        self.rf_title = label("RF unknown", "model")
        self.limits_text = label("", "hint", True)
        path_link = button("Edit path limits", lambda: conn.main.tabs.setCurrentIndex(conn.main.tabs.count()-1))
        self.pulse_reading = label("", "reading", True)
        self.pulse_bar = W.QProgressBar()
        self.pulse_bar.setRange(0, 1000)
        self.pulse_bar.setFixedHeight(7)
        self.pulse_bar.setTextVisible(False)
        self.condition = label("", "notice", True)
        right = box(card(box(self.rf_title, None, self.off, self.on), self.path, self.checked,
                         box(self.limits_text, path_link)),
                    card(label("LAST INSTRUMENT READBACK", "caption"), self.summary,
                         self.pulse_reading, self.pulse_bar, self.condition,
                         label("Disconnect and Close leave RF unchanged. Verify the front panel before leaving the bench.",
                               "notice", True)), None, vertical=True)
        layout = W.QVBoxLayout(self)
        top = box(label("HP 83650B", "model"), self.target, self.read, self.status)
        top.layout().setStretch(3, 1)
        layout.addWidget(top)
        layout.addWidget(self.metrics)
        layout.addWidget(split_controls(left, scroll(right), 545), 1)
        self.target.currentIndexChanged.connect(self.sync)
        self.checked.toggled.connect(self.update_buttons)
        self.fields.edited.connect(self.refresh_edits)
        self.sync()

    def selected(self):
        return self.conn.sessions.get(self.target.currentText())

    def set_edges(self):
        center, half = self.center.value(), self.span.value()/2
        if center <= half:
            self.review.setText("Choose a center above half the span.")
            return
        for key, value in (("sweep_start", center-half), ("sweep_stop", center+half)):
            self.inputs[key].setValue(value)
            self.modes[key].setCurrentIndex(1)

    def set_period(self):
        if self.prf.value() <= 0:
            self.review.setText("Enter a positive repetition frequency.")
            return
        self.inputs["internal_period_s"].setValue(round(1/self.prf.value()/25e-9)*25e-9)
        self.modes["internal_period_s"].setCurrentIndex(1)

    def set_width(self):
        width = self.inputs["internal_period_s"].value()*self.duty.value()/100
        self.inputs["internal_width_s"].setValue(round(width/25e-9)*25e-9)
        self.modes["internal_width_s"].setCurrentIndex(1)

    def reset(self):
        d = self.loaded or {}
        self.fields.populate(d)
        lo, hi = d.get("sweep_start", 0), d.get("sweep_stop", 0)
        self.center.setValue((lo+hi)/2)
        self.span.setValue(hi-lo)
        self.prf.setValue(d.get("internal_prf_hz", 0))
        self.duty.setValue(100*d.get("internal_duty", 0))
        self.convert.setEnabled("internal_period_s" in d)
        if "internal_period_s" not in d:
            self.prf.n.clear()
            self.duty.clear()
        if "sweep_start" not in d:
            self.center.n.clear()
            self.span.n.clear()
        self.diagnostics.setText(
            "\n".join(title+"    "+str(d.get(k,"—")) for k, title in [
                ("leveling","ALC source"), ("freq_offset_on","Frequency offset"),
                ("multiplier","Frequency multiplier"), ("power_offset","Power offset"),
                ("slope","Power slope"), ("correction","Flatness correction"),
                ("condition","Questionable status"), ("options","Options")]))
        self.invalidate()

    def refresh_edits(self):
        if self.loaded:
            target = self.loaded | self.fields.changes()
            if target.get("internal_period_s", 0) > 0:
                self.prf.setValue(1 / target["internal_period_s"])
                self.duty.setValue(100 * target["internal_width_s"] / target["internal_period_s"])
            if "sweep_start" in target:
                lo, hi = target["sweep_start"], target["sweep_stop"]
                self.center.setValue((hi+lo)/2)
                self.span.setValue(hi-lo)
        self.invalidate()

    def invalidate(self, *_):
        self.checked.setChecked(False)
        self.update_buttons()

    def sync(self, *_):
        sessions = self.conn.sessions
        self.last = {s: v for s, v in self.last.items() if sessions.get(s.address) is s}
        target_list(self.target, [a for a, s in sessions.items() if s.profile == "83650B"])
        s = self.selected()
        data = self.last[s][0] if s in self.last else None
        if self.session is not s or data is not self.loaded or not self.fields.data:
            self.session, self.loaded = s, data
            self.reset()
        else:
            self.update_buttons()

    def update_buttons(self, *_):
        s, d = self.session, self.loaded or {}
        busy = bool(s and s.address in self.conn.busy)
        self.target.setEnabled(not busy)
        self.read.setEnabled(bool(s) and not busy)
        self.off.setEnabled(bool(s))
        self.on.setEnabled(False)
        self.checked.setEnabled(False)
        self.apply.setEnabled(False)
        editable = "power_mode" in d and d["rf"] == "OFF" and not busy
        self.fields.access(editable, offline=s is None or ("power_mode" in d and not busy))
        self.discard.setEnabled(editable)
        self.review.clear()
        self.timing.clear()
        limits = self.conn.main.limits()
        self.limits_text.setText(
            f"Source limit {limits['max_dbm']:g} dBm    •    Input limit {limits['input_limit_dbm']:g} dBm\n"
            f"Gain {limits['gain_db']:g} dB    •    Loss {limits['loss_db']:g} dB   (verify values)")
        self.rf_title.setText("RF pending" if busy else "RF " + d.get("rf", "unknown"))
        self.path.setText("Read the generator settings and verify the RF path before enabling output.")
        self.summary.setText(
            f"ALC   {SWITCH.get(d.get('alc'), '—')}     /     Pulse source   {SOURCE.get(d.get('pulse_source'), '—')}"
            f"     /     AM   {SWITCH.get(d.get('am_enabled'), '—')}     /     FM   {SWITCH.get(d.get('fm_enabled'), '—')}"
            if "mode" in d else "No full readback available.")
        internal = "internal_duty" in d
        self.pulse_bar.setVisible(internal)
        self.pulse_reading.setVisible(internal)
        if internal:
            self.pulse_bar.setValue(round(d["internal_duty"] * 1000))
            self.pulse_reading.setText(
                f"Internal timing    {engineering(d['internal_prf_hz'])} PRF    /    "
                f"{engineering(d['internal_period_s'], T)} period    /    "
                f"{engineering(d['internal_width_s'], T)} width    /    {d['internal_duty']:.3%} duty")
        self.condition.setVisible(d.get("condition","0") != "0")
        self.condition.setText(f"Questionable status {d.get('condition')}. Check front-panel warnings.")
        self.metrics.show_values(d.get("rf","—"), *(self.actual[k].text() for k in
            ("cw_hz", "power_setting", "mode", "pulse_enabled", "reference_clock")))
        if busy:
            self.status.setText("Request pending. Verify output locally.")
            return
        if not d:
            self.status.setText("Read Settings to load the generator." if s else
                                "Connect the 83650B in Instrument Connection.")
            return
        _, stamp, message = self.last[s]
        self.status.setText(f"{message}    •    Last read {stamp[11:19]}")
        if "mode" not in d:
            return
        if "power_mode" not in d:
            self.status.setText("Basic read. Click Read Settings here for all fields.")
            self.fields.setEnabled(False)
            self.discard.setEnabled(False)
            return
        edits = self.fields.changes()
        period = self.inputs["internal_period_s"].value()
        if period:
            width = self.inputs["internal_width_s"].value()
            self.timing.setText(f"Internal timing    {engineering(1/period)}   •   "
                                f"{engineering(width,T)} wide   •   {width/period:.5%} duty")
        if d["rf"] != "OFF":
            self.path.setText("Switch RF OFF and read settings again before applying edits.")
            return
        if edits:
            try:
                gen.commands(d, edits, limits)
            except ValueError as exc:
                self.review.setText(str(exc))
                return
            description = self.fields.description(edits)
            if "cw_hz" in edits:
                description += "   •   Select CW"
            self.review.setText(description if len(edits) <= 5 else f"{len(edits)} edits · Review all values in Apply Settings.")
            self.review.setToolTip(description)
            self.apply.setEnabled(True)
            self.path.setText("Apply or discard your edits before enabling RF.")
            return
        try:
            estimate = gen.check_output(d, limits)
            if d["power_mode"] != "FIX" or d["leveling"] != "INT":
                raise ValueError("Select fixed power and internal leveling.")
            for key in ("am_enabled","fm_enabled","freq_offset_on","multiplier","power_offset","slope","correction"):
                if d[key] != "0":
                    raise ValueError("Check " + key.replace("_"," ") + " on the generator.")
        except ValueError as exc:
            self.path.setText("RF ON blocked • " + str(exc))
            return
        self.path.setText(f"Estimated input   {estimate:g} dBm at the programmed ON level. "
                          "Verify load and attenuation before RF ON.")
        self.checked.setEnabled(True)
        self.on.setEnabled(self.checked.isChecked())

    def commit(self):
        s, d = self.session, self.loaded
        if not s or not self.apply.isEnabled() or not self.conn.available():
            return
        edits, limits = self.fields.changes(), self.conn.main.limits()
        prompt = (f"HP 83650B    {s.address}\n\n{self.review.toolTip()}\n\n"
                  "Apply to the physical generator with RF OFF? Check the returned settings before RF ON.")
        if W.QMessageBox.question(self, "Confirm generator settings", prompt,
                                  W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No) == W.QMessageBox.Yes:
            if (s is self.selected() and self.loaded is d and self.apply.isEnabled()
                    and limits == self.conn.main.limits() and edits == self.fields.changes()):
                self.conn.call(s, "program", edits=(d.copy(), edits, limits))

    def record(self, session, values, message):
        self.last[session] = (values.copy(), self.conn.main.now(), message)
        self.sync()

    def request(self):
        if self.selected() and self.conn.available():
            self.conn.call(self.selected(), "full")

    def disable(self):
        if self.selected():
            self.conn.call(self.selected(), "off")

    def enable(self):
        s = self.selected()
        if not s or not self.on.isEnabled() or not self.conn.available():
            return
        data = self.last[s][0]
        limits = self.conn.main.limits()
        text = (f"Enable physical RF on {s.address}?\n\n{readout('83650B', data)}\n\n"
                f"{self.path.text()}\n{self.limits_text.text()}\n\nThis will energize the connected RF path. "
                "The estimate depends on your settings. Verify the actual load and attenuation.")
        answer = W.QMessageBox.warning(self, "Enable microwave output", text,
                                       W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No)
        if (answer == W.QMessageBox.Yes and s is self.selected() and self.on.isEnabled()
                and self.last[s][0] is data and limits == self.conn.main.limits()):
            self.conn.call(s, "on", edits=(data.copy(), limits))
