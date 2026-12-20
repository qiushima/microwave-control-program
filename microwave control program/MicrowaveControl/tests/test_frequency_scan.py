"""No physical I/O. Exercise the actual scan controller and both command drivers."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch

import h5py
import numpy as np

from acquisition.frequency_grid import AnalyzerGrid, stitch, MAX_SEGMENTS

from acquisition.frequency_scan import FrequencyPlan, FrequencyRun
from drivers.visa_manager import Session
from storage.data_manager import load_point
from storage.frequency_map import load_map


class Bench:
    def __init__(self):
        self.g = Session("83650B","GPIB0::17::INSTR")
        self.a = Session("8565E","GPIB0::30::INSTR")
        for s in [self.g,self.a]:
            s.info = dict(model=s.profile, address=s.address)
            s.io = Mock(timeout=4000)
            s.resources.callback(s.io.close)
        self.g.io.query.side_effect = lambda q:self.source.get(q,"0")
        self.g.io.write.side_effect = self.write_g
        self.a.io.query.side_effect = self.query_a
        self.a.io.write.side_effect = self.write_a
        self.source = {"*OPT?":"001,002", "FREQ:MODE?":"CW", "FREQ:CW?":"6E9",
                       "UNIT:POW?":"DBM", "POW:LEV?":"-20", "POW:ALC:STAT?":"1",
                       "POW:MODE?":"FIX", "POW:ALC:SOUR?":"INT", "PULM:INT:PER?":"1e-6",
                       "PULM:INT:WIDTH?":"5e-7", "PULM:SOUR?":"INT","PULM:STAT?":"1",
                       "ROSC:SOUR?":"INT","POWER:STATE?":"0"}
        self.sa = dict(FA="5.95e9",FB="6.05e9",CF="6e9",SP="1e8",AUNITS="DBM",
                       TDF="P",RB="1e5",VB="3e4",RL="-10",AT="10",ST="0.25",
                       SS="1e6",LG="10",VAVG="1",FOFFSET="0",ROFFSET="0",
                       TM="FREE",DET="POS",MEAS="CONTS",TRIGPOL="POS",FREF="INT",
                       DLYSWP="0", VTL="-15")
        self.writes = []
        self.measured = []
        self.fail_at = None
        self.bad_frequency = False
        self.lose_off = False
        self.block = None
        self.triggered = Event()

    def write_g(self, cmd):
        self.writes.append(cmd)
        if cmd.startswith("FREQ:"):
            assert self.source["POWER:STATE?"] == "0"
            if cmd.startswith("FREQ:CW ") and not self.bad_frequency:
                self.source["FREQ:CW?"]=cmd.split()[1][:-2]
        elif cmd == "POWER:STATE OFF":
            if self.lose_off:
                raise TimeoutError("Unconfirmed shutdown")
            self.source["POWER:STATE?"]="0"
        elif cmd == "POWER:STATE ON":
            self.source["POWER:STATE?"]="1"
        else:
            raise AssertionError(cmd)

    def write_a(self, cmd):
        if cmd in ("TRA?;", "TRB?;"):
            # Binary transfers issue a query via write() followed by read_raw().
            assert self.sa["TDF"]=="B" and self.source["POWER:STATE?"]=="1"
            return
        assert self.source["POWER:STATE?"] == "0"
        self.writes.append(cmd)
        code, arg = cmd.split()
        if arg == "AUTO;":
            return
        self.sa[code] = arg.removesuffix(";").removesuffix("HZ").removesuffix("SEC")
        center, half = float(self.sa["CF"]), float(self.sa["SP"])/2
        self.sa.update(FA=str(center-half),FB=str(center+half))

    def query_a(self, cmd):
        if cmd in ("SNGLS;CLRW TRA;TS;DONE?;", "SNGLS;CLRW TRB;TS;DONE?;"):
            assert self.source["POWER:STATE?"] == "1"
            self.measured.append(float(self.source["FREQ:CW?"]))
            self.sa["MEAS"]="SNGLS"
            self.triggered.set()
            if self.block is not None:
                self.block.wait(5)
            return "0" if len(self.measured)==self.fail_at else "1"
        if cmd in ("TRA?;","TRB?;"):
            return ",".join(["-60"]*300+[str(-10-len(self.measured))]+["-60"]*300)
        return self.sa[cmd[:-2]]

    def run(self, directory, **kwargs):
        plan = FrequencyPlan(settle=0, **kwargs)
        limits = dict(max_dbm=0,input_limit_dbm=-10,gain_db=0,loss_db=0,enbw_factor=1.0)
        return FrequencyRun(plan,self.g,self.a,self.g.execute("full"),self.a.execute("full"),
                            limits, {"Sample":"offline fixture"}, directory)


class ScanTests(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)
        self.bench = Bench()

    def test_plan(self):
        self.assertEqual(FrequencyPlan().frequencies(),list(range(6_000_000_000,7_000_000_001,100_000_000)))
        for params in [dict(step=0),dict(step=300e6),dict(step=1),dict(first=8e9),
                       dict(first=1),dict(low=7e9),dict(high=51e9),dict(step=float("nan")),
                       dict(settle=-1),dict(duration=.001),dict(rbw=9999),dict(vbw=2e6)]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                FrequencyPlan(**params).frequencies()

    def test_mock_driver_sequence_and_files(self):
        b = self.bench
        run = b.run(self.path,channel="B")
        events=[]
        run.run(events.append)
        self.assertEqual(b.measured,run.plan.frequencies())
        self.assertEqual(b.writes.count("POWER:STATE ON"),11)
        self.assertEqual(b.writes.count("POWER:STATE OFF"),11)
        self.assertTrue(run.verified_off)
        self.assertEqual(b.writes[-1],"POWER:STATE OFF")
        self.assertEqual(sum(event[0]=="row" for event in events),11)
        axis, target, data, status = load_map(self.path/"map.h5")
        self.assertEqual((data.shape,status),((11,601),"complete"))
        np.testing.assert_array_equal(axis,np.linspace(5e9,7e9,601))
        np.testing.assert_array_equal(target,b.measured)
        np.testing.assert_array_equal(data[:,300],np.arange(-11,-22,-1))
        with (self.path/"matrix.csv").open() as stream:
            rows = list(csv.reader(stream))
        self.assertEqual((len(rows),len(rows[0])),(12,602))
        self.assertEqual(float(rows[11][0]),7e9)
        self.assertEqual(float(rows[11][301]),-21)
        x,y,m = load_point(self.path/"row_00011.h5")
        self.assertEqual(m["generator"]["cw_hz"],7e9)
        self.assertEqual(m["generator"]["rf"],"ON")
        self.assertEqual(m["channel"],"Trace B")
        self.assertEqual(m["sample"]["Sample"],"offline fixture")
        self.assertTrue(m["generator_off_confirmed"])

    def test_segment_dimensions_and_rounding(self):
        for segments in (1, 2, 3, 10, 17, MAX_SEGMENTS):
            grid = FrequencyPlan(segments=segments).grid
            self.assertEqual(grid.points, segments*600+1)
            self.assertAlmostEqual(grid.spacing, 2e9/(segments*600))
            x = grid.axis()
            self.assertEqual(len(x), grid.points)
            self.assertTrue(np.all(np.diff(x)>0))
            np.testing.assert_array_equal(x[::600],grid.edges)
            np.testing.assert_allclose(x,np.linspace(5e9,7e9,grid.points),rtol=0,atol=1.00001)
            self.assertEqual((x[0], x[-1]), (5e9,7e9))
        for bad in [0,-1,MAX_SEGMENTS+1,2.3,True]:
            with self.assertRaises(ValueError):
                FrequencyPlan(segments=bad).frequencies()
        with self.assertRaisesRegex(ValueError,"1 kHz"):
            FrequencyPlan(segments=3,low=5e9,high=5e9+2999).frequencies()
        with self.assertRaisesRegex(ValueError,"Map exceeds"):
            FrequencyPlan(segments=MAX_SEGMENTS,step=1e6).frequencies()

    def test_shared_sample_and_invalid_join(self):
        grid=AnalyzerGrid(5.9e9,6.1e9,2)
        first = np.linspace(5.9e9,6e9,601),np.full(601,-52.)
        second = np.linspace(6e9,6.1e9,601),np.full(601,-48.)
        x,y=stitch(grid,[first,second])
        self.assertEqual(len(x),1201)
        self.assertEqual(np.count_nonzero(x==6e9),1)
        self.assertEqual((y[600], y[601]), (-52.,-48.))
        with self.assertRaises(ValueError):
            stitch(grid,[first])
        with self.assertRaises(RuntimeError):
            stitch(grid,[first,(second[0]+100,second[1])])
        with self.assertRaises(RuntimeError):
            stitch(grid,[first,(second[0],np.full(601,np.nan))])

    def test_ten_segments_export(self):
        b=self.bench
        run=b.run(self.path,segments=10,step=1e9,channel="B")
        events=[]
        run.run(events.append)
        self.assertEqual(b.measured,[6e9]*10+[7e9]*10)
        self.assertEqual([b.writes.count("POWER:STATE "+v) for v in ["ON","OFF"]],[20,20])
        self.assertEqual(sum(cmd.startswith("FREQ:CW ") for cmd in b.writes),2)
        windows=[e[1] for e in events if e[0]=="segment"]
        self.assertEqual(len(windows),20)
        self.assertEqual([part[2][0] for part in windows],run.plan.grid.edges[:-1]*2)
        x,carriers,data,status=load_map(self.path/"map.h5")
        self.assertEqual((data.shape,status),((2,6001),"complete"))
        np.testing.assert_array_equal(carriers,[6e9,7e9])
        np.testing.assert_allclose(x,np.linspace(5e9,7e9,6001),rtol=0,atol=1e-5)
        np.testing.assert_array_equal(data[0,300::600],np.arange(-11,-21,-1))
        with (self.path/"matrix.csv").open() as stream:
            rows=list(csv.reader(stream))
        self.assertEqual([len(row) for row in rows],[6002]*3)
        np.testing.assert_array_equal(np.array(rows[0][1:],float),x)
        np.testing.assert_array_equal(np.array(rows[1][1:],float),data[0])
        raw_x, raw_y, meta=load_point(self.path/"row_00002.h5")
        np.testing.assert_array_equal(raw_x,x)
        np.testing.assert_array_equal(raw_y,data[1])
        self.assertEqual([meta[k] for k in ("start","stop","segments","points")],[5e9,7e9,10,6001])
        self.assertEqual(len(meta["segment_readbacks"]),10)
        self.assertEqual(meta["segment_readbacks"][1]["start"],5.2e9)
        self.assertEqual(meta["channel"],"Trace B")
        self.assertAlmostEqual(meta["duration"],2.5)
        self.assertTrue(meta["generator_off_confirmed"])
        with h5py.File(self.path/"map.h5","r+") as f:
            f["analyzer_hz"][600]+=1
        with self.assertRaises(ValueError):
            load_map(self.path/"map.h5")

    def test_old_map_without_segment_attributes(self):
        self.bench.run(self.path,step=1e9).run(lambda _:None)
        with h5py.File(self.path/"map.h5","r+") as f:
            del f.attrs["segments"]
            del f.attrs["nominal_spacing_hz"]
            del f["segment_edges_hz"]
        self.assertEqual(load_map(self.path/"map.h5")[2].shape,(2,601))

    def test_partial_segment_failure_keeps_only_completed_rows(self):
        self.bench.fail_at=5
        run=self.bench.run(self.path,segments=3,step=1e9)
        with self.assertRaisesRegex(RuntimeError,"completion"):
            run.run(lambda _:None)
        self.assertTrue(run.verified_off)
        self.assertEqual(run.count,1)
        self.assertFalse((self.path/"row_00002.h5").exists())
        _,_,matrix,status=load_map(self.path/"map.h5")
        self.assertEqual((matrix.shape,status),((1,1801),"failed"))

    def test_binary_segment_readbacks_survive_large_metadata(self):
        b=self.bench
        b.sa["TDF"]="B"
        payload=np.full(601,299,dtype=">u2").tobytes()
        b.a.io.read_raw.return_value=payload
        b.run(self.path,segments=25,step=1e9).run(lambda _:None)
        x,y,meta=load_point(self.path/"row_00001.h5")
        self.assertEqual(len(x),15001)
        self.assertEqual(len(meta["segment_readbacks"]),25)
        self.assertTrue(all(d["binary_hex"]==payload.hex() for d in meta["segment_readbacks"]))

    def test_cancel_between_segments_never_reenables_rf(self):
        run=self.bench.run(self.path,segments=3)
        def stop(event):
            if event[0]=="segment":
                self.assertTrue(run.verified_off)
                run.cancel.set()
        with self.assertRaises(InterruptedError):
            run.run(stop)
        self.assertEqual(self.bench.measured,[6e9])
        self.assertEqual(self.bench.writes[-1],"POWER:STATE OFF")
        self.assertEqual(run.count,0)
        self.assertFalse((self.path/"row_00001.h5").exists())

    def test_bandwidth_change_rejected_before_rf_enable(self):
        b=self.bench
        def write(cmd):
            b.write_a(cmd)
            if len(b.measured)==1:
                b.sa["RB"]="30000"
        b.a.io.write.side_effect=write
        with self.assertRaisesRegex(RuntimeError,"Bandwidth"):
            b.run(self.path,segments=2,rbw="AUTO").run(lambda _:None)
        self.assertEqual(b.measured,[6e9])
        self.assertEqual(b.source["POWER:STATE?"],"0")

    def test_abort_on_incomplete_sweep(self):
        b = self.bench
        b.fail_at=3
        run = b.run(self.path)
        with self.assertRaisesRegex(RuntimeError,"completion"):
            run.run(lambda _:None)
        self.assertEqual(b.writes[-1],"POWER:STATE OFF")
        self.assertTrue(run.verified_off)
        self.assertEqual(len(b.measured),3)
        _,_,matrix,status = load_map(self.path/"map.h5")
        self.assertEqual((len(matrix),status),(2,"failed"))

    def test_stop_after_first(self):
        run = self.bench.run(self.path)
        def cancel(event):
            if event[0]=="row":
                run.cancel.set()
        with self.assertRaises(InterruptedError):
            run.run(cancel)
        self.assertEqual((run.count,run.verified_off),(1,True))
        self.assertEqual(load_map(self.path/"map.h5")[3],"stopped")

    def test_stale_preflight(self):
        run = self.bench.run(self.path)
        self.bench.source["POW:LEV?"] = "-5"
        with self.assertRaisesRegex(RuntimeError,"changed"):
            run.run(lambda _:None)
        self.assertEqual(self.bench.writes,[])

    def test_mismatched_frequency(self):
        self.bench.bad_frequency=True
        run = self.bench.run(self.path,first=6.1e9)
        with self.assertRaisesRegex(RuntimeError,"readback"):
            run.run(lambda _:None)
        self.assertNotIn("POWER:STATE ON",self.bench.writes)

    def test_rf_checks(self):
        run = self.bench.run(self.path)
        for key, value in [("rf","ON"),("am_enabled","1"),("power_setting",1),
                           ("power_setting",-8),("leveling","EXT"),("condition","2")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                run.plan.validate(run.baseline|{key:value},run.setup,run.limits)
        self.assertFalse(self.bench.writes)

    def test_cancel_before_trigger(self):
        b = self.bench
        run = b.run(self.path)
        def query(cmd):
            if b.source["POWER:STATE?"] == "1" and cmd=="FREF?;":
                run.cancel.set()
            return b.query_a(cmd)
        b.a.io.query.side_effect = query
        with self.assertRaises(InterruptedError):
            run.run(lambda _:None)
        self.assertEqual(b.writes[-1],"POWER:STATE OFF")
        self.assertFalse(b.measured)
        self.assertEqual(run.count,0)

    def test_abort_if_source_drifted(self):
        b = self.bench
        run = b.run(self.path)
        def query(cmd):
            if cmd == "TRA?;":
                b.source["FREQ:CW?"] = "6.5e9"
            return b.query_a(cmd)
        b.a.io.query.side_effect = query
        with self.assertRaisesRegex(RuntimeError, "Generator changed"):
            run.run(lambda _:None)
        self.assertTrue(run.verified_off)
        self.assertEqual(run.count,0)

    def test_preflight_blocked_by_wrong_analyzer(self):
        b = self.bench
        b.sa["TM"]="EXT"
        with self.assertRaisesRegex(ValueError, "Free run"):
            b.run(self.path).run(lambda _:None)
        self.assertFalse(b.writes)

    def test_failed_save_prevents_next_carrier(self):
        b = self.bench
        run = b.run(self.path)
        with patch("storage.frequency_map.save_point",side_effect=OSError("full disk")):
            with self.assertRaisesRegex(OSError,"full disk"):
                run.run(lambda _:None)
        self.assertTrue(run.verified_off)
        self.assertEqual(len(b.measured),1)
        self.assertEqual(run.count,0)

    def test_unverified_off(self):
        self.bench.lose_off=True
        run = self.bench.run(self.path)
        with self.assertRaisesRegex(RuntimeError,"RF UNKNOWN"):
            run.run(lambda _:None)
        self.assertIsNone(self.bench.g.io)
        self.assertFalse(run.verified_off)
        self.assertEqual(len(self.bench.measured),1)
        self.assertEqual(run.count,0)


class ScanGui(unittest.TestCase):
    def setUp(self):
        from tests.test_gui import MainWindow, app
        self.app = app
        self.w = MainWindow()
        self.ui = self.w.scan2d
        self.w.tabs.setCurrentWidget(self.ui)
        self.w.show()
        self.app.processEvents()
        self.b = Bench()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ui.output=Path(self.tmp.name)
        self.ui.settle.setValue(0)
        self.w.conn.idle_confirmed.setChecked(True)
        for session in (self.b.g,self.b.a):
            self.w.conn.sessions[session.address]=session
            self.w.conn.row(session.address,"Connected",session.info)
        self.w.refresh()
        self.ui.read.click()
        self.until(lambda:not self.w.jobs)
        self.assertTrue(self.ui.check.isEnabled(), self.ui.path.text())
        self.ui.check.setChecked(True)
        self.assertTrue(self.ui.start.isEnabled(), self.ui.path.text())

    def until(self, fn):
        deadline=time.monotonic()+12
        while not fn() and time.monotonic()<deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(fn(),self.w.console.toPlainText()+"\n"+self.ui.status.text())

    def tearDown(self):
        if self.b.block:
            self.b.block.set()
        self.ui.halt()
        self.until(lambda:not self.w.jobs)
        self.w.close()
        self.until(lambda:not self.w.jobs)
        self.app.processEvents()

    def start_scan(self):
        from PySide6.QtWidgets import QMessageBox
        with patch.object(QMessageBox,"warning",return_value=QMessageBox.Yes) as confirm:
            self.ui.start.click()
            self.assertIn("11 CW frequencies",confirm.call_args.args[2])
            self.assertIn("5 GHz to 7 GHz",confirm.call_args.args[2])
        self.assertIsNotNone(self.ui.active,self.ui.status.text())

    def test_review_and_complete(self):
        from PySide6.QtWidgets import QMessageBox, QFileDialog
        with patch.object(QMessageBox,"warning",return_value=QMessageBox.No):
            self.ui.start.click()
        self.assertFalse(self.b.writes)
        self.ui.check.setChecked(True)
        self.start_scan()
        self.assertFalse(self.w.analyzer.run.isEnabled())
        self.assertFalse(self.w.generator.on.isEnabled())
        self.until(lambda:not self.w.jobs)
        self.assertIn("Completed",self.ui.status.text())
        self.assertIn("RF OFF",self.w.state.text())
        self.assertFalse(self.w.conn.busy)
        self.assertEqual(self.ui.graph.count,11)
        self.ui.graph.row.setValue(3)
        self.assertIn("6.2 GHz",self.ui.graph.stats.text())
        with patch.object(QFileDialog,"getOpenFileName",return_value=(str(self.ui.directory/"map.h5"),"")):
            self.ui.load.click()
        self.assertEqual(self.ui.graph.count,11)
        self.assertIn("Saved map",self.ui.status.text())

    def test_segment_preview_and_review(self):
        from PySide6.QtWidgets import QMessageBox, QTableWidget, QDialog
        from PySide6.QtCore import QTimer
        s=self.ui
        s.segments.setValue(10)
        self.assertFalse(s.start.isEnabled())
        self.assertIn("333.3333 kHz",s.spacing.text())
        self.assertIn("6,001 points",s.bins.text())
        self.assertIn("110 sweeps",s.summary.text())
        s.step.setValue(10)
        self.assertIn("101 rows",s.drives.text())
        self.assertIn("1,010 sweeps",s.summary.text())
        seen=[]
        def inspect():
            dialog=self.app.activeModalWidget()
            if isinstance(dialog,QDialog):
                t=dialog.findChild(QTableWidget)
                if t:
                    seen.extend([t.rowCount(),t.item(0,1).text(),t.item(9,2).text(),t.item(2,4).text()])
                dialog.reject()
        QTimer.singleShot(50,inspect)
        s.details.click()
        self.assertEqual(seen,[10,"5.000000000","7.000000000","333,333.333333 Hz"])
        s.low.setValue(6)
        self.assertIn("166.6667 kHz",s.spacing.text())
        self.assertEqual(len(s.graph.x),6001)
        s.check.setChecked(True)
        with patch.object(QMessageBox,"warning",return_value=QMessageBox.No) as prompt:
            s.start.click()
        self.assertIn("1,010 sweeps and RF cycles",prompt.call_args.args[2])
        self.assertFalse(self.b.writes)
        s.high.setValue(6)
        self.assertFalse(s.details.isEnabled())
        self.assertFalse(s.check.isEnabled())
        self.assertEqual(s.spacing.text(),"—")

    def test_segmented_gui_pause_and_stop(self):
        self.ui.segments.setValue(3)
        self.ui.check.setChecked(True)
        self.b.block=Event()
        self.start_scan()
        self.until(self.b.triggered.is_set)
        self.ui.pause.click()
        self.b.block.set()
        self.until(lambda:"Paused" in self.ui.status.text())
        self.assertEqual(self.ui.graph.preview_count,1)
        self.assertEqual(self.ui.graph.count,0)
        self.assertEqual(self.ui.progress.value(),1)
        self.assertEqual(self.b.source["POWER:STATE?"],"0")
        self.ui.stop.click()
        self.until(lambda:not self.w.jobs)
        self.assertEqual(self.ui.graph.preview_count,0)
        self.assertFalse(self.ui.graph.partial.isVisible())
        self.assertEqual(self.ui.graph.count,0)
        self.assertEqual(self.b.measured,[6e9])

    def test_segmented_gui_complete(self):
        self.ui.segments.setValue(2)
        self.ui.check.setChecked(True)
        self.start_scan()
        self.until(lambda:not self.w.jobs)
        graph=self.ui.graph
        self.assertEqual(graph.count,11)
        self.assertEqual(graph.power.shape,(11,1201))
        self.assertEqual(graph.preview_count,0)
        self.assertEqual(graph.img.image.max(),graph.power.max())
        self.assertEqual(len(graph.curve.getData()[0]),1201)
        self.assertEqual(len(self.b.measured),22)
        self.assertEqual(self.ui.progress.value(),11)
        self.assertEqual(self.ui.progress.maximum(),11)

    def test_pause_resume_then_emergency(self):
        self.b.block = Event()
        self.start_scan()
        self.until(self.b.triggered.is_set)
        self.ui.pause.click()
        self.b.block.set()
        self.until(lambda:"Paused" in self.ui.status.text())
        self.assertEqual(self.b.source["POWER:STATE?"],"0")
        self.assertEqual(self.ui.graph.count,1)
        self.b.triggered.clear()
        self.b.block.clear()
        self.ui.pause.click()
        self.until(self.b.triggered.is_set)
        self.w.emergency()
        # OFF can be verified while the other device's sweep is still blocked.
        self.until(lambda:self.b.source["POWER:STATE?"]=="0")
        self.assertIsNotNone(self.ui.active)
        self.b.block.set()
        self.until(lambda:not self.w.jobs)
        self.assertIn("Stopped", self.ui.status.text())
        self.assertEqual(self.b.writes.count("POWER:STATE ON"),2)
        self.assertFalse(self.w.conn.pending_off)
        self.assertEqual(self.ui.graph.count,1)
        self.assertFalse(self.w.conn.busy)

    def test_close_stops_and_releases(self):
        self.ui.settle.setValue(10000)
        self.ui.check.setChecked(True)
        self.start_scan()
        self.until(lambda:self.b.source["POWER:STATE?"]=="1")
        self.w.close()
        self.until(lambda:not self.w.jobs and not self.w.conn.sessions)
        self.assertEqual(self.b.source["POWER:STATE?"],"0")
        self.assertEqual(self.b.writes.count("POWER:STATE ON"),1)
        self.assertFalse(self.b.measured)
