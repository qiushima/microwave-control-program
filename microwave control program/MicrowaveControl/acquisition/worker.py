import threading
import time

from PySide6.QtCore import QThread, Signal

from acquisition.sequence import tasks
from analysis.signal_tools import summary
from storage.data_manager import load_point, now, save_point


class Job(QThread):
    result = Signal(object)
    error = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.stop = threading.Event()
        self.pause = threading.Event()

    def run(self):
        try:
            self.fn(self)
        except InterruptedError as exc:
            if not self.stop.is_set():
                self.error.emit(f"Operation interrupted • {exc}")
        except Exception as e:
            self.error.emit(f"{type(e).__name__} • {e}")

    def wait_active(self, seconds):
        remaining = seconds
        while True:
            if self.stop.is_set():
                raise InterruptedError
            if self.pause.is_set():
                self.stop.wait(0.04)
                continue
            if remaining <= 0:
                return
            start = time.monotonic()
            self.stop.wait(min(0.04, remaining))
            remaining -= time.monotonic() - start


def scan(job, bench, plan, directory, total):
    start = time.monotonic()
    count = 0
    for i, (device, s, g, pos) in enumerate(tasks(plan)):
        job.wait_active(0)
        path = directory / f"{i:06d}.h5"
        if path.exists():
            x, y, m = load_point(path)
            if (
                m.get("origin") != plan["origin"]
                or m.get("index") != i
                or m.get("mode") != plan["mode"]
                or m.get("generator") != g
                or m.get("sample") != plan["sample"]
                or any(m.get(k) != v for k, v in {**s, **pos}.items())
            ):
                raise ValueError(f"Existing point does not match plan: {path.name}")
        else:
            job.wait_active(plan["settle"])
            x, y, m = bench.acquire(device, s, g, job.wait_active)
            if not m.get("origin") or m["origin"] != plan["origin"]:
                raise ValueError("Acquisition origin does not match plan")
            m.update(
                pos,
                sample=plan["sample"],
                timestamp=now(),
                index=i,
                mode=plan["mode"],
                limits=plan["limits"],
                enbw_factor=plan["limits"]["enbw_factor"],
            )
            save_point(path, x, y, m)
            count += 1
        eta = (time.monotonic() - start) * (total - i - 1) / max(1, count)
        job.result.emit((x, y, m, summary(x, y, m), i + 1, total, eta))
        job.wait_active(0.025)
