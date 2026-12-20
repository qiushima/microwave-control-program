# Anritsu 37369D trace viewer

## Windows setup

Use Python 3.11 and a working NI-VISA installation for the GPIB adapter. From the VNA folder, run these commands in PowerShell for a standalone installation.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Double-click **Launch VNA.bat**. It prefers the local virtual environment and can also reuse a sibling MicrowaveControl environment. If the GPIB address differs, edit ADDRESS in instrument.py. The driver checks for the Anritsu 37369D before sending settings.

## Read a trace

1. Pause other programs using the VNA. Set up a frequency sweep and display the desired S-parameter on the instrument. Wait for a complete sweep.
2. Detect VNA checks only GPIB1::6::INSTR. Read trace also checks the model before every read. GPIB access can put the front panel in remote mode.
3. Select S21, S11, S12 or S22 and click Read trace. Repeat waits two seconds after each read. It can show repeated or partially updated data if the VNA is held or sweeping. Trace reads do not trigger sweeps.
4. Export CSV saves the displayed snapshot with frequency in Hz, complex components, magnitude in dB, phase in degrees, parameter, correction flag, local read time and identity. The correction flag does not certify calibration validity. With correction off the instrument returns raw data.

## Frequency range

Use Read range to load the instrument settings. Enter Start and Stop in GHz (for example 0.05 and 2.5 for 50 MHz to 2.5 GHz). Apply range changes the physical sweep and verifies both endpoints. These controls pause automatic refresh. Wait for a full sweep before reading a new trace. The 40 MHz to 40 GHz limits can be narrowed by calibration. If a setting fails, use Read range to check both endpoints before continuing.

Run check_range.py for offline GUI tests.

The live test check_live.py reads the actual VNA and checks a temporary CSV. Use only when the VNA is available.

[Anritsu programming manual, chapter 7](https://dl.cdn-anritsu.com/en-us/test-measurement/files/Manuals/Programming-Manual/10410-00262.pdf)


## Averaging measurements

Select the same S-parameter on the VNA and in the GUI. Use a frequency sweep with internal averaging off. Apply any range changes first. For 12-term calibration, let two full sweeps finish after connecting the device before starting.

- Choose Sweep count and enter e.g. 10 to average exactly ten fresh sweeps, or Duration (s) and enter e.g. 30 for a timed run. Delay is an optional pause after each trace transfer. Zero runs back to back.
- Start average uses hold and triggers full sweeps. It resumes continuous sweeping afterward if initially running. Hold can affect RF or bias according to the instrument settings. The timer includes sweep, transfer and delay. A sweep already started finishes even if time runs out. Check the actual count in the result.
- Stop discards the unfinished average after the current operation. The previous plot stays visible. If communication fails, verify hold status on the instrument.
- The program averages complex values at each measured frequency before calculating dB and phase. Export CSV saves this mean with sweep_count and elapsed_s. Ordinary snapshots leave those fields blank.

Run check_average.py to test without hardware.

Use Set max points (1601) to maximize sweep resolution while keeping the current instrument range. Changing points restarts the sweep. Wait for a full sweep before reading. The button leaves held or correction-enabled sweeps unchanged.

## Source level and CSV folder

Read power shows the VNA source setting in relative dB and the instrument estimate for port 1 in dBm. The estimate does not include losses in the external cable or fixture. Enter a relative level from -20 to 0 dB and click Apply power to change the internal source. This affects the physical output. The GUI checks the instrument limits and reads back the result. Wait for a complete sweep before reading a new trace. No power is applied automatically at startup.

After a successful CSV export, viewer.ini remembers the destination folder across launches. The first export defaults to the user’s Documents folder if available. Cancelling the dialog keeps the previous folder.

Run check_power.py to test the source controls and folder persistence offline.
