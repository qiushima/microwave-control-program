"""Live analyzer-by-generator power map. Only completed measurements are displayed."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore as C, QtWidgets as W

from gui.controls import box, button, combo, number
from gui.editor import label
from gui.plots import BLUE, ORANGE, graph


class FrequencyMap(W.QWidget):
    def __init__(self):
        super().__init__()
        self.count = 0
        self.x = self.y = self.power = None
        self.plot = graph()
        self.plot.setLabel("bottom", "Analyzer frequency (GHz)")
        self.plot.setLabel("left", "Generator frequency (GHz)")
        self.plot.getAxis("left").enableAutoSIPrefix(False)
        self.plot.showGrid(x=False,y=False)
        self.img = pg.ImageItem(axisOrder="row-major")
        self.plot.addItem(self.img)
        self.colors = pg.ColorBarItem(values=(-90, 0), colorMap="viridis", label="Power (dBm)",
                                      width=14, interactive=False, colorMapMenu=False)
        self.colors.setImageItem(self.img, insert_in=self.plot.getPlotItem())
        self.marker = pg.InfiniteLine(angle=0, pen=pg.mkPen(ORANGE, width=1.4))
        self.plot.addItem(self.marker, ignoreBounds=True)
        self.marker.hide()
        self.plot.scene().sigMouseClicked.connect(self.pick)
        self.title = label("No spectra recorded", "reading")
        self.cmap = combo(["viridis", "inferno", "plasma", "CET-L9"])
        self.cmap.currentTextChanged.connect(lambda name:self.colors.setColorMap(pg.colormap.get(name)))
        self.row = number(1, 1, 1, 0)
        self.row.setEnabled(False)
        self.row.valueChanged.connect(self.show_row)
        self.trace = graph()
        self.trace.setMinimumHeight(88)
        self.trace.setLabel("bottom", "Analyzer frequency (GHz)")
        self.trace.setLabel("left", "dBm")
        self.trace.setXLink(self.plot)
        self.curve = self.trace.plot(pen=pg.mkPen(BLUE, width=1.6))
        self.stats = label("Click a measured row to inspect its spectrum.", "hint")
        split = W.QSplitter(C.Qt.Vertical)
        split.addWidget(self.plot)
        split.addWidget(box(box("Row", self.row, self.stats, None), self.trace, vertical=True))
        split.setSizes([350,165])
        split.setChildrenCollapsible(False)
        lay = W.QVBoxLayout(self)
        lay.setContentsMargins(8,0,0,0)
        lay.addWidget(box(self.title,None,self.cmap,button("Reset zoom",self.reset_zoom)))
        lay.addWidget(split,1)

    def prepare(self, x_hz, y_hz, power=None):
        self.x, self.y = np.asarray(x_hz)/1e9, np.asarray(y_hz)/1e9
        self.count = 0
        self.power = np.empty((len(self.y),len(self.x)), dtype=float)
        self.img.clear()
        self.marker.hide()
        self.curve.clear()
        self.row.setEnabled(False)
        self.row.setMaximum(1)
        self.title.setText(f"Planned    {len(self.y)} × {len(self.x)}   •   {self.x[0]:g}–{self.x[-1]:g} GHz")
        self.stats.setText("Click a measured row to inspect its spectrum.")
        self.reset_zoom()
        if power is not None:
            self.power[:len(power)] = power
            self.count = len(power)
            self.draw()

    def reset_zoom(self):
        if self.x is None:
            return
        self.dx, self.dy = self.x[1]-self.x[0], self.y[1]-self.y[0]
        self.plot.setRange(xRange=(self.x[0]-self.dx*8,self.x[-1]+self.dx*8),
                           yRange=(self.y[0]-self.dy/2,self.y[-1]+self.dy/2),padding=0)
        self.trace.enableAutoRange(axis="y")

    def append(self, x, y, meta):
        if meta["generator"]["cw_hz"]/1e9 != self.y[self.count]:
            raise ValueError("Unexpected generator row in map.")
        if self.count == 0:
            self.x = x/1e9
            self.reset_zoom()
        self.power[self.count] = y
        self.count += 1
        self.draw()

    def draw(self):
        z = self.power[:self.count]
        low, high = float(z.min()), float(z.max())
        self.colors.setLevels((low, max(low+0.1,high)))
        self.img.setImage(z, autoLevels=False)
        self.img.setRect(C.QRectF(self.x[0]-self.dx/2, self.y[0]-self.dy/2,
                                  len(self.x)*self.dx, self.count*self.dy))
        self.row.setEnabled(True)
        self.row.setMaximum(self.count)
        self.row.setValue(self.count)
        self.title.setText(f"Measured power    {self.count} / {len(self.y)} spectra")
        self.show_row()

    def show_row(self, *_):
        i = self.row.value()-1
        if not 0 <= i < self.count:
            return
        self.marker.setValue(self.y[i])
        self.marker.show()
        z = self.power[i]
        self.curve.setData(self.x,z)
        k = int(np.argmax(z))
        self.stats.setText(f"Generator   {self.y[i]:.10g} GHz     •     Peak   {z[k]:.2f} dBm at {self.x[k]:.9g} GHz")

    def pick(self, event):
        if self.count and event.button() == C.Qt.LeftButton and self.plot.plotItem.vb.sceneBoundingRect().contains(event.scenePos()):
            coord = self.plot.plotItem.vb.mapSceneToView(event.scenePos())
            index = round((coord.y()-self.y[0])/self.dy)
            if 0 <= index < self.count:
                self.row.setValue(index+1)
