"""A reviewed set of CW frequencies, one or more verified 8565E sweeps per carrier."""
from dataclasses import dataclass, asdict
import math
from threading import Event
import time

from acquisition.frequency_grid import AnalyzerGrid, stitch, validate_segment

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
    segments: int = 1

    @property
    def grid(self):
        return AnalyzerGrid(self.low, self.high, self.segments)

    def frequencies(self):
        if not 10e6 <= self.first < self.last <= 50e9:
            raise ValueError("Generator start and stop must increase within 10 MHz–50 GHz.")
        if not math.isfinite(self.step) or self.step < 1:
            raise ValueError("Use a positive generator step of at least 1 Hz.")
        values = (self.first, self.last, self.step)
        if any(abs(v-round(v)) > 1e-5 for v in values):
            raise ValueError("Use whole Hz for the generator and analyzer ranges.")
        first, last, step = map(round, values)
        intervals, remainder = divmod(last-first, step)
        if remainder:
            raise ValueError("Choose a step that divides the generator range exactly.")
        if not 1 <= intervals < 10000:
            raise ValueError("Choose 2–10,000 rows per scan.")
        if not 0 <= self.settle <= 600 or self.channel not in ("A","B"):
            raise ValueError("Select trace A or B and 0–600 seconds of settling.")
        grid = self.grid
        grid.validate_size(intervals+1)
        for j in range(grid.segments):
            sa.commands(dict(center=self.low, span=0, rbw=0, vbw=0, duration=0), self.edits(j))
        return list(range(first, last+1, step))

    def edits(self, index=0):
        lo, hi = self.grid.bounds(index)
        return dict(center=(lo+hi)/2, span=hi-lo,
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


def check_analyzer(plan, result, original, timeout, index=0):
    lo, hi = plan.grid.bounds(index)
    for key, target in plan.edits(index).items():
        if target != "AUTO" and not math.isclose(result[key], target, rel_tol=1e-12, abs_tol=1e-10):
            raise RuntimeError(f"Segment {index+1} {key} readback is {result[key]:.12g}, "
                               f"expected {target:.12g}. Check the analyzer or use different edges.")
    if (not math.isclose(result["start"],lo,abs_tol=0.01,rel_tol=0)
            or not math.isclose(result["stop"],hi,abs_tol=0.01,rel_tol=0)):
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

    def wait_with_rf_off(self, emit, between_segments=False):
        self.checkpoint()
        if self.pause.is_set():
            where = "segments" if between_segments else "rows"
            emit(("stage", ("Paused between " + where, "OFF")))
            while self.pause.is_set():
                self.cancel.wait(0.05)
                self.checkpoint()

    def acquire(self, review, emit, index=0):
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
                or meta["channel"] != "Trace " + self.plan.channel):
            raise RuntimeError("Unexpected trace or frequency grid. Row rejected.")
        validate_segment(self.plan.grid, index, x, y)
        return x, y, meta, enabled, captured

    def configure_segment(self, baseline, index):
        self.checkpoint()
        if not self.verified_off:
            raise RuntimeError("RF OFF must be confirmed before analyzer setup.")
        changes = self.plan.edits(index)
        # Preserve the reviewed bandwidth and timing after the initial setup.
        if self.count or index:
            changes = {key: changes[key] for key in ("center", "span")
                       if changes[key] != baseline[key]}
        if changes:
            actual, _ = self.analyzer.execute("apply", edits=(baseline, changes), cancelled=self.cancel)
        else:
            actual = baseline
        check_analyzer(self.plan, actual, self.setup, self.analyzer.timeout, index)
        return actual

    def scan_row(self, row, current, configured, reference, emit):
        grid = self.plan.grid
        traces, details = [], []
        for j in range(grid.segments):
            if j:
                self.wait_with_rf_off(emit, between_segments=True)
                configured = self.configure_segment(configured, j)
            self.checkpoint()
            if self.analyzer.execute("full") != configured:
                raise RuntimeError("Analyzer changed between sweeps. Read both instruments again.")
            if any(configured[key] != reference[key] for key in ("rbw","vbw","video_count")):
                raise RuntimeError("Bandwidth or averaging changed. Check coupling or set RBW and VBW manually.")

            def progress(event):
                stage, state = event[1]
                emit(("stage", (f"Row {row+1}  /  Segment {j+1} of {grid.segments}  •  {stage}", state)))

            x, y, meta, output, stamp = self.acquire(current, progress, j)
            expected = dict(configured, sweep_mode="SNGLS")
            if any(meta.get(k) != value for k, value in expected.items()):
                raise RuntimeError("Analyzer settings changed during the scan. Row rejected.")
            configured = expected
            traces.append((x,y))
            details.append(dict(meta, timestamp=stamp, first_dbm=float(y[0])))
            if grid.segments > 1:
                emit(("segment", (row, j, x, y)))
        x, y = stitch(grid, traces)
        if grid.segments > 1:
            # Preserve each native trace's settings and both readings at the seam.
            meta = {k:v for k,v in meta.items() if k not in ("binary_hex","byte_order")}
            meta.update(start=float(x[0]), stop=float(x[-1]), center=float((x[0]+x[-1])/2),
                        span=float(x[-1]-x[0]), duration=sum(t["duration"] for t in details),
                        segment_readbacks=details, shared_edge="keep earlier segment")
        meta.update(segments=grid.segments, nominal_spacing_hz=grid.spacing, points=grid.points)
        return x, y, meta, output, stamp, configured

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
            configured = reference = self.configure_segment(self.setup, 0)
            for i, carrier in enumerate(carriers):
                self.wait_with_rf_off(emit)
                started = time.monotonic()
                if i and plan.segments > 1:
                    configured = self.configure_segment(configured, 0)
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
                x, y, m, output, stamp, configured = self.scan_row(i, current, configured, reference, emit)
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
