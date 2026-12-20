"""RF switching tests. All I/O is mocked."""
from threading import Event
import unittest
from unittest.mock import Mock, patch

from drivers import agilent_83650b as gen
from drivers.visa_manager import Session


class Output(unittest.TestCase):
    def setUp(self):
        self.snapshot = dict(rf="OFF", mode="CW", cw_hz=6e9, power_setting=-15,
                             power_unit="DBM", alc="1")
        self.limits = dict(max_dbm=0, input_limit_dbm=-10, gain_db=0, loss_db=0)
        self.io = Mock()
        self.event = Event()
        self.answers = {"POW:MODE?": "FIX", "POW:ALC:SOUR?": "INT",
                        "POWER:STATE?": "1"}
        self.io.query.side_effect = lambda key: self.answers.get(key, "0")

    def run_enable(self, **changes):
        with patch.object(gen, "settings", return_value=dict(self.snapshot, **changes)):
            return gen.enable(self.io, self.snapshot, self.limits, self.event)

    def test_stale(self):
        self.run_enable(power_setting=-14)
        self.io.write.assert_not_called()

    def test_limits(self):
        for change in [dict(gain_db=10), dict(max_dbm=-20), dict(loss_db=float("nan"))]:
            with self.assertRaises(ValueError):
                gen.check_output(self.snapshot, dict(self.limits, **change))
        for change in [dict(mode="SWE"), dict(alc="0"), dict(power_unit="W"), dict(rf="ON")]:
            with self.assertRaises(ValueError):
                gen.check_output(dict(self.snapshot, **change), self.limits)

    def test_interlocks(self):
        for cmd, value in [("POW:MODE?", "SWE"), ("POW:OFFS:STAT?", "1"),
                           ("AM:STAT?", "1"), ("POW:ALC:SOUR?", "DIODE")]:
            with patch.dict(self.answers, {cmd: value}):
                self.assertIn("blocked", self.run_enable()[1])
        self.event.set()
        self.run_enable()
        self.io.write.assert_not_called()

    def test_failed_readback_attempts_off(self):
        with patch.object(gen, "rf_state", side_effect=[TimeoutError(), "OFF"]):
            with self.assertRaisesRegex(RuntimeError, "Fallback"):
                self.run_enable()
        self.assertEqual([c.args[0] for c in self.io.write.call_args_list],
                         ["POWER:STATE ON", "POWER:STATE OFF"])

    def test_wrong_device(self):
        session = Session("8565E", "GPIB0::30::INSTR")
        session.io = self.io
        with self.assertRaises(ValueError):
            session.execute("on", edits=(self.snapshot, self.limits))
        self.io.write.assert_not_called()
