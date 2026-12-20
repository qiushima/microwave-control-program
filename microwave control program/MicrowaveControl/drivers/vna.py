"""Physical driver awaits identification and official model-specific documentation."""

from typing import Protocol

import numpy as np


class VectorNetworkAnalyzer(Protocol):
    def acquire(self, parameter: str) -> tuple[np.ndarray, np.ndarray]:
        """Return measured Hz axis and complex calibrated or explicitly uncalibrated data."""
        ...


class FieldController(Protocol):
    def read_tesla(self) -> float: ...
