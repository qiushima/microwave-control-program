"""Offline tests only. Never create a vendor resource manager."""
import unittest
from unittest.mock import Mock, patch

from pyvisa.constants import AccessModes, StatusCode

from drivers.access import SharedBenchResource
from drivers.visa_manager import Session
from tools.discover_instruments import discover, enumerate_visa


class SharedBench(unittest.TestCase):
    @patch("pyvisa.ResourceManager")
    @patch("tools.discover_instruments.environment", return_value={})
    def test_default_inventory_offline(self, env, factory):
        discover()
        factory.assert_not_called()

    @patch("pyvisa.ResourceManager")
    def test_shared_lifetime(self, factory):
        rm = factory.return_value
        first, second = Mock(), Mock()
        first.query.side_effect = ["HP8565E,001,005,006,007,008", "123"]
        second.query.return_value = "HP,83650B,123,1"
        rm.open_resource.side_effect = [first, second]
        a = Session("8565E", "GPIB0::30::INSTR")
        b = Session("83650B", "GPIB0::9::INSTR")
        a.connect()
        b.connect()
        self.assertEqual(rm.open_resource.call_args.kwargs["access_mode"],
                         AccessModes.exclusive_lock)
        enumerate_visa()
        a.close()
        a.close()
        first.close.assert_called_once()
        rm.close.assert_not_called()
        second.query.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            b.execute("read")
        second.close.assert_called_once()
        rm.close.assert_called_once()

    @patch("pyvisa.ResourceManager")
    def test_lock_failure_never_retries(self, factory):
        rm = factory.return_value
        rm.open_resource.side_effect = RuntimeError("locked")
        with self.assertRaisesRegex(RuntimeError, "locked"):
            Session("8565E", "GPIB0::30::INSTR").connect()
        rm.open_resource.assert_called_once()
        rm.close.assert_called_once()

    def test_missing_device_never_cleared(self):
        resource = Mock()
        resource._resource_manager.open_bare_resource.return_value = (
            15, StatusCode.success_device_not_present
        )
        with self.assertRaises(RuntimeError):
            SharedBenchResource.open(resource)
        resource.clear.assert_not_called()
        resource.close.assert_called_once()

    @patch("pyvisa.ResourceManager")
    def test_known_legacy_address_blocks_scpi(self, factory):
        with self.assertRaises(ValueError):
            Session("SCPI-ID", "GPIB0::30::INSTR").connect()
        factory.assert_not_called()
