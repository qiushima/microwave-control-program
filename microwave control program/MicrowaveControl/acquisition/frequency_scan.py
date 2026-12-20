"""A reviewed set of CW frequencies, one completed 8565E sweep per carrier."""
from dataclasses import dataclass, asdict
import math
from threading import Event
import time

import numpy as np

from drivers import agilent_83650b as gen, agilent_8565e as sa
from storage.data_manager import now
from storage.frequency_map import MapWriter


@dataclass(frozen=True)
class FrequencyPlan:
    first: float = 6e9
    last: float = 7e9
    step: float = 100e6
    low: float = 5e9
    high: float = 7e9
    rbw: float | str = 1e6
    vbw: float | str = 1e6
    duration: float | str = "AUTO"
    settle: float = 0.25
    channel: str = "A"

    def frequencies(self):
        if not 10e6 <= self.first < self.last <= 50e9:
            raise ValueError("Generator start and stop must increase within 10 MHz–50 GHz.")
        if not 30 <= self.low < self.high <= 50e9 or self.high-self.low < 1000:
            raise ValueError("Use an analyzer window of at least 1 kHz within 30 Hz–50 GHz.")
        if not math.isfinite(self.step) or self.step < 1:
            raise ValueError("Use a positive generator step of at least 1 Hz.")
        values = (self.first, self.last, self.step, self.low, self.high)
        if any(abs(v-round(v)) > 1e-5 for v in values):
            raise ValueError("Use whole Hz for the generator and analyzer ranges.")
        first, last, step = map(round, values[:3])
        intervals, remainder = divmod(last-first, step)
        if remainder:
            raise ValueError("Choose a step that divides the generator range exactly.")
        if not 1 <= intervals < 10000:
            raise ValueError("Choose 2–10,000 rows per scan.")
        if not 0 <= self.settle <= 600 or self.channel not in ("A","B"):
            raise ValueError("Select trace A or B and 0–600 seconds of settling.")
        sa.commands(dict(center=self.low, span=0, rbw=0, vbw=0, duration=0), self.edits())
        return list(range(first, last+1, step))

    def edits(self):
        return dict(center=(self.low+self.high)/2, span=self.high-self.low,
                    rbw=self.rbw, vbw=self.vbw, duration=self.duration)

    def validate(self, source, analyzer, limits):
        self.frequencies()
        estimate = gen.check_output(source, limits)
        if source.get("power_mode") != "FIX" or source.get("leveling") != "INT":
            raise ValueError("Read both settings. Use fixed power with internal leveling.")
        for key in ("am_enabled","fm_enabled","power_offset","slope","correction",
                    "freq_offset_on","multiplier"):
            if source.get(key) != "0":
                raise ValueError("Check generator setting • " + key.replace("_"," "))
        if source.get("condition") != "0":
            raise ValueError("Check generator warnings and read settings again.")
        if source.get("cw_coupling") != "0":
            raise ValueError("Turn off Link CW / center in Carrier before scanning.")
        if (analyzer.get("units") != "DBM" or analyzer.get("format") not in ("P","B")
                or analyzer.get("trigger") != "FREE" or analyzer.get("freq_offset") != 0
                or analyzer.get("level_offset") != 0 or analyzer.get("delay") != 0):
            raise ValueError("Use dBm, P or B, Free run, zero delay and no analyzer offsets.")
        if analyzer["format"] == "B" and analyzer.get("db_per_div", 0) <= 0:
            raise ValueError("Binary transfer requires logarithmic amplitude.")
        sa.commands(analyzer, self.edits())
        gen.commands(source, {"cw_hz":self.first}, limits)
        return estimate


def check_analyzer(plan, result, original, timeout):
    for key, target in plan.edits().items():
        if target != "AUTO" and not math.isclose(result[key], target, rel_tol=1e-12, abs_tol=1e-10):
            raise RuntimeError("Unexpected analyzer " + key + " readback.")
    if (not math.isclose(result["start"],plan.low,abs_tol=0.01,rel_tol=0)
            or not math.isclose(result["stop"],plan.high,abs_tol=0.01,rel_tol=0)):
        raise RuntimeError("Analyzer did not confirm the requested frequency window.")
    if any(result[k] != original[k] for k in ("reference","attenuation","units","format",
              "trigger","detector","level_offset","freq_offset","delay","ref_clock","db_per_div")):
        raise RuntimeError("Analyzer setup changed. Check reference, attenuation and trigger.")
    if min(result[k] for k in ("duration","rbw","vbw")) <= 0 or result["duration"]*1000 >= timeout:
        raise RuntimeError("Check analyzer bandwidth, sweep time and connection timeout.")


class FrequencyRun:
    """Owns both sessions until the acquisition and any concurrent shutdown finish."""
    def __init__(self, plan, source, analyzer, baseline, setup, limits, sample, directory):
        self.plan, self.source, self.analyzer = plan, source, analyzer
        self.baseline, self.setup = baseline.copy(), setup.copy()
        self.limits, self.sample, self.directory = limits.copy(), sample.copy(), directory
        self.cancel = source.cancel_on
        self.pause = Event()
        self.verified_off = False
        self.count = 0

    def checkpoint(self):
        if self.cancel.is_set():
            raise InterruptedError("Stop requested.")

    def wait_between_rows(self, emit):
        self.checkpoint()
        if self.pause.is_set():
            emit(("stage", ("Paused between rows", "OFF")))
            while self.pause.is_set():
                self.cancel.wait(0.05)
                self.checkpoint()

    def acquire(self, review, emit):
        # The source remains off during tuning, between rows and during all file I/O.
        self.checkpoint()
        self.verified_off = False
        try:
            emit(("stage", ("Checking output", "PENDING")))
            enabled, message = self.source.execute("on", edits=(review, self.limits))
            self.checkpoint()
            if enabled != dict(review, rf="ON") or message != gen.OUTPUT_ENABLED:
                raise RuntimeError(message)
            emit(("stage", ("Settling", "ON")))
            if self.cancel.wait(self.plan.settle):
                self.checkpoint()
            emit(("stage", ("Sweeping analyzer", "ON")))
            self.checkpoint()
            action = "sweep" if self.plan.channel == "A" else "sweep_b"
            x, y, meta = self.analyzer.execute(action, cancelled=self.cancel)
            self.checkpoint()
            # Keep the session open for the finally block even on readback errors.
            with self.source.lock:
                self.checkpoint()
                actual = gen.settings(self.source.io)
                if self.source.io.query("STAT:QUES:COND?").strip() not in ("0", "+0"):
                    raise RuntimeError("Generator reported a warning during acquisition. Row rejected.")
            for key, value in actual.items():
                if key in gen.DISCRETE:
                    value = gen.canonical(value)
                if enabled.get(key) != value:
                    raise RuntimeError("Generator changed during acquisition • " + key)
            captured = now()
        finally:
            try:
                self.source.execute("off")
                self.verified_off = True
            except Exception as exc:
                raise RuntimeError("RF UNKNOWN • Check the physical RF switch immediately. " + str(exc)) from exc
        emit(("stage", ("Checking spectrum", "OFF")))
        if (not meta.get("sweep_confirmed") or meta["axis"] != "Hz"
                or meta["channel"] != "Trace " + self.plan.channel
                or not np.allclose(x, np.linspace(self.plan.low,self.plan.high,601), rtol=0, atol=.01)):
            raise RuntimeError("Unexpected trace or frequency grid. Row rejected.")
        return x, y, meta, enabled, captured

    def run(self, emit):
        plan, g, a = self.plan, self.source, self.analyzer
        if (g.profile != "83650B" or a.profile != "8565E" or g.address == a.address
                or a.info.get("model") != "8565E"):
            raise ValueError("Two identified instruments are required.")
        plan.validate(self.baseline, self.setup, self.limits)
        carriers = plan.frequencies()
        metadata = dict(plan=asdict(plan), source=g.info.copy(), analyzer=a.info.copy(),
                        source_before=self.baseline, analyzer_before=self.setup,
                        sample=self.sample, limits=self.limits)
        writer = MapWriter(self.directory, carriers, metadata)
        status, detail = "failed", "Incomplete acquisition"
        try:
            self.checkpoint()
            emit(("stage", ("Verifying both instruments", "PENDING")))
            current = g.execute("full")
            if current != self.baseline or a.execute("full") != self.setup:
                raise RuntimeError("Settings changed since review. Read both instruments again.")
            self.verified_off = True
            self.checkpoint()
            configured, _ = a.execute("apply", edits=(self.setup, plan.edits()), cancelled=self.cancel)
            check_analyzer(plan, configured, self.setup, a.timeout)
            for i, carrier in enumerate(carriers):
                self.wait_between_rows(emit)
                started = time.monotonic()
                emit(("stage", (f"Tuning to {carrier/1e9:.10g} GHz", "OFF")))
                self.verified_off = False
                programmed, message = g.execute("program", edits=(current, {"cw_hz":carrier}, self.limits))
                self.checkpoint()
                if (message != gen.SETTINGS_APPLIED
                        or programmed != dict(current, cw_hz=carrier, mode="CW")):
                    raise RuntimeError("Generator readback changed or failed. " + message)
                self.verified_off = True
                current = programmed
                self.checkpoint()
                before = a.execute("full")
                if before != configured:
                    raise RuntimeError("Analyzer changed between sweeps. Read both instruments again.")
                x, y, m, output, stamp = self.acquire(current, emit)
                expected = dict(configured, sweep_mode="SNGLS")
                if any(m.get(k) != value for k, value in expected.items()):
                    raise RuntimeError("Analyzer settings changed during the scan. Row rejected.")
                configured = expected
                m.update(a.info, device="Spectrum", mode="2D Frequency Scan",
                         generator=output, generator_info=g.info.copy(), sample=self.sample,
                         timestamp=stamp, index=i, requested_generator_hz=carrier,
                         limits=self.limits, enbw_factor=self.limits["enbw_factor"],
                         settle_s=plan.settle, generator_off_confirmed=True)
                writer.append(x, y, m)
                self.count += 1
                emit(("row", (x, y, m, time.monotonic()-started)))
            status, detail = "complete", "All rows saved."
        except InterruptedError as exc:
            status, detail = "stopped", str(exc)
            raise
        except Exception as exc:
            detail = str(exc)
            raise
        finally:
            writer.finish(status, detail)
