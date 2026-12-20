import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore as C
from PySide6 import QtWidgets as W

from analysis.signal_tools import summary
from gui.controls import box, button, combo, number
from gui.plots import BLUE, ORANGE, graph


class Mapping(W.QWidget):
    def __init__(self):
        super().__init__()
        self.series = {}
        self.choose = combo([])
        self.cmap = combo(["viridis", "inferno", "plasma", "magma", "CET-L9"])
        self.metric = combo(
            [
                "peak_db",
                "peak_x",
                "integrated_dbm",
                "snr_db",
                "splitting_hz",
                "fwhm",
                "dip_x",
                "dip_db",
            ]
        )
        self.lo = number(-110, -400, 400, 1)
        self.hi = number(-30, -400, 400, 1)
        self.auto = W.QCheckBox("Auto")
        self.auto.setChecked(True)
        self.map = graph()
        self.img = pg.ImageItem(axisOrder="row-major")
        self.map.addItem(self.img)
        self.v = pg.InfiniteLine(angle=90, movable=True, pen=ORANGE)
        self.h = pg.InfiniteLine(angle=0, movable=True, pen=ORANGE)
        for line in (self.v, self.h):
            self.map.addItem(line)
            line.sigPositionChanged.connect(self.cut)
        self.row = graph()
        self.col = graph()
        self.trend = graph()
        self.status = W.QLabel()
        grid = W.QGridLayout(self)
        grid.addWidget(
            box(
                "8565E snapshots",
                button("Clear map", self.reset),
                self.choose,
                self.cmap,
                self.auto,
                self.lo,
                self.hi,
                self.metric,
            ),
            0,
            0,
            1,
            2,
        )
        for i, p in enumerate([self.map, self.col, self.row, self.trend]):
            grid.addWidget(p, i // 2 + 1, i % 2)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        grid.setRowStretch(1, 3)
        grid.setRowStretch(2, 2)
        grid.addWidget(self.status, 3, 0, 1, 2)
        for c in (self.choose, self.metric, self.cmap):
            c.currentIndexChanged.connect(self.refresh)
        for n in (self.lo, self.hi):
            n.valueChanged.connect(self.refresh)
        self.auto.toggled.connect(self.refresh)

    def reset(self):
        self.series.clear()
        self.choose.clear()
        self.img.clear()
        self.status.clear()
        for p in (self.row, self.col, self.trend):
            p.clear()

    def append_snapshot(self, x, y, m):
        """Keep manually requested traces grouped by device, sample and display grid."""
        signature = (m["address"], m["channel"], m["axis"], m["center"], m["span"],
                     m["duration"], m["rbw"], m["vbw"], m["attenuation"], m["reference"],
                     m["sample"], m["enbw_factor"], m.get("origin"), m.get("detector"))
        key = next((k for k, rows in self.series.items()
                    if rows[0][2]["signature"] == signature and np.array_equal(rows[0][0], x)), None)
        if key is None:
            key = f"{len(self.series)+1}  /  {m['channel']}  /  {m['center']/1e9:g} GHz"
            key += "  /  " + ("Single" if m.get("sweep_confirmed") else "Stored")
        data = self.series.setdefault(key, [])
        row = dict(m, signature=signature, first=len(data) + 1)
        data.append((x, y, row, summary(x, y, m)))
        if len(data) == 1:
            self.choose.addItem(key)
        self.choose.setCurrentText(key)
        self.refresh()

    def refresh(self, *_):
        data = self.series.get(self.choose.currentText(), [])
        if not data:
            return
        x, _, m, _ = data[0]
        time = m["axis"] == "s"
        axis = x * 1000 if time else x / 1e9
        self.axis = axis
        self.label = "Elapsed (ms)" if time else "Frequency (GHz)"
        self.ys = np.array([d[2]["first"] for d in data])
        self.axis_name = "Snapshot number"
        z = np.stack([d[1] for d in data])
        self.z = z
        self.level_unit = "dB" if m["device"] == "VNA" else "dBm"
        limits = (
            [float(z.min()), float(z.max())]
            if self.auto.isChecked()
            else [self.lo.value(), self.hi.value()]
        )
        if limits[1] <= limits[0]:
            limits[1] = limits[0] + 1e-6
        self.img.setColorMap(pg.colormap.get(self.cmap.currentText()))
        self.img.setImage(z, levels=limits)
        self.img.setRect(C.QRectF(-0.5, -0.5, len(axis), len(data)))

        def ticks(values):
            return [
                [
                    (int(i), f"{values[i]:.7g}")
                    for i in np.linspace(
                        0, len(values) - 1, min(len(values), 5), dtype=int
                    )
                ]
            ]

        self.map.getAxis("bottom").setTicks(ticks(axis))
        self.map.getAxis("left").setTicks(ticks(self.ys))
        self.map.getAxis("left").enableAutoSIPrefix(False)
        self.map.setLabel("bottom", self.label)
        self.map.setLabel("left", self.axis_name)
        self.map.setTitle(
            f"{m['origin']}    {limits[0]:.2f} to {limits[1]:.2f} {'dB' if m['device'] == 'VNA' else 'dBm'}"
        )
        if len(data) == 1:
            self.v.setValue(len(axis) // 2)
            self.h.setValue(0)
        self.v.setBounds([0, len(axis) - 1])
        self.h.setBounds([0, len(data) - 1])
        metric = self.metric.currentText()
        self.trend.clear()
        self.trend.plot(
            self.ys,
            [
                d[3].get(metric) if d[3].get(metric) is not None else np.nan
                for d in data
            ],
            pen=ORANGE,
            symbol="o",
            symbolSize=4,
        )
        self.trend.setLabel("bottom", self.axis_name)
        self.trend.setLabel(
            "left",
            {
                "peak_db": "Peak (" + self.level_unit + ")",
                "peak_x": "Peak (" + m["axis"] + ")",
                "dip_x": "Dip (" + m["axis"] + ")",
                "dip_db": "Dip (" + self.level_unit + ")",
                "fwhm": "FWHM (" + m["axis"] + ")",
            }.get(metric, metric.replace("_", " ")),
        )
        self.cut()

    def cut(self, *_):
        if not self.series or not hasattr(self, "z"):
            return
        r = int(np.clip(round(self.h.value()), 0, len(self.z) - 1))
        c = int(np.clip(round(self.v.value()), 0, len(self.axis) - 1))
        for p, x, y, label in [
            (self.row, self.axis, self.z[r], self.label),
            (self.col, self.ys, self.z[:, c], self.axis_name),
        ]:
            p.clear()
            p.plot(x, y, pen=BLUE)
            p.setLabel("bottom", label)
            p.setLabel("left", self.level_unit)
        self.status.setText(
            f"{self.axis_name}   {self.ys[r]:.8g}      /      {self.label}   {self.axis[c]:.9g}      /      Level   {self.z[r, c]:.4f}"
        )
