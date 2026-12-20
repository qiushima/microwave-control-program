"""Keysight 9018-40390, programming reference, ch. 5. GPIB with EOI."""

import re

import numpy as np


def identify(io):
    reply = io.query("ID?;").strip()
    if not re.search(r"8565E(?![A-Z0-9])", reply, re.I):
        raise ValueError("Unexpected analyzer ID " + reply)
    return dict(
        manufacturer="HP" if reply.upper().startswith("HP") else "HP/Agilent (family)",
        model="8565E",
        firmware=io.query("REV?;").strip(),
        identity=reply,
    )


def settings(io):
    result = {
        key: float(io.query(cmd + "?;"))
        for key, cmd in [
            ("start", "FA"),
            ("stop", "FB"),
            ("center", "CF"),
            ("span", "SP"),
            ("rbw", "RB"),
            ("vbw", "VB"),
            ("duration", "ST"),
            ("attenuation", "AT"),
            ("reference", "RL"),
        ]
    }
    result.update(
        units=io.query("AUNITS?;").strip().upper(),
        format=io.query("TDF?;").strip().upper(),
    )
    if not all(np.isfinite(v) for v in result.values() if isinstance(v, float)):
        raise ValueError("Nonfinite analyzer readback")
    if result["start"] < 0:
        result["warning"] = "Negative display edge. Check front panel before interpreting frequencies."
    if result["format"] == "B":
        result["db_per_div"] = float(io.query("LG?;"))
    return result


def decode_binary(payload: bytes, reference: float, scale: float):
    """Accept only unambiguous 601-word on-screen data. See TRB example, p. 5-85."""
    if len(payload) == 1203 and payload.endswith(b"\n"):
        payload = payload[:-1]
    if len(payload) != 1202 or not np.isfinite(scale) or scale <= 0:
        raise ValueError("Expected 601 binary words and logarithmic scaling")
    options = []
    for endian, tag in ((">u2", "big"), ("<u2", "little")):
        codes = np.frombuffer(payload, dtype=endian)
        if codes.max() <= 600:
            options.append((codes, tag))
    if len(options) != 1:
        raise ValueError("Ambiguous byte order or off-screen codes. Check the display.")
    codes, order = options[0]
    return reference + scale * (codes / 60.0 - 10), order


def all_settings(io):
    """Extended panel read. Standard connection checks use the smaller settings() set."""
    result = settings(io)
    for key, code in (("step", "SS"), ("db_per_div", "LG"), ("video_count", "VAVG"),
                      ("freq_offset", "FOFFSET"), ("level_offset", "ROFFSET"),
                      ("delay", "DLYSWP"), ("video_level", "VTL")):
        result[key] = float(io.query(code + "?;"))
        if not np.isfinite(result[key]):
            raise ValueError(f"Invalid {key} readback")
    for key, code in (("trigger", "TM"), ("detector", "DET"), ("sweep_mode", "MEAS"),
                      ("polarity", "TRIGPOL"), ("ref_clock", "FREF")):
        result[key] = io.query(code + "?;").strip().upper()
    return result


def snapshot(io, channel="A", *, fresh=False, cancelled=None):
    """Read a held trace or wait for one new clear-write sweep before transfer."""
    if channel not in ("A", "B"):
        raise ValueError("Select trace A or B")
    read = all_settings if fresh else settings
    s = read(io)
    if s["units"] != "DBM" or s["format"] not in ("P", "B"):
        raise ValueError(
            "Snapshot requires existing TDF P or B and dBm. No format settings changed."
        )
    if not np.allclose([s["center"], s["span"]],
                       [(s["start"] + s["stop"]) / 2, s["stop"] - s["start"]],
                       rtol=1e-6, atol=1):
        raise ValueError("Conflicting display axes. No trace requested.")
    if s["stop"] < s["start"] or s["duration"] <= 0 or s["rbw"] <= 0:
        raise ValueError("Invalid analyzer range")
    if fresh:
        if s["freq_offset"] or s["level_offset"]:
            raise ValueError("Check analyzer offsets before acquiring a fresh trace.")
        if (s["duration"] + s["delay"]) * 1000 >= io.timeout:
            raise ValueError("Increase VISA timeout in Settings and reconnect before a long sweep.")
        if s["format"] == "B" and s["db_per_div"] <= 0:
            raise ValueError("Binary transfer needs log display.")
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError("Stopped before starting the analyzer sweep.")
        answer = io.query(f"SNGLS;CLRW TR{channel};TS;DONE?;")
        if float(answer.strip()) != 1:
            raise RuntimeError("8565E sweep completion not confirmed. Trace rejected.")
        s["sweep_mode"] = "SNGLS"
    query = "TR" + channel + "?;"
    details = {}
    if s["format"] == "B":
        if not np.isfinite(s["db_per_div"]) or s["db_per_div"] <= 0:
            raise ValueError("Binary snapshots require a logarithmic display")
        io.write(query)
        payload = io.read_raw()
        values, order = decode_binary(payload, s["reference"], s["db_per_div"])
        details.update(byte_order=order, binary_hex=payload.hex())
    else:
        values = np.asarray(
            [float(v) for v in io.query(query).strip().rstrip(",").split(",")]
        )
    if values.size != 601 or not np.isfinite(values).all():
        raise ValueError("Invalid trace or settings. Expected 601 finite values.")
    if s != read(io):
        raise ValueError("Analyzer settings changed during transfer")
    zero = s["start"] == s["stop"]
    return (
        np.linspace(
            0 if zero else s["start"], s["duration"] if zero else s["stop"], 601
        ),
        values,
        dict(
            s,
            axis="s" if zero else "Hz",
            channel="Trace " + channel,
            **details,
            origin="VISA • unverified sweep" if fresh else "VISA • unverified snapshot",
            sweep_confirmed=fresh,
            calibration="unknown",
        ),
    )


# 8560E/EC Quick Reference, ch. 5. Limits below are the application's
# conservative working subset for the 8565E internal mixer.
COMMANDS = {
    "center": ("CF", "HZ"),
    "span": ("SP", "HZ"),
    "rbw": ("RB", "HZ"),
    "vbw": ("VB", "HZ"),
    "reference": ("RL", "DBM"),
    "duration": ("ST", "SEC"),
    "step": ("SS", "HZ"),
    "attenuation": ("AT", "DB"),
    "db_per_div": ("LG", "DB"),
    "units": ("AUNITS", ""),
    "trigger": ("TM", ""),
    "polarity": ("TRIGPOL", ""),
    "detector": ("DET", ""),
    "ref_clock": ("FREF", ""),
    "video_count": ("VAVG", ""),
    "delay": ("DLYSWP", "SEC"),
    "video_level": ("VTL", "DBM"),
    "format": ("TDF", ""),
    "sweep_mode": ("", ""),
}
COUPLED = {"rbw", "vbw", "duration", "step", "attenuation"}
CHOICES = {
    "trigger": ("FREE", "VID", "LINE", "EXT"),
    "detector": ("POS", "NEG", "NRM", "SMP"),
    "ref_clock": ("INT", "EXT"),
    "polarity": ("POS", "NEG"),
    "units": ("DBM", "DBMV", "DBUV", "V", "W"),
    "db_per_div": (0, 1, 2, 5, 10),
    "attenuation": (0, 10, 20, 30, 40, 50, 60),
    "format": ("P", "B"),
    "sweep_mode": ("SNGLS", "CONTS"),
}
RBW = {n * 10**i for i in range(1, 6) for n in (1, 3)} | {1000000, 2000000}
VBW = RBW.difference({2000000}) | {1, 3, 3000000}


def commands(current: dict, changes: dict) -> list[str]:
    """Validate every field before creating any instrument commands."""
    if not changes or not changes.keys() <= COMMANDS.keys():
        raise ValueError("Select at least one supported analyzer setting.")
    for key, value in changes.items():
        if key not in current:
            raise ValueError("Read full analyzer settings before editing " + key)
        if key in COUPLED and value == "AUTO":
            continue
        if key in CHOICES:
            if isinstance(value, bool) or value not in CHOICES[key]:
                raise ValueError("Invalid analyzer choice for " + key)
            continue
        if type(value) not in (float, int) or not np.isfinite(value):
            raise ValueError(f"Invalid {key} value")
        if key == "step" and not 1 <= value <= 50e9:
            raise ValueError("Frequency step must be 1 Hz to 50 GHz.")
        if key == "video_count" and (int(value) != value or not 0 <= value <= 100):
            raise ValueError("Choose 1–100 averages or 0 for Off.")
        if key in ("rbw", "vbw") and value not in (RBW if key == "rbw" else VBW):
            raise ValueError(f"Choose a supported {key.upper()} step.")
        if key == "delay" and not 0 <= value <= 100:
            raise ValueError("Select a trigger delay from 0 to 100 s. Zero turns delay off.")
        if key in ("reference", "video_level"):
            if current["units"] != "DBM" or changes.get("units", "DBM") != "DBM":
                raise ValueError("Select dBm on the analyzer before editing levels.")
            if not -80 <= value <= 10:
                raise ValueError("Level must be between −80 and +10 dBm.")
        if key == "duration" and not 0.05 <= value <= 100:
            raise ValueError("Choose 50 ms to 100 s or Auto.")
    merged = current | changes
    if changes.keys() & {"center", "span"}:
        center, span = merged["center"], merged["span"]
        if span != 0 and span < 1000:
            raise ValueError("Select zero span or at least 1 kHz.")
        if center - span / 2 < 30 or center + span / 2 > 50e9:
            raise ValueError("Set center and span together so both edges fall within 30 Hz–50 GHz.")

    order = list(COMMANDS)
    if merged["span"] < current["span"]:
        order[:2] = ["span", "center"]
    result = []
    for key in order:
        if key in changes:
            code, unit = COMMANDS[key]
            value = changes[key]
            if key == "sweep_mode":
                result.append(value + ";")
                continue
            if key in ("video_count", "delay") and value == 0:
                result.append(code + " OFF;")
                continue
            if key == "db_per_div" and value == 0:
                result.append("LN;")
                continue
            argument = value if isinstance(value, str) else np.format_float_positional(
                float(f"{value:.14g}"), trim="-"
            ) + unit
            result.append(f"{code} {argument};")
    return result


def configure(io, baseline: dict, changes: dict, *, cancelled=None) -> tuple[dict, str]:
    """Called under the session lock. Reject stale edits and report actual values."""
    pending = commands(baseline, changes)
    read = all_settings if "detector" in baseline else settings
    before = read(io)
    if before != baseline:
        if cancelled is not None:
            raise ValueError("Analyzer changed since review. No edits sent.")
        return before, "Settings changed since last read. Nothing sent. Review the new values."
    for command in pending:
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError("Stopped during analyzer setup. Check the settings.")
        io.write(command)
    actual = read(io)
    differences = [
        key.upper() for key, value in changes.items()
        if value != "AUTO" and (actual[key] != value if isinstance(value, str)
                               else not np.isclose(actual[key], value, rtol=1e-10, atol=1e-10))
    ]
    if differences:
        status = "Readback differs for " + ", ".join(differences) + ". Check the analyzer."
    else:
        status = "Settings readback matches." if any(v != "AUTO" for v in changes.values()) else ""
    if "AUTO" in changes.values():
        status += " Auto requested. Verify coupling indicators on the analyzer."
    return actual, status.strip()
