from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6 import QtWidgets as W
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgGenerator
from scipy.signal import find_peaks

from analysis.signal_tools import db, fit, process, summary
from gui.controls import box, button, combo, number, scroll
from storage.data_manager import ROOT, export, load_point, write_touchstone

BLUE = "#54d9fa"
ORANGE = "#ffb253"
GREEN = "#66e2a3"


def graph():
    p = pg.PlotWidget()
    p.showGrid(x=True, y=True, alpha=0.16)
    p.setMinimumSize(200, 130)
    p.getAxis("bottom").enableAutoSIPrefix(False)
    return p


def smith_grid(p):
    t = np.linspace(0, 2 * np.pi, 320)
    for r in (0, 0.2, 0.5, 1, 2, 5):
        p.plot((r + np.cos(t)) / (1 + r), np.sin(t) / (1 + r), pen="#34506b")
    for im in (0.2, 0.5, 1, 2, 5):
        for sign in (-1, 1):
            z = np.geomspace(1e-6, 1e3, 300) + 1j * im * sign
            g = (z - 1) / (z + 1)
            p.plot(g.real, g.imag, pen="#34506b")


class Trace(W.QWidget):
    def __init__(self, log, center=None, spectrum=False):
        super().__init__()
        self.log = log
        self.center = center
        self.data = None
        self.ref = None
        self.fit_record = None
        self.channels = {}
        self.peak_index = 0
        self.markers = []
        self.holds = {}
        self.plot = graph()
        self.residual = graph()
        self.residual.setMaximumHeight(145)
        self.residual.hide()
        self.residual.setXLink(self.plot)
        self.view = combo(
            [
                "Magnitude",
                "Phase",
                "Unwrapped",
                "Real",
                "Imaginary",
                "Group delay",
                "Smith",
            ]
        )
        self.operation = combo(["None", "Normalize", "Subtract"])
        self.filter = combo(["None", "Moving average", "Savitzky–Golay"])
        self.width = number(9, 3, 501, 0)
        self.metrics = W.QLabel("Waiting for a trace")
        self.metrics.setWordWrap(True)
        self.mark_text = W.QLabel()
        self.mark_text.setWordWrap(True)
        self.freeze = W.QCheckBox("Freeze")
        self.region = W.QCheckBox("Select fit region")
        self.region.toggled.connect(self.draw)
        self.result = W.QLabel()
        self.result.setWordWrap(True)
        self.overlay = W.QCheckBox("Overlay captured S")
        self.overlay.toggled.connect(self.draw)
        side = box(
            "MEASUREMENT",
            self.metrics,
            box(
                button("Peak", lambda: self.mark("peak")),
                button("Dip", lambda: self.mark("dip")),
            ),
            box(
                button("Next peak", lambda: self.mark("next")),
                button("Clear M", self.clear_marks),
            ),
            self.mark_text,
            vertical=True,
        )
        if center or spectrum:
            side.layout().addWidget(button("Marker → center", self.move_center))
        side.layout().addWidget(
            box(
                "REFERENCE",
                box(button("Capture", self.capture), button("Remove", self.remove)),
                self.operation,
                self.overlay,
                "SMOOTHING",
                self.filter,
                self.width,
                self.region,
                box(
                    button("Lorentzian", lambda: self.fitting(False)),
                    *([] if spectrum else [button("Complex", lambda: self.fitting(True))]),
                ),
                self.result,
                None,
                vertical=True,
            )
        )
        left = box(
            box(
                self.view,
                self.freeze,
                button("Reset view", lambda: self.plot.autoRange()),
                button("Clear", self.clear),
                button("Export", self.save),
            ),
            self.plot,
            self.residual,
            vertical=True,
        )
        split = W.QSplitter()
        split.addWidget(left)
        a = scroll(side)
        a.setMinimumWidth(195)
        split.addWidget(a)
        split.setStretchFactor(0, 1)
        split.setSizes([800, 222])
        W.QVBoxLayout(self).addWidget(split)
        if spectrum:
            self.overlay.setText("Overlay A / B")
            for w in (self.view, self.freeze):
                w.hide()
            self.plot.setLabel("bottom", "Frequency", units="GHz")
            self.plot.setLabel("left", "Power", units="dBm")
            self.plot.getAxis("left").enableAutoSIPrefix(False)
        for q in [self.view, self.filter, self.operation]:
            q.currentIndexChanged.connect(self.draw)
        self.width.valueChanged.connect(self.draw)
        self.plot.scene().sigMouseClicked.connect(self.clicked)

    def clear(self):
        self.data = self.ref = None
        self.holds.clear()
        self.channels.clear()
        self.plot.clear()
        self.residual.hide()
        self.metrics.clear()
        self.markers = []
        self.mark_text.clear()
        self.result.clear()

    def put(self, data):
        if self.freeze.isChecked():
            return
        x, y, m = data
        if (
            self.data is None
            or not np.array_equal(x, self.data[0])
            or self.data[2]["origin"] != m["origin"]
            or self.data[2].get("address") != m.get("address")
            or self.data[2].get("sample") != m.get("sample")
            or self.data[2]["axis"] != m["axis"]
            or (m["axis"] == "s" and self.data[2]["center"] != m["center"])
        ):
            self.channels.clear()
            self.markers = []
            self.mark_text.clear()
            self.holds.clear()
            if self.data is not None:
                self.plot.enableAutoRange()
            self.ref = None
        self.data = data
        self.channels[m["channel"]] = y
        hold = m.get("hold", "Clear write")
        key = m["channel"]
        if hold == "Clear write":
            self.holds.pop(key, None)
        else:
            self.holds[key] = (np.maximum if hold == "Max hold" else np.minimum)(
                self.holds.get(key, y), y
            )
        self.draw()

    def capture(self):
        if self.data:
            self.ref = self.data[1].copy()
            self.draw()

    def remove(self):
        self.ref = None
        self.operation.setCurrentIndex(0)
        self.draw()

    def processed(self):
        x, y, m = self.data
        return process(
            self.holds.get(m["channel"], y),
            self.ref,
            self.operation.currentText(),
            self.filter.currentText(),
            self.width.value(),
        )

    def draw(self, *_):
        if not self.data:
            return
        x, y, m = self.data
        p = self.plot
        v = self.view.currentText()
        if (not np.iscomplexobj(y) and v != "Magnitude") or (m["axis"] == "s" and v == "Group delay"):
            self.view.setCurrentIndex(0)
            return
        try:
            z = self.processed()
        except ValueError as e:
            self.operation.setCurrentIndex(0)
            self.log(str(e))
            return
        self.result.clear()
        self.fit_record = None
        self.residual.hide()
        old = (
            self.roi.getRegion()
            if hasattr(self, "roi") and self.roi in p.listDataItems() + p.plotItem.items
            else None
        )
        p.clear()
        p.setAspectLocked(v == "Smith")
        self.scale = 1e9 if m["axis"] == "Hz" else 0.001
        self.unit = "GHz" if m["axis"] == "Hz" else "ms"
        self.xx = x / self.scale
        self.yunit = (
            "dB"
            if np.iscomplexobj(y) or self.operation.currentText() == "Normalize"
            else "dBm"
        )
        if v == "Smith":
            smith_grid(p)
            p.setLabel("bottom", "Real Γ")
            p.setLabel("left", "Imaginary Γ")
        else:
            p.setLabel(
                "bottom",
                "Frequency (GHz)" if m["axis"] == "Hz" else "Elapsed time (ms)",
            )
            p.setLabel(
                "left",
                {
                    "Magnitude": self.yunit,
                    "Phase": "Phase (°)",
                    "Unwrapped": "Phase (°)",
                    "Group delay": "Delay (ns)",
                }.get(v, v),
            )

        def curve(a, color, width=1):
            if v == "Smith":
                p.plot(a.real, a.imag, pen=pg.mkPen(color, width=width))
                return a.imag
            b = {
                "Magnitude": lambda: db(a),
                "Phase": lambda: np.angle(a, deg=True),
                "Unwrapped": lambda: np.rad2deg(np.unwrap(np.angle(a))),
                "Real": lambda: a.real,
                "Imaginary": lambda: a.imag,
                "Group delay": lambda: (
                    -np.gradient(np.unwrap(np.angle(a)), x) * 1e9 / (2 * np.pi)
                ),
            }[v]()
            p.plot(self.xx, b, pen=pg.mkPen(color, width=width))
            return b

        p.setTitle(f"{m['origin']}   /   {m['channel']}", color=BLUE, size="11pt")
        if self.overlay.isChecked():
            for (k, a), c in zip(
                self.channels.items(), [ORANGE, GREEN, "#bf8fff", "#ff7891"]
            ):
                if k != m["channel"]:
                    curve(a, c)
        if self.ref is not None:
            curve(self.ref, ORANGE)
        if not np.array_equal(z, y):
            curve(y, "#77889f")
        self.yy = curve(z, BLUE, 1.8)
        if self.region.isChecked() and v == "Magnitude":
            a, b = self.xx[0], self.xx[-1]
            self.roi = pg.LinearRegionItem(
                old
                if old and a <= old[0] < old[1] <= b
                else [a + 0.25 * (b - a), a + 0.75 * (b - a)],
                bounds=[a, b],
                brush=(80, 160, 240, 30),
            )
            p.addItem(self.roi)
        stats = summary(x, y, m)
        axis_unit = m["axis"]
        level_unit = "dB" if np.iscomplexobj(y) else "dBm"
        labels = {
            "peak_x": "Peak (" + axis_unit + ")",
            "dip_x": "Dip (" + axis_unit + ")",
            "peak_db": "Peak (" + level_unit + ")",
            "dip_db": "Dip (" + level_unit + ")",
            "fwhm": "FWHM (" + axis_unit + ")",
            "Q_est": "Est. Q",
            "noise_dbm": "Floor (dBm)",
            "snr_db": "SNR (dB)",
            "integrated_dbm": "Integral (dBm)",
            "splitting_hz": "Separation (Hz)",
        }
        self.metrics.setText(
            "Raw trace\n"
            + "\n".join(
                f"{labels.get(k, k)}   {val:.7g}"
                for k, val in stats.items()
                if val is not None
            )
        )
        self.show_markers()

    def clicked(self, e):
        if self.data and e.double() and self.view.currentText() != "Smith":
            pos = self.plot.plotItem.vb.mapSceneToView(e.scenePos())
            self.add_mark(int(np.argmin(abs(self.xx - pos.x()))))

    def mark(self, kind):
        if not self.data or self.view.currentText() == "Smith":
            return
        if kind == "next":
            peaks = find_peaks(self.yy)[0]
            if not peaks.size:
                return
            peaks = peaks[np.argsort(self.yy[peaks])[::-1]]
            self.peak_index = (self.peak_index + 1) % len(peaks)
            i = peaks[self.peak_index]
        else:
            self.peak_index = 0
            i = np.argmax(self.yy) if kind == "peak" else np.argmin(self.yy)
        self.add_mark(i)

    def add_mark(self, i):
        self.markers = (self.markers + [i])[-5:]
        self.draw()

    def clear_marks(self):
        self.markers = []
        self.mark_text.clear()
        self.draw()

    def show_markers(self):
        if self.view.currentText() == "Smith":
            self.mark_text.clear()
            return
        lines = []
        for n, i in enumerate(self.markers):
            self.plot.addLine(x=self.xx[i], pen=ORANGE)
            suffix = self.yunit if self.view.currentText() == "Magnitude" else ""
            lines.append(f"M{n + 1}   {self.xx[i]:.10g} {self.unit}\n{self.yy[i]:.5g} {suffix}")
        if len(lines) > 1:
            a, b = self.markers[-2:]
            lines.append(
                f"Δ {self.xx[b] - self.xx[a]:.6g} {self.unit}   /   {self.yy[b] - self.yy[a]:.5g}"
            )
        self.mark_text.setText("\n".join(lines))

    def move_center(self):
        if self.markers and self.unit == "GHz" and self.center.isEnabled():
            self.center.setValue(self.data[0][self.markers[-1]])

    def fitting(self, complex_fit):
        if not self.data:
            return
        try:
            self.view.setCurrentIndex(0)
            self.draw()
            x, y, m = self.data
            if (
                m["axis"] != "Hz"
                or self.operation.currentText() == "Normalize"
                and not np.iscomplexobj(y)
            ):
                raise ValueError("Select a frequency trace in dBm or complex S")
            a, b = (
                self.roi.getRegion()
                if self.region.isChecked()
                else (self.xx[0], self.xx[-1])
            )
            use = (self.xx >= a) & (self.xx <= b)
            params, pred = fit(x[use], self.processed()[use], complex_fit)
            self.fit_record = dict(
                model="complex pole" if complex_fit else "Lorentzian power",
                parameters={k: float(v) for k, v in params.items()},
                frequency_hz=x[use], predicted_db=pred,
                residual_db=self.yy[use] - pred,
            )
            self.plot.plot(self.xx[use], pred, pen=pg.mkPen(GREEN, width=2))
            self.residual.clear()
            self.residual.plot(self.xx[use], self.yy[use] - pred, pen=ORANGE)
            self.residual.setLabel("left", "Residual (dB)")
            self.residual.show()
            self.result.setText(
                "\n".join(
                    f"{k}   {params[k]:.8g}\n± {params[k + '_se']:.4g} {'' if k == 'Q' else 'Hz'}"
                    for k in ["center", "width", "Q"]
                )
            )
        except Exception as e:
            self.log(str(e))

    def load(self):
        name = W.QFileDialog.getOpenFileName(
            self, "Open raw point", str(ROOT), "HDF5 (*.h5)"
        )[0]
        if name:
            try:
                self.freeze.setChecked(False)
                self.put(load_point(name))
            except Exception as e:
                self.log(str(e))

    def save(self):
        if not self.data:
            return self.log("Acquire or load a trace first")
        x, y, m = self.data
        ROOT.mkdir(exist_ok=True)
        name = W.QFileDialog.getSaveFileName(
            self,
            "Export a new file",
            str(ROOT / (m["origin"].split()[0] + "_" + m["channel"] + ".h5")),
            "HDF5 (*.h5);;CSV (*.csv);;NumPy (*.npz);;Image (*.png);;Vector (*.svg);;Touchstone (*.s1p *.s2p)",
        )[0]
        if not name:
            return
        try:
            path = Path(name)
            ext = path.suffix.lower()
            if path.exists():
                raise ValueError("Choose a new filename. Existing data preserved.")
            if ext in (".png", ".svg"):
                buffer = QBuffer()
                buffer.open(QIODevice.WriteOnly)
                if ext == ".png":
                    if not self.plot.grab().save(buffer, "PNG"):
                        raise ValueError("PNG encoding failed")
                else:
                    generator = QSvgGenerator()
                    generator.setOutputDevice(buffer)
                    generator.setSize(self.plot.size())
                    generator.setViewBox(self.plot.rect())
                    painter = QPainter(generator)
                    try:
                        self.plot.render(painter)
                    finally:
                        painter.end()
                with path.open("xb") as f:
                    f.write(bytes(buffer.data()))
                buffer.close()
            elif ext in (".s1p", ".s2p") and m["axis"] != "Hz":
                raise ValueError("Touchstone requires a frequency axis")
            elif ext == ".s2p":
                write_touchstone(path, x, self.channels, m["origin"])
            else:
                export(
                    path,
                    x,
                    y,
                    dict(
                        m,
                        processing=[
                            self.operation.currentText(),
                            self.filter.currentText(),
                            self.width.value(),
                        ],
                    ),
                    self.processed(),
                    fit_record=self.fit_record, reference=self.ref,
                )
            self.log("Exported " + name)
        except Exception as e:
            self.log(str(e))
