import json
from datetime import datetime
from pathlib import Path

from PySide6 import QtWidgets as W

from drivers.visa_manager import Session
from gui.controls import box, button, combo, scroll
from gui.editor import card, label
from gui.icons import icon
from gui.plots import Trace
from tools.discover_instruments import enumerate_visa


class Connections(W.QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.sessions = {}
        self.history = json.loads((Path(__file__).resolve().parents[1] /
                                   "config/instruments.json").read_text())
        self.busy = set()
        self.pending_off = set()
        self.scanning = False
        self.idle_confirmed = W.QCheckBox(
            "I have exclusive bench time. LabVIEW and other measurements are idle."
        )
        self.idle_confirmed.toggled.connect(self.main.refresh)
        self.address = combo([])
        self.address.setEditable(True)
        self.address.setInsertPolicy(W.QComboBox.NoInsert)
        self.address.setMinimumWidth(240)
        self.address.lineEdit().setPlaceholderText("Select or type VISA resource")
        self.profile = combo(["Choose profile", "8565E", "83650B", "SCPI-ID"])
        self.channel = combo(["A", "B"])
        self.table = W.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Resource", "Profile", "Manufacturer", "Model", "Firmware", "State"]
        )
        self.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.cellClicked.connect(
            lambda r, c: self.address.setCurrentText(self.table.item(r, 0).text())
        )
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(98)
        self.table.setMaximumHeight(125)
        self.details = W.QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(64)
        self.details.setMaximumHeight(85)
        self.trace = Trace(main.log, spectrum=True)
        self.rf = label("RF status unknown. Verify on the instrument.", "notice")
        self.cards = {}
        devices = box()
        for addr, info in self.history.items():
            model = info["model"]
            source = model == "83650B"
            title = "Microwave generator" if source else "Spectrum analyzer"
            logo = W.QLabel()
            logo.setPixmap(icon("source" if source else "spectrum", 46, tile=True).pixmap(46, 46))
            status = label("Offline", "badge")
            action = button("Connect", lambda a=addr: self.quick(a))
            action.setObjectName("run")
            controls = button("Open controls", lambda g=source: main.tabs.setCurrentWidget(
                main.generator if g else main.analyzer))
            controls.setEnabled(False)
            self.cards[addr] = status, action, controls
            header = box(logo, box(label(title,"model"), label("HP "+model), vertical=True), None, status)
            devices.layout().addWidget(card(header, box(label(addr,"address"), None, controls, action)), 1)
        devices.layout().setSpacing(12)
        self.scan = button("Scan instruments", self.discover)
        self.manual = button("Connect", self.connect_device)
        self.release = button("Disconnect", self.disconnect)
        self.basic = button("Read settings", self.read)
        access = card(box(self.idle_confirmed, None, self.rf),
                      label("Confirm only when the bench is idle. Saved addresses are historical. "
                            "Verify each identity before connecting and disconnect before returning to LabVIEW.", wrap=True))
        resources = card(
            box(label("VISA resources", "model"), None, self.scan),
            box(self.address, self.profile, self.manual, self.release, self.basic), self.table,
            self.details)
        body = box(access, devices, resources, None, vertical=True)
        body.layout().setSpacing(12)
        layout = W.QVBoxLayout(self)
        layout.addWidget(scroll(body))
        self.details.setPlainText(
            "Select a saved device above or enter an address and profile here. "
            "Read settings shows a basic summary. Open the instrument controls for the full editor."
        )
        for address, info in self.history.items():
            self.row(address, "Saved • offline", info)
        self.address.setCurrentIndex(-1)
        self.address.currentTextChanged.connect(self.suggest)

    def quick(self, address):
        self.address.setCurrentText(address)
        self.suggest(address)
        if address in self.sessions:
            self.disconnect()
        else:
            self.connect_device()

    def sync(self, *_):
        ready = self.idle_confirmed.isChecked() and not self.scanning
        addr = self.address_key()
        self.scan.setEnabled(ready and not self.sessions and not self.busy)
        self.manual.setEnabled(ready and addr not in self.busy and addr not in self.sessions)
        self.release.setEnabled(addr in self.sessions and addr not in self.busy)
        self.basic.setEnabled(self.release.isEnabled() and self.sessions[addr].profile != "SCPI-ID")
        for addr, (status, action, controls) in self.cards.items():
            busy, connected = addr in self.busy, addr in self.sessions
            action.setEnabled(ready and not busy)
            action.setText("Disconnect" if connected else "Connect")
            controls.setEnabled(connected)
            status.setText("Busy" if busy else "Connected" if connected else "Offline")
            status.setStyleSheet("color:#6be8c3;background:#103938" if connected else "")

    def suggest(self, address):
        model = self.history.get(address, {}).get("model", "Choose profile")
        self.profile.setCurrentText(model)
        self.sync()

    def row(self, addr, state, info=None):
        info = info or {}
        i = self.address.findText(addr)
        if i < 0:
            self.address.addItem(addr)
            i = self.address.count() - 1
            self.table.insertRow(i)
        for j, t in enumerate(
            [
                addr,
                info.get("profile", info.get("model", "—")),
                info.get("manufacturer", "—"),
                info.get("model", "—"),
                info.get("firmware", "—"),
                state,
            ]
        ):
            item = W.QTableWidgetItem(t)
            item.setToolTip(t)
            self.table.setItem(i, j, item)

    def available(self):
        if not self.idle_confirmed.isChecked():
            self.main.log("VISA blocked. Confirm exclusive bench time on Instrument Connection first.")
            return False
        return True

    def discover(self):
        if not self.available():
            return
        if self.scanning or self.busy or self.sessions:
            return self.main.log("Finish pending operations and disconnect before scanning")
        self.scanning = True
        self.sync()
        self.idle_confirmed.setEnabled(False)
        backend = self.main.limits()["backend"]

        def done(r):
            self.scanning = False
            self.idle_confirmed.setEnabled(True)
            if "error" not in r:
                self.address.clear()
                self.table.setRowCount(0)
            self.details.setPlainText(r.get("error") or "VISA resource list updated. Confirm the correct instrument profile before connecting.")
            for d in r["resources"]:
                if d["address"].endswith("::INSTR") and d["address"] not in self.sessions:
                    addr = d["address"]
                    self.row(addr, "Listed • ID unverified", self.history.get(addr))
            self.sync()
            self.main.log(r.get("error", f"Listed {self.table.rowCount()} instruments"))

        self.main.background(lambda j: j.result.emit(enumerate_visa(backend)), done, lambda msg: done({"resources": [], "error": msg}))

    def address_key(self):
        return self.address.currentText().strip().upper()

    def connect_device(self):
        if not self.available():
            return
        if self.scanning:
            return self.main.log("Wait for discovery to finish")
        addr = self.address_key()
        profile = self.profile.currentText()
        if not addr or profile == "Choose profile":
            return self.main.log("Choose the address and matching profile first")
        saved = self.history.get(addr)
        if saved and profile != saved["model"]:
            return self.main.log("Profile conflicts with saved bench identity. Verify the address and update config/instruments.json offline.")
        if addr in self.sessions or addr in self.busy:
            return self.main.log("Disconnect before changing a profile")
        query = "ID?; then REV?;" if profile == "8565E" else "*IDN?"
        if (
            W.QMessageBox.question(
                self,
                "Identify resource",
                f"Confirm {addr} is compatible with {profile}.\nSend {query} to this address?",
            )
            != W.QMessageBox.Yes
        ):
            return
        cfg = self.main.limits()
        s = Session(profile, addr, cfg["backend"], cfg["timeout_ms"])
        self.call(s, "connect")

    def disconnect(self):
        self.selected("close")

    def read(self):
        self.selected("read")

    def snapshot(self, session=None):
        session = session or self.sessions.get(self.address_key())
        if session is None or session.profile != "8565E":
            return self.main.log("Select a connected 8565E first.")
        channel = self.channel.currentText()
        if (
            W.QMessageBox.question(
                self,
                "Existing 8565E trace",
                f"TR{channel}? enters View mode and can stop updates. Confirm linear frequency or zero span, dBm and no offsets. Binary scaling is unverified. Continue?",
            )
            == W.QMessageBox.Yes
        ):
            self.call(session, "snapshot" if channel == "A" else "snapshot_b")

    def selected(self, action):
        s = self.sessions.get(self.address_key())
        if s is None:
            return self.main.log("Select a connected address")
        if (
            s.profile == "SCPI-ID"
            and action != "close"
            or action.startswith("snapshot")
            and s.profile != "8565E"
        ):
            return self.main.log("Unavailable for this profile")
        self.call(s, action)

    def call(self, s, action, *, edits=None):
        addr = s.address
        if action == "off":
            run = self.main.scan2d.active
            if run is not None and s is run.source:
                self.main.scan2d.halt()
                return
            s.cancel_on.set()
            self.main.generator.invalidate()
        if addr in self.busy:
            if action == "off":
                self.pending_off.add(s)
                return self.main.log(addr + " • OFF queued. Check the front panel immediately.")
            return self.main.log("Resource busy")
        if action in ("on", "program"):
            s.cancel_on.clear()
        if action == "close" and s is self.main.analyzer.session:
            self.main.analyzer.stop()
        repeated = action.startswith("sweep") and bool(self.main.analyzer.running)
        self.busy.add(addr)
        self.main.refresh()
        self.idle_confirmed.setEnabled(False)

        def work(j):
            value = (
                s.connect()
                if action == "connect"
                else s.close()
                if action == "close"
                else s.execute(action, edits=edits)
            )
            j.result.emit(value)

        def done(value):
            self.busy.discard(addr)
            if action == "close":
                self.sessions.pop(addr, None)
                self.main.refresh()
                self.details.setPlainText(f"{addr} disconnected. Verify the front panel.")
                self.row(addr, "Disconnected", self.history.get(addr))
                if s.profile == "83650B":
                    self.rf.setText("Physical RF unknown after disconnect")
                return
            if s.io is None:
                self.row(addr, "Unknown")
                return
            self.sessions[addr] = s
            self.main.refresh()
            self.row(addr, "Connected", dict(s.info, profile=s.profile))
            if action == "connect":
                try:
                    directory = Path(__file__).resolve().parents[1] / "reports"
                    directory.mkdir(exist_ok=True)
                    path = directory / datetime.now().strftime(
                        "identity_%Y%m%d_%H%M%S_%f.json"
                    )
                    with path.open("x") as f:
                        json.dump(s.info, f, indent=2)
                    self.main.log("Identification saved to " + str(path))
                except OSError as exc:
                    self.main.log(str(exc))
            if action.startswith(("snapshot", "sweep")):
                x, y, m = value
                m.update(
                    s.info,
                    device="Spectrum", hold=self.main.analyzer.hold.currentText(),
                    timestamp=self.main.now(),
                    sample=self.main.sample(),
                    enbw_factor=self.main.limits()["enbw_factor"],
                )
                self.trace.freeze.setChecked(False)
                try:
                    self.trace.put((x, y, m))
                    self.main.analyzer.received(m)
                except Exception:
                    self.main.analyzer.stop()
                    raise
                if repeated:
                    return
                self.main.mapping.append_snapshot(x, y, m)
                self.details.setPlainText(readout("8565E", m))
                self.main.log(addr + " • " + m["channel"] + " received")
                return
            if action in ("off", "on", "read", "program", "full") and s.profile == "83650B":
                status = "Settings read"
                if action in ("on", "program"):
                    value, status = value
                    self.main.log(addr + " • " + status)
                elif action == "off":
                    status = value + ". Read Settings before enabling."
                self.main.generator.record(s, {"rf": "OFF"} if action == "off" else value, status)
                msg = value if action == "off" else "RF " + value["rf"]
                self.rf.setText(f"{addr}   •   {msg}   •   last read {self.main.now()}")
                self.main.log(addr + " " + msg)
            if action in ("read", "apply", "on", "program", "full"):
                if s.profile == "8565E":
                    message = ""
                    if action == "apply":
                        value, message = value
                        self.main.log(addr + " • " + message)
                    self.main.analyzer.populate(s, value, message)
                self.details.setPlainText(readout(s.profile, value))
            else:
                self.details.setPlainText(
                    f"Identified    {addr}    •    {s.info['model']}    •    Firmware {s.info['firmware']}\n"
                    "Open controls and click Read Settings to load the instrument." if action == "connect" else str(value)
                )
            self.main.log(addr + " • " + action + " completed")

        def error(msg):
            self.busy.discard(addr)
            if s.io is None:
                self.sessions.pop(addr, None)
                self.row(addr, "Unknown")
            if s is self.main.analyzer.session:
                self.main.analyzer.stop()
                self.main.analyzer.trace_status.setText("Request failed. Check front panel and log. Any plotted data is older.")
            self.main.generator.last.pop(s, None)
            self.main.refresh()
            if s.profile == "83650B":
                self.rf.setText(addr + " • RF UNKNOWN • check front panel")
            self.details.setPlainText(f"{addr}    {msg}\nCheck the physical panel before retrying.")
            self.main.log(addr + " • " + msg)
            if action == "apply":
                self.main.analyzer.status.setText(
                    "Apply failed. Check the analyzer front panel and reconnect. See the log."
                )

        def finish(callback, value):
            try:
                callback(value)
            finally:
                if s in self.pending_off:
                    self.pending_off.discard(s)
                    if self.sessions.get(addr) is s and s.io is not None:
                        self.call(s, "off")
                    else:
                        self.main.log(addr + " • OFF NOT VERIFIED. Use the physical RF switch.")
                self.main.refresh()
                released = not self.sessions and not self.busy
                self.idle_confirmed.setEnabled(released)
                if released:
                    self.idle_confirmed.setChecked(False)

        self.main.background(work, lambda value: finish(done, value),
                             lambda msg: finish(error, msg))

    def shutdown(self):
        sources = [s for s in self.sessions.values() if s.profile == "83650B"]
        self.rf.setText(
            "Physical RF unknown until verified. Check all sources locally."
        )
        if not sources:
            self.main.log("No identified 83650B connected. Physical RF unknown.")
        for s in sources:
            self.call(s, "off")


def readout(profile: str, data: dict) -> str:
    """Render a single settings readback without presenting it as a live monitor."""
    s = data
    if profile == "8565E":
        lines = [
            f"8565E   •   Display {s['start']/1e9:.10g} – {s['stop']/1e9:.10g} GHz    |    Center {s['center']/1e9:.10g} GHz    |    Span {s['span']/1e6:.10g} MHz",
            f"RBW {s['rbw']/1e3:g} kHz    |    VBW {s['vbw']/1e3:g} kHz    |    Sweep {s['duration']:g} s",
            f"Reference {s['reference']:g} {s['units']}    |    Attenuation {s['attenuation']:g} dB    |    Format {s['format']}",
        ]
        if "warning" in s:
            lines.append(s["warning"])
    else:
        lines = [
            f"83650B   •   {s['mode']}    |    CW setting {s['cw_hz']/1e9:.10g} GHz    |    Power {s['power_setting']:g} {s['power_unit']}    |    RF {s['rf']}",
            f"ALC {s['alc']}    |    Reference {s['reference_clock']}    |    Pulse {s['pulse_enabled']} ({s['pulse_source']})    |    Options {s['options']}",
        ]
        if "internal_duty" in s:
            lines.append(f"Internal PRF {s['internal_prf_hz']:g} Hz    |    Period {s['internal_period_s']*1e6:g} µs    |    Width {s['internal_width_s']*1e6:g} µs    |    Duty {s['internal_duty']:.3%}")
    return "\n".join(lines)
