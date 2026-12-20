"""Offline power and save-folder regression check."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import instrument
import viewer
from check_average import Fake


class PowerFake(Fake):
    level = 0
    def query(self, cmd):
        values = {"OID":"37369D,0.04,40,-20,0,005.06", "PWR?":str(self.level),
                  "P1P?":str(self.level - 7)}
        return values[cmd] if cmd in values else super().query(cmd)

    def write(self, cmd):
        super().write(cmd)
        if cmd.startswith("PWR "):
            self.level = float(cmd.split()[1])


if __name__ == "__main__":
    app = viewer.W.QApplication([])
    fake = PowerFake()
    def click(btn):
        btn.click()
        while w.job:
            app.processEvents()
            viewer.C.QThread.msleep(5)

    with TemporaryDirectory() as tmp, patch.object(viewer, "HERE", Path(tmp)), patch.object(
            instrument, "session", lambda: nullcontext((fake, "37369D"))):
        w = viewer.Viewer()
        click(w.read_power)
        assert "-7 dBm" in w.power_info.text() and not fake.commands
        for value in ("-21","1","nan","-1.333"):
            w.power.setText(value)
            click(w.apply_power)
            assert not fake.commands
        w.power.setText("-5.5")
        click(w.apply_power)
        assert fake.commands == ["PWR -5.50 DB"] and "-12.5 dBm" in w.power_info.text()
        click(w.read)
        folder = Path(tmp) / "new folder"
        folder.mkdir()
        path = folder / "trace.csv"
        with patch.object(viewer.W.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            w.save_csv()
        assert path.exists()
        w.close()
        w = viewer.Viewer()
        click(w.read)
        with patch.object(viewer.W.QFileDialog, "getSaveFileName", return_value=("", "")) as dialog:
            w.save_csv()
            assert Path(dialog.call_args.args[2]).parent == folder.resolve()
        w.close()
    print("Power read, limits, write, verification and save folder persistence passed")
