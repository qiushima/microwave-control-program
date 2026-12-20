"""Frequency coordinates for adjacent 601-point analyzer sweeps."""
from dataclasses import dataclass

import numpy as np

INTERVALS = 600
MAX_SEGMENTS = 100
# Bound the live image, its cached rendering and the double-precision power matrix.
MAX_CELLS = 20_000_000


@dataclass(frozen=True)
class AnalyzerGrid:
    low: float
    high: float
    segments: int = 1

    def __post_init__(self):
        if type(self.segments) is not int or not 1 <= self.segments <= MAX_SEGMENTS:
            raise ValueError(f"Use 1–{MAX_SEGMENTS} analyzer segments.")
        if not 30 <= self.low < self.high <= 50e9:
            raise ValueError("Use increasing analyzer frequencies within 30 Hz–50 GHz.")
        if any(abs(v-round(v)) > 1e-5 for v in (self.low, self.high)):
            raise ValueError("Use whole Hz for the analyzer range.")
        if self.span < 1000*self.segments:
            raise ValueError("Each segment needs at least 1 kHz. Widen the range or reduce segments.")

    @property
    def span(self):
        return round(self.high)-round(self.low)

    @property
    def points(self):
        return self.segments*INTERVALS+1

    @property
    def spacing(self):
        return self.span/(self.points-1)

    @property
    def edges(self):
        # Share the exact same endpoint between neighbors. When possible use
        # whole-Hz centers too, including when the span is not evenly divisible.
        unit = 2 if self.span % 2 == 0 else 1
        return [round(self.low)+unit*round(i*self.span/(unit*self.segments))
                for i in range(self.segments+1)]

    def bounds(self, index):
        if not 0 <= index < self.segments:
            raise IndexError("Invalid segment index.")
        return self.edges[index:index+2]

    def axis(self):
        edges = self.edges
        parts = [np.linspace(lo, hi, INTERVALS+1) for lo,hi in zip(edges, edges[1:])]
        return np.concatenate([part[int(i > 0):] for i,part in enumerate(parts)])

    def validate_size(self, rows):
        if self.points*rows > MAX_CELLS:
            raise ValueError(f"Map exceeds {MAX_CELLS:,} points. Use fewer segments or a larger generator step.")


def validate_segment(grid, index, x, y):
    expected = np.linspace(*grid.bounds(index), INTERVALS+1)
    if (x.shape != expected.shape or y.shape != expected.shape or not np.isfinite(y).all()
            or not np.allclose(x, expected, rtol=0, atol=.01)):
        raise RuntimeError(f"Invalid data or frequency axis in segment {index+1}. Row rejected.")


def stitch(grid, traces):
    """Join verified measurements. Keep the earlier sample at each shared edge."""
    if len(traces) != grid.segments:
        raise ValueError("Incomplete analyzer row.")
    x, y = np.empty(grid.points), np.empty(grid.points)
    for i,(axis, values) in enumerate(traces):
        validate_segment(grid, i, axis, values)
        if i and axis[0] != x[i*INTERVALS]:
            raise ValueError("Adjacent segments do not share a boundary.")
        skip = int(i > 0)
        dest = slice(i*INTERVALS+skip, (i+1)*INTERVALS+1)
        x[dest], y[dest] = axis[skip:], values[skip:]
    if not np.all(np.diff(x)>0):
        raise ValueError("Analyzer frequencies must increase.")
    return x, y
