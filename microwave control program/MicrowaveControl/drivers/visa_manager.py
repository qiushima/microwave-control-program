"""One lock for each persistent instrument, with a restricted set of operations."""

import re
import json
from pathlib import Path
from contextlib import ExitStack

from drivers.access import SharedBenchResource, manager
from threading import Event, RLock

from drivers import agilent_8565e as sa
from drivers import agilent_83650b as gen


class Session:
    def __init__(
        self, profile: str, address: str, backend: str = "", timeout: int = 3000
    ):
        self.profile, self.address, self.backend, self.timeout = (
            profile,
            address.strip(),
            backend,
            timeout,
        )
        self.lock = RLock()
        self.cancel_on = Event()
        self.io = None
        self.info = {}
        self.resources = ExitStack()

    def close(self):
        with self.lock:
            self.io = None
            self.info = {}
            self.resources.close()

    def connect(self):
        import pyvisa

        with self.lock:
            config = Path(__file__).resolve().parents[1] / "config/instruments.json"
            known = json.loads(config.read_text(encoding="utf8")).get(self.address.upper())
            if known and known["model"] != self.profile:
                raise ValueError("Profile does not match saved address. Verify bench inventory.")
            if self.profile not in ("8565E", "83650B", "SCPI-ID"):
                raise ValueError("Choose an identification profile")
            if not re.match(r"^(GPIB|USB|TCPIP)\d*::.+::INSTR$", self.address, re.I):
                raise ValueError("Select a GPIB, USB or TCPIP INSTR address")
            if self.profile == "8565E" and not self.address.upper().startswith("GPIB"):
                raise ValueError("Legacy profile requires GPIB")
            self.close()
            rm = self.resources.enter_context(manager(self.backend))
            try:
                self.io = rm.open_resource(
                    self.address, access_mode=pyvisa.constants.AccessModes.exclusive_lock,
                    open_timeout=0, resource_pyclass=SharedBenchResource,
                )
                self.resources.callback(self.io.close)
                self.io.timeout = self.timeout
                self.io.write_termination = "\n"
                self.io.read_termination = None
                if self.profile == "8565E":
                    info = sa.identify(self.io)
                else:
                    reply = self.io.query("*IDN?").strip()
                    fields = [f.strip() for f in reply.split(",")]
                    if len(fields) < 2:
                        raise ValueError("Unexpected identification " + reply)
                    if self.profile == "83650B" and not re.fullmatch(
                        r"(?:HP\s*)?83650B", fields[1], re.I
                    ):
                        raise ValueError("Unexpected model " + reply)
                    info = dict(
                        manufacturer=fields[0],
                        model=fields[1],
                        firmware=fields[3] if len(fields) > 3 else "unknown",
                        identity=reply,
                    )
                self.info = dict(
                    info,
                    address=self.address,
                    interface=self.address.split("::")[0],
                    status="identified",
                )
                return self.info
            except Exception:
                self.close()
                raise

    def execute(self, action, *, edits=None, cancelled=None):
        with self.lock:
            if self.io is None:
                raise RuntimeError("Disconnected. Reconnect before retrying.")
            if action == "on":
                if self.profile != "83650B" or not re.fullmatch(
                    r"(?:HP\s*)?83650B", self.info.get("model", ""), re.I
                ):
                    raise ValueError("RF ON requires an identified 83650B.")
                reviewed, limits = edits
                gen.check_output(reviewed, limits)
                try:
                    return gen.enable(self.io, reviewed, limits, self.cancel_on)
                except Exception:
                    self.close()
                    raise
            if action == "program":
                if self.profile != "83650B" or not re.fullmatch(
                    r"(?:HP\s*)?83650B", self.info.get("model", ""), re.I
                ):
                    raise ValueError("Requires an identified 83650B.")
                baseline, changes, limits = edits
                gen.commands(baseline, changes, limits)
                try:
                    return gen.configure(self.io, baseline, changes, limits, self.cancel_on)
                except Exception as exc:
                    self.close()
                    raise RuntimeError(f"Check generator. Edits may be partial. {exc}") from exc
            if action == "apply":
                if self.profile != "8565E" or self.info.get("model") != "8565E":
                    raise ValueError("Only an identified 8565E accepts analyzer settings")
                baseline, changes = edits
                sa.commands(baseline, changes)
                try:
                    return sa.configure(self.io, baseline, changes, cancelled=cancelled)
                except InterruptedError:
                    if cancelled is None or not cancelled.is_set():
                        self.close()
                    raise
                except Exception as exc:
                    self.close()
                    raise RuntimeError(
                        f"Analyzer state unknown. Some changes may have been applied. "
                        f"Check the front panel before reconnecting. {exc}"
                    ) from exc
            ops = {
                "8565E": {
                    "read": sa.settings, "full": sa.all_settings,
                    "snapshot": sa.snapshot, "snapshot_b": lambda io: sa.snapshot(io, "B"),
                    "sweep": lambda io: sa.snapshot(io, "A", fresh=True, cancelled=cancelled),
                    "sweep_b": lambda io: sa.snapshot(io, "B", fresh=True, cancelled=cancelled),
                },
                "83650B": {"read": gen.settings, "full": gen.all_settings, "off": gen.shutdown},
                "SCPI-ID": {},
            }
            if action not in ops[self.profile]:
                raise ValueError("Unavailable for this profile")
            try:
                return ops[self.profile][action](self.io)
            except InterruptedError:
                if cancelled is None or not cancelled.is_set():
                    self.close()
                raise
            except Exception:
                self.close()
                raise
