"""Live status snapshots, with optional descriptions from Studio's local cache."""
import json
import re
import threading
import time


class Status:
    def __init__(self, descriptions=None):
        self.lock = threading.Lock()
        self.status = None
        self.received = None
        self.descriptions = descriptions or {}

    def accept(self, item):
        # 1000 is the full current status. Do not accumulate 1085 notifications:
        # historical alerts would otherwise remain after the fault clears.
        if item.get('commandType') == 1000 and isinstance(item.get('status'), dict):
            with self.lock:
                self.status = item['status']
                self.received = time.monotonic()

    def view(self, connected):
        with self.lock:
            status = self.status
            age = time.monotonic() - self.received if self.received is not None else None
        fresh = bool(connected and age is not None and age < 60)
        codes = ((status or {}).get('ext') or {}).get('errorCodes', [])
        if not isinstance(codes, list):
            codes = [codes] if codes else []
        return {'known': status is not None, 'fresh': fresh,
                'errors': [{'code': str(code), 'description': self.descriptions.get(str(code).upper())}
                           for code in codes if code],
                'state': (status or {}).get('state')}


def descriptions(profile):
    """Use cached notification text only as a code dictionary, never as live state."""
    result = {}
    try:
        data = json.loads((profile / 'cache/offline/user_info/offline_messages.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return result
    def visit(value):
        if isinstance(value, dict):
            code, text = value.get('msgErrorCode'), value.get('msgContent')
            if code and isinstance(text, str):
                result.setdefault(str(code).upper(), re.sub('<[^>]*>', '', text))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(data)
    return result


def discover(module):
    if module.os.environ.get('EUFY_USER_ID') and module.os.environ.get('EUFY_SECRET_KEY'):
        cfg = module.load_cfg()
        return [(cfg, 'E1', {})]
    profile = module._find_profile()
    devices = json.loads((profile / 'cache/offline/device_info/device_list.json').read_text(encoding='utf-8')).get('data') or []
    labels = descriptions(profile)
    return [(module.load_cfg(i), dev.get('station_name') or dev.get('machine_name') or f'E1 {i+1}', labels)
            for i, dev in enumerate(devices)]
