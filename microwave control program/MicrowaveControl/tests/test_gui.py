import os
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from unittest.mock import patch

from PySide6 import QtWidgets as W

from gui.controls import F, Quantity
from gui.main_window import MainWindow

app = W.QApplication.instance() or W.QApplication([])


class Gui(unittest.TestCase):
    def setUp(self):
        self.w = MainWindow()
        self.w.show()
        app.processEvents()

    def tearDown(self):
        self.idle()
        self.w.close()
        app.processEvents()

    def idle(self):
        until = time.monotonic() + 12
        while self.w.jobs and time.monotonic() < until:
            app.processEvents()
            time.sleep(0.005)
        self.assertFalse(self.w.jobs)

    def test_units(self):
        w = Quantity(2e9, F, "GHz")
        w.u.setCurrentText("kHz")
        self.assertAlmostEqual(w.n.value(), 2e6)

    def test_startup(self):
        self.assertIs(self.w.tabs.currentWidget(), self.w.conn)
        self.assertIsNone(self.w.conn.trace.data)
        self.assertIsNone(self.w.analysis.data)
        self.assertFalse(self.w.mapping.series)
        self.assertFalse(self.w.conn.sessions)
        self.assertFalse(self.w.conn.idle_confirmed.isChecked())

    def test_snapshot_map(self):
        w = self.w
        c = w.conn
        with (tempfile.TemporaryDirectory() as td,
              patch("gui.connection.__file__", str(Path(td) / "gui" / "connection.py")),
              patch("pyvisa.ResourceManager") as rm,
              patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes)):
            io = rm.return_value.open_resource.return_value
            answers = dict(ID="HP8565E", REV="123", FA="1E9", FB="2E9",
                           CF="1.5E9", SP="1E9", AUNITS="DBM", TDF="P",
                           TRA=",".join(["-40"]*601))
            io.query.side_effect = lambda cmd: answers.get(cmd[:-2], "1")
            c.idle_confirmed.setChecked(True)
            c.address.setCurrentText("GPIB0::30::INSTR")
            c.connect_device()
            self.idle()
            for _ in range(2):
                c.snapshot()
                self.idle()
            self.assertEqual(w.mapping.z.shape, (2, 601), w.console.toPlainText())
            w.copy_trace()
            self.assertEqual(w.analysis.data[2]["model"], "8565E")
            w.mapping.reset()
            self.assertFalse(w.mapping.series)
            c.disconnect()
            self.idle()

    def test_images(self):
        import numpy as np
        t = self.w.analysis
        t.put((np.arange(3.), np.full(3, -30.), dict(
            channel="A", origin="TEST", axis="Hz", rbw=1)))
        with tempfile.TemporaryDirectory() as d:
            for ext in (".png", ".svg"):
                path = Path(d) / ("test" + ext)
                with patch.object(
                    W.QFileDialog, "getSaveFileName", return_value=(str(path), "")
                ):
                    t.save()
                self.assertGreater(path.stat().st_size, 500)

    def test_connection(self):
        w = self.w
        c = w.conn
        with (
            tempfile.TemporaryDirectory() as td,
            patch("gui.connection.__file__", str(Path(td) / "gui" / "connection.py")),
            patch("pyvisa.ResourceManager") as mock,
            patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes),
        ):
            io = mock.return_value.open_resource.return_value
            io.query.side_effect = ["HP,83650B,123,1.0", "1", "CW", "12345", "001, 002", "DBM", "-15", "1", "INT", "0", "INT", "2e-6", "1e-6", "0"]
            c.address.setCurrentText("GPIB0::9::INSTR")
            c.profile.setCurrentText("83650B")
            c.idle_confirmed.setChecked(True)
            c.connect_device()
            self.idle()
            self.assertEqual(len(c.sessions), 1, w.console.toPlainText())
            c.read()
            self.idle()
            self.assertIn("RF ON", c.rf.text())
            self.assertIn("50.000%", c.details.toPlainText())
            w.emergency()
            self.idle()
            self.assertIn("RF OFF", c.rf.text())
            io.write.assert_called_once_with("POWER:STATE OFF")
            c.disconnect()
            self.idle()
            self.assertFalse(c.sessions)

    @patch("pyvisa.ResourceManager")
    def test_offline_and_window_close(self, factory):
        c = self.w.conn
        c.discover()
        c.connect_device()
        self.w.emergency()
        factory.assert_not_called()
        c.idle_confirmed.setChecked(True)
        io = factory.return_value.open_resource.return_value
        io.query.side_effect = ["HP8565E,001", "123"]
        c.address.setCurrentText("GPIB0::30::INSTR")
        c.profile.setCurrentText("8565E")
        with (tempfile.TemporaryDirectory() as td,
              patch("gui.connection.__file__", str(Path(td) / "gui" / "connection.py")),
              patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes)):
            c.connect_device()
            self.idle()
            self.assertTrue(c.sessions)
            self.w.close()
            self.idle()
            self.assertFalse(c.sessions)
            io.close.assert_called_once()
            factory.return_value.close.assert_called_once()
            io.write.assert_not_called()

    def test_fit_export(self):
        import h5py
        import numpy as np
        t = self.w.analysis
        x = np.linspace(5.9e9, 6.1e9, 801)
        y = 1 - 0.8 / (1 + 2j * (x - 6e9) / 5e6)
        t.put((x, y, dict(origin="TEST", channel="S21", axis="Hz")))
        t.capture()
        t.fitting(True)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "fit.h5"
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
                t.save()
            with h5py.File(path) as file:
                self.assertAlmostEqual(file["fit"].attrs["center"], 6e9, delta=1e5)
                self.assertEqual(file["fit/residual_db"].shape, (801,))
                self.assertEqual(file["reference/y"].shape, (801,))

    def test_analyzer_settings(self):
        w = self.w
        c, panel = w.conn, w.analyzer
        self.assertFalse(panel.apply.isEnabled())
        with (tempfile.TemporaryDirectory() as td,
              patch("gui.connection.__file__", str(Path(td) / "gui" / "connection.py")),
              patch("pyvisa.ResourceManager") as rm,
              patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes) as confirm):
            io = rm.return_value.open_resource.return_value
            answers = dict(ID="HP8565E", REV="990108", FA="-100000050", FB="12100000050",
                           CF="6E9", SP="12200000100", AUNITS="DBM", TDF="P",
                           RB="1E6", VB="1E6", RL="0", AT="10", ST="0.25",
                           SS="1E6", LG="10", VAVG="1", FOFFSET="0", ROFFSET="0",
                           TM="FREE", DET="POS", MEAS="CONTS", TRIGPOL="POS", FREF="INT", DLYSWP="0", VTL="-15")
            io.query.side_effect = lambda cmd: answers[cmd[:-2]]
            c.idle_confirmed.setChecked(True)
            c.address.setCurrentText("GPIB0::30::INSTR")
            c.connect_device()
            self.idle()
            w.tabs.setCurrentWidget(panel)
            self.assertTrue(panel.read.isEnabled())
            self.assertFalse(panel.fields.isEnabled())
            panel.read.click()
            self.idle()
            self.assertEqual(panel.actual["center"].text(), "6 GHz")
            panel.inputs["center"].u.setCurrentText("MHz")
            self.assertEqual(panel.changes(), {})
            panel.inputs["center"].n.setValue(10000)
            panel.inputs["span"].n.setValue(100)
            panel.inputs["rbw"].setCurrentText("100 kHz")
            panel.inputs["vbw"].setCurrentText("30 kHz")
            self.assertTrue(panel.apply.isEnabled(), panel.review.text())
            self.assertIn("9.95 GHz – 10.05 GHz", panel.review.text())
            confirm.return_value = W.QMessageBox.No
            panel.apply.click()
            io.write.assert_not_called()
            confirm.return_value = W.QMessageBox.Yes
            io.write.side_effect = lambda cmd: answers.update({cmd[:2]: cmd[3:-3]})
            panel.apply.click()
            self.idle()
            self.assertEqual([c.args[0] for c in io.write.call_args_list],
                             ["SP 100000000HZ;", "CF 10000000000HZ;", "RB 100000HZ;", "VB 30000HZ;"])
            self.assertEqual(panel.actual["center"].text(), "10 GHz")
            self.assertFalse(panel.apply.isEnabled())
            self.assertIn("matches", panel.status.text())
            c.disconnect()
            self.idle()
            self.assertIsNone(panel.baseline)
            self.assertFalse(panel.read.isEnabled())

    def test_physical_output_controls_with_mock_visa(self):
        w = self.w
        c, panel = w.conn, w.generator
        self.assertFalse(panel.on.isEnabled())
        self.assertFalse(panel.off.isEnabled())
        with (tempfile.TemporaryDirectory() as td,
              patch("gui.connection.__file__", str(Path(td) / "gui" / "connection.py")),
              patch("pyvisa.ResourceManager") as rm,
              patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes),
              patch.object(W.QMessageBox, "warning", return_value=W.QMessageBox.No) as confirm):
            io = rm.return_value.open_resource.return_value
            replies = {"*IDN?":"HP,83650B,123,1", "FREQ:MODE?":"CW", "FREQ:CW?":"6E9",
                       "UNIT:POW?":"DBM", "POW:LEV?":"-20", "POW:ALC:STAT?":"1",
                       "POW:MODE?":"FIX", "POW:ALC:SOUR?":"INT"}
            io.query.side_effect = lambda cmd: replies.get(cmd, "0")
            io.write.side_effect = lambda cmd: replies.update({"POWER:STATE?":cmd.split()[-1]})
            c.idle_confirmed.setChecked(True)
            c.address.setCurrentText("GPIB0::17::INSTR")
            c.connect_device()
            self.idle()
            w.tabs.setCurrentWidget(panel)
            self.assertTrue(panel.off.isEnabled())
            panel.read.click()
            self.idle()
            self.assertFalse(panel.on.isEnabled())
            panel.checked.setChecked(True)
            self.assertTrue(panel.on.isEnabled())
            panel.on.click()
            confirm.assert_called_once()
            io.write.assert_not_called()
            confirm.return_value = W.QMessageBox.Yes
            panel.on.click()
            self.idle()
            self.assertIn("RF ON", w.state.text())
            io.write.assert_called_once_with("POWER:STATE ON")
            self.assertFalse(panel.on.isEnabled())
            panel.off.click()
            self.idle()
            self.assertIn("RF OFF", w.state.text())
            self.assertFalse(panel.on.isEnabled())
            panel.read.click()
            w.emergency()
            self.idle()
            self.assertFalse(c.pending_off)
            self.assertEqual([c.args[0] for c in io.write.call_args_list],
                             ["POWER:STATE ON", "POWER:STATE OFF", "POWER:STATE OFF"])
            c.disconnect()
            self.idle()
            self.assertFalse(panel.off.isEnabled())

    def test_generator_edit_review_and_cw_copy(self):
        from drivers.visa_manager import Session
        from unittest.mock import Mock
        c, g, a = self.w.conn, self.w.generator, self.w.analyzer
        c.idle_confirmed.setChecked(True)
        source = Session("83650B", "GPIB0::17::INSTR")
        analyzer = Session("8565E", "GPIB0::30::INSTR")
        source.io = io = Mock()
        source.info = {"model":"83650B","address":source.address}
        analyzer.io = Mock()
        analyzer.info = {"model":"8565E","address":analyzer.address}
        c.sessions.update({s.address:s for s in (source,analyzer)})
        replies = {"*OPT?":"001,002", "FREQ:MODE?":"CW", "FREQ:CW?":"6E9",
                   "UNIT:POW?":"DBM", "POW:LEV?":"-20", "POW:ALC:STAT?":"1",
                   "POW:MODE?":"FIX", "POW:ALC:SOUR?":"INT", "PULM:INT:PER?":"1e-6",
                   "PULM:INT:WIDTH?":"5e-7","PULM:SOUR?":"INT","PULM:STAT?":"1",
                   "ROSC:SOUR?":"INT","FREQ:STAR?":"5E9","FREQ:STOP?":"7E9"}
        io.query.side_effect = lambda q: replies.get(q,"0")
        def update(command):
            if command.startswith("FREQ:CW "):
                replies["FREQ:CW?"] = command.split()[1][:-2]
        io.write.side_effect = update
        self.w.refresh()
        self.w.tabs.setCurrentWidget(g)
        g.read.click()
        self.idle()
        self.assertEqual(g.actual["cw_hz"].text(),"6 GHz")
        g.prf.n.setValue(500)
        g.set_period()
        self.assertAlmostEqual(g.inputs["internal_period_s"].value(),2e-6)
        self.assertEqual(g.duty.value(),25)
        g.duty.setValue(20)
        g.set_width()
        self.assertAlmostEqual(g.inputs["internal_width_s"].value(),400e-9)
        g.discard.click()
        g.checked.setChecked(True)
        self.assertTrue(g.on.isEnabled())
        g.inputs["cw_hz"].n.setValue(6.1)
        self.assertFalse(g.on.isEnabled())
        self.assertTrue(g.apply.isEnabled(), g.review.text())
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.No) as question:
            g.apply.click()
            io.write.assert_not_called()
            question.return_value = W.QMessageBox.Yes
            g.apply.click()
            self.idle()
        self.assertEqual([x.args[0] for x in io.write.call_args_list],
                         ["FREQ:MODE CW", "FREQ:CW 6100000000HZ"])
        self.assertEqual(g.actual["cw_hz"].text(),"6.1 GHz")
        self.assertFalse(g.on.isEnabled())
        a.populate(analyzer,dict(center=6e9, span=1e8, start=5.95e9, stop=6.05e9,
                                 rbw=1e5, vbw=3e4, duration=.25, attenuation=10,
                                 reference=-10, units="DBM", format="P"))
        a.copy_cw.click()
        self.assertEqual(a.changes(),{"center":6.1e9})
        self.assertEqual(a.actual["center"].text(),"6 GHz")
        analyzer.io.write.assert_not_called()
        c.quick(source.address)
        c.quick(analyzer.address)
        self.idle()

    def test_repeat_and_stop(self):
        from drivers.visa_manager import Session
        from unittest.mock import Mock
        c, a = self.w.conn, self.w.analyzer
        c.idle_confirmed.setChecked(True)
        analyzer = Session("8565E", "GPIB0::30::INSTR")
        analyzer.io = io = Mock(timeout=3000)
        analyzer.info = {"model":"8565E","address":analyzer.address}
        c.sessions[analyzer.address]=analyzer
        self.w.refresh()
        answers = dict(FA="5.95e9", FB="6.05e9", CF="6e9", SP="1e8", AUNITS="DBM",
                       TDF="P", RB="1E5", VB="3E4", RL="-10", AT="10", ST="0.25",
                       SS="1E6", LG="10", VAVG="1", FOFFSET="0", ROFFSET="0",
                       TM="FREE", DET="POS", MEAS="CONTS", TRIGPOL="POS", FREF="INT",
                       DLYSWP="0", VTL="-15", TRA=",".join(["-40"]*601))
        def query(cmd):
            if cmd == "SNGLS;CLRW TRA;TS;DONE?;":
                answers["MEAS"]="SNGLS"
                return "1"
            return answers[cmd[:-2]]
        io.query.side_effect = query
        a.read.click()
        self.idle()
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Yes):
            a.run.click()
            self.idle()
            self.assertTrue(a.timer.isActive(), self.w.console.toPlainText())
            self.assertEqual(a.baseline["sweep_mode"],"SNGLS")
            self.assertTrue(c.trace.data[2]["sweep_confirmed"])
            self.assertFalse(self.w.mapping.series)
            a.stop_button.click()
            self.assertFalse(a.timer.isActive())
            self.assertIsNone(a.running)
            a.single.click()
            self.idle()
            self.assertTrue(self.w.mapping.series)
        c.quick(analyzer.address)
        self.idle()
