#!/usr/bin/env python3
"""
E1 Ink Tracker  —  a local dashboard for the eufyMake / Anker Make E1.

It reuses masto/eufy-ink (which must sit next to this file) to read your
printer's live ink feed, then:
  * shows the TRUE remaining % for every cartridge, all the way from 100%
    down (Anker Make Studio hides it above ~50%; the feed does not),
  * lets you mark "topped off" so you keep a dated refill log and see how
    much the printer's number has dropped since,
  * warns you before the ~10% lockout so you refill in time,
  * tracks each cartridge by serial, so swapping in a new one is detected.

Windows: sign in to eufyMake Studio, then double-click Start Tracker.cmd.
Dashboard: http://127.0.0.1:8787. History stays in your Windows user profile.
The live feed connects to Anker's cloud broker using Studio's saved login.
"""

from __future__ import annotations

import math
import windows_support
import printer_status
from urllib.parse import urlparse, parse_qs
import json
import os
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8787
POLL_SECONDS = 20
LEDGER_PATH = os.path.expanduser("~/.e1-ink-tracker.json")

# code, display name, swatch color, bar fill color (chosen to stay legible on dark)
CHANNELS = [
    ("C", "Cyan",    "#22b8e6", "#22b8e6"),
    ("M", "Magenta", "#e7489b", "#e7489b"),
    ("Y", "Yellow",  "#f2c230", "#f2c230"),
    ("K", "Black",   "#20262d", "#7d8893"),
    ("W", "White",   "#eef1f5", "#eef1f5"),
    ("G", "Gloss",   "#aeb6c2", "#aeb6c2"),
]
LOCKOUT_PCT = 10.0  # the printer refuses to print around here

_lock = threading.Lock()


# --------------------------------------------------------------------------
# helpers that do NOT depend on eufy_ink (so the logic is testable alone)
# --------------------------------------------------------------------------

def to_pct(raw):
    """leftInk is reported in 1/100ths of a percent (8560 -> 85.60)."""
    if raw is None:
        return None
    try:
        n = float(raw)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(100.0, n / 100.0)) if math.isfinite(n) else None


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_ledger():
    try:
        with open(LEDGER_PATH) as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    d.setdefault("markers", {})   # serial -> {"at": iso, "atPct": float}
    d.setdefault("warn", {})      # color  -> int percent
    d.setdefault("serials", {})   # color  -> last-seen serial
    d.setdefault("events", [])    # list of {ts, type, color, serial, pct, note}
    return d


def save_ledger(d):
    tmp = LEDGER_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(d, fh, indent=2)
    os.replace(tmp, LEDGER_PATH)


def status_for(pct, warn):
    if pct is None:
        return "unknown"
    if pct <= LOCKOUT_PCT + 2:
        return "crit"
    if pct <= warn:
        return "low"
    return "ok"


def build_view(latest_ink, ledger, connected, updated_iso):
    """Turn the newest commandType-1100 dict into the dashboard payload,
    reconciling swaps and recording them in the ledger (caller holds lock)."""
    view = {
        "connected": connected,
        "updated": updated_iso,
        "lockout": LOCKOUT_PCT,
        "printer": None,
        "cartridges": [],
        "cleaning": None,
    }
    if not latest_ink:
        return view, False

    ink = latest_ink.get("ink") or {}
    left = ink.get("leftInk") or []
    sns = ink.get("sn") or []
    exps = ink.get("distanceExpiration") or []
    dates = ink.get("expirationDate") or []
    installed = ink.get("status") or []
    view["printer"] = latest_ink.get("stationSn") or latest_ink.get("sn") or "E1"

    dirty = False
    for i, (code, name, sw, bar) in enumerate(CHANNELS):
        pct = to_pct(left[i]) if i < len(left) else None
        serial = (sns[i] if i < len(sns) else "") or ""
        exp = (exps[i] if i < len(exps) else None)
        present = installed[i] != 0 if i < len(installed) else True
        if not present:
            pct = None
        warn = int(ledger["warn"].get(code, 20))

        # swap detection: serial changed for this color
        prev = ledger["serials"].get(code)
        if serial and serial != prev:
            ledger["serials"][code] = serial
            ledger["events"].append({
                "ts": now_iso(), "type": "insert", "color": code,
                "serial": serial, "pct": pct,
            })
            # a genuinely new cartridge supersedes any old refill marker
            dirty = True

        marker = ledger["markers"].get(serial) if serial else None
        since = None
        if marker:
            dropped = None
            if pct is not None and marker.get("atPct") is not None:
                dropped = max(0.0, round(marker["atPct"] - pct, 2))
            since = {"at": marker["at"], "atPct": marker.get("atPct"), "dropped": dropped}

        view["cartridges"].append({
            "color": code, "name": name, "swatch": sw, "bar": bar,
            "pct": None if pct is None else round(pct, 2),
            "serial": serial, "expDays": exp if present else None, "expDate": dates[i] if present and i < len(dates) else None, "installed": present, "warn": warn,
            "since": since, "status": status_for(pct, warn),
        })

    waste = latest_ink.get("wasteInk") or {}

    def _rnd(x):
        return None if x is None else round(x, 2)

    def _first(v):
        if isinstance(v, list) and v:
            return to_pct(v[0])
        if isinstance(v, (int, float)):
            return to_pct(v)
        return None

    view["cleaning"] = {
        "cleaning": _rnd(to_pct(waste.get("cleaningRemaining"))),
        "moisturizing": _rnd(to_pct(waste.get("moisturizingRemaining"))),
        "wasteSpace": _rnd(_first(waste.get("leftInk"))),
        "wasteExp": waste.get("distanceExpiration"),
        "wasteDate": waste.get("expirationDate"),
    }

    return view, dirty


# --------------------------------------------------------------------------
# live feed (this part needs eufy_ink)
# --------------------------------------------------------------------------

class Feed:
    def __init__(self, cfg=None, name="E1", descriptions=None):
        self.cfg = cfg
        self.name = name
        self.status = printer_status.Status(descriptions)
        self.stopped = threading.Event()
        self.client = None
        self.error = None
        self.connected = False
        self.updated_iso = None

    def find_ca(self, eufy_ink, region):
        return windows_support.find_ca(region)

    def start(self):
        try:
            import eufy_ink  # noqa: E402  (imported here so we can report nicely)
        except Exception as e:  # pragma: no cover
            self.error = (
                "Missing dependency. Run Start Tracker.cmd to install dependencies.\n  (%s)" % e
            )
            return
        try:
            windows_support.configure(eufy_ink)
            cfg = self.cfg or eufy_ink.load_cfg(device_index=int(os.environ.get("EUFY_DEVICE_INDEX", "0")))
            ca = self.find_ca(eufy_ink, getattr(cfg, "ab_code", "US"))
            self.client = eufy_ink.Client(cfg, ca_file=ca)
            self.client.status_observer = self.status.accept
            self.client.connect()
            time.sleep(0.3)
            self.client.trigger_state_dump()
            self.connected = True
            t = threading.Thread(target=self._poll, daemon=True)
            t.start()
        except SystemExit as e:
            self.error = str(e)
            self.stop()
        except Exception as e:  # pragma: no cover
            self.error = "Feed error: %s" % e
            self.stop()

    def _poll(self):
        while not self.stopped.wait(POLL_SECONDS):
            try:
                self.client.trigger_state_dump()
            except Exception:
                self.connected = False

    def stop(self):
        self.stopped.set()
        if self.client is not None:
            self.client.disconnect()

    def latest(self):
        if self.client is not None:
            stamp = getattr(self.client, "latest_ink_at", None)
            self.updated_iso = stamp
            self.connected = self.client._client.is_connected()
            if stamp:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()
                self.connected = self.connected and age < POLL_SECONDS * 3
            return self.client.latest_ink
        return None


FEED = Feed()
FEEDS = {}
STARTUP_ERROR = None


def start_feeds():
    global STARTUP_ERROR
    try:
        import eufy_ink
        windows_support.configure(eufy_ink)
        found = printer_status.discover(eufy_ink)
        with _lock:
            for cfg, name, descriptions in found:
                FEEDS[cfg.station_sn] = Feed(cfg, name, descriptions)
        for feed in list(FEEDS.values()):
            threading.Thread(target=feed.start, daemon=True).start()
        if not found:
            STARTUP_ERROR = "No printers found. Sign in to Studio and select your printers, then restart."
    except (Exception, SystemExit) as exc:
        STARTUP_ERROR = str(exc)


def printer_ledger(root, printer):
    if printer == 'default':
        return root
    # Preserve existing refill markers by cartridge serial on upgrade.
    return root.setdefault('printers', {}).setdefault(printer, {
        'markers': dict(root.get('markers', {})), 'warn': dict(root.get('warn', {})),
        'serials': {}, 'events': []})



# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def selected(self):
        query = parse_qs(urlparse(self.path).query)
        key = query.get('printer', [next(iter(FEEDS), 'default')])[0]
        feed = FEEDS.get(key) if FEEDS else (FEED if key == 'default' else None)
        return key, feed

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/" or path.startswith("/index"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif path == "/api/printers":
            with _lock:
                entries = [{'id': key, 'name': feed.name} for key, feed in FEEDS.items()]
            self._send(200, json.dumps({'printers': entries, 'error': STARTUP_ERROR}))
        elif path == "/api/state":
            with _lock:
                key, feed = self.selected()
                if feed is None:
                    self._send(404, '{"ok":false,"reason":"Unknown printer"}')
                    return
                root = load_ledger()
                led = printer_ledger(root, key)
                view, dirty = build_view(feed.latest(), led, feed.connected, feed.updated_iso)
                view['printer'] = feed.name if key != 'default' else view['printer']
                view['printerId'] = key
                view["feedError"] = feed.error or STARTUP_ERROR
                view['printerStatus'] = feed.status.view(feed.connected) if hasattr(feed, 'status') else None
                if dirty:
                    save_ledger(root)
            self._send(200, json.dumps(view))
        else:
            self._send(404, "{}")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            return {}

    def do_POST(self):
        req = self._body()
        path = urlparse(self.path).path
        with _lock:
            key, feed = self.selected()
            if feed is None:
                self._send(404, '{"ok":false,"reason":"Unknown printer"}')
                return
            root = load_ledger()
            led = printer_ledger(root, key)
            latest = feed.latest()
            if not feed.connected:
                self._send(409, '{"ok":false,"reason":"Wait for fresh printer data before changing markers."}')
                return
            # map color -> current serial + pct from the freshest reading
            cur = {}
            if latest:
                ink = latest.get("ink") or {}
                left = ink.get("leftInk") or []
                sns = ink.get("sn") or []
                for i, (code, *_rest) in enumerate(CHANNELS):
                    cur[code] = {
                        "serial": ((sns[i] if i < len(sns) else "") or "") if i >= len(ink.get("status") or []) or ink["status"][i] != 0 else "",
                        "pct": to_pct(left[i]) if i < len(left) else None,
                    }

            if path == "/api/refill":
                code = req.get("color")
                info = cur.get(code)
                if info and info["serial"]:
                    led["markers"][info["serial"]] = {"at": now_iso(), "atPct": info["pct"]}
                    led["events"].append({
                        "ts": now_iso(), "type": "refill", "color": code,
                        "serial": info["serial"], "pct": info["pct"],
                    })
                    save_ledger(root)
                    self._send(200, json.dumps({"ok": True}))
                    return
                self._send(200, json.dumps({"ok": False, "reason": "no reading yet"}))
                return

            if path == "/api/warn":
                code = req.get("color")
                try:
                    led["warn"][code] = max(0, min(100, int(req.get("warn"))))
                    save_ledger(root)
                    self._send(200, json.dumps({"ok": True}))
                except (TypeError, ValueError):
                    self._send(200, json.dumps({"ok": False}))
                return

            if path == "/api/forget":
                code = req.get("color")
                info = cur.get(code)
                if info and info["serial"]:
                    led["markers"].pop(info["serial"], None)
                    save_ledger(root)
                self._send(200, json.dumps({"ok": True}))
                return

        self._send(404, "{}")


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>E1 Ink Tracker</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#0f141a;--panel:#182029;--panel2:#202a35;--line:#2b3744;--text:#e6edf3;
--muted:#93a1b0;--accent:#4aa8ff;--ok:#3fb950;--warn:#e3b341;--crit:#f85149;--radius:14px}
*{box-sizing:border-box}html,body{margin:0}
body{background:var(--bg);color:var(--text);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:22px 18px 60px}
h1{font-size:22px;margin:0}
.sub{color:var(--muted);font-size:13px;margin-top:4px}
.statusbar{display:flex;align-items:center;gap:10px;margin:14px 0;font-size:13px;color:var(--muted)}
.dot{width:9px;height:9px;border-radius:50%;background:var(--muted)}
.dot.on{background:var(--ok)}.dot.off{background:var(--crit)}
.err{background:#2a1210;border:1px solid #6a2420;color:#ff9b93;border-radius:12px;padding:11px 15px;font-size:13.5px;margin:12px 0;white-space:pre-wrap}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;margin:12px 0 24px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:15px 16px}
.hd{display:flex;align-items:center;gap:11px;margin-bottom:11px}
.sw{width:28px;height:28px;border-radius:50%;border:1px solid rgba(255,255,255,.25)}
.nm{font-weight:650;font-size:16px}
.big{font-size:30px;font-weight:700;letter-spacing:-.02em}
.row{display:flex;align-items:baseline;gap:8px}
.muted{color:var(--muted);font-size:12.5px}
.bar{height:11px;border-radius:7px;background:#0b1117;border:1px solid var(--line);overflow:hidden;margin:9px 0;position:relative}
.bar>span{display:block;height:100%;border-radius:7px;transition:width .4s}
.bar .mark{position:absolute;top:-2px;bottom:-2px;width:2px;background:var(--crit);opacity:.8}
.bar .mark.mid{background:var(--accent);opacity:.5}
.meta{display:flex;justify-content:space-between;gap:8px;font-size:12px;color:var(--muted);margin-top:8px}
.pill{font-size:11px;font-weight:650;padding:3px 9px;border-radius:20px;border:1px solid}
.pill.ok{color:var(--ok);border-color:#1f5b2e;background:#11321c}
.pill.low{color:var(--warn);border-color:#6a561d;background:#2e2611}
.pill.crit{color:var(--crit);border-color:#6a2420;background:#2e1413}
.pill.unknown{color:var(--muted);border-color:var(--line)}
.act{display:flex;gap:8px;margin-top:12px}
.act button{flex:1;font:inherit;cursor:pointer;border:1px solid var(--line);background:var(--panel2);color:var(--text);border-radius:9px;padding:8px}
.act button:hover{background:#2a3744}
.act button.primary{background:var(--accent);border-color:var(--accent);color:#06243f;font-weight:650}
.act2{display:flex;justify-content:flex-end;gap:10px;margin-top:12px}
.act2 button{font:inherit;cursor:pointer;background:transparent;border:1px solid var(--line);color:var(--muted);border-radius:8px;padding:5px 11px;font-size:12.5px}
.act2 button:hover{color:var(--text);border-color:#3a4a59}
.since{font-size:12px;color:var(--muted);margin-top:6px}
.note{color:var(--muted);font-size:12px;line-height:1.6;margin-top:26px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;margin-top:4px}
.panel h2{font-size:15px;margin:0 0 12px}
.mb{margin:12px 0}.mb:first-of-type{margin-top:0}
.mb-top{display:flex;justify-content:space-between;font-size:13.5px}
.mb-pct{font-weight:650}
.bar2{height:9px;border-radius:6px;background:#0b1117;border:1px solid var(--line);overflow:hidden;margin:5px 0}
.bar2>span{display:block;height:100%;border-radius:6px;transition:width .4s}
.mb-note{font-size:11.5px;color:var(--muted)}
.mb-warn{background:#2a2410;border:1px solid #6a561d;color:#e3b341;border-radius:9px;padding:8px 11px;font-size:12px;margin-top:10px}
</style></head><body><div class="wrap">
<h1>E1 Ink Tracker</h1>
<div class="sub">Live levels straight from the printer — including the 50–100% range Studio hides. Topping off records a dated marker; the printer's own number keeps counting toward the ~10% lockout, so refill before you get there.</div>
<div style="margin-top:16px"><label for="printerSelect">Printer: </label><select id="printerSelect" style="font:inherit;padding:8px;background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px"><option>Discovering printers…</option></select></div>
<div class="statusbar"><span class="dot" id="dot"></span><span id="statusText">Connecting…</span><span id="updated"></span></div>
<div id="err"></div>
<div class="panel" id="printerErrors">Waiting for printer status…</div>
<div class="grid" id="cards"></div>
<div id="cleaning"></div>
<div class="note" id="foot"></div>
</div>
<script>
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c];});}
function fmt(n){return (n==null)?"—":(Math.round(n*10)/10).toFixed(1);}
function ago(iso){if(!iso)return"";var s=(Date.now()-new Date(iso).getTime())/1000;if(s<90)return"just now";var m=Math.round(s/60);if(m<90)return m+" min ago";var h=Math.round(m/60);if(h<48)return h+" h ago";return Math.round(h/24)+" d ago";}
function dateShort(iso){if(!iso)return"";try{return new Date(iso).toLocaleDateString(undefined,{month:"short",day:"numeric"});}catch(e){return"";}}
function barColor(p){return p==null?"var(--muted)":(p>25?"var(--ok)":(p>12?"var(--warn)":"var(--crit)"));}
function miniBar(label,pct,note){var p=(pct==null)?0:Math.max(0,Math.min(100,pct));
  return '<div class="mb"><div class="mb-top"><span>'+label+'</span><span class="mb-pct">'+fmt(pct)+'%</span></div>'+
    '<div class="bar2"><span style="width:'+p+'%;background:'+barColor(pct)+'"></span></div>'+
    '<div class="mb-note">'+note+'</div></div>';}
function renderCleaning(c){var el=document.getElementById("cleaning");if(!c){el.innerHTML="";return;}
  var warn="";
  if(c.wasteSpace!=null&&c.wasteSpace<=15)warn='<div class="mb-warn">Waste box is nearly full — soon the printer will allow only a final shutdown cycle. Empty or replace the cleaning cartridge.</div>';
  else if((c.cleaning!=null&&c.cleaning<=15)||(c.moisturizing!=null&&c.moisturizing<=15))warn='<div class="mb-warn">Cleaning or moisturizing fluid is low — top up or replace soon.</div>';
  el.innerHTML='<div class="panel"><h2>Cleaning cartridge</h2>'+
    miniBar("Cleaning solution",c.cleaning,"fluid remaining · est. ±5%")+
    miniBar("Moisturizing solution",c.moisturizing,"fluid remaining · est. ±5%")+
    miniBar("Waste box (available space)",c.wasteSpace,"calculated, not measured · est. ±20%"+((c.wasteExp!=null||c.wasteDate)?(" · "+expiration(c.wasteExp,c.wasteDate)):""))+
    warn+'</div>';}

var selectedPrinter = localStorage.getItem("e1-printer") || "";
var refreshGeneration = 0;
function expiration(days,date){
  if(date)return 'expires '+esc(date)+(days!=null?' · '+Number(days).toLocaleString()+' days':'');
  if(days==null)return '';
  return days<0?'expired '+Math.abs(days)+' days ago':'expires in '+Number(days).toLocaleString()+' days';
}
async function refresh(){
  var generation = ++refreshGeneration;
  try{
    var list=await (await fetch('/api/printers')).json();
    if(generation!==refreshGeneration)return;
    var entries=list.printers||[], select=document.getElementById('printerSelect');
    if(entries.length){
      if(!entries.some(p=>p.id===selectedPrinter))selectedPrinter=entries[0].id;
      select.innerHTML=entries.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+' · '+esc(p.id.slice(-6))+'</option>').join('');
      select.value=selectedPrinter;
    }else{selectedPrinter="";}
    var r=await fetch("/api/state?printer="+encodeURIComponent(selectedPrinter||'default'));var v=await r.json();
    if(generation===refreshGeneration)render(v);
  }catch(e){if(generation!==refreshGeneration)return;document.getElementById("statusText").textContent="Tracker not reachable";document.getElementById("dot").className="dot off";document.getElementById("printerErrors").textContent="Current errors unknown — tracker not reachable.";}
}
document.getElementById('printerSelect').addEventListener('change',function(){
  selectedPrinter=this.value;localStorage.setItem('e1-printer',selectedPrinter);
  document.getElementById('cards').innerHTML='';document.getElementById('cleaning').innerHTML='';
  document.getElementById('printerErrors').textContent='Loading printer status…';refresh();
});
function render(v){
  var ps=v.printerStatus, pe=document.getElementById('printerErrors');
  var heading='<h2>Active printer errors</h2>';
  if(!ps||!ps.known)pe.innerHTML=heading+'<span class="muted">Waiting for a printer status report; errors are unknown.</span>';
  else{
    var stale=ps.fresh?'':'<div class="mb-warn">Status is stale or disconnected. These are the last reported errors.</div>';
    var items=(ps.errors||[]).map(e=>'<div class="err"><strong>'+esc(e.code)+'</strong><br>'+esc(e.description||'Description unavailable. Check this code in eufyMake Studio.')+'</div>').join('');
    pe.innerHTML=heading+stale+(items||'<span class="muted">'+(ps.fresh?'No active errors reported by the printer.':'No errors in the last status report; current status is unknown.')+'</span>');
  }
  var dot=document.getElementById("dot"),st=document.getElementById("statusText");
  if(v.feedError){dot.className="dot off";st.textContent="Feed problem";document.getElementById("err").innerHTML='<div class="err">'+esc(v.feedError)+'</div>';}
  else{document.getElementById("err").innerHTML="";
    if(v.connected&&v.updated){dot.className="dot on";st.textContent="Connected to "+esc(v.printer||"E1");}
    else{dot.className="dot";st.textContent="Waiting for fresh printer data…";}}
  document.getElementById("updated").textContent=v.updated?("· updated "+ago(v.updated)):"";

  renderCleaning(v.cleaning);

  var el=document.getElementById("cards");el.innerHTML="";
  (v.cartridges||[]).forEach(function(c){
    var p=(c.pct==null)?0:Math.max(0,Math.min(100,c.pct));
    var lock=(v.lockout||10);
    var mlStr=(c.pct==null)?"— mL":(Math.round(c.pct)+" mL");
    var card=document.createElement("div");card.className="card";
    var sinceHtml="";
    if(c.since){
      var dr=(c.since.dropped==null)?"—":fmt(c.since.dropped);
      sinceHtml='<div class="since">Refilled '+esc(dateShort(c.since.at))+' at '+fmt(c.since.atPct)+'% — printer has dropped '+dr+'% since</div>';
    }
    card.innerHTML=
      '<div class="hd"><span class="sw" style="background:'+c.swatch+'"></span><span class="nm">'+esc(c.name)+'</span>'+
      '<span class="pill '+c.status+'" style="margin-left:auto">'+({ok:"OK",low:"Low",crit:"Near lockout",unknown:"—"}[c.status])+'</span></div>'+
      '<div class="row"><span class="big">'+fmt(c.pct)+'%</span><span class="muted">≈ '+mlStr+' · printer level</span></div>'+
      '<div class="bar"><span style="width:'+p+'%;background:'+c.bar+'"></span><span class="mark mid" style="left:50%" title="50% — Studio starts showing a number here"></span><span class="mark" style="left:'+lock+'%" title="~10% lockout"></span></div>'+
      sinceHtml+
      '<div class="meta"><span>'+(c.installed===false?"Not installed":expiration(c.expDays,c.expDate))+'</span><span>'+(c.serial?esc(c.serial):"")+'</span></div>'+
      '<div class="act2"><button data-refill="'+c.color+'" data-name="'+esc(c.name)+'">Mark refilled</button>'+
      (c.since?'<button data-forget="'+c.color+'">Clear</button>':'')+'</div>';
    el.appendChild(card);
  });
  document.getElementById("foot").innerHTML=
    "Each bar has two ticks: the lighter one at 50% is where Studio first starts showing a number, and the red one at ~"+(v.lockout||10)+"% is the lockout — refilling doesn't move the printer's number, so treat the red tick as your real deadline. mL is estimated from the printer's % against a 100 mL cartridge. Levels refresh every "+Math.round("+POLL_SECONDS+")+"s. History is saved on this Windows PC only. Readings come through Anker’s cloud service.";
}
document.addEventListener("click",function(e){
  var t=e.target;
  if(t.hasAttribute("data-refill")){var col=t.getAttribute("data-refill");var nm=t.getAttribute("data-name")||col;if(window.confirm("Mark "+nm+" as refilled?\n\nThis sets its baseline to the current printer level and stamps today's date.")){post("/api/refill",{color:col});}}
  else if(t.hasAttribute("data-forget")){if(window.confirm("Clear the refill marker for this cartridge?")){post("/api/forget",{color:t.getAttribute("data-forget")});}}
});
async function post(url,body){try{var r=await fetch(url+"?printer="+encodeURIComponent(selectedPrinter||"default"),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});var result=await r.json();if(!result.ok)alert(result.reason||"Could not save the change.");await refresh();}catch(e){alert("Tracker not reachable. Change was not saved.");}}
refresh();setInterval(refresh,15000);
</script></body></html>
"""
PAGE = PAGE.replace("+POLL_SECONDS+", str(POLL_SECONDS))


def main(open_browser=True):
    print("E1 Ink Tracker")
    print("Reading your printer's feed via eufy_ink …")
    # Bind before connecting so duplicate launches cannot start extra feeds.
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=start_feeds, daemon=True).start()
    if FEED.error:
        print("\n! " + FEED.error + "\n  (the dashboard will still open and show the problem)\n")
    url = "http://localhost:%d" % PORT
    print("Dashboard: " + url + "   (Ctrl-C to stop)")
    try:
        if open_browser:
            webbrowser.open(url)
    except Exception:
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        srv.server_close()
        for feed in list(FEEDS.values()):
            feed.stop()


if __name__ == "__main__":
    main()
