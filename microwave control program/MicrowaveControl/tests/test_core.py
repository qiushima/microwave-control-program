import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from acquisition.sequence import MODES, axis, preflight, tasks, validate
from acquisition.worker import scan
from analysis.signal_tools import db, fit, process, summary
from drivers import agilent_8565e as analyzer
from drivers import agilent_83650b as generator
from acquisition.sequence import GEN, SA, VNA

DEFAULTS = {
    VNA: {},
    SA: dict(center=1e9, span=1e6, duration=1, points=3, averages=1,
             attenuation=10, rbw=1000, vbw=1000),
    GEN: dict(mode="CW", power=-20, carrier=20e9, width=1e-5, delay=0,
              rate=1000, duration=1)
}


def point_fixture(device, s, g, wait):
    return np.arange(3.), np.full(3, -60.), dict(s, origin="TEST", axis="Hz", generator=g)

from drivers.visa_manager import Session
from storage.data_manager import export, load_point, write_touchstone
from tools.discover_instruments import enumerate_visa

LIMITS = json.loads(
    (Path(__file__).resolve().parents[1] / "config/settings.json").read_text()
)


def example():
    return dict(
        settings=copy.deepcopy(DEFAULTS),
        mode=MODES[3],
        fields=["Power (dBm)", "Frequency (GHz)"],
        first=[-30, -20],
        second=[19, 20],
        repeat=2,
        windows=[dict(ratio=0.5, offset=1e6), dict(ratio=1.0, offset=0)],
        settle=0,
        sample={},
        limits=LIMITS,
        origin="TEST",
    )


class Core(unittest.TestCase):
    def test_identification(self):
        io = Mock()
        io.query.side_effect = ["HP8565E,002", "010201"]
        self.assertEqual(analyzer.identify(io)["firmware"], "010201")
        self.assertEqual(
            [c.args[0] for c in io.query.call_args_list], ["ID?;", "REV?;"]
        )
        io.write.assert_not_called()

    @patch("pyvisa.ResourceManager")
    def test_list_only(self, rm):
        rm.return_value.list_resources.return_value = [
            "GPIB0::1::INSTR",
            "TCPIP0::test::inst0::INSTR",
        ]
        self.assertEqual(len(enumerate_visa()["resources"]), 2)
        rm.return_value.open_resource.assert_not_called()

    @patch("pyvisa.ResourceManager")
    def test_mismatch(self, rm):
        io = rm.return_value.open_resource.return_value
        io.query.return_value = "HP,83620B,123,456"
        session = Session("83650B", "GPIB0::1::INSTR")
        with self.assertRaises(ValueError):
            session.connect()
        self.assertIsNone(session.io)
        io.write.assert_not_called()

    def test_off(self):
        io = Mock()
        io.query.return_value = "1"
        with self.assertRaises(RuntimeError):
            generator.shutdown(io)
        io.write.assert_called_once_with("POWER:STATE OFF")
        io.query.return_value = "0"
        self.assertIn("OFF", generator.shutdown(io))

    def test_snapshot(self):
        io = Mock()
        answers = dict(
            FA="1E9", FB="2E9", CF="1.5E9", SP="1E9", AUNITS="DBM", TDF="P", TRA=",".join(["-40"] * 601)
        )
        io.query.side_effect = lambda cmd: answers.get(cmd[:-2], "1")
        x, y, m = analyzer.snapshot(io)
        self.assertEqual(len(y), 601)
        self.assertEqual(x[-1], 2e9)
        answers.update(FB="1E9", CF="1E9", SP="0")
        self.assertEqual(analyzer.snapshot(io)[2]["axis"], "s")
        answers["TRA"] = "1,2"
        with self.assertRaises(ValueError):
            analyzer.snapshot(io)
        answers["TDF"] = "I"
        with self.assertRaises(ValueError):
            analyzer.snapshot(io)
        io.write.assert_not_called()

    def test_fits(self):
        x = np.linspace(5.9e9, 6.1e9, 1001)
        y = 1 - 0.8 / (1 + 2j * (x - 6e9) / 5e6)
        for use in [True, False]:
            p, _ = fit(x, y, use)
            self.assertAlmostEqual(p["center"], 6e9, delta=2)
            self.assertAlmostEqual(p["width"], 5e6, delta=10)
            self.assertAlmostEqual(p["Q"], 1200, delta=0.1)
        self.assertAlmostEqual(summary(x, y, dict(axis="Hz"))["fwhm"], 5e6, delta=1e4)

    def test_linear_integration(self):
        x = np.linspace(1e9, 1.01e9, 201)
        s = summary(x, np.full(201, -60.0), dict(axis="Hz", rbw=1e5, enbw_factor=1.0))
        self.assertAlmostEqual(s["integrated_dbm"], -40)

    def test_processing(self):
        y = np.linspace(1, 2, 25) + 2j
        original = y.copy()
        np.testing.assert_allclose(process(y, y, "Normalize", "Savitzky–Golay"), 1)
        np.testing.assert_array_equal(y, original)
        self.assertAlmostEqual(db(np.array([0.1 + 0j]))[0], -20)

    def test_axis(self):
        self.assertEqual(axis("Step", 5, 1, 9, 2, "", True), [1, 3, 5])
        self.assertEqual(axis("Custom", 0, 0, 0, 0, "9,1,2", False), [9, 1, 2])
        self.assertAlmostEqual(axis("Log", 1, 100, 3, 0, "", False)[1], 10)

    def test_limits(self):
        p = example()
        p["first"] = [-20, 2]
        with self.assertRaises(ValueError):
            preflight(p)
        with self.assertRaises(ValueError):
            validate(GEN, DEFAULTS[GEN], dict(LIMITS, gain_db=45))
        with self.assertRaises(ValueError):
            validate(GEN, dict(DEFAULTS[GEN], rate=1e6), LIMITS)

    def test_pulse(self):
        p = example()
        p.update(fields=["Width (µs)", "PRF (kHz)"], first=[3], second=[100])
        g = next(tasks(p))[2]
        self.assertAlmostEqual(g["width"] * g["rate"], 0.3)
        self.assertEqual(g["pulse"], "Internal")

    def test_windows(self):
        p = example()
        self.assertEqual(preflight(p)[0], 16)
        seq = list(tasks(p))
        self.assertEqual(seq[0][1]["center"], 9.501e9)
        self.assertEqual(seq[-1][1]["center"], 20e9)

    def test_recovery(self):
        b = Mock()
        b.acquire.side_effect = point_fixture
        j = Mock()
        p = example()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            j.result.emit.side_effect = InterruptedError()
            with self.assertRaises(InterruptedError):
                scan(j, b, p, d, 16)
            first = d / "000000.h5"
            saved = first.read_bytes()
            j.result.emit.side_effect = None
            scan(j, b, p, d, 16)
            self.assertEqual(len(list(d.glob("*.h5"))), 16)
            self.assertEqual(saved, first.read_bytes())
            self.assertEqual(load_point(first)[2]["origin"], "TEST")

    def test_export(self):
        x = np.linspace(1e9, 2e9, 801)
        y = np.ones(801, complex)
        m = dict(channel="S21", origin="TEST", axis="Hz")
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for ext in [".npz", ".csv", ".h5"]:
                path = d / ("x" + ext)
                export(path, x, y, m, y)
                with self.assertRaises(FileExistsError):
                    export(path, x, y, m, y)
            np.testing.assert_array_equal(load_point(d / "x.h5")[1], y)
            np.testing.assert_array_equal(np.load(d / "x.npz")["raw"], y)
            with self.assertRaises(ValueError):
                export(d / "bad.s1p", x, y, m, y)
            write_touchstone(
                d / "data.s2p",
                x,
                dict.fromkeys(["S11", "S21", "S12", "S22"], y),
                "TEST",
            )
            self.assertEqual(np.loadtxt(d / "data.s2p", skiprows=2).shape, (801, 9))

    def test_resume_refuses_changed_plan(self):
        b = Mock()
        b.acquire.side_effect = point_fixture
        j = Mock()
        p = example()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            scan(j, b, p, d, 16)
            p["first"][0] = -25
            with self.assertRaises(ValueError):
                scan(j, b, p, d, 16)

    def test_binary_trace(self):
        io = Mock()
        answers = dict(FA="1E9", FB="2E9", CF="1.5E9", SP="1E9", AUNITS="DBM", TDF="B", LG="10", RL="-10")
        io.query.side_effect = lambda cmd: answers.get(cmd[:-2], "1")
        for fmt in (">u2", "<u2"):
            io.read_raw.return_value = np.arange(601, dtype=fmt).tobytes() + bytes([10])
            _, y, m = analyzer.snapshot(io, "B")
            io.write.assert_called_with("TRB?;")
            np.testing.assert_allclose(y[[0, 300, 600]], [-110, -60, -10])
            self.assertEqual(m["channel"], "Trace B")
        for payload in (bytes(1202), bytes(1201), bytes([255])*1202):
            with self.assertRaises(ValueError):
                analyzer.decode_binary(payload, -10, 10)

    def test_inner_axis_order(self):
        seq = list(tasks(example()))
        self.assertEqual([p[3]["first"] for p in seq[:4]], [-30, -30, -20, -20])
        self.assertEqual([p[3]["second"] for p in seq[:4]], [19]*4)
