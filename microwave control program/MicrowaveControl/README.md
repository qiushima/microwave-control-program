# Microwave Spectroscopy Control

Double-click **Launch Microwave Control.bat** in the parent folder or **launch.bat** beside this guide. Startup opens Instrument Connection offline. No VISA manager is opened on startup.

## LabVIEW coexistence

Stay offline whenever LabVIEW may be measuring. Leave the exclusive bench checkbox empty. This also blocks instrument enumeration. Only explicitly confirmed **Run** and **Start 2D Scan** requests repeat measurements. Startup and Connect never poll. The bench can be shared **at different times**. A VISA lock cannot detect every LabVIEW or non-VISA client. An unlocked resource does not prove that the bench is idle.

1. Arrange exclusive bench time before using the connection tab. Confirm that the VIs, compiled applications and other users have released the instruments. Do not terminate LabVIEW.
2. On Instrument Connection check the idle-bench box. Use **Connect** on each saved card or use **Scan instruments** to list resources. The saved entries in config/instruments.json are examples for the original instrument pair. Verify the physical address and command language before confirming Connect. The profiles guard against using SCPI-ID at the known legacy address. They do not change VISA aliases. If the bench has changed, verify the new mapping and update only the project inventory.
3. Connect opens an exclusive session without waiting for a busy device. A failed lock ends the attempt. The app never retries with a device clear. Read Settings shows a snapshot. It does not apply physical settings. See the verification table below for tested operations.
4. Disconnect each instrument before returning to LabVIEW. Closing the window waits for outstanding operations and closes sessions. The shared VISA manager closes with its last user. Check the local panels before restarting a VI. Closing during a 2D scan stops the scan and requests RF OFF. Outside a scan, closing or disconnecting leaves RF unchanged. Verify the output on the generator.
5. **Emergency RF OFF** requests shutdown on connected and identified 83650B sources, from any tab. It attempts readback. This physical operation has not been bench tested. Verify locally. Other sources, including a future VNA, require their own controls. This software is not a hardware interlock.

## Installation and recovery

The tested environment used 64-bit Python 3.11 with system site packages disabled. Keep the base interpreter installed. For a fresh project copy omit .venv, run setup_env.bat, then launch.bat. Setup uses a locally available Python launcher, the lab's existing 3.11 interpreter if present, or python on PATH. It installs requirements only through .venv. A working 64-bit Python 3.11 or 3.12 with pip is recommended. Use the existing vendor VISA installation. No NI or Keysight installation is required for offline file analysis.

For an offline rebuild, create .venv with an existing compatible Python using `-m venv .venv`. Run `.venv\Scripts\python.exe -m pip --require-virtualenv install --no-index --find-links WHEEL_FOLDER -r requirements-windows.lock` using matching Windows wheels, then launch.bat. The lock file records the tested environment. Do not change the system PATH, NI MAX, driver versions or LabVIEW projects. If the backend is incompatible, stay offline and check the interpreter bitness or select an existing matching VISA library in Settings.

## Discovery and hardware verification

- **discover.bat** performs offline inventory only, writing JSON in reports. Device inventory may be unavailable under restricted Windows permissions. For VISA enumeration use the idle-bench checkbox or CLI flag only after exclusive bench time is confirmed.
- **Scan Instruments** lists VISA resources. No reset, calibration, trigger, power change or identity query is performed in this step. Missing network resources can be entered as complete TCPIP INSTR addresses registered or reachable via VISA. Serial, raw TCP sockets and generic USB converters are outside these profiles.
- Confirm each address and command language using the instrument panel or existing lab configuration. Do not guess a profile. Select a resource, choose its profile and click **Connect**. A confirmation names the query. A successful identification creates an **identity_*.json** file. For an unidentified VNA, use **SCPI-ID** only after confirming IEEE 488.2 identification support. Otherwise record the exact front-panel label and installed options. No generic VNA control is attempted.
- Select a connected row and click **Read settings** for a basic summary. For extended settings, use **Open controls** on a device card and click **Read Settings** there. A read replaces pending edits. Opening a GPIB session can place a unit under remote control. If a command times out, the app closes the affected session and reports unknown status. Inspect the front panel and reconnect. Never assume that loss of communication means RF is off.
- **Spectrum Analyzer → Snapshot** requests the selected Trace A or B only after confirmation. The query itself can enter View mode and stop trace updates. No sweep or format change is requested. Supported input is an existing TDF P, dBm, 601-value ASCII trace or TDF B with 601 binary words on a logarithmic amplitude display, linear frequency or zero span, GPIB end-of-message termination. Binary conversion uses reference + dB/div × (code/60 − 10). It accepts only one unambiguous byte order with codes in 0–600. Other formats and ambiguous payloads are rejected. The frequency or elapsed-time axis is reconstructed from settings. Zero span gives detected power versus elapsed time, not the carrier waveform. Reject log sweeps, nonstandard display offsets and other unsupported configurations. Compare first, center, last and marker values and trace length against the instrument display before using measurements. The result may be stale and is excluded from automation.
- **83650B** requires its SCPI language to be active. The app reads RF state, frequency mode and programmed CW frequency, options, power setting and units, ALC, reference source, pulse state and internal timing for Option 002. Use Microwave Generator for explicit RF switching and status readback. Timeouts, an incorrect mode, a stalled bus or disconnect can prevent shutdown. The button cannot stop the VNA or other instruments. There is no hardware interlock.
- For a local CLI inventory, run the following commands from the project folder. Only the first command is offline. The rest require an idle bench and verified addresses.

```bat
.venv\Scripts\python.exe tools\discover_instruments.py
.venv\Scripts\python.exe tools\discover_instruments.py --bench-idle
.venv\Scripts\python.exe tools\discover_instruments.py --bench-idle --identify 8565E GPIB0::30::INSTR --read-settings
.venv\Scripts\python.exe tools\discover_instruments.py --bench-idle --identify 83650B GPIB0::17::INSTR --read-settings
```

Use --backend with the appropriate VISA library path if multiple installations coexist. Leave the GUI backend blank for the default. Timeouts apply at the next connection. VISA implementation selection is separate from installing PyVISA.

## Work with both instruments

1. Connect each instrument during exclusive bench time. The two panels work independently. You can browse their tabs offline. Numerical readbacks and writes require a connection.
2. Click **Read Settings** in each instrument panel. The top strip and the small values below the field names show last readbacks. Editing a field changes its action from Keep to Set or Manual. The unit selector converts the displayed value. Auto requests instrument coupling where available. **Discard edits** restores readbacks without I/O.
3. **Apply Settings** previews the physical address and pending changes. Confirm only after checking the setup. The app rereads the device first, rejects stale edits, and compares values after a write. Some parameters are coupled. A failure can leave partial edits. Check the physical display and reconnect if necessary.
4. For a CW signal such as 6 GHz, set the generator carrier first with RF off. On the analyzer, **Use generator CW** copies the last read CW setting into the pending center field. Select span and bandwidths, review the range, then apply. The analyzer center only determines where to look. A signal also requires an active, properly connected source and suitable measurement settings. Check pulse gating, the RF path, and the last-read output state.
5. When the path and levels are verified, use the independent RF controls below. Use **Single Sweep** for new data. **Peak** adds a marker to the strongest displayed point. Check its frequency and amplitude against the instrument. **Marker → center** edits the pending center only.

## Configure the HP 83650B

| Panel | Available settings |
|---|---|
| Carrier | CW frequency, programmed power, CW or sweep mode, frequency and power steps, CW/center coupling, restore fixed power or enable ALC |
| Sweep | Start and stop, center and span conversion, sweep time, stepped or analog generation, point count, single or continuous initiation, sweep and step triggers, manual or automatic control |
| Pulse | On/off, source, internal timing, trigger, gating, external delay and polarity |
| AM and FM | On/off, internal or external source, waveform and rate, AM depth, range and response, FM deviation, high-pass filter and coupling |
| Clock | 10 MHz reference selection and condition, offset, slope, correction and leveling readbacks |

- **RF must be OFF** for generator edits. After using RF OFF, read settings again. Changing the CW frequency explicitly selects CW. Select **Sweep** on Carrier to request sweep mode. **Use center and span** converts the sweep to endpoints. Applying sweep settings does not issue an explicit trigger. Enabling continuous initiation can change instrument activity.
- Option 002 enables internal timing controls. **Set period** converts PRF to period. **Set width** converts duty percentage using the edited period. Both round to 25 ns. The duty bar represents the programmed internal width divided by period. It cannot represent externally timed pulses or measured output. Internal period ranges from 300 ns to 400 ms. Keep at least 25 ns off time. External delay starts at 225 ns.
- The Clock page displays raw questionable status. Check the front panel for UNLOCK, UNLVLED and errors. The application leaves the error queue intact. It does not edit service, calibration, memory, or interface configuration. Unsupported modes, options and firmware can require front-panel operation.

## Switch RF on the HP 83650B

Connect the 83650B on Instrument Connection. The last verified address was GPIB0::17::INSTR. Open **Microwave Generator**, select the connected address and click **Read Settings**. No output command is sent at startup, on connect or during readback.

- **RF OFF** requests shutdown immediately on the selected generator without an enable confirmation. **Emergency RF OFF** addresses every connected generator. During a pending operation OFF is queued and a pending enable is cancelled where possible. A stalled bus or lost connection can prevent shutdown. Always verify the panel. Outside a 2D scan, closing or disconnecting alone leaves RF unchanged.
- **RF ON** uses the current instrument settings. It preserves pulse modulation, carrier and level. Check the RF load, amplifiers and attenuation. Set actual gain and loss in Settings. The included 20 dB loss entry is an assumption. With no verified attenuation, do not count it toward the allowable power. Set the source and input limits for the actual equipment. The estimated input uses programmed power plus gain minus loss, without a pulse duty discount. It is not a measurement or a hardware interlock.
- Confirm the path checkbox and review the address, power and current pulse state in the confirmation dialog. The app rereads the settings before enabling. It requires CW, fixed power, dBm, internal ALC and no active level or frequency offsets, slope, flatness correction, AM or FM. A frequency multiplier also blocks enable. Sweeps and AM/FM are available for setup only. The GUI restricts output enable to the reviewed CW configuration, including supported pulse settings. If the checks fail, read the message and verify the instrument before retrying.
- ON and OFF use POWER:STATE and check POWER:STATE? as documented in the [8360 B-Series guide, SCPI command summary S-44](https://www.keysight.com/sc/en/assets/9018-40004/user-manuals/9018-40004.pdf). On a failed ON query the application attempts OFF. Treat errors as unknown output. Verify locally. Status reflects the last query and does not measure RF power. Physical switching has only been tested with mock I/O.

## Set the HP 8565E frequency and bandwidth

1. Confirm exclusive bench time in Instrument Connection and connect the identified 8565E (previously GPIB0::30::INSTR). Open **Spectrum Analyzer**, check the target address and click **Read Settings**. Reading replaces pending edits.
2. On **Frequency**, edit center and span, or enter start and stop and click **Use edges**. Zero span changes the horizontal axis to time. Full range proposes the nominal 30 Hz to 50 GHz window. For a 9.95–10.05 GHz window, enter 10 GHz center and 100 MHz span. Choose 100 kHz RBW and 30 kHz VBW if appropriate for your measurement. Set sweep time to Auto to request automatic coupling. These are example values only.
3. **Amplitude** contains reference level, input attenuation, logarithmic or linear scale, amplitude units and trace transfer format. **Sweep** contains single or continuous panel mode, trigger, edge, detector, trigger delay, video trigger level, video averaging and reference clock. Zero requests delay or averaging off. Check the range below the controls.
4. Click **Apply Settings** and review the physical address and edits before confirming. The software reads the panel settings again first. If they changed, it discards the edits and displays the new readback. After writing, it rereads the settings. Compare Last read against the display, including input attenuation and the analyzer's coupling and uncalibrated indicators. Automatic mode itself cannot be established from a numeric reply.
5. The previous plot remains historical until the next transfer. Applying panel sweep mode can change analyzer activity. Use the trace controls to refresh the plot.

The application supports internal-mixer windows with edges from 30 Hz to 50 GHz, zero span or spans of at least 1 kHz, and a restricted set of bandwidth steps. Its manual time range is 50 ms to 100 s and reference range is −80 to +10 dBm in dBm mode. These are software limits. Available settings depend on analyzer mode and options. Reference level can alter coupled attenuation. Check incident power before editing it. If communication fails, some settings may already have changed. Inspect locally before reconnecting. There is no automatic rollback.

The legacy commands CF, SP, RB, VB, RL and ST follow the [Keysight 8560E/EC programming reference, chapter 5](https://www.keysight.com/us/en/assets/9018-40390/installation-guides/9018-40390.pdf). A physical bench test verified a span change and a single sweep. Other edits still require hardware checks.

## 2D Frequency Scan

This tab steps the 83650B through **discrete CW frequencies**. Each row holds the generator at one frequency while the 8565E measures one or more adjacent frequency windows. Each window contributes a fresh 601-point trace. The map uses analyzer frequency (GHz) on X, generator frequency (GHz) on Y and measured power (dBm) for color. Two adjacent Trace A sweeps were verified on the bench with generator RF off. Automated generator stepping and RF switching have been tested with mock instrument I/O only.

### Choose the point spacing

You can plan offline. Set the **generator Step** to choose the spacing between rows (Y). Set the analyzer **Start**, **Stop** and **Segments** to choose the spacing within a row (X). **Step size** updates while you edit. Click **View steps** for the individual windows, exact planned edges, spacing and timing. A segment is one complete sweep across part of the analyzer range.

Each sweep covers 600 intervals. Adjacent sweeps share an endpoint, so one row has **600 × segments + 1 distinct points**. The nominal analyzer step equals the full span divided by **600 × segments**. RBW remains a separate filter setting.

| Analyzer range | Segments | Span per sweep | Points per row | Point spacing |
|---|---:|---:|---:|---:|
| 5–7 GHz | 1 | 2 GHz | 601 | 3.333333 MHz |
| 5–7 GHz | 5 | 400 MHz | 3,001 | 666.666667 kHz |
| 5–7 GHz | 10 | 200 MHz | 6,001 | 333.333333 kHz |
| 5–7 GHz | 50 | 40 MHz | 30,001 | 66.666667 kHz |

For a 6–7 GHz generator scan in 10 MHz steps, 10 segments produce 101 rows × 6,001 points. This requires 1,010 sweeps and RF cycles. At 250 ms per segment the settling delays alone take 252.5 seconds. Sweep time, device readbacks, data transfers and saving add to this.

The software allows 1–100 segments, at least 1 kHz each, and up to 20 million map points to limit memory use. It rounds shared edges to whole Hz, favoring whole-Hz centers. Check **View steps** for small differences when the span cannot divide evenly. If an instrument cannot reproduce the grid, or the actual RBW or VBW changes between segments, the scan stops. Check the readback, use round frequency boundaries and consider manual bandwidths before trying again.

### Example scan

| Setting | Initial value |
|---|---|
| Generator start, stop and step | 6 GHz, 7 GHz and 100 MHz |
| Analyzer start and stop | 5 GHz and 7 GHz |
| RBW, VBW and sweep time | 1 MHz, 1 MHz and Auto |
| Segments | 1 |
| Settling after RF ON | 250 ms per segment |
| Trace | A, overwritten at each step |
| Matrix | 11 generator frequencies × 601 analyzer points |

1. Confirm exclusive bench time, connect both instruments and stop any analyzer Run. Check the actual gain, loss and power limits across all selected frequencies in **Settings**. The default 20 dB loss is only an assumption. Enter the sample metadata before starting.
2. On **Microwave Generator**, turn RF OFF and read settings. On **Carrier**, choose CW and fixed power. Select **Set** beside **RF power**, enter the desired level in dBm and click **Apply Settings**. Verify the readback with RF still off. Use dBm, internal leveling with ALC enabled, CW/center coupling off, AM and FM off, and no offsets, multiplier, slope or flatness correction. The scan preserves programmed power and pulse settings. Verify any pulse triggering and gating separately. Resolve any instrument warnings.
3. On **Spectrum Analyzer**, use free run, zero trigger delay, no offsets, dBm and a supported linear frequency display. ASCII format P is recommended. Check reference level, detector, averaging and input attenuation. Apply or discard outstanding edits on both panels.
4. Open **2D Frequency Scan** and click **Read both**. Confirm the two addresses, adjust the ranges and choose the trace. The scan uses the same generator power for every row. **Settle** is the delay after RF turns on and before the analyzer starts each sweep. With 11 rows, one segment and a 250 ms delay, settling adds 2.75 seconds. The generator step must evenly divide the generator range. The scan includes both endpoints. Check that the sweep duration fits the analyzer timeout. Use **Save to…** to choose the parent folder if desired.
5. Verify the physical RF path and check the box. Click **Start 2D Scan** and review the physical output, scan bounds and trace overwrite before confirming. The software tunes the generator once per row with RF off. Each segment configures and checks the analyzer with RF off, verifies the generator, enables RF, waits for settling, triggers a fresh sweep and checks its completion. It checks the generator again and requests verified RF OFF before the next segment. The map previews each segment and saves only complete rows.
6. **Pause** takes effect between sweeps with RF off. **Resume** continues the same run. **Stop** cancels further steps and requests RF OFF. **Emergency RF OFF** also targets other connected 83650B sources. An in-flight VISA request may take time to finish. If communication fails, check the physical RF switch immediately. Software cannot guarantee shutdown during a bus or device failure.
7. Click any acquired map row or use the row selector to inspect the corresponding spectrum. Drag the color bar to set contrast. **Reset zoom** restores automatic levels. When several columns share a screen pixel, the map displays their highest power. Zoom in to inspect individual points. When finished, verify RF is off locally. The last carrier and final analyzer segment remain in place, including Single and View. Click **Read both** again before a new scan.

### Bench check

With RF off, two Trace A sweeps from 5.9–6.0 and 6.0–6.1 GHz produced 1,201 distinct points at 166.667 kHz spacing. This verified the analyzer windows, trace transfers and stitching. It did not test RF-enabled automation or amplitude calibration.

### Saved results

Each run creates a unique dated directory under **data** or the selected parent. **Open folder** shows the files. Earlier completed rows remain on disk after a stop. A new scan creates a new directory.

- **map.h5** opens in **2D Frequency Scan → Open map**. It stores analyzer_hz, planned_generator_hz, generator_hz and power_dbm. New files include segment_edges_hz, segments and nominal_spacing_hz. Older 601-point maps remain readable. The completed_rows attribute identifies the valid rows. Unmeasured rows are NaN. The file also contains the review settings, time and completion status.
- **matrix.csv** contains analyzer frequencies in Hz across the header, generator frequency in Hz in column one, and raw dBm readings in the matrix.
- **row_00001.h5**, **row_00002.h5** and subsequent files contain individual raw spectra and readbacks. At each shared boundary the stitched spectrum keeps the earlier measurement. The segment_readbacks metadata stores each segment’s settings, time and first reading, including the second observation of the shared edge. Inspect a single row using **Data Analysis → Open HDF5**.

## Acquire a spectrum

Enter the sample information in Settings. In **Spectrum Analyzer**, select trace A or B. Check the analyzer is configured for linear frequency or zero span, dBm and a supported transfer format. Use **Export** to keep results before replacing them.

- **Snapshot** reads the stored trace. This can freeze updates by putting the trace into View. It may contain old data.
- **Single Sweep** clears the selected analyzer trace and requests a new sweep. It requires a completion reply to TS followed by DONE?, reads 601 points and checks the settings again. The analyzer remains in Single and View. Trigger waits and sweep duration must fit the timeout configured before connecting. An unconfirmed or inconsistent trace is rejected.
- **Run** repeats the same single-sweep sequence after confirmation. **Stop** prevents additional requests. An outstanding request may finish. Repeated traces update the plot in memory without automatically saving or growing the map. Repeated queries and transfer time limit the update rate.
- Clear write, Max hold and Min hold in the plot toolbar control software display accumulation. **Clear** clears the plot and holds. Capture a reference or enable **Overlay A / B** for compatible traces. Raw data represents the last transfer. The software does not restore the previous physical analyzer mode automatically.
- **Snapshot Map** groups manual acquisitions by compatible settings, sample, device and acquisition type. Stored snapshots and single sweeps are kept in separate groups. The map is held in memory. Drag the lines to inspect cuts.

**Analysis** — Use the last analyzer trace or load an application HDF5 point. Capture a reference before processing, then acquire the comparison. Cyan shows the selected result, gray raw data when processed, amber the reference and green the fit. Complex subtraction and division operate on S. Analyzer subtraction operates on linear mW with a display floor of −300 dBm. Analyzer normalization gives a dB difference. The raw summary remains unchanged. Clear removes the captured channels. Freeze holds the current display.

The Lorentzian fit uses linear power and a constant background. The complex fit uses a single pole plus constant complex offset. Width is in Hz, Q is center/width and standard errors come from local least-squares covariance. Residuals show dB differences. Cable delays, overlapping modes and structured backgrounds require a different model. The quick width estimate interpolates crossings at half contrast from median linear power. Noise is the trace median in dBm, SNR is peak minus median. Splitting is the separation of the two strongest local maxima passing 6 dB prominence. Integrated level in dBm uses 10 log10 of the trapezoidal integral of mW over Hz divided by RBW × ENBW factor. This includes background. Set a measured ENBW factor and verify frequency sampling, detector response and calibration before interpreting it. A half-frequency feature can also reflect spurs, leakage, harmonics or background.

## Storage, recovery and code

- HDF5 raw/x is Hz or seconds, raw/y is complex S or dBm. Metadata and metrics are JSON attributes. Manual HDF5 export also includes processed/y. Settings, origin, timestamp and sample fields travel with the trace. A session snapshot only includes known fields. Unsupported state remains unknown. The viewer reopens raw data. Manual HDF5 saves reference/y when present and fit/frequency_hz, predicted_db, residual_db and fit attributes after fitting. Refit after changing the processing or region. Marker positions are not persisted.
- Manual Export supports HDF5, CSV with a JSON comment, NPZ, PNG and SVG. Touchstone uses 50 Ω, Hz, real and imaginary columns in S11, S21, S12, S22 order for two ports. Existing files are refused. Filename extensions select the format.
- main.py starts Qt. gui/ provides controls, sessions, plotting and maps. drivers/ provides restricted VISA operations. acquisition/ holds QThread jobs and the scan planner. analysis/ contains NumPy/SciPy processing. storage/ handles persistence. drivers/vna.py reserves interfaces for a future VNA and field controller.
- Run `.venv\Scripts\python.exe -m unittest discover -v` for local tests. These use mocks and test fixtures and do not connect to physical instruments.

## Verification and outstanding work

| Status | Scope |
|---|---|
| Hardware verified | Windows VISA enumeration, exclusive sessions, identification and basic settings readback for both instruments. The 8565E also completed an extended read, span change, one Trace A sweep and 601-point ASCII transfer with the generator fixed at 6 GHz. Two adjacent windows were stitched with RF off. |
| Implemented, hardware unverified | Automated 2D frequency scans and RF switching between segments. Other analyzer edits, repeated sweeps, Trace B and binary transfer, generator extended readback, programming and RF switching, USB-TMC and LAN identification. Absolute amplitude calibration has not been verified. |
| Pending | Bench comparison of all writes, trace accuracy and additional firmware/option behavior, VNA model and calibration readback, additional trace formats and warning decoding. |
| Unsupported by hardware | No such determination made without identifying the actual instruments and options. |

**Troubleshooting** — If no resources appear, inspect the generated report, instrument addresses and GPIB adapter in the existing NI MAX or Keysight Connection Expert installation. Check Python and VISA library architecture. Close other clients holding exclusive sessions. For missing Python packages rerun setup_env.bat after removing only the .venv/microwave.ready marker. For unexpected map blanks check the selected series and whether the metric exists for that trace. For failed writes check free space and permissions. Keep experimental files outside any folder you plan to replace.

**Programming references** — Keysight [8560E/EC Series Quick Reference Guide, chapter 5](https://www.keysight.com/us/en/assets/9018-40390/installation-guides/9018-40390.pdf) covers ID, REV, FA, FB, RB, VB, RL, AT, ST, AUNITS, TDF and TRA/TRB, including the binary scaling example. Keysight [8360 B-Series User's Guide, Getting Started Programming](https://www.keysight.com/sc/en/assets/9018-40004/user-manuals/9018-40004.pdf) covers SCPI identification, FREQ:CW?, FREQ:MODE? and POWER:STATE. Check the serial prefix and command language on the actual unit. See the verification table for tested operations.
