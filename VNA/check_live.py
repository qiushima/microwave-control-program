import csv
import tempfile
from pathlib import Path
import viewer as ui
import numpy as np

app = ui.W.QApplication([])
w = ui.Viewer()
w.show()
for button in (w.detect, w.read):
    button.click()
    while w.job is not None:
        app.processEvents()
        ui.C.QThread.msleep(20)
    print(w.device.text(), w.status.text())
    assert "37369D" in w.device.text()
w.fit_plots()
app.processEvents()
print(w.summary.text())
assert w.save.isEnabled()
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / "check.csv"
    ui.export(path, *w.trace)
    with path.open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len(w.lines[0].getData()[0]) > 0
    assert np.isclose(float(rows[0]["magnitude_dB"]), w.lines[0].getData()[1][0])
w.close()
