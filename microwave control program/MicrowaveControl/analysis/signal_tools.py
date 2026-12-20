"""Magnitude, peak statistics, linear-power integration and least-squares resonance fits."""

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.optimize import least_squares
from scipy.signal import find_peaks, savgol_filter


def db(y):
    return 20 * np.log10(np.maximum(np.abs(y), 1e-15)) if np.iscomplexobj(y) else y


def process(y, ref=None, operation="None", filter_name="None", width=9):
    z = y.copy()
    if operation != "None":
        if ref is None:
            raise ValueError("Capture a matching reference first")
        if operation == "Normalize" and np.iscomplexobj(z):
            if np.any(abs(ref) < 1e-14):
                raise ValueError("Zero reference amplitude")
            z /= ref
        elif operation == "Subtract" and not np.iscomplexobj(z):
            z = 10 * np.log10(np.maximum(10 ** (z / 10) - 10 ** (ref / 10), 1e-30))
        else:
            z -= ref
    if filter_name != "None":
        n = min(width, len(z))
        n -= 1 - n % 2
        if n < 3:
            raise ValueError("Filter requires at least 3 samples")

        def smooth(a):
            return (
                savgol_filter(a, n, 2)
                if filter_name == "Savitzky–Golay"
                else uniform_filter1d(a, n, mode="nearest")
            )

        z = smooth(z.real) + 1j * smooth(z.imag) if np.iscomplexobj(z) else smooth(z)
    return z


def width_at_half(x, p, i, level):
    """Nearest left and right crossings, with linear interpolation."""
    d = p - level
    sign = 1 if d[i] > 0 else -1
    a = np.flatnonzero(sign * d[:i] <= 0)
    b = np.flatnonzero(sign * d[i + 1 :] <= 0)
    if not a.size or not b.size:
        return None

    def cross(k):
        return x[k] - d[k] * (x[k + 1] - x[k]) / (d[k + 1] - d[k])

    return float(cross(i + b[0]) - cross(a[-1]))


def summary(x, y, meta):
    a = db(y)
    p = 10 ** (a / 10)
    i = int(a.argmax())
    j = int(a.argmin())
    baseline = np.median(a)
    is_vna = np.iscomplexobj(y)
    k = j if is_vna and baseline - a[j] > a[i] - baseline else i
    w = width_at_half(x, p, k, (p[k] + np.median(p)) / 2)
    peaks = find_peaks(a, prominence=6)[0]
    peaks = peaks[np.argsort(a[peaks])[::-1]]
    results = dict(
        peak_x=float(x[i]),
        peak_db=float(a[i]),
        dip_x=float(x[j]),
        dip_db=float(a[j]),
        fwhm=w,
    )
    if w and meta["axis"] == "Hz":
        results["Q_est"] = float(x[k] / w)
    if not is_vna:
        results.update(noise_dbm=float(baseline), snr_db=float(a[i] - baseline))
        if meta["axis"] == "Hz":
            enbw = meta["rbw"] * meta.get("enbw_factor", 1.0)
            results["integrated_dbm"] = float(10 * np.log10(np.trapezoid(p, x) / enbw))
            if len(peaks) > 1:
                results["splitting_hz"] = float(abs(x[peaks[0]] - x[peaks[1]]))
    return results


def fit(x, y, complex_fit=False):
    if len(x) < 10 or np.ptp(x) <= 0:
        raise ValueError("Select at least ten distinct samples")
    span = np.ptp(x)
    u = (x - x[0]) / span
    if complex_fit and not np.iscomplexobj(y):
        raise ValueError("Complex fitting needs VNA data")
    p = 10 ** (db(y) / 10)
    scale = p.max()
    p = p / scale
    if np.ptp(p) < 1e-10:
        raise ValueError("Flat trace")
    edge = np.r_[0 : len(x) // 10, -len(x) // 10 : 0]
    base = p[edge].mean()
    i = np.argmax(abs(p - base))
    w = width_at_half(u, p, i, (p[i] + base) / 2) or 0.08
    init = [u[i], w]
    if complex_fit:
        b = y[edge].mean()
        a = y[i] - b
        init.extend([b.real, b.imag, a.real, a.imag])

        def model(t):
            return t[2] + 1j * t[3] + (t[4] + 1j * t[5]) / (1 + 2j * (u - t[0]) / t[1])

        def err(t):
            d = model(t) - y
            return np.r_[d.real, d.imag]
    else:
        init.extend([base, p[i] - base])

        def model(t):
            return t[2] + t[3] / (1 + 4 * ((u - t[0]) / t[1]) ** 2)

        def err(t):
            return model(t) - p

    n = len(init) - 2
    res = least_squares(
        err,
        init,
        bounds=([0, 1e-10] + [-np.inf] * n, [1, 2] + [np.inf] * n),
        max_nfev=3000,
    )
    if not res.success or np.linalg.matrix_rank(res.jac) < len(init):
        raise ValueError("Fit unconstrained. Adjust the region.")
    cov = (
        np.linalg.pinv(res.jac.T @ res.jac) * 2 * res.cost / (res.fun.size - len(init))
    )
    f = x[0] + res.x[0] * span
    w = res.x[1] * span
    gradient = np.array([span / w, -f * span / w**2])
    params = dict(
        center=f,
        width=w,
        Q=f / w,
        center_se=span * np.sqrt(abs(cov[0, 0])),
        width_se=span * np.sqrt(abs(cov[1, 1])),
        Q_se=np.sqrt(abs(gradient @ cov[:2, :2] @ gradient)),
    )
    pred = model(res.x)
    if not complex_fit and np.min(pred) <= 0:
        raise ValueError("Nonphysical fit. Narrow the region.")
    return params, db(pred) if complex_fit else 10 * np.log10(pred * scale)
