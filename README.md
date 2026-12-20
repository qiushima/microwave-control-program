# Microwave Spectroscopy Control

A Windows desktop application for an HP 8565E spectrum analyzer and an HP 83650B microwave generator. The PySide6 interface supports instrument settings, single and repeated spectrum sweeps, markers, analysis and local export.

## Run on Windows

1. Download and extract the repository, or clone it. Use 64-bit Python 3.11 or 3.12 with pip.
2. Open [microwave control program](microwave%20control%20program/) and double-click **Launch Microwave Control.bat**. The first launch creates a project-local virtual environment and installs the Python packages.
3. The GUI starts offline. Use **Data Analysis** to open a saved HDF5 trace without connecting to hardware.

[Application source](microwave%20control%20program/MicrowaveControl/) · [Operating guide and verification status](microwave%20control%20program/MicrowaveControl/README.md)

## 2D Frequency Scan

The [scan guide](microwave%20control%20program/MicrowaveControl/README.md#2d-frequency-scan) covers discrete generator steps, segmented analyzer sweeps and live step sizes, RF output review, live power maps and automatic CSV and HDF5 saving. Set **Segments** to 10 for 6,001 points per row. **View steps** previews each range and point spacing offline. Two adjacent sweeps were tested on the analyzer with RF off. Automated RF switching was tested with mock instruments only.

## Bench use

Use an existing compatible VISA installation. Confirm exclusive bench time before connecting. Verify the instrument addresses, signal path, attenuation and equipment limits for your setup. The included configuration is an example. The 20 dB loss value is an assumption.

During a 2D scan, closing the window stops the scan and requests RF OFF. Outside a scan, closing or disconnecting leaves RF unchanged. Always verify the output on the generator before leaving the bench.

## Tests

From the application directory after initial setup, run the offline test suite with the project interpreter.

    .venv\Scripts\python.exe -m unittest discover -v
