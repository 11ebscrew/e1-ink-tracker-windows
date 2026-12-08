# E1 Ink Tracker for Windows

A local dashboard for eufyMake E1 printers: ink levels, cleaning supplies,
refill markers, multiple printers, and active printer errors.

## Download and run

Download **E1-Ink-Tracker-Windows.zip** from this repository's Releases page,
extract it, and double-click **Start Tracker.cmd** inside the extracted folder.

Requirements:

- Windows with Python 3.10 or newer, including the Python launcher.
- eufyMake Studio installed and signed in, with your printers visible.
- Internet access for dependency installation and the printer's cloud feed.

The launcher installs dependencies in its own `.venv` folder and opens
http://localhost:8787. Leave the command window open; Ctrl+C stops the tracker.

## Features

- Six ink channels, cleaning and moisturizing fluid, and waste space.
- Printer selector populated from Studio's saved device list.
- Separate refill history for each printer; selection remembered by the browser.
- Current error codes, with descriptions from Studio's local cache when available.
- Expiration dates and decimal day counts exactly as reported by the printer.
- Stale and disconnected status identified explicitly.

Refill markers are a local log. They do not reset cartridge chips or change
the printer's reported ink level. Missing cartridges show no percentage.
The inherited approximately 10% warning is a guide, not a verified firmware limit.
Fluid amounts and available waste space are printer estimates.

## Privacy and connection

The dashboard listens only on this computer's loopback address. It reads
Studio's saved account configuration and connects to Anker's MQTT cloud service
over verified TLS. It is not an offline or LAN-only connection.

History is saved in `%USERPROFILE%\.e1-ink-tracker.json`. Do not upload this
history, Studio profiles, account configuration, or raw printer captures when
reporting a problem.

## Development

```powershell
cd E1-Ink-Tracker-Windows
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest -v test_tracker.py
.\.venv\Scripts\python.exe -X utf8 e1tracker.py
```

See [the setup and troubleshooting guide](E1-Ink-Tracker-Windows/README.txt)
for custom installation paths and headless startup.

## Credits and licensing

The dashboard is adapted from the original E1 Ink Tracker scripts shared by
Alek. The supplied scripts did not include a license; this repository does not
assign a new license to that original work.

The bundled protocol client comes from [masto/eufy-ink](https://github.com/masto/eufy-ink),
revision `8c299880bff356b1e817e5fa7bc0f908ab8a025e`, with local additions for
receipt timestamps and live status observation. Its
[Unlicense](E1-Ink-Tracker-Windows/LICENSE-eufy-ink.txt) is included.

This is an independent community project, not an official Eufy or Anker product.

