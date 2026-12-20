"""Offline command and transfer tests. These do not open VISA."""
import unittest
from threading import Event
from unittest.mock import Mock, patch

from drivers import agilent_83650b as gen
from drivers import agilent_8565e as sa
from drivers.visa_manager import Session


class SourceEdit(unittest.TestCase):
    def setUp(self):
        self.source = dict(rf="OFF", mode="CW", power_mode="FIX", power_unit="DBM",
                           cw_hz=6e9, power_setting=-25, alc="1", correction="0",
                           freq_offset_on="0", multiplier="0", power_offset="0",
                           slope="0", internal_period_s=1e-6, internal_width_s=500e-9,
                           sweep_start=5e9, sweep_stop=7e9, pulse_enabled="1")
        self.limits = dict(max_dbm=0, gain_db=0, loss_db=0, input_limit_dbm=-10)
        self.io = Mock()
        self.cancel = Event()

    def plan(self, **edits):
        return gen.commands(self.source, edits, self.limits)

    def test_cw_and_pairs(self):
        self.assertEqual(self.plan(cw_hz=6.1e9, power_setting=-15),
                         ["FREQ:MODE CW","FREQ:CW 6100000000HZ","POW:LEV -15DBM"])
        self.assertEqual(self.plan(sweep_start=2e9, sweep_stop=3e9),
                         ["FREQ:STAR 2000000000HZ;:FREQ:STOP 3000000000HZ"])
        self.assertEqual(self.plan(internal_period_s=4e-6, internal_width_s=1500e-9),
                         ["PULM:INT:PER 4e-06S;:PULM:INT:WIDTH 1.5e-06S"])

    def test_unsafe_or_invalid(self):
        for changes in [dict(power_setting=-5), dict(cw_hz=51e9),
                        dict(internal_width_s=250.5e-9), dict(internal_period_s=500e-9),
                        dict(pulse_enabled="1;*RST"), dict(sweep_stop=4e9),
                        dict(cw_hz=5e9, mode="SWE"), dict(rf="ON")]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.plan(**changes)
        self.source["rf"] = "ON"
        with self.assertRaises(ValueError):
            self.plan(cw_hz=6.5e9)

    @patch.object(gen, "all_settings")
    def test_stale_or_interrupted(self, read):
        changes = dict(cw_hz=6.5e9)
        def apply():
            return gen.configure(self.io, self.source, changes, self.limits, self.cancel)
        read.return_value = dict(self.source, cw_hz=6.3e9)
        self.assertIn("No edits", apply()[1])
        read.return_value = self.source
        self.cancel.set()
        self.assertIn("interrupted", apply()[1])
        self.cancel.clear()
        self.io.query.return_value = "1"
        self.assertIn("interrupted", apply()[1])
        self.io.write.assert_not_called()

    @patch.object(gen, "all_settings")
    def test_live_power_bounds_and_readback(self, read):
        read.return_value = self.source
        def adjust():
            return gen.configure(self.io, self.source, dict(power_setting=-20), self.limits, self.cancel)
        self.io.query.side_effect = ["-15", "8"]
        self.assertIn("outside", adjust()[1])
        self.io.write.assert_not_called()
        self.io.query.side_effect = ["-90", "8", "0"]
        self.assertIn("Check readback", adjust()[1])
        self.io.write.assert_called_once_with("POW:LEV -20DBM")

    def test_profile_guard(self):
        device = Session("8565E","GPIB0::30::INSTR")
        device.io = self.io
        with self.assertRaises(ValueError):
            device.execute("program", edits=(self.source, dict(cw_hz=6.1e9), self.limits))
        self.io.write.assert_not_called()

    def test_option_guard(self):
        self.io.query.side_effect = lambda q: {"*OPT?":"001", "PULM:SOUR?":"EXT"}.get(q, "0")
        data = gen.all_settings(self.io)
        self.assertNotIn("internal_width_s", data)
        with self.assertRaises(ValueError):
            gen.commands(data, {"pulse_source":"INT"}, self.limits)
        self.assertFalse(any(call.args[0].startswith("PULM:INT") for call in self.io.query.call_args_list))


class AnalyzerSweep(unittest.TestCase):
    def setUp(self):
        self.io = Mock(timeout=3000)
        self.d = dict(start=5.95e9, stop=6.05e9, center=6e9, span=1e8, rbw=1e5, vbw=3e4,
                      reference=-10., units="DBM", duration=.2, format="P", detector="POS",
                      sweep_mode="CONTS", freq_offset=0, level_offset=0, delay=0,
                      trigger="FREE", video_count=10, attenuation=20, db_per_div=10)

    def test_extended_settings(self):
        result = sa.commands(self.d, dict(trigger="EXT", attenuation="AUTO", delay=.002,
                                          video_count=0, detector="SMP", db_per_div=5))
        self.assertEqual(result, ["AT AUTO;", "LG 5DB;", "TM EXT;", "DET SMP;",
                                  "VAVG OFF;", "DLYSWP 0.002SEC;"])
        for key, bad in [("attenuation", 70), ("delay",-1), ("trigger","INVALID")]:
            with self.assertRaises(ValueError):
                sa.commands(self.d, {key:bad})

    @patch.object(sa, "all_settings")
    def test_confirmed_sweep(self, read):
        read.side_effect = [self.d.copy(), dict(self.d, sweep_mode="SNGLS")]
        self.io.query.side_effect = ["1", ",".join(["-30"]*601)]
        x, y, meta = sa.snapshot(self.io, "B", fresh=True)
        self.assertEqual([call.args[0] for call in self.io.query.call_args_list],
                         ["SNGLS;CLRW TRB;TS;DONE?;", "TRB?;"])
        self.assertTrue(meta["sweep_confirmed"])
        self.assertEqual(meta["channel"],"Trace B")
        self.assertEqual(x[300],6e9)
        self.assertEqual(len(y),601)

    @patch.object(sa, "all_settings")
    def test_no_transfer_before_completion(self, read):
        read.return_value = self.d
        self.io.query.return_value = "0"
        with self.assertRaisesRegex(RuntimeError, "completion"):
            sa.snapshot(self.io, fresh=True)
        self.io.query.assert_called_once_with("SNGLS;CLRW TRA;TS;DONE?;")

    @patch.object(sa, "all_settings")
    def test_refuse_incompatible_sweep(self, read):
        for change in [dict(duration=3), dict(delay=5), dict(freq_offset=10),
                       dict(units="V"), dict(format="B",db_per_div=0)]:
            read.return_value = dict(self.d, **change)
            with self.assertRaises(ValueError):
                sa.snapshot(self.io, fresh=True)
        self.io.query.assert_not_called()
        self.io.write.assert_not_called()
