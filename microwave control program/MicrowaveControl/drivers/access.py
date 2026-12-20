"""Shared manager lifetime and non-clearing VISA open for a shared lab bench."""

from contextlib import contextmanager
from threading import RLock

from pyvisa.constants import AccessModes, StatusCode
from pyvisa.resources import MessageBasedResource

_lock = RLock()
_users = {}


@contextmanager
def manager(backend: str):
    """PyVISA can return the same manager across sessions and backend aliases."""
    import pyvisa

    with _lock:
        rm = pyvisa.ResourceManager(backend)
        _users[rm] = _users.get(rm, 0) + 1
    try:
        yield rm
    finally:
        with _lock:
            _users[rm] -= 1
            if not _users[rm]:
                del _users[rm]
                rm.close()


class SharedBenchResource(MessageBasedResource):
    def open(self, access_mode=AccessModes.exclusive_lock, open_timeout=0):
        # Standard PyVISA open can retry with viClear if a device is absent.
        # Never issue a clear or fall back to unlocked operation.
        if access_mode != AccessModes.exclusive_lock:
            raise ValueError("Exclusive VISA access required")
        self.session, status = self._resource_manager.open_bare_resource(
            self._resource_name, access_mode, open_timeout
        )
        if status != StatusCode.success:
            self.close()
            raise RuntimeError(f"VISA open returned {status}. No query sent.")
