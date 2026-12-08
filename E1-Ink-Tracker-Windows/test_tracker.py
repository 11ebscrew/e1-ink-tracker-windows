import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from unittest.mock import patch

import e1tracker as tracker
import windows_support
import printer_status


class TrackerTests(unittest.TestCase):
    def test_errors_clear_on_new_snapshot_and_stale_is_unknown(self):
        status = printer_status.Status({'0XFD01100008': 'Missing black cartridge'})
        self.assertFalse(status.view(True)['known'])
        status.accept({'commandType': 1000, 'status': {'state': 10, 'ext': {'errorCodes': ['0xFD01100008']}}})
        self.assertEqual(status.view(True)['errors'][0]['description'], 'Missing black cartridge')
        self.assertFalse(status.view(False)['fresh'])
        status.accept({'commandType': 1000, 'status': {'state': 0, 'ext': {}}})
        self.assertEqual(status.view(True)['errors'], [])

    def test_printer_history_isolation_and_migration(self):
        root = {'markers': {'old': {'atPct': 80}}, 'warn': {}}
        a = tracker.printer_ledger(root, 'A')
        b = tracker.printer_ledger(root, 'B')
        a['markers']['new'] = {'atPct': 50}
        a['serials']['C'] = 'cyan-a'
        self.assertIn('old', a['markers'])
        self.assertNotIn('new', b['markers'])
        self.assertEqual(b['serials'], {})

    def test_expiration_and_absent_cartridge(self):
        ledger = {'markers': {}, 'warn': {}, 'serials': {}, 'events': []}
        view, _ = tracker.build_view({'ink': {'status': [1, 0], 'leftInk': [10000, 10000], 'distanceExpiration': [22745, 22745], 'expirationDate': ['2089-03-15', '']}}, ledger, True, None)
        self.assertEqual(view['cartridges'][0]['expDate'], '2089-03-15')
        self.assertEqual(view['cartridges'][0]['expDays'], 22745)
        self.assertIsNone(view['cartridges'][1]['pct'])

    def test_percent_and_refill(self):
        self.assertEqual(tracker.to_pct(8560), 85.6)
        self.assertEqual(tracker.to_pct(100), 1)
        self.assertIsNone(tracker.to_pct(float('nan')))
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'LEDGER_PATH', str(Path(tmp) / 'ledger.json')):
            ledger = tracker.load_ledger()
            data = {'ink': {'leftInk': [8560], 'sn': ['test-cartridge']}}
            view, dirty = tracker.build_view(data, ledger, True, None)
            self.assertTrue(dirty)
            ledger['markers']['test-cartridge'] = {'at': tracker.now_iso(), 'atPct': 90}
            tracker.save_ledger(ledger)
            view, dirty = tracker.build_view(data, tracker.load_ledger(), True, None)
            self.assertFalse(dirty)
            self.assertEqual(view['cartridges'][0]['since']['dropped'], 4.4)

    def test_windows_certificate(self):
        with tempfile.TemporaryDirectory() as tmp:
            cert = Path(tmp) / 'resources' / 'crt' / 'make-us.crt'
            cert.parent.mkdir(parents=True)
            cert.touch()
            with patch.dict(os.environ, {'EUFY_STUDIO_DIR': tmp, 'EUFY_CA_FILE': ''}):
                self.assertEqual(windows_support.find_ca('US'), str(cert))

    def test_http_refill_round_trip(self):
        class FakeFeed:
            connected = True
            updated_iso = tracker.now_iso()
            error = None
            def latest(self):
                return {'ink': {'leftInk': [8560], 'sn': ['test-cartridge']}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracker, 'LEDGER_PATH', str(Path(tmp) / 'ledger.json')), patch.object(tracker, 'FEED', FakeFeed()):
            server = tracker.ThreadingHTTPServer(('127.0.0.1', 0), tracker.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = 'http://127.0.0.1:' + str(server.server_port)
            try:
                with urlopen(base) as response:
                    self.assertIn(b'E1 Ink Tracker', response.read())
                req = Request(base + '/api/refill', data=b'{"color":"C"}', headers={'Content-Type': 'application/json'})
                with urlopen(req) as response:
                    self.assertTrue(json.load(response)['ok'])
                with urlopen(base + '/api/state') as response:
                    self.assertEqual(json.load(response)['cartridges'][0]['since']['atPct'], 85.6)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()


if __name__ == '__main__':
    unittest.main()
