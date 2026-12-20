"""Offline averaging test using known complex samples."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import csv
from contextlib import nullcontext
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
import instrument
import viewer


class Fake:
    def __init__(self):
        self.commands = []
        self.n = 0

    def query(self, cmd):
        if cmd == "TRS;WFS;*OPC?":
            self.n += 1
            return "1"
        return {"HLD?": "0", "AOF?": "0", "FMX?": "0", "CON?": "0", "ONP": "2"}[cmd]

    def write(self, cmd):
        self.commands.append(cmd)

    def read_raw(self):
        values = {"OFV": "40000000,50000000", "OS21C": f"{self.n},1,1,0"}[self.commands[-1]]
        return f"#2{len(values):02}{values}".encode()


if __name__ == "__main__":
    app = viewer.W.QApplication([])
    w = viewer.Viewer()
    fake = Fake()

    def wait():
        while w.job:
            app.processEvents()
            viewer.C.QThread.msleep(5)

    with patch.object(instrument, "session", lambda: nullcontext((fake, "37369D"))):
        w.target.setValue(3)
        w.run.click()
        wait()
        assert fake.n == 3 and fake.commands[-1] == "CTN", w.status.text()
        assert np.allclose(w.trace[1][3][0, 1:], [2, 1, 10*np.log10(5), np.degrees(np.arctan(.5))])
        with TemporaryDirectory() as d:
            path = Path(d) / "avg.csv"
            instrument.export(path, *w.trace)
            with path.open() as f:
                assert next(csv.DictReader(f))["sweep_count"] == "3"
        w.mode.setCurrentIndex(1)
        w.target.setValue(1)
        w.delay.setValue(.3)
        w.run.click()
        wait()
        assert w.trace[1][-1] >= 1 and w.trace[1][-2] == fake.n - 3
        previous = w.trace
        w.run.click()
        w.stop.click()
        wait()
        assert w.trace is previous and "Stopped" in w.status.text()
        w.read.click()
        wait()
        assert len(w.trace[1]) == 4
    w.close()
    print("Count, complex mean, export, duration, cancellation and snapshot passed")
