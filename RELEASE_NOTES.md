# Windows release v1.0.0

Download **E1-Ink-Tracker-Windows.zip**, extract it, and run **Start Tracker.cmd**.
Python 3.10+ and a signed-in eufyMake Studio installation are required.

- Windows certificate and Studio profile discovery.
- Live ink and cleaning supply dashboard.
- Multiple printer selection and separate refill history.
- Active printer errors, with cached descriptions where available.
- Reported expiration dates and readable day counts.
- Stale-data handling and missing-cartridge display.

Validated on Windows with two live printers. Six automated tests cover
refill persistence, history isolation, status clearing, expiration display data,
percentage conversion and certificate discovery.
