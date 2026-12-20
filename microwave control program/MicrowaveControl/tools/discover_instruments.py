"""Local environment inventory. No instrument is opened without a selected profile."""

import argparse
import datetime
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))


def windows_inventory():
    code = r"""
    $paths = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*','HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    $apps = @(Get-ItemProperty $paths -ErrorAction SilentlyContinue | Where-Object DisplayName -Match 'VISA|Measurement & Automation|NI MAX|488\.2|GPIB|IO Libraries|Keysight Connection' | Select-Object DisplayName,DisplayVersion)
    $deviceError = $null
    try {
    $devices = @(Get-CimInstance Win32_PnPEntity -ErrorAction Stop | Where-Object Name -Match 'GPIB|USB.?TMC|488\.2|82357|VISA' | Select-Object Name,Status)
    } catch { $deviceError = $_.Exception.Message; $devices = @() }
    @{software=$apps; adapters=$devices; device_error=$deviceError} | ConvertTo-Json -Depth 4
    """
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code],
            capture_output=True,
            text=True,
            timeout=35,
            check=True,
            creationflags=0x08000000,
        )
        return json.loads(result.stdout)
    except Exception as exc:
        return {"inventory_error": str(exc)}


def environment(root=ROOT):
    info = dict(
        os=platform.platform(),
        python=sys.version,
        executable=sys.executable,
        bits=struct.calcsize("P") * 8,
        packages={},
        venvs=[],
        scripts=[],
    )
    for pkg in [
        "PyVISA",
        "PyVISA-py",
        "PySide6-Essentials",
        "pyqtgraph",
        "numpy",
        "scipy",
        "pandas",
        "h5py",
    ]:
        try:
            info["packages"][pkg] = version(pkg)
        except PackageNotFoundError:
            info["packages"][pkg] = "not installed"
    for folder, dirs, files in os.walk(root):
        if "pyvenv.cfg" in files:
            info["venvs"].append(folder)
            dirs.clear()
            continue
        dirs[:] = [
            d
            for d in dirs
            if d not in (".git", "data", "__pycache__", "node_modules")
            and len(Path(folder).relative_to(root).parts) < 3
        ]
        info["scripts"] += [
            str(Path(folder) / f)
            for f in files
            if f.lower().endswith((".py", ".vi", ".m", ".ipynb"))
            and re.search(
                "gpib|visa|vna|microwave|agilent|keysight|836|856|spectrum|sweep",
                f,
                re.I,
            )
        ]
    if os.name == "nt":
        info.update(windows_inventory())
        if shutil.which("py"):
            try:
                info["python_installations"] = subprocess.check_output(
                    ["py", "-0p"], text=True, timeout=8
                ).splitlines()
            except Exception:
                pass
    return info


def enumerate_visa(backend=""):
    result = {
        "backend": backend or "default",
        "resources": [],
        "policy": "enumeration only, no device queries",
    }
    try:
        import pyvisa
        from drivers.access import manager

        result["available_wrappers"] = pyvisa.highlevel.list_backends()
        with manager(backend) as rm:
            result["manager"] = str(rm)
            addresses = rm.list_resources("?*")
        for address in addresses:
            result["resources"].append(
                dict(
                    address=address,
                    interface=re.sub(r"\d+$", "", address.split("::")[0]),
                    status="Listed, unprobed",
                    manufacturer=None,
                    model=None,
                    firmware=None,
                )
            )
    except Exception as e:
        result["error"] = str(e)
    return result


def discover(backend="", root=ROOT, *, bench_idle=False):
    return {
        "created": datetime.datetime.now().astimezone().isoformat(),
        "environment": environment(root),
        "visa": enumerate_visa(backend) if bench_idle else {"policy": "Offline inventory. No VISA access."},
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--backend", default="")
    p.add_argument("--folder", type=Path, default=ROOT)
    p.add_argument(
        "--identify",
        nargs=2,
        metavar=("PROFILE", "ADDRESS"),
        help="Explicitly select 8565E, 83650B or SCPI-ID only for a known compatible resource",
    )
    p.add_argument("--timeout", type=int, default=3000)
    p.add_argument("--bench-idle", action="store_true", help="Confirm exclusive bench time with no LabVIEW or other measurement running")
    p.add_argument("--read-settings", action="store_true")
    args = p.parse_args()
    if args.identify and not args.bench_idle:
        p.error("Confirm exclusive use with --bench-idle before instrument access")
    if args.read_settings and not args.identify:
        p.error("--read-settings requires --identify")
    report = discover(args.backend, args.folder.resolve(), bench_idle=args.bench_idle)
    if args.identify:
        from drivers.visa_manager import Session

        s = Session(*args.identify, args.backend, args.timeout)
        try:
            report["identification"] = s.connect()
            for resource in report["visa"].get("resources", []):
                if resource["address"] == s.address:
                    resource.update(s.info)
            if args.read_settings:
                report["settings"] = s.execute("read")
        except Exception as e:
            report["communication_error"] = str(e)
        finally:
            s.close()
    dest = ROOT / "reports"
    dest.mkdir(exist_ok=True)
    path = dest / datetime.datetime.now().strftime("discovery_%Y%m%d_%H%M%S_%f.json")
    with path.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report, indent=2))
    print("Report saved to", path)
