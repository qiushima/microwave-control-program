"""Durable, row-by-row frequency maps with a CSV matrix and raw point files."""
import csv
import json
from pathlib import Path

import h5py
import numpy as np

from storage.data_manager import save_point, now


class MapWriter:
    def __init__(self, directory, carriers, metadata):
        self.directory = Path(directory)
        self.path = self.directory / "map.h5"
        self.csv = self.directory / "matrix.csv"
        self.count = 0
        self.axis = None
        self.carriers = np.array(carriers, dtype=float)
        with h5py.File(self.path, "x") as f:
            f.attrs.update(created=now(), status="running", completed_rows=0,
                           metadata=json.dumps(metadata, allow_nan=False))
            f.create_dataset("planned_generator_hz", data=self.carriers)
            f.create_dataset("generator_hz", (len(carriers),), dtype="f8", fillvalue=np.nan)
            f.create_dataset("power_dbm", (len(carriers), 601), dtype="f8",
                             chunks=(1, 601), fillvalue=np.nan)
        with self.csv.open("x", encoding="utf8", newline=""):
            pass

    def append(self, x, y, meta):
        i = self.count
        carrier = meta["generator"]["cw_hz"]
        if (carrier != self.carriers[i] or x.shape != (601,) or y.shape != (601,)
                or not np.isfinite(y).all() or not np.isfinite(x).all()
                or not np.all(np.diff(x) > 0) or not meta["sweep_confirmed"]):
            raise ValueError("Refusing an invalid scan row.")
        if self.axis is not None and not np.array_equal(self.axis, x):
            raise ValueError("Analyzer grid changed during the scan.")
        save_point(self.directory / f"row_{i+1:05d}.h5", x, y, meta)
        with self.csv.open("a", encoding="utf8", newline="") as stream:
            writer = csv.writer(stream)
            if i == 0:
                writer.writerow(["generator_Hz / analyzer_Hz", *x])
            writer.writerow([carrier, *y])
        with h5py.File(self.path, "r+") as f:
            if i == 0:
                self.axis = x.copy()
                f.create_dataset("analyzer_hz", data=x)
            f["generator_hz"][i] = carrier
            f["power_dbm"][i, :] = y
            f.flush()
            f.attrs.modify("completed_rows", i+1)
        self.count += 1

    def finish(self, status, message):
        with h5py.File(self.path, "r+") as f:
            f.attrs.update(status=status, message=message, finished=now())


def load_map(path):
    with h5py.File(path, "r") as f:
        n = int(f.attrs.get("completed_rows", 0))
        if not 1 <= n <= 10000 or "planned_generator_hz" not in f:
            raise ValueError("Select a map.h5 with at least one completed row.")
        planned = f["planned_generator_hz"]
        if (planned.ndim != 1 or not max(n, 2) <= len(planned) <= 10000
                or f["analyzer_hz"].shape != (601,)
                or f["generator_hz"].shape != planned.shape
                or f["power_dbm"].shape != (len(planned), 601)):
            raise ValueError("Invalid frequency map dimensions.")
        axis, target = f["analyzer_hz"][:], planned[:]
        recorded, power = f["generator_hz"][:n], f["power_dbm"][:n]
        if not np.array_equal(recorded, target[:n]) or not np.isfinite(power).all():
            raise ValueError("Incomplete or invalid row readbacks.")
        for a in (axis, target):
            if (not np.isfinite(a).all() or a[-1] <= a[0]
                    or not np.allclose(np.diff(a), (a[-1]-a[0])/(len(a)-1), atol=1e-4, rtol=1e-9)):
                raise ValueError("Expected uniformly spaced frequencies.")
        return axis, target, power, str(f.attrs["status"])
