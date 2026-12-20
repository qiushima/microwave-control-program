"""Common settings form. Every row retains its actual reading until the next read."""
from PySide6 import QtCore as C, QtWidgets as W

from gui.controls import F, T, Quantity, box, button, combo, number, scroll


def label(text, name="hint", wrap=False):
    w = W.QLabel(text)
    w.setObjectName(name)
    w.setTextFormat(C.Qt.PlainText)
    w.setWordWrap(wrap)
    return w


def card(*children):
    w = W.QFrame()
    w.setObjectName("card")
    layout = W.QVBoxLayout(w)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    for child in children:
        if child is None:
            layout.addStretch()
        else:
            layout.addWidget(child)
    return w


class Metrics(W.QFrame):
    def __init__(self, *titles):
        super().__init__()
        self.setObjectName("metrics")
        layout = W.QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        self.values = []
        for i, title in enumerate(titles):
            value = label("—", "metric")
            value.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
            self.values.append(value)
            if i:
                line = W.QFrame()
                line.setObjectName("separator")
                line.setFixedWidth(1)
                layout.addWidget(line)
            layout.addWidget(box(label(title.upper(), "caption"), value, vertical=True), 1)

    def show_values(self, *items):
        for i, value in enumerate(self.values):
            text = str(items[i]) if i < len(items) else "—"
            value.setText(text)
            value.setToolTip(text)


def engineering(v, units=F):
    for unit, factor in units.items():
        if abs(v) >= factor * (1-1e-12):
            return f"{v/factor:.12g} {unit}"
    return f"{v / list(units.values())[-1]:.10g} {list(units)[-1]}" if v else ("0 Hz" if units is F else "0 s")


class Editor(W.QTabWidget):
    edited = C.Signal()

    def __init__(self, pages, auto=()):
        super().__init__()
        self.setObjectName("editor")
        self.setUsesScrollButtons(True)
        self.inputs, self.actual, self.modes, self.labels, self.types = {}, {}, {}, {}, {}
        self.loading = True
        self.grids = {}
        for name, rows in pages.items():
            page = W.QWidget()
            grid = self.grids[name] = W.QGridLayout(page)
            grid.setColumnStretch(1, 1)
            grid.setSpacing(9)
            grid.setAlignment(C.Qt.AlignTop)
            for col, title in enumerate(["Setting  /  readback", "New value", "Action"]):
                grid.addWidget(label(title, "caption"), 0, col)
            for i, (key, title, kind) in enumerate(rows, 1):
                self.labels[key], self.types[key] = title, kind
                actual = self.actual[key] = label("—", "reading")
                actual.setWordWrap(True)
                caption = box(label(title, "field"), actual, vertical=True)
                caption.layout().setSpacing(1)
                if isinstance(kind, dict):
                    field = W.QComboBox()
                    for code, text in kind.items():
                        field.addItem(text, code)
                    field.setCurrentIndex(-1)
                    signal = field.currentIndexChanged
                elif kind in F or kind in T:
                    field = Quantity(0, T if kind in T else F, kind)
                    field.n.setMinimumWidth(90)
                    signal = field.n.valueChanged
                else:
                    field = number(0, -1e6, 1e6, 0 if kind == "count" else 2)
                    if kind != "count":
                        field.setSuffix(" " + kind)
                    signal = field.valueChanged
                self.inputs[key] = field
                signal.connect(lambda _, k=key: self.change(k))
                mode = self.modes[key] = combo(["Keep", "Manual", "Auto"] if key in auto
                                                else ["Keep", "Set"])
                mode.setToolTip("Keep skips this field. Editing a value selects it for Apply.")
                mode.currentIndexChanged.connect(lambda _, k=key: self.mode_change(k))
                for col, widget in enumerate([caption, field, mode]):
                    grid.addWidget(widget, i, col)
            self.addTab(scroll(page), name)
        self.loading = False
        self.data = {}
        self.setEnabled(False)

    def access(self, editable, *, offline=False):
        # Allow browsing the tabs offline. Inputs still require a real readback.
        self.setEnabled(editable or offline)
        for grid in self.grids.values():
            grid.parentWidget().setEnabled(editable)

    def extra(self, page, widget):
        grid = self.grids[page]
        grid.addWidget(widget, grid.rowCount(), 0, 1, 3)

    def text(self, key, value):
        kind = self.types[key]
        if value is None:
            return "—"
        if key in ("video_count", "delay") and value == 0:
            return "Off"
        if isinstance(kind, dict):
            return kind.get(value, str(value))
        if kind in F or kind in T:
            return engineering(value, F if kind in F else T)
        return f"{value:g}" if kind == "count" else f"{value:g} {kind}"

    def value(self, key):
        w = self.inputs[key]
        return w.currentData() if isinstance(w, W.QComboBox) else w.value()

    def set_value(self, key, v):
        w = self.inputs[key]
        if isinstance(w, W.QComboBox):
            w.setCurrentIndex(next((i for i in range(w.count()) if w.itemData(i) == v), -1))
        else:
            w.setValue(int(v) if isinstance(w, W.QSpinBox) and v is not None else (v or 0))
            if v is None:
                (w.n if isinstance(w, Quantity) else w).clear()

    def populate(self, data):
        self.loading = True
        self.data = data.copy()
        for key, field in self.inputs.items():
            v = data.get(key)
            allowed = v is not None
            text = self.text(key, v)
            if key in ("power_setting", "reference", "video_level"):
                unit = data.get("power_unit", data.get("units", "DBM"))
                if unit != "DBM" and allowed:
                    text, allowed = f"{v:g} {unit}", False
            if key == "am_depth" and data.get("am_units", "PCT") != "PCT" and allowed:
                text, allowed = f"{v:g} {data['am_units']}", False
            if data.get(key + "_auto") == "1":
                text += " · Auto"
            self.actual[key].setText(text)
            self.set_value(key, v if allowed else None)
            field.setEnabled(allowed)
            self.modes[key].setEnabled(allowed)
            self.modes[key].setCurrentIndex(0)
        self.loading = False

    def change(self, key):
        if self.loading:
            return
        self.loading = True
        self.modes[key].setCurrentIndex(1)
        self.loading = False
        self.edited.emit()

    def mode_change(self, key):
        if self.loading:
            return
        self.loading = True
        mode = self.modes[key].currentText()
        self.inputs[key].setEnabled(mode != "Auto")
        if mode == "Keep":
            self.set_value(key, self.data.get(key))
        self.loading = False
        self.edited.emit()

    def changes(self):
        return {k: ("AUTO" if w.currentText() == "Auto" else self.value(k))
                for k, w in self.modes.items() if w.currentIndex() != 0}

    def description(self, changes):
        return "   •   ".join(self.labels[k] + "  " + ("Auto" if v == "AUTO" else self.text(k, v))
                              for k, v in changes.items())

    def reset(self):
        self.populate(self.data)
        self.edited.emit()


def target_list(combo_box, addresses):
    combo_box.setPlaceholderText("No connection")
    if addresses == [combo_box.itemText(i) for i in range(combo_box.count())]:
        return
    old = combo_box.currentText()
    with C.QSignalBlocker(combo_box):
        combo_box.clear()
        combo_box.addItems(addresses)
        if old in addresses:
            combo_box.setCurrentText(old)
        elif addresses:
            combo_box.setCurrentIndex(0)


def split_controls(left, right, width=460):
    split = W.QSplitter()
    left.setMinimumWidth(360)
    split.addWidget(left)
    split.addWidget(right)
    split.setSizes([width, 1400-width])
    split.setStretchFactor(1, 1)
    split.setChildrenCollapsible(False)
    split.setHandleWidth(9)
    return split
