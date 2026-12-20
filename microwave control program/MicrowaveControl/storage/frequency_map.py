"""Durable, row-by-row frequency maps with a CSV matrix and raw point files."""
import csv
import json
from pathlib import Path

import h5py
import numpy as np

from acquisition.frequency_grid import AnalyzerGrid, INTERVALS, MAX_SEGMENTS, MAX_CELLS
from storage.data_manager import save_point, now


class MapWriter:
    def __init__(self, directory, carriers, metadata):
        self.directory = Path(directory)
        self.path = self.directory / "map.h5"
        self.csv = self.directory / "matrix.csv"
        self.count = 0
        plan = metadata["plan"]
        self.grid = AnalyzerGrid(plan["low"], plan["high"], plan.get("segments", 1))
        self.grid.validate_size(len(carriers))
        self.axis = self.grid.axis()
        width = self.grid.points
        self.carriers = np.array(carriers, dtype=float)
        with h5py.File(self.path, "x") as f:
            f.attrs.update(created=now(), status="running", completed_rows=0,
                           metadata=json.dumps(metadata, allow_nan=False),
                           segments=self.grid.segments, nominal_spacing_hz=self.grid.spacing)
            f.create_dataset("segment_edges_hz", data=self.grid.edges)
            f.create_dataset("planned_generator_hz", data=self.carriers)
            f.create_dataset("generator_hz", (len(carriers),), dtype="f8", fillvalue=np.nan)
            f.create_dataset("power_dbm", (len(carriers), width), dtype="f8",
                             chunks=(1, width), fillvalue=np.nan)
        with self.csv.open("x", encoding="utf8", newline=""):
            pass

    def append(self, x, y, meta):
        i = self.count
        carrier = meta["generator"]["cw_hz"]
        if (carrier != self.carriers[i] or x.shape != self.axis.shape or y.shape != self.axis.shape
                or not np.isfinite(y).all() or not np.isfinite(x).all()
                or not np.all(np.diff(x) > 0) or not meta["sweep_confirmed"]):
            raise ValueError("Refusing an invalid scan row.")
        if not (np.array_equal(self.axis, x) if i else np.allclose(self.axis, x, rtol=0, atol=.01)):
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
        segments = int(f.attrs.get("segments", 1))
        width = segments*INTERVALS+1
        if (not 1 <= segments <= MAX_SEGMENTS or planned.ndim != 1 or not max(n, 2) <= len(planned) <= 10000
                or len(planned)*width > MAX_CELLS or f["analyzer_hz"].shape != (width,)
                or f["generator_hz"].shape != planned.shape
                or f["power_dbm"].shape != (len(planned), width)):
            raise ValueError("Invalid frequency map dimensions.")
        axis, target = f["analyzer_hz"][:], planned[:]
        recorded, power = f["generator_hz"][:n], f["power_dbm"][:n]
        if not np.array_equal(recorded, target[:n]) or not np.isfinite(power).all():
            raise ValueError("Incomplete or invalid row readbacks.")
        if (not np.isfinite(target).all() or target[-1] <= target[0]
                or not np.allclose(np.diff(target), (target[-1]-target[0])/(len(target)-1),
                                   atol=1e-4, rtol=1e-9)):
            raise ValueError("Expected uniformly spaced generator frequencies.")
        grid = AnalyzerGrid(axis[0], axis[-1], segments)
        if (not np.allclose(axis, grid.axis(), rtol=0, atol=.01)
                or (segments > 1 and ("segment_edges_hz" not in f
                    or not np.array_equal(f["segment_edges_hz"][:], grid.edges)))):
            raise ValueError("Invalid analyzer frequency grid.")
        return axis, target, power, str(f.attrs["status"])
