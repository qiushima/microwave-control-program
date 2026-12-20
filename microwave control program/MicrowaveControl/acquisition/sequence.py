from itertools import product

import numpy as np

VNA, SA, GEN = "VNA", "Spectrum", "Generator"

MODES = ["VNA frequency", "VNA power", "Generator + analyzer", "Magnon down-conversion"]
FIELDS = {
    "Power (dBm)": ("power", 1.0),
    "Frequency (GHz)": ("carrier", 1e9),
    "Width (µs)": ("width", 1e-6),
    "PRF (kHz)": ("rate", 1e3),
}


def axis(kind, start, stop, count, step, custom, reverse):
    if kind == "Custom":
        a = np.asarray([float(v) for v in custom.split(",")])
    elif kind == "Step":
        if step <= 0 or abs(stop - start) / step > 100000:
            raise ValueError("Choose a positive step and at most 100000 points")
        a = start + np.sign(stop - start) * step * np.arange(
            int(np.floor(abs(stop - start) / step + 1e-10)) + 1
        )
    elif kind == "Log":
        if start * stop <= 0:
            raise ValueError("Log endpoints must have the same nonzero sign")
        a = np.geomspace(start, stop, count)
    else:
        a = np.linspace(start, stop, count)
    if not np.isfinite(a).all() or not 1 <= len(a) <= 100000:
        raise ValueError("Invalid axis")
    return [float(v) for v in (a[::-1] if reverse else a)]


def validate(device, s, limits):
    for v in [*s.values(), *limits.values()]:
        if isinstance(v, (float, int)) and not np.isfinite(v):
            raise ValueError("Nonfinite parameter")
    if not 0 < s["duration"] <= 86400:
        raise ValueError("Choose a sweep time above zero and up to 86400 s")
    if device in (VNA, GEN):
        if not -150 <= s["power"] <= limits["max_dbm"]:
            raise ValueError("Source power outside configured range")
        estimate = s["power"] + limits["gain_db"] - limits["loss_db"]
        if estimate > limits["input_limit_dbm"]:
            raise ValueError(f"Estimated input {estimate:g} dBm exceeds limit")
    if device == GEN:
        if not 10e6 <= s["carrier"] <= 50e9:
            raise ValueError("Carrier outside 10 MHz to 50 GHz")
        if (
            min(s["rate"], s["width"]) <= 0
            or s["delay"] < 0
            or (s["width"] + s["delay"]) * s["rate"] > 1 + 1e-10
        ):
            raise ValueError("Width and delay must fit within one period")
        if s["mode"] == "CW":
            return
    elif not (3 <= s["points"] <= 100001 and 1 <= s["averages"] <= 1000):
        raise ValueError("Invalid points or averaging")
    if device == VNA and s["ifbw"] <= 0:
        raise ValueError("IF bandwidth must be positive")
    if device == SA:
        if (
            min(s["rbw"], s["vbw"], limits["enbw_factor"]) <= 0
            or not 0 <= s["attenuation"] <= 60
        ):
            raise ValueError("Invalid analyzer bandwidth or attenuation")
    if device == VNA and s["sweep"] == "CW":
        if not 1 <= s["center"] <= 50e9:
            raise ValueError("CW frequency outside planning range")
        return
    if s["span"] < 0 or (device != SA and s["span"] == 0):
        raise ValueError("Invalid frequency span")
    if (
        s["center"] - s["span"] / 2 < {SA: 30, GEN: 1e7, VNA: 1}[device]
        or s["center"] + s["span"] / 2 > 50e9
    ):
        raise ValueError("Frequency outside planning range")


def tasks(plan):
    """Iterate a serializable scan description without materializing the grid."""
    mode = plan["mode"]
    dev = VNA if mode in MODES[:2] else SA
    windows = plan["windows"] if mode == MODES[3] else [{}]
    for rep, (outer, b), a, (wi, win) in product(
        range(plan["repeat"]), enumerate(plan["second"]), plan["first"], enumerate(windows)
    ):
        s = plan["settings"][dev].copy()
        g = plan["settings"][GEN].copy()
        for field, v in zip(plan["fields"], (a, b)):
            if field:
                key, scale = FIELDS[field]
                target = s if dev == VNA else g
                target[key] = v * scale
                if key in ("width", "rate"):
                    g["pulse"] = "Internal"
        if dev == SA:
            g["mode"] = "CW"
            if win:
                s.update(win)
                s["center"] = g["carrier"] * win["ratio"] + win["offset"]
            validate(GEN, g, plan["limits"])
        validate(dev, s, plan["limits"])
        yield (
            dev,
            s,
            g,
            dict(rep=rep, window=wi, outer_index=outer, first=a, second=b, fields=plan["fields"]),
        )


def preflight(plan):
    n = (
        plan["repeat"]
        * len(plan["first"])
        * len(plan["second"])
        * (len(plan["windows"]) if plan["mode"] == MODES[3] else 1)
    )
    if not 1 <= n <= 100000:
        raise ValueError("Select 1–100000 acquisitions")
    if (
        n * plan["settings"][VNA if plan["mode"] in MODES[:2] else SA]["points"]
        > 15000000
    ):
        raise ValueError(
            "Map exceeds 15 million samples. Reduce points or split the scan."
        )
    if not np.isfinite(plan["settle"]) or plan["settle"] < 0:
        raise ValueError("Invalid settling time")
    lo, hi = np.inf, -np.inf
    for dev, s, g, _ in tasks(plan):
        half = 0 if s.get("sweep") == "CW" else s["span"] / 2
        lo = min(lo, s["center"] - half)
        hi = max(hi, s["center"] + half)
    return n, lo, hi
