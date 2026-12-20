"""8360 B-series SCPI mode only. See Keysight 9018-40004."""


import math


OUTPUT_ENABLED = "Generator reports RF ON."
SETTINGS_APPLIED = "Settings readback matches. RF remains off."


def rf_state(io):
    state = io.query("POWER:STATE?").strip().upper()
    if state in ("0", "OFF", "+0"):
        return "OFF"
    if state in ("1", "ON", "+1"):
        return "ON"
    raise ValueError("Unknown RF readback " + state)


def settings(io):
    result = dict(
        rf=rf_state(io),
        mode=io.query("FREQ:MODE?").strip(),
        cw_hz=float(io.query("FREQ:CW?")),
        options=io.query("*OPT?").strip(),
        power_unit=io.query("UNIT:POW?").strip(),
        power_setting=float(io.query("POW:LEV?")),
        alc=io.query("POW:ALC:STAT?").strip(),
        reference_clock=io.query("ROSC:SOUR?").strip(),
        pulse_enabled=io.query("PULM:STAT?").strip(),
        pulse_source=io.query("PULM:SOUR?").strip(),
    )
    if not all(math.isfinite(result[k]) for k in ("cw_hz", "power_setting")):
        raise ValueError("Invalid generator frequency or level")
    if "002" in {v.strip() for v in result["options"].split(",")}:
        period = float(io.query("PULM:INT:PER?"))
        width = float(io.query("PULM:INT:WIDTH?"))
        if not 0 < width <= period or not math.isfinite(period):
            raise ValueError("Unexpected internal pulse timing")
        result.update(internal_period_s=period, internal_width_s=width,
                      internal_prf_hz=1 / period, internal_duty=width / period)
    return result


def shutdown(io):
    io.write("POWER:STATE OFF")
    if rf_state(io) != "OFF":
        raise RuntimeError("RF OFF could not be confirmed")
    return "83650B reports RF OFF"


def check_output(values: dict, limits: dict) -> float:
    """Estimate input from the programmed ON level, with no pulse duty discount."""
    if values["rf"] != "OFF":
        raise ValueError("RF is not confirmed OFF. Read settings again.")
    if values["mode"].upper() != "CW" or not 10e6 <= values["cw_hz"] <= 50e9:
        raise ValueError("Select a CW frequency from 10 MHz to 50 GHz first.")
    if values["alc"].upper() not in ("1", "+1", "ON"):
        raise ValueError("RF ON requires ALC enabled.")
    if values["power_unit"].upper() != "DBM":
        raise ValueError("Set generator power units to dBm first.")
    power = values["power_setting"]
    gain, loss = limits["gain_db"], limits["loss_db"]
    maximum, input_limit = limits["max_dbm"], limits["input_limit_dbm"]
    if not all(math.isfinite(x) for x in (power, gain, loss, maximum, input_limit)):
        raise ValueError("Invalid power or path settings.")
    if min(gain, loss) < 0 or power > maximum:
        raise ValueError("Check path settings and maximum source power in Settings.")
    estimate = power + gain - loss
    if estimate > input_limit:
        raise ValueError(f"Estimated input {estimate:g} dBm exceeds {input_limit:g} dBm. Check Settings.")
    return estimate


def enable(io, reviewed: dict, limits: dict, cancelled) -> tuple[dict, str]:
    """One explicit request. Never change frequency, power level or modulation."""
    check_output(reviewed, limits)
    current = all_settings(io) if "power_mode" in reviewed else settings(io)
    if current != reviewed:
        return current, "Generator settings changed. No ON command sent. Review again."
    check_output(current, limits)
    if current.get("multiplier", "0") != "0":
        return current, "RF ON blocked • disable the frequency multiplier on the front panel."
    checks = [
        ("POW:MODE?", ("FIX", "FIXED"), "fixed power required"),
        ("POW:ALC:SOUR?", ("INT", "INTERNAL"), "internal leveling required"),
    ]
    for command in ("POW:OFFS:STAT?", "POW:SLOP:STAT?", "CORR:STAT?",
                    "FREQ:OFFS:STAT?", "FREQ:MULT:STAT?", "AM:STAT?", "FM:STAT?"):
        checks.append((command, ("0", "+0", "OFF"), f"{command} must report OFF"))
    for query, allowed, reason in checks:
        if cancelled.is_set():
            return current, "RF ON cancelled."
        if io.query(query).strip().upper() not in allowed:
            return current, "RF ON blocked • " + reason
    if cancelled.is_set():
        return current, "RF ON cancelled."
    try:
        io.write("POWER:STATE ON")
        current["rf"] = rf_state(io)
        if current["rf"] != "ON":
            return current, "Generator did not confirm RF ON."
        if cancelled.is_set():
            return current, "Shutdown requested. Check RF OFF readback."
        return current, OUTPUT_ENABLED
    except Exception as exc:
        try:
            shutdown(io)
        except Exception as off_error:
            raise RuntimeError(
                f"RF UNKNOWN after ON request. Check front panel immediately. {off_error}"
            ) from exc
        raise RuntimeError("ON readback failed. Fallback shutdown reported RF OFF.") from exc


# Keysight 8360 B-Series User's Guide, SCPI command summary S-26 through S-55.
# All writers are allow-listed. Nothing here starts a sweep or enables RF.
NUMERIC = {
    "cw_hz": ("FREQ:CW", "HZ", 10e6, 50e9),
    "power_setting": ("POW:LEV", "DBM", -110, 10),
    "freq_step": ("FREQ:STEP:INCR", "HZ", 1, 50e9),
    "power_step": ("POW:STEP:INCR", "DB", 0.1, 30),
    "sweep_start": ("FREQ:STAR", "HZ", 10e6, 50e9),
    "sweep_stop": ("FREQ:STOP", "HZ", 10e6, 50e9),
    "sweep_time": ("SWE:TIME", "S", .01, 100),
    "sweep_points": ("SWE:POIN", "", 2, 801),
    "internal_period_s": ("PULM:INT:PER", "S", 300e-9, .4),
    "internal_width_s": ("PULM:INT:WIDTH", "S", 25e-9, .4),
    "external_delay": ("PULM:EXT:DEL", "S", 225e-9, .01),
    "am_depth": ("AM:DEPT", "PCT", 0, 99.9),
    "am_frequency": ("AM:INT:FREQ", "HZ", 1, 1e6),
    "fm_deviation": ("FM:DEV", "HZ", 1, 10e6),
    "fm_filter": ("FM:FILT:HPAS", "HZ", 20, 100000),
    "fm_frequency": ("FM:INT:FREQ", "HZ", 1, 1e6),
}
SWITCH = ("0", "1")
SHAPES = ("SIN", "SQU", "TRI", "RAMP", "NOIS")
SOURCES = ("INT", "EXT")
DISCRETE = {
    "mode": ("FREQ:MODE", ("CW", "SWE")),
    "power_mode": ("POW:MODE", ("FIX",)),
    "sweep_kind": ("SWE:GEN", ("ANAL", "STEP")),
    "sweep_control": ("SWE:MODE", ("AUTO", "MAN")),
    "step_trigger": ("SWE:TRIG:SOUR", ("IMM", "EXT", "BUS")),
    "cw_coupling": ("FREQ:CW:AUTO", SWITCH),
    "continuous": ("INIT:CONT", SWITCH),
    "sweep_trigger": ("TRIG:SOUR", ("IMM", "EXT", "BUS")),
    "pulse_source": ("PULM:SOUR", SOURCES),
    "pulse_trigger": ("PULM:INT:TRIG:SOUR", SOURCES),
    "pulse_gate": ("PULM:INT:GATE", SWITCH),
    "external_polarity": ("PULM:EXT:POL", ("NORM", "INV")),
    "pulse_enabled": ("PULM:STAT", SWITCH),
    "am_source": ("AM:SOUR", SOURCES),
    "am_type": ("AM:TYPE", ("LIN", "EXP")),
    "am_mode": ("AM:MODE", ("NORM", "DEEP")),
    "am_wave": ("AM:INT:FUNC", SHAPES),
    "am_enabled": ("AM:STAT", SWITCH),
    "fm_source": ("FM:SOUR", SOURCES),
    "fm_wave": ("FM:INT:FUNC", SHAPES),
    "fm_coupling": ("FM:COUP", ("AC", "DC")),
    "fm_enabled": ("FM:STAT", SWITCH),
    "reference_clock": ("ROSC:SOUR", SOURCES),
    "alc": ("POW:ALC:STAT", ("1",)),
}
AUTO = {"freq_step":"FREQ:STEP:AUTO", "power_step":"POW:STEP:AUTO",
        "reference_clock":"ROSC:SOUR:AUTO", "sweep_time":"SWE:TIME:AUTO"}
OPTION = {"pulse_trigger", "pulse_gate", "am_wave", "am_frequency", "am_depth",
          "fm_wave", "fm_frequency", "fm_deviation", "internal_period_s", "internal_width_s"}
READ_ONLY = {"leveling":"POW:ALC:SOUR", "power_offset":"POW:OFFS:STAT",
             "freq_offset_on":"FREQ:OFFS:STAT", "multiplier":"FREQ:MULT:STAT",
             "slope":"POW:SLOP:STAT", "correction":"CORR:STAT",
             "condition":"STAT:QUES:COND", "am_units":"UNIT:AM"}


def canonical(reply):
    word = reply.strip().upper()
    return {"ON":"1", "OFF":"0", "+1":"1", "+0":"0", "FIXED":"FIX",
            "SWEEP":"SWE", "INTERNAL":"INT", "EXTERNAL":"EXT",
            "ANALOG":"ANAL", "STEPPED":"STEP", "IMMEDIATE":"IMM"}.get(word, word)


def all_settings(io):
    data = settings(io)
    option = "internal_width_s" in data
    for key, (command, *_) in NUMERIC.items():
        if key not in data and (key not in OPTION or option):
            data[key] = float(io.query(command + "?"))
            if not math.isfinite(data[key]):
                raise ValueError("Invalid generator readback for " + key)
    for key, (command, _) in DISCRETE.items():
        if key not in OPTION or option:
            data[key] = canonical(data[key] if key in data else io.query(command + "?"))
    for key, command in READ_ONLY.items():
        data[key] = canonical(io.query(command + "?"))
    for key, command in AUTO.items():
        data[key + "_auto"] = canonical(io.query(command + "?"))
    return data


def commands(base, changes, limits):
    """Build a complete RF-off edit plan before issuing any writes."""
    if base.get("rf") != "OFF":
        raise ValueError("Switch RF off before editing generator settings.")
    if not changes or not changes.keys() <= (NUMERIC.keys() | DISCRETE.keys()):
        raise ValueError("Choose supported settings.")
    merged = base | changes
    option = "internal_width_s" in base
    checked = {}
    for key, value in changes.items():
        if key not in base:
            raise ValueError("Read all settings first. Internal modulation requires Option 002.")
        if key in AUTO and value == "AUTO":
            checked[key] = AUTO[key] + " ON"
        elif key in DISCRETE:
            cmd, choices = DISCRETE[key]
            if value not in choices:
                raise ValueError("Invalid choice for " + key)
            if key.endswith("_source") and value == "INT" and not option:
                raise ValueError("Internal modulation requires Option 002.")
            checked[key] = f"{cmd} {value}"
        else:
            cmd, unit, lo, hi = NUMERIC[key]
            if type(value) not in (int, float) or not lo <= value <= hi:
                raise ValueError(f"{key.replace('_',' ')} allowed range {lo:g}–{hi:g} {unit}")
            if key == "fm_filter" and value not in (20, 100000):
                raise ValueError("FM high-pass filter supports 20 Hz or 100 kHz.")
            if key == "am_depth" and abs(value*10 - round(value*10)) > 1e-8:
                raise ValueError("AM depth uses 0.1% steps.")
            if key == "sweep_points" and value != int(value):
                raise ValueError("Use a whole number of sweep points.")
            checked[key] = f"{cmd} {value:.14g}{unit}"
    if "am_depth" in changes and base.get("am_units") != "PCT":
        raise ValueError("Choose percent AM units on the instrument first.")
    if changes.keys() & {"sweep_start", "sweep_stop"} or changes.get("mode") == "SWE":
        if not 10e6 <= merged["sweep_start"] < merged["sweep_stop"] <= 50e9:
            raise ValueError("Use increasing sweep endpoints within 10 MHz–50 GHz.")
    if changes.keys() & {"sweep_start", "sweep_stop", "cw_hz", "mode"}:
        if base.get("multiplier") != "0" or base.get("freq_offset_on") != "0":
            raise ValueError("Turn off frequency multiplier and offset on the generator first.")
    if (merged.get("cw_coupling") == "1" and "cw_hz" in changes
            and changes.keys() & {"sweep_start", "sweep_stop"}):
        raise ValueError("Disable CW/center coupling or edit carrier and sweep separately.")
    if "cw_hz" in changes:
        if changes.get("mode", "CW") != "CW":
            raise ValueError("Apply the CW carrier separately from sweep mode.")
        checked["mode"] = "FREQ:MODE CW"
    if "power_setting" in changes or "power_mode" in changes:
        if merged["power_mode"] != "FIX" or base["power_unit"].upper() != "DBM":
            raise ValueError("Use fixed power and dBm units.")
        if any(base.get(k) != "0" for k in ("power_offset", "slope", "correction")):
            raise ValueError("Disable power offset, slope and flatness correction first.")
        check_output(dict(merged, mode="CW"), limits)
    if changes.keys() & {"internal_width_s", "internal_period_s"}:
        width, period = merged["internal_width_s"], merged["internal_period_s"]
        if width + 25e-9 > period + 1e-15:
            raise ValueError("Leave at least 25 ns between pulses.")
        for t in (period, width):
            if abs(t / 25e-9 - round(t / 25e-9)) > 1e-5:
                raise ValueError("Use multiples of 25 ns for internal pulse timing.")
    # Couple related parameter pairs in one SCPI message (S-35, S-46).
    for left, right in (("sweep_start","sweep_stop"), ("internal_period_s","internal_width_s")):
        if left in checked and right in checked:
            checked[left] += ";:" + checked.pop(right)
    order = list(dict.fromkeys(["power_mode", "mode", "cw_coupling", "sweep_kind", "am_mode", "am_type"] + list(NUMERIC) + list(DISCRETE)))
    return [checked[k] for k in order if k in checked]


def configure(io, baseline, changes, limits, cancelled):
    pending = commands(baseline, changes, limits)
    before = all_settings(io)
    if before != baseline:
        return before, "Settings changed. No edits sent. Check current values."
    if "power_setting" in changes:
        low, high = (float(io.query("POW:LEV? " + bound)) for bound in ("MIN","MAX"))
        if not low <= changes["power_setting"] <= high:
            return before, f"Requested level outside reported {low:g} to {high:g} dBm. No edits sent."
    for command in pending:
        if cancelled.is_set() or rf_state(io) != "OFF" or cancelled.is_set():
            return all_settings(io), "Edits interrupted. Check partially applied settings."
        io.write(command)
    actual = all_settings(io)
    expected = dict(changes)
    if "cw_hz" in expected:
        expected["mode"] = "CW"
    mismatches = []
    for key, value in expected.items():
        if key in AUTO and value == "AUTO":
            match = actual.get(key + "_auto") == "1"
        elif key in NUMERIC:
            match = math.isclose(actual[key], value, rel_tol=1e-10, abs_tol=1e-15)
        else:
            match = actual[key] == value
        if key in AUTO and value != "AUTO" and actual.get(key + "_auto") == "1":
            match = False
        if not match:
            mismatches.append(key.replace("_", " "))
    if actual["rf"] != "OFF":
        return actual, "Unexpected RF state. Check front panel immediately."
    return actual, ("Check readback for " + ", ".join(mismatches) if mismatches
                    else SETTINGS_APPLIED)
