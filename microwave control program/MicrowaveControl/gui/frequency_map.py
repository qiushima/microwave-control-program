"""Measured power map with a separate preview for the unfinished row."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore as C, QtWidgets as W

from acquisition.frequency_grid import INTERVALS
from gui.controls import box, button, combo, number
from gui.editor import label, engineering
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
        self.plot.showGrid(x=True,y=True,alpha=0.09)
        self.img = pg.ImageItem(axisOrder="row-major")
        self.plot.addItem(self.img)
        self.plot.setToolTip("When columns share a screen pixel, the map shows their strongest value. Zoom to inspect individual readings.")
        self.rendered = None
        self.plot.getViewBox().sigXRangeChanged.connect(self.paint_data)
        self.plot.getViewBox().sigResized.connect(self.paint_data)
        self.partial = pg.ImageItem(axisOrder="row-major")
        self.plot.addItem(self.partial)
        self.partial.hide()
        self.preview_count = 0
        self.dividers = pg.PlotCurveItem(pen=pg.mkPen("#344f67", style=C.Qt.DashLine))
        self.plot.addItem(self.dividers, ignoreBounds=True)
        self.guide = pg.TextItem(color="#91abc3", anchor=(0.5,0.5), fill="#0b131f")
        self.plot.addItem(self.guide, ignoreBounds=True)
        self.colors = pg.ColorBarItem(values=(-90, 0), colorMap="viridis", label="Power (dBm)",
                                      width=14, interactive=True, colorMapMenu=False)
        self.colors.setImageItem([self.img,self.partial], insert_in=self.plot.getPlotItem())
        self.colors.setToolTip("Drag the color scale to adjust contrast. Reset zoom restores auto levels.")
        self.colors.sigLevelsChangeFinished.connect(self.manual_levels)
        self.auto_levels = True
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
        self.trace.setClipToView(True)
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
        self.power = None
        self.auto_levels = True
        self.limits = None
        self.preview_count = 0
        self.partial.clear()
        self.partial.hide()
        self.colors.setLevels((-90,0))
        self.rendered = None
        self.img.clear()
        self.marker.hide()
        self.curve.clear()
        self.row.setEnabled(False)
        self.row.setMaximum(1)
        self.segments = (len(self.x)-1)//INTERVALS
        self.plan_title = f"Planned    {self.x[0]:.11g}–{self.x[-1]:.11g} GHz"
        self.title.setText(self.plan_title)
        self.title.setToolTip("")
        self.guide.setText("   1 sweep per row   " if self.segments == 1 else
                           f"   {self.segments} segments per row    •    {len(self.x):,} points   ")
        self.guide.setPos((self.x[0]+self.x[-1])/2, (self.y[0]+self.y[-1])/2)
        self.guide.show()
        self.dividers.clear()
        if 1 < self.segments <= 25:
            edges = self.x[INTERVALS:-1:INTERVALS]
            self.dividers.setData(np.repeat(edges, 2),
                np.tile([self.y[0],self.y[-1]], len(edges)), connect="pairs")
        self.dividers.show()
        self.stats.setText("Click a measured row to inspect its spectrum.")
        self.reset_zoom()
        if power is not None:
            self.power = power
            self.limits = (float(power.min()), float(power.max()))
            self.count = len(power)
            self.draw()

    def manual_levels(self, *_):
        self.auto_levels = False

    def reset_zoom(self):
        if self.x is None:
            return
        self.auto_levels = True
        if self.limits:
            self.set_levels(*self.limits)
        self.dx = (self.x[-1]-self.x[0])/(len(self.x)-1)
        self.dy = (self.y[-1]-self.y[0])/(len(self.y)-1)
        margin = (self.x[-1]-self.x[0])*.018
        self.plot.setRange(xRange=(self.x[0]-margin,self.x[-1]+margin),
                           yRange=(self.y[0]-self.dy/2,self.y[-1]+self.dy/2),padding=0)
        self.trace.enableAutoRange(axis="y")

    def set_levels(self, low, high):
        if self.auto_levels:
            self.colors.setLevels((low, max(low+.1, high)))

    def preview(self, row, index, x, y):
        # Keep a transient segment image separate from the rows committed on disk.
        if row != self.count or index != self.preview_count:
            raise ValueError("Out-of-order segment.")
        if index == 0:
            self.pending = np.empty(len(self.x))
            self.guide.hide()
            self.dividers.hide()
        skip = int(index > 0)
        end = (index+1)*INTERVALS+1
        self.pending[index*INTERVALS+skip:end] = y[skip:]
        self.preview_count += 1
        values = self.pending[:end]
        lo, hi = float(values.min()), float(values.max())
        if self.limits:
            lo, hi = min(lo,self.limits[0]), max(hi,self.limits[1])
        self.set_levels(lo,hi)
        self.paint_preview()
        self.partial.show()
        self.title.setText(f"Live    Row {row+1}    •    Segment {index+1} / {self.segments}")
        self.stats.setText(f"Preview    {engineering(x[0])} – {engineering(x[-1])}    •    Row not yet saved")
        self.curve.setData(self.x[:end],values)
        self.trace.enableAutoRange(axis="y")
        self.marker.hide()
        self.row.setEnabled(False)

    def clear_preview(self):
        if not self.preview_count:
            return
        self.preview_count = 0
        self.partial.clear()
        self.partial.hide()
        if self.count:
            self.draw()
        else:
            self.title.setText(self.plan_title)
            self.guide.show()
            self.dividers.show()
            self.curve.clear()
            self.stats.setText("No complete rows saved.")
            self.colors.setLevels((-90,0))

    def append(self, x, y, meta):
        if meta["generator"]["cw_hz"]/1e9 != self.y[self.count]:
            raise ValueError("Unexpected generator row in map.")
        self.preview_count = 0
        if self.count == 0:
            self.power = np.empty((len(self.y),len(self.x)),dtype=float)
            self.x = x/1e9
            self.reset_zoom()
        self.partial.hide()
        self.partial.clear()
        lo, hi = float(y.min()), float(y.max())
        if self.limits:
            lo, hi = min(lo,self.limits[0]), max(hi,self.limits[1])
        self.limits = (lo,hi)
        self.power[self.count] = y
        self.count += 1
        self.draw()

    def display_columns(self, data):
        # Nearest-neighbor image scaling can hide a narrow peak in a wide scan.
        # Reduce the visible columns only for rendering. Preserve the raw row.
        view = self.plot.getViewBox()
        start, end = view.viewRange()[0]
        width = data.shape[1]
        pixels = max(1, int(view.width()*width*self.dx/max(self.dx, end-start)))
        if pixels >= width:
            return data
        boundaries = np.rint(np.arange(pixels)*(width/pixels)).astype(int)
        return np.maximum.reduceat(data, boundaries, axis=1)

    def paint_data(self, *_):
        if self.x is None:
            return
        view = self.plot.getViewBox()
        left, right = view.viewRange()[0]
        key = (self.count, self.preview_count, int(view.width()), right-left)
        if key == self.rendered:
            return
        self.rendered = key
        if self.count:
            self.img.setImage(self.display_columns(self.power[:self.count]), autoLevels=False)
            self.img.setRect(C.QRectF(self.x[0]-self.dx/2, self.y[0]-self.dy/2,
                                      len(self.x)*self.dx, self.count*self.dy))
        if self.preview_count:
            self.paint_preview()

    def paint_preview(self):
        end = self.preview_count*INTERVALS+1
        self.partial.setImage(self.display_columns(self.pending[None,:end]),autoLevels=False)
        self.partial.setRect(C.QRectF(self.x[0]-self.dx/2, self.y[self.count]-self.dy/2,
                                      end*self.dx, self.dy))

    def draw(self):
        self.guide.hide()
        self.dividers.hide()
        self.set_levels(*self.limits)
        self.paint_data()
        self.row.setEnabled(True)
        self.row.setMaximum(self.count)
        self.row.setValue(self.count)
        self.title.setText(f"Saved    {self.count} / {len(self.y)} rows   •   {len(self.x):,} points per row")
        self.title.setToolTip(f"Analyzer step {engineering(self.dx*1e9)}    •    Generator step {engineering(self.dy*1e9)}")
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
        if self.count and not self.preview_count and event.button() == C.Qt.LeftButton and self.plot.plotItem.vb.sceneBoundingRect().contains(event.scenePos()):
            coord = self.plot.plotItem.vb.mapSceneToView(event.scenePos())
            index = round((coord.y()-self.y[0])/self.dy)
            if 0 <= index < self.count:
                self.row.setValue(index+1)
