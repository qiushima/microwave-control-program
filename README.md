# Microwave Spectroscopy Control

A Windows desktop application for an HP 8565E spectrum analyzer and an HP 83650B microwave generator. The PySide6 interface supports instrument settings, single and repeated spectrum sweeps, markers, analysis and local export.

## Run on Windows

1. Download and extract the repository, or clone it. Use 64-bit Python 3.11 or 3.12 with pip.
2. Open [microwave control program](microwave%20control%20program/) and double-click **Launch Microwave Control.bat**. The first launch creates a project-local virtual environment and installs the Python packages.
3. The GUI starts offline. Use **Data Analysis** to open a saved HDF5 trace without connecting to hardware.

[Application source](microwave%20control%20program/MicrowaveControl/) · [Operating guide and verification status](microwave%20control%20program/MicrowaveControl/README.md)

## Bench use

Use an existing compatible VISA installation. Confirm exclusive bench time before connecting. Verify the instrument addresses, signal path, attenuation and equipment limits for your setup. The included configuration is an example. The 20 dB loss value is an assumption.

RF output has separate controls. Disconnecting or closing the application leaves physical output unchanged. Check the generator before leaving the bench.

## Tests

From the application directory after initial setup, run the offline test suite with the project interpreter.

    .venv\Scripts\python.exe -m unittest discover -v
