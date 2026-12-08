E1 INK TRACKER - WINDOWS

1. Install Python 3.10 or newer from https://www.python.org/downloads/windows/
   (include the Python launcher).
2. Open eufyMake Studio, sign in and make sure your printer appears.
3. Double-click Start Tracker.cmd. On first run it downloads dependencies
   into a private .venv folder. Your browser opens at http://localhost:8787.
4. Leave the command window open. Press Ctrl+C there to stop the tracker.

Extract the ZIP before running. Keep the files together.
The dashboard shows ink, cleaning fluid and waste space, with refill markers.
Mark refilled only records a dated marker; it does not reset cartridge chips
or change the printer's reported amount. Volume is an estimate for 100 mL
cartridges. The inherited ~10% warning is a guide, not a verified firmware limit.

This program reads Studio's saved account configuration locally and uses it
to connect to Anker's cloud MQTT service over verified TLS. Internet access
is required. The dashboard itself listens only on this PC's loopback address.
History is stored at %USERPROFILE%\.e1-ink-tracker.json.
Do not share your Studio profile files, which contain account credentials.

Troubleshooting:
- Missing login/device files: sign in to Studio and select the printer once.
- Certificate not found: set EUFY_STUDIO_DIR to Studio's installation folder,
  or EUFY_CA_FILE to the full path to its make-us.crt (or regional certificate).
- Custom profile location: set EUFY_PROFILE_DIR to the Studio Profile folder.
- Multiple printers: use the Printer selector above the dashboard. It discovers
  all printers in Studio and remembers your choice in this browser. Restart
  after adding a printer in Studio. Each printer has its own refill history.
- Active printer errors: read from the latest live status snapshot (command 1000).
  Descriptions come from Studio's cached code messages when available; unknown
  codes are shown as-is. Old notifications are never treated as active errors.
  A disconnected or stale status is explicitly marked; it is not an all-clear.
- Expiration dates and decimal day counts are displayed as reported by the
  printer. Unusually distant dates are not converted or guessed.
- No fresh data: check printer power, Internet access and Studio sign-in.
  Restart the tracker after resolving an initial connection error.
- Address already in use: close the other tracker window before restarting.
- No browser wanted: .venv\Scripts\python.exe -X utf8 run_headless.py

Credits:
Dashboard adapted from the E1 Ink Tracker scripts shared by Alek.
Protocol client: https://github.com/masto/eufy-ink
Bundled revision: 8c299880bff356b1e817e5fa7bc0f908ab8a025e
See LICENSE-eufy-ink.txt. Client modified to record actual receipt timestamps and observe live status.
Windows changes include certificate/profile discovery, launcher, stale-data
status and percent conversion at values of 1% and below.

Tests: .venv\Scripts\python.exe -m unittest -v test_tracker.py
