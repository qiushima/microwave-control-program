"""Immutable point files. Commit after a complete HDF5 close, never reuse a final path."""

import datetime as dt
import json
import os
import re
import uuid
from pathlib import Path

import h5py
import numpy as np
import pandas as pd

from analysis.signal_tools import db, summary

ROOT = Path(__file__).resolve().parents[1] / "data"


def now():
    return dt.datetime.now().astimezone().isoformat()


def folder(sample, kind, root=None):
    clean = re.sub("[^A-Za-z0-9_-]+", "_", sample)[:40] or "sample"
    date = now()[:10]
    dest = (root or ROOT) / date / f"{date}_{clean}_{kind}_{uuid.uuid4().hex[:10]}"
    dest.mkdir(parents=True)
    return dest


def save_point(path, x, y, meta, processed=None, *, fit_record=None, reference=None):
    path = Path(path)
    tmp = path.with_name(uuid.uuid4().hex + ".partial")
    # Segmented rows can exceed the small HDF5 attribute limit (binary traces).
    with h5py.File(tmp, "x", track_order=True) as f:
        f.attrs["metadata"] = json.dumps(meta, ensure_ascii=False, allow_nan=False)
        f.attrs["metrics"] = json.dumps(summary(x, y, meta), allow_nan=False)
        f.create_dataset("raw/x", data=x)
        f.create_dataset("raw/y", data=y)
        if processed is not None:
            f.create_dataset("processed/y", data=processed)
        if reference is not None:
            f.create_dataset("reference/y", data=reference)
        if fit_record is not None:
            group = f.create_group("fit")
            group.attrs["model"] = fit_record["model"]
            group.attrs.update(fit_record["parameters"])
            for key in ("frequency_hz", "predicted_db", "residual_db"):
                group.create_dataset(key, data=fit_record[key])
    if os.name == "nt":
        os.rename(tmp, path)
    else:
        os.link(tmp, path)
        tmp.unlink()


def load_point(path):
    with h5py.File(path, "r") as f:
        return f["raw/x"][:], f["raw/y"][:], json.loads(f.attrs["metadata"])


def export(path, x, y, meta, z, *, fit_record=None, reference=None):
    path = Path(path)
    ext = path.suffix.lower()
    label = meta["axis"]
    if ext == ".h5":
        return save_point(path, x, y, meta, z, fit_record=fit_record, reference=reference)
    if ext == ".npz":
        with path.open("xb") as f:
            np.savez_compressed(f, x=x, raw=y, processed=z, metadata=json.dumps(meta))
    elif ext == ".csv":
        data = {
            label: x,
            "raw_dB" if np.iscomplexobj(y) else "raw_dBm": db(y),
            "processed": db(z),
        }
        if np.iscomplexobj(y):
            data.update(
                real=y.real,
                imag=y.imag,
                phase_deg=np.angle(y, deg=True),
                unwrapped_deg=np.rad2deg(np.unwrap(np.angle(y))),
                processed_real=z.real,
                processed_imag=z.imag,
            )
        with path.open("x", encoding="utf8", newline="") as f:
            f.write("# " + json.dumps(meta) + "\n")
            pd.DataFrame(data).to_csv(f, index=False)
    elif ext in (".s1p", ".s2p"):
        if label != "Hz":
            raise ValueError("Touchstone requires a frequency axis")
        write_touchstone(path, x, {meta["channel"]: y}, meta["origin"])
    else:
        raise ValueError("Choose .h5, .npz, .csv, .s1p or .s2p")


def write_touchstone(path, x, traces, origin):
    channels = (
        ["S11"] if path.suffix.lower() == ".s1p" else ["S11", "S21", "S12", "S22"]
    )
    if not all(
        k in traces and np.iscomplexobj(traces[k]) and len(traces[k]) == len(x)
        for k in channels
    ):
        raise ValueError(
            "Requires complex " + ", ".join(channels) + " on one common grid"
        )
    with path.open("x", encoding="utf8") as f:
        f.write("! " + origin + "\n# Hz S RI R 50\n")
        np.savetxt(
            f,
            np.column_stack(
                [x] + [v for k in channels for v in (traces[k].real, traces[k].imag)]
            ),
        )
