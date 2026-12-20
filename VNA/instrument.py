"""Anritsu 37369D interface, programming manual 10410-00262."""
from contextlib import closing, contextmanager
from datetime import datetime
import csv
from time import monotonic
import numpy as np
import pyvisa

ADDRESS = "GPIB1::6::INSTR"
PARAMETERS = ("S21", "S11", "S12", "S22")


def decode(block, dtype, count):
    if block[:1] != b"#" or not b"1" <= block[1:2] <= b"9":
        raise ValueError("Expected a definite-length GPIB block")
    start = 2 + int(block[1:2])
    end = start + int(block[2:start])
    if end > len(block) or block[end:].strip():
        raise ValueError("Invalid GPIB block length")
    payload = block[start:end]
    if dtype is None:
        values = np.array(payload.replace(b",", b" ").split(), dtype=float)
    else:
        values = np.frombuffer(payload, dtype=dtype).astype(float)
    if values.size != count or not np.isfinite(values).all():
        raise ValueError(f"Expected {count} finite values, received {values.size} values")
    return values


@contextmanager
def session():
    with closing(pyvisa.ResourceManager()) as rm, closing(rm.open_resource(
        ADDRESS, access_mode=pyvisa.constants.AccessModes.exclusive_lock,
        open_timeout=2000
    )) as v:
        v.timeout = 8000
        identity = v.query("*IDN?").strip()
        if identity.upper().split(",")[:2] != ["ANRITSU", "37369D"]:
            raise ValueError(f"Unexpected instrument at {ADDRESS}: {identity}")
        yield v, identity


def source_power(target=None):
    """PWR controls the relative source level. P1P estimates absolute port power."""
    with session() as (v, identity):
        fields = v.query("OID").strip().split(",")
        low, reset = map(float, fields[3:5])
        if fields[0] != "37369D" or not np.isfinite([low, reset]).all() or low >= reset:
            raise ValueError("Invalid power limits from VNA")
        current = float(v.query("PWR?"))
        if target is not None:
            if not low <= target <= reset:
                raise ValueError(f"Enter a source setting from {low:g} to {reset:g} dB.")
            if target != current:
                v.write(f"PWR {target:.2f} DB")
                current = float(v.query("PWR?"))
            if not np.isclose(current, target, atol=0.0001, rtol=0):
                raise ValueError(f"VNA returned {current:g} dB instead of {target:g} dB.")
        port = float(v.query("P1P?"))
        if not np.isfinite([current, port]).all():
            raise ValueError("Invalid power readback")
        return identity, (current, port, low, reset)


def limits(v):
    return tuple(float(v.query(cmd)) / 1e9 for cmd in ("SRT?", "STP?"))


def validate(start, stop):
    if not 0.04 <= start < stop <= 40:
        raise ValueError("Enter 0.04 to 40 GHz with start below stop.")


def configure(bounds=None):
    if bounds is not None:
        validate(*bounds)
    with session() as (v, identity):
        current = limits(v)
        if bounds is not None:
            validate(*current)
            # Move the far endpoint first for a sweep above the previous range.
            for i in ((1, 0) if bounds[0] >= current[1] else (0, 1)):
                if bounds[i] != current[i]:
                    command = ("SRT", "STP")[i]
                    v.write(f"{command} {bounds[i]:.9f} GHZ")
                    current = limits(v)
                    if abs(current[i] - bounds[i]) > 0.5e-9:
                        raise ValueError(f"VNA reports {current[0]:.11g} to {current[1]:.11g} GHz. Check calibration and sweep mode.")
            if not np.allclose(current, bounds, rtol=0, atol=0.5e-9):
                raise ValueError("Range changed unexpectedly. Read the range again.")
        return identity, current


def set_max_points():
    with session() as (v, identity):
        before = limits(v)
        if int(v.query("ONP")) != 1601:
            if v.query("HLD?").strip() != "0":
                raise ValueError("VNA is on hold. Resume sweeping before changing points.")
            if v.query("CON?").strip() != "0":
                raise ValueError("Correction is active. Check calibration limits before changing points on the front panel.")
            v.write("NP1601")
        actual = int(v.query("ONP"))
        if actual != 1601 or limits(v) != before:
            raise ValueError(f"VNA reports {actual} points. Check sweep mode and range.")
        return identity, before


def read_vna(parameter=None):
    if parameter is not None and parameter not in PARAMETERS:
        raise ValueError("Unsupported S-parameter")
    with session() as (v, identity):
        if parameter is None:
            return identity, None

        freq, pairs, correction = sample(v, parameter)
        return identity, make_trace(parameter, freq, pairs, correction)


def sample(v, parameter):
    def array(cmd, count):
        v.write(cmd)
        return decode(v.read_raw(), dtype, count)
    
    mode = v.query("FMX?").strip()
    dtype = None
    if mode != "0":
        order = {"0": "<", "1": ">"}[v.query("XSB?").strip()]
        dtype = order + {"1": "f8", "2": "f4"}[mode]
    correction = {"0": "Off", "1": "On"}[v.query("CON?").strip()]
    n = int(v.query("ONP"))
    freq = array("OFV", n)
    if n < 1 or np.any(freq <= 0):
        raise ValueError("Select a frequency sweep on the VNA")
    pairs = array(f"O{parameter}C", 2*n).reshape(n, 2)
    return freq, pairs, correction


def make_trace(parameter, freq, pairs, correction):
    z = pairs[:, 0] + 1j * pairs[:, 1]
    with np.errstate(divide="ignore"):
        db = 20 * np.log10(np.abs(z))
    data = np.column_stack((freq, pairs, db, np.angle(z, deg=True)))
    return parameter, datetime.now().astimezone(), correction, data


def average(parameter, count, seconds, delay, cancel, progress):
    """Acquire by count or elapsed time. Keep one locked session for the run."""
    if parameter not in PARAMETERS or (count > 0) == (seconds > 0) or delay < 0:
        raise ValueError("Select one averaging target")
    with session() as (v, identity):
        held = v.query("HLD?").strip()
        if held not in ("0", "1"):
            raise ValueError("Unknown sweep state")
        if v.query("AOF?").strip() != "0":
            raise ValueError("Turn off VNA internal averaging before starting software averaging.")
        v.timeout = 120000
        n = 0
        start = monotonic()
        try:
            if held == "0":
                v.write("HLD")
            while not cancel.is_set():
                if v.query("TRS;WFS;*OPC?").strip() not in ("1", "+1"):
                    raise ValueError("Sweep completion not confirmed")
                if cancel.is_set():
                    break
                x, pairs, flag = sample(v, parameter)
                if not n:
                    freq, mean, correction = x, pairs.copy(), flag
                elif not np.array_equal(freq, x) or correction != flag:
                    raise ValueError("Frequency grid or correction changed during averaging")
                n += 1
                mean += (pairs - mean) / n
                elapsed = monotonic() - start
                progress(n, elapsed)
                if (count and n >= count) or (seconds and elapsed >= seconds):
                    break
                if cancel.wait(min(delay, seconds - elapsed) if seconds else delay):
                    break
                if seconds and monotonic() - start >= seconds:
                    break
        finally:
            if held == "0":
                v.write("CTN")
        if cancel.is_set():
            return identity, None
        trace = make_trace(parameter, freq, mean, correction)
        return identity, (*trace, n, round(monotonic() - start, 3))


def export(path, identity, trace):
    parameter, stamp, correction, data, *stats = trace
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["frequency_Hz", "real", "imag", "magnitude_dB", "phase_deg",
                         "parameter", "correction_enabled", "read_time", "instrument",
                         "sweep_count", "elapsed_s"])
        for row in data:
            writer.writerow([*row, parameter, correction, stamp.isoformat(), identity, *(stats or ["", ""])])


if __name__ == "__main__":
    print(ADDRESS, read_vna()[0])

