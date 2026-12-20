import unittest
from unittest.mock import Mock, patch

from drivers import agilent_8565e as sa
from drivers.visa_manager import Session


class AnalyzerControl(unittest.TestCase):
    def setUp(self):
        self.base = dict(center=6e9, span=12_200_000_100, units="DBM",
                         duration=0.25, reference=0, rbw=1e6, vbw=1e6)

    def test_control_commands(self):
        edits = dict(center=10e9, span=100e6, rbw=100e3, vbw=30e3,
                     reference=-10, duration=0.1)
        self.assertEqual(sa.commands(self.base, edits), [
            "SP 100000000HZ;", "CF 10000000000HZ;", "RB 100000HZ;",
            "VB 30000HZ;", "RL -10DBM;", "ST 0.1SEC;",
        ])
        self.assertEqual(sa.commands(self.base, dict(span=0)), ["SP 0HZ;"])
        self.assertEqual(sa.commands(self.base, dict(rbw="AUTO", vbw="AUTO", duration="AUTO")),
                         ["RB AUTO;", "VB AUTO;", "ST AUTO;"])

    def test_reject_invalid_before_writing(self):
        io = Mock()
        for edits in [dict(center=51e9), dict(span=-1), dict(span=1),
                      dict(center=10e9, rbw=999), dict(duration=float("nan")),
                      dict(reference=20), dict(vbw="OFF"), dict(attenuation=0),
                      dict(center="AUTO"), dict(duration=0.001)]:
            with self.assertRaises(ValueError):
                sa.configure(io, self.base, edits)
        with self.assertRaises(ValueError):
            sa.configure(io, dict(self.base, units="DBV"), dict(reference=-10))
        io.write.assert_not_called()

    @patch("drivers.agilent_8565e.settings")
    def test_stale_and_readback(self, read):
        io = Mock()
        changed = dict(self.base, rbw=30000)
        read.return_value = changed
        actual, status = sa.configure(io, self.base, dict(rbw=100000))
        self.assertIn("Nothing sent", status)
        io.write.assert_not_called()
        read.side_effect = [self.base, changed]
        actual, status = sa.configure(io, self.base, dict(rbw=100000))
        io.write.assert_called_once_with("RB 100000HZ;")
        self.assertEqual(actual["rbw"], 30000)
        self.assertIn("differs", status)

    def test_guard_generator(self):
        device = Session("83650B", "GPIB0::17::INSTR")
        device.io = Mock()
        with self.assertRaises(ValueError):
            device.execute("apply", edits=(self.base, dict(span=1e6)))
        device.io.write.assert_not_called()

    @patch("drivers.agilent_8565e.settings")
    def test_partial_failure(self, read):
        device = Session("8565E", "GPIB0::30::INSTR")
        io = device.io = Mock()
        device.info = dict(model="8565E")
        device.resources.callback(io.close)
        read.return_value = self.base
        io.write.side_effect = [None, TimeoutError("timeout")]
        with self.assertRaisesRegex(RuntimeError, "state unknown"):
            device.execute("apply", edits=(self.base, dict(span=1e6, center=10e9)))
        io.close.assert_called_once()
        self.assertIsNone(device.io)
