"""Offline range-control test. No VISA session is opened."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from contextlib import nullcontext
from unittest.mock import patch
import instrument
import viewer


class FakeVNA:
    def __init__(self):
        self.bounds = [1., 2.]
        self.calls = []

    def query(self, command):
        return str(self.bounds[["SRT?", "STP?"].index(command)] * 1e9)

    def write(self, command):
        key, value, unit = command.split()
        assert unit == "GHZ"
        self.calls.append(key)
        self.bounds[["SRT", "STP"].index(key)] = float(value)
        instrument.validate(*self.bounds)


if __name__ == "__main__":
    app = viewer.W.QApplication([])
    window = viewer.Viewer()
    fake = FakeVNA()

    def click(button):
        button.click()
        while window.job:
            app.processEvents()
            viewer.C.QThread.msleep(5)

    with patch.object(instrument, "session", lambda: nullcontext((fake, "37369D"))):
        click(window.fetch)
        assert [f.text() for f in window.fields] == ["1", "2"]
        for bounds in [(3, 4), (.05, 2.5), (.04, 40)]:
            for field, val in zip(window.fields, bounds):
                field.setText(str(val))
            click(window.apply)
            assert "verified at" in window.status.text(), window.status.text()
            assert fake.bounds == list(bounds)
        assert fake.calls == ["STP", "SRT", "SRT", "STP", "SRT", "STP"]
        for bounds in [(0, 1), (2, 2), (3, 2), (1, 41), ("", 5)]:
            for field, val in zip(window.fields, bounds):
                field.setText(str(val))
            click(window.apply)
            assert len(fake.calls) == 6
    window.close()
    print("Offline GUI range tests passed")
