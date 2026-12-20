from PySide6 import QtWidgets as W


F = {"GHz": 1e9, "MHz": 1e6, "kHz": 1e3, "Hz": 1}
T = {"s": 1, "ms": 1e-3, "µs": 1e-6, "ns": 1e-9}


def combo(items, selected=None):
    c = W.QComboBox()
    c.addItems(items)
    if selected is not None:
        c.setCurrentText(selected)
    return c


def button(label, fn):
    b = W.QPushButton(label)
    b.clicked.connect(lambda checked=False: fn())
    return b


def box(*items, vertical=False):
    w = W.QWidget()
    layout = (W.QVBoxLayout if vertical else W.QHBoxLayout)(w)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(W.QLabel(item) if isinstance(item, str) else item)
    return w


def scroll(w):
    a = W.QScrollArea()
    a.setWidgetResizable(True)
    a.setWidget(w)
    a.setFrameShape(W.QFrame.NoFrame)
    return a


def number(value, lo=-1e12, hi=1e12, digits=5):
    n = W.QDoubleSpinBox() if digits else W.QSpinBox()
    if digits:
        n.setDecimals(digits)
    n.setRange(lo, hi)
    n.setValue(value)
    n.setKeyboardTracking(False)
    n.setAccelerated(True)
    return n


class CompactSpin(W.QDoubleSpinBox):
    def textFromValue(self, value):
        return (
            self.locale()
            .toString(value, "f", self.decimals())
            .rstrip("0")
            .rstrip(self.locale().decimalPoint())
            if self.decimals()
            else str(int(value))
        )


class Quantity(W.QWidget):
    def __init__(self, value, units, unit):
        super().__init__()
        self.units = units
        self.unit = unit
        self.n = CompactSpin()
        self.n.setDecimals(10)
        self.n.setRange(0, 1e15)
        self.n.setKeyboardTracking(False)
        self.n.setValue(value / units[unit])
        self.n.setMinimumWidth(110)
        self.n.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.u = combo(list(units), unit)
        self.u.setFixedWidth(68)
        layout = W.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.n, 1)
        layout.addWidget(self.u)
        self.u.currentTextChanged.connect(self.convert)

    def convert(self, u):
        old = self.value()
        self.unit = u
        previous = self.n.blockSignals(True)
        try:
            self.setValue(old)
        finally:
            self.n.blockSignals(previous)

    def value(self):
        return self.n.value() * self.units[self.unit]

    def setValue(self, v):
        self.n.setValue(v / self.units[self.unit])
