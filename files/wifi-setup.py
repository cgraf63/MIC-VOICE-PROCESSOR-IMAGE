#!/usr/bin/env python3
"""
MIC VOICE PROCESSOR - WLAN-Einrichtung (nur im fertigen Image)
Abgeleitet von der WLAN-Einrichtung des SHACK-SERVER-Images.

At boot: when the Pi has no network (no cable, no working Wi-Fi), it opens
the Wi-Fi "VOICEPROC-Setup". A phone that joins it gets a page (captive
portal) to choose the home Wi-Fi and enter the password. Then the hotspot
stops and the Pi joins that Wi-Fi.

The audio processing (voiceproc.service) is independent and keeps running
the whole time. While the hotspot is up, the voice processor itself is
reachable at http://10.42.0.1:8080/ (portable operation without Wi-Fi).

  - cable plugged in or Wi-Fi works  -> nothing happens, the script ends
  - Wi-Fi from the Raspberry Pi Imager -> is used, no hotspot
  - wrong password                    -> the hotspot comes back with a hint
  - saved Wi-Fi not reachable (router still starting after a power cut)
                                      -> waits 10 minutes before the hotspot
                                         opens, and keeps retrying the saved
                                         Wi-Fi while nobody uses the page

Runs as root (systemd: voiceproc-wifi-setup.service), needs NetworkManager.
Only the Python standard library.
"""

import html
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

IFACE = os.environ.get("VOICEPROC_WIFI_IFACE", "wlan0")
HOTSPOT_SSID = os.environ.get("VOICEPROC_HOTSPOT_SSID", "VOICEPROC-Setup")
HOTSPOT_CON = "voiceproc-setup-hotspot"
AP_IP = "10.42.0.1"
APP_PORT = os.environ.get("VOICEPROC_APP_PORT", "8080")
APP_HOST = os.environ.get("VOICEPROC_HOST", "voiceproc")

# seconds
WAIT_NO_PROFILE = 90        # first boot without any Wi-Fi: hotspot soon
WAIT_WITH_PROFILE = 180     # saved Wi-Fi: give the router time after a power cut
LOST_AFTER = 180            # Wi-Fi gone this long while running -> hotspot again
RETRY_IDLE = 300            # hotspot unused this long -> try the saved Wi-Fi again
RETRY_WAIT = 60

COUNTRIES = [
    ("CH", "Schweiz"), ("DE", "Deutschland"), ("AT", "Österreich"), ("LI", "Liechtenstein"),
    ("FR", "Frankreich"), ("IT", "Italien"), ("NL", "Niederlande"), ("BE", "Belgien"),
    ("LU", "Luxemburg"), ("GB", "Grossbritannien"), ("IE", "Irland"), ("ES", "Spanien"),
    ("PT", "Portugal"), ("DK", "Dänemark"), ("SE", "Schweden"), ("NO", "Norwegen"),
    ("FI", "Finnland"), ("PL", "Polen"), ("CZ", "Tschechien"), ("US", "USA"),
    ("CA", "Kanada"), ("AU", "Australien"), ("NZ", "Neuseeland"), ("JP", "Japan"),
]


BOOT_LOG = [d + "/voiceproc-log.txt" for d in ("/boot/firmware", "/boot")]
BOOT_LOG_MAX = 256 * 1024


def log(message):
    """Ins Journal und zusätzlich auf die Boot-Partition (am PC lesbar)."""
    print(message, flush=True)
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n"
    for path in BOOT_LOG:
        if not os.path.isdir(os.path.dirname(path)):
            continue
        try:
            if os.path.exists(path) and os.path.getsize(path) > BOOT_LOG_MAX:
                os.replace(path, path + ".old")
            with open(path, "a") as f:
                f.write(line)
        except OSError:
            pass
        break


def log_status(prefix=""):
    code, out, _ = nmcli("-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device")
    ip = run(["hostname", "-I"])[1] or "-"
    sig = run(["iw", "dev", IFACE, "link"])[1].replace("\n", " | ")[:200]
    log(f"{prefix}IP: {ip} | Geräte: {out.replace(chr(10), ' ; ')} | {sig}")


def run(args, timeout=60):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, "", str(error)


def nmcli(*args, timeout=60):
    return run(["nmcli", *args], timeout=timeout)


def split_terse(line):
    """nmcli -t: fields separated by ':', a ':' inside a field is '\\:'."""
    fields, current, escape = [], "", False
    for char in line:
        if escape:
            current += char
            escape = False
        elif char == "\\":
            escape = True
        elif char == ":":
            fields.append(current)
            current = ""
        else:
            current += char
    fields.append(current)
    return fields


# ------------------------------------------------------------------
# Network state
# ------------------------------------------------------------------

def has_wifi_device():
    code, out, _ = nmcli("-t", "-f", "DEVICE,TYPE", "device")
    return code == 0 and any(split_terse(l)[:2] == [IFACE, "wifi"] for l in out.splitlines())


def online():
    """An active Ethernet or Wi-Fi connection that is not our hotspot."""
    code, out, _ = nmcli("-t", "-f", "NAME,TYPE,STATE", "connection", "show", "--active")
    if code != 0:
        return False
    for line in out.splitlines():
        name, kind, state = (split_terse(line) + ["", "", ""])[:3]
        if name == HOTSPOT_CON:
            continue
        if kind in ("802-3-ethernet", "802-11-wireless") and state == "activated":
            return True
    return False


def saved_wifi_profiles():
    code, out, _ = nmcli("-t", "-f", "NAME,TYPE", "connection", "show")
    if code != 0:
        return []
    return [f[0] for f in map(split_terse, out.splitlines())
            if len(f) >= 2 and f[1] == "802-11-wireless" and f[0] != HOTSPOT_CON]


def wait_online(seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if online():
            return True
        time.sleep(5)
    return online()


def current_country():
    code, out, _ = run(["raspi-config", "nonint", "get_wifi_country"])
    return out.strip().upper() if code == 0 and len(out.strip()) == 2 else ""


def set_country(country):
    country = (country or "CH").upper()
    if run(["raspi-config", "nonint", "do_wifi_country", country])[0] != 0:
        run(["iw", "reg", "set", country])
    run(["rfkill", "unblock", "wifi"])
    nmcli("radio", "wifi", "on")


def scan():
    nmcli("device", "wifi", "rescan", "ifname", IFACE)
    time.sleep(4)
    code, out, _ = nmcli("-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                         "ifname", IFACE, "--rescan", "no")
    networks = {}
    if code == 0:
        for line in out.splitlines():
            ssid, signal, security = (split_terse(line) + ["", "0", ""])[:3]
            if not ssid or ssid == HOTSPOT_SSID:
                continue
            try:
                signal = int(signal)
            except ValueError:
                signal = 0
            if ssid not in networks or networks[ssid]["signal"] < signal:
                networks[ssid] = {"ssid": ssid, "signal": signal,
                                  "secure": security not in ("", "--")}
    return sorted(networks.values(), key=lambda n: -n["signal"])


# ------------------------------------------------------------------
# Hotspot
# ------------------------------------------------------------------

def start_hotspot():
    nmcli("connection", "delete", HOTSPOT_CON)
    code, _, err = nmcli(
        "connection", "add", "type", "wifi", "ifname", IFACE, "con-name", HOTSPOT_CON,
        "autoconnect", "no", "ssid", HOTSPOT_SSID,
        "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg",
        "ipv4.method", "shared", "ipv4.addresses", f"{AP_IP}/24",
        "ipv6.method", "disabled")
    if code != 0:
        raise RuntimeError(f"hotspot profile: {err}")
    code, _, err = nmcli("connection", "up", HOTSPOT_CON, timeout=60)
    if code != 0:
        raise RuntimeError(f"hotspot start: {err}")
    log(f"Hotspot '{HOTSPOT_SSID}' is up - http://{AP_IP}/")


def hotspot_has_clients():
    """A phone is connected to the hotspot (e.g. using the voice processor
    in the field) - then the hotspot must not go down for a retry."""
    code, out, _ = run(["iw", "dev", IFACE, "station", "dump"], timeout=10)
    return code == 0 and "Station" in out


def stop_hotspot():
    nmcli("connection", "down", HOTSPOT_CON)
    nmcli("connection", "delete", HOTSPOT_CON)


def join(ssid, password, hidden):
    """Join a Wi-Fi; on success the profile stays and retries forever."""
    nmcli("device", "wifi", "rescan", "ifname", IFACE)
    time.sleep(5)

    before = set(saved_wifi_profiles())
    args = ["--wait", "60", "device", "wifi", "connect", ssid, "ifname", IFACE]
    if password:
        args += ["password", password]
    if hidden:
        args += ["hidden", "yes"]
    code, out, err = nmcli(*args, timeout=90)
    log(f"nmcli connect: code {code} {out} {err}".strip())

    created = [p for p in saved_wifi_profiles() if p not in before]

    if not (code == 0 and wait_online(30)) and password:
        # WPA2/WPA3-Mischbetrieb: der WLAN-Chip von Zero 2 W / Pi 3 scheitert
        # oft an WPA3 (SAE) - zweiter Versuch fest mit WPA2-PSK
        for profile in created:
            nmcli("connection", "delete", profile)
        log("zweiter Versuch mit WPA2-PSK")
        con = f"wifi-{ssid}"[:60]
        nmcli("connection", "delete", con)
        add = ["connection", "add", "type", "wifi", "con-name", con, "ifname", IFACE, "ssid", ssid,
               "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password,
               "802-11-wireless.powersave", "2"]
        if hidden:
            add += ["802-11-wireless.hidden", "yes"]
        c2, o2, e2 = nmcli(*add)
        if c2 == 0:
            code, out, err = nmcli("--wait", "60", "connection", "up", con, timeout=90)
            log(f"nmcli up (WPA2): code {code} {out} {err}".strip())
        created = [p for p in saved_wifi_profiles() if p not in before]

    if code == 0 and wait_online(30):
        for profile in created or [ssid]:
            nmcli("connection", "modify", profile, "connection.autoconnect-retries", "0",
                  "802-11-wireless.powersave", "2")
        return True, ""

    for profile in created:
        nmcli("connection", "delete", profile)

    message = (err or out or "keine Verbindung").replace("Error: ", "")
    if "Secrets were required" in message or "802-1X" in message or "password" in message.lower():
        message = "falsches Passwort?"
    return False, message


# ------------------------------------------------------------------
# Web page
# ------------------------------------------------------------------

PAGE_STYLE = """
*{box-sizing:border-box}body{margin:0;font:16px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
background:#050904;color:#d9f6c6}main{max-width:480px;margin:0 auto;padding:20px 16px 40px}
h1{font-size:22px;margin:4px 0 2px;letter-spacing:.12em;color:#a6ff2e}p.sub{margin:0 0 18px;color:#6c8c5e}
.err{background:#4a1d1d;border:1px solid #a33;padding:10px 12px;border-radius:8px;margin:0 0 16px}
.net{display:flex;align-items:center;gap:10px;padding:12px;border:1px solid #2a4521;border-radius:8px;
margin:0 0 8px;background:#0e180c}.net input{width:20px;height:20px;accent-color:#a6ff2e}.net span{flex:1;overflow-wrap:anywhere}
.net small{color:#6c8c5e}label.f{display:block;margin:16px 0 6px;color:#6c8c5e;font-size:14px}
input[type=text],input[type=password],select{width:100%;padding:12px;font-size:16px;border-radius:8px;
border:1px solid #2a4521;background:#0a1209;color:#d9f6c6}button{width:100%;margin-top:20px;padding:14px;
font-size:17px;font-weight:600;border:0;border-radius:8px;background:#a6ff2e;color:#071003}
.note{margin-top:18px;color:#6c8c5e;font-size:14px}a{color:#a6ff2e}
.direct{display:block;margin-top:22px;padding:12px;border:1px dashed #2a4521;border-radius:8px;text-align:center}
"""


def page(title, body):
    return (f"<!doctype html><html lang=de><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><style>{PAGE_STYLE}</style></head>"
            f"<body><main>{body}</main></body></html>").encode()


def form_page(networks, error, country):
    esc = html.escape
    items = []
    for index, net in enumerate(networks):
        lock = " 🔒" if net["secure"] else ""
        items.append(
            f"<label class=net><input type=radio name=ssid value=\"{esc(net['ssid'])}\""
            f"{' checked' if index == 0 else ''}><span>{esc(net['ssid'])}{lock}</span>"
            f"<small>{net['signal']}%</small></label>")
    items.append("<label class=net><input type=radio name=ssid value=\"\""
                 f"{'' if networks else ' checked'}><span>Anderes / verstecktes Netz:</span></label>"
                 "<input type=text name=other placeholder='Netzwerkname (SSID)' autocapitalize=off>")
    options = "".join(
        f"<option value={code}{' selected' if code == country else ''}>{esc(name)} ({code})</option>"
        for code, name in COUNTRIES)
    if country and country not in dict(COUNTRIES):
        options += f"<option value={esc(country)} selected>{esc(country)}</option>"
    body = (
        "<h1>VOICE PROC</h1><p class=sub>Mit deinem WLAN verbinden</p>"
        + (f"<div class=err>Letzter Versuch fehlgeschlagen: {esc(error)}</div>" if error else "")
        + "<form method=post action=/connect>"
        + "".join(items)
        + "<label class=f for=pw>Passwort</label>"
          "<input type=password id=pw name=password autocomplete=off>"
          "<label class=f for=cc>Land (WLAN-Kanäle)</label>"
          f"<select id=cc name=country>{options}</select>"
          "<button type=submit>Verbinden</button></form>"
          f"<a class=direct href='http://{AP_IP}:{APP_PORT}/'>Ohne WLAN weiter: Voice-Prozessor direkt öffnen</a>"
          "<p class=note>Mit Netzwerkkabel ist dieser Schritt nicht nötig. Die Audio-Verarbeitung "
          "läuft auch ohne WLAN.</p>")
    return page("VOICE PROC WLAN", body)


def connecting_page(ssid):
    esc = html.escape
    body = (
        "<h1>Verbinde …</h1>"
        f"<p>Der Voice-Prozessor verbindet sich jetzt mit <b>{esc(ssid)}</b>. Das WLAN "
        f"<b>{esc(HOTSPOT_SSID)}</b> verschwindet.</p>"
        "<p>Verbinde dein Handy wieder mit deinem WLAN und öffne in etwa einer Minute:</p>"
        f"<p><a href='http://{APP_HOST}.local:{APP_PORT}/'>http://{APP_HOST}.local:{APP_PORT}/</a></p>"
        "<p class=note>Öffnet sich die Adresse nicht (manche Android-Handys), such im Router die "
        f"IP-Adresse von \"{APP_HOST}\" und öffne http://&lt;IP&gt;:{APP_PORT}/."
        f"<br><br>Erscheint <b>{esc(HOTSPOT_SSID)}</b> wieder, hat die Verbindung nicht "
        "geklappt (falsches Passwort?). Dann erneut verbinden und nochmals versuchen.</p>")
    return page("Verbinde", body)


class Portal:

    def __init__(self, networks, error, country):
        self.networks = networks
        self.error = error
        self.country = country or "CH"
        self.requests = queue.Queue()
        self.last_activity = time.time()
        portal = self

        class Handler(BaseHTTPRequestHandler):

            def log_message(self, *args):
                pass

            def send(self, status, body=b"", headers=None):
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                portal.last_activity = time.time()
                host = (self.headers.get("Host") or "").split(":")[0]
                # every other address (captive portal checks of the phones) -> our page
                if host != AP_IP or self.path not in ("/", "/index.html"):
                    return self.send(302, b"", {"Location": f"http://{AP_IP}/"})
                self.send(200, form_page(portal.networks, portal.error, portal.country),
                          {"Content-Type": "text/html; charset=utf-8"})

            def do_POST(self):
                portal.last_activity = time.time()
                if self.path != "/connect":
                    return self.send(302, b"", {"Location": f"http://{AP_IP}/"})
                length = min(int(self.headers.get("Content-Length") or 0), 4096)
                form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
                value = lambda key: (form.get(key) or [""])[0]
                other = value("other").strip()
                ssid = value("ssid") or other
                if not ssid or len(ssid.encode()) > 32:
                    portal.error = "bitte ein Netz wählen"
                    return self.send(302, b"", {"Location": f"http://{AP_IP}/"})
                password = value("password")
                if password and not 8 <= len(password) <= 63:
                    portal.error = "ein WLAN-Passwort hat 8 bis 63 Zeichen"
                    return self.send(302, b"", {"Location": f"http://{AP_IP}/"})
                country = value("country").strip().upper()[:2] or portal.country
                self.send(200, connecting_page(ssid), {"Content-Type": "text/html; charset=utf-8"})
                portal.requests.put({
                    "ssid": ssid, "password": password, "country": country,
                    "hidden": not value("ssid") and bool(other)})

        # all addresses: the page is up BEFORE the hotspot (and its address
        # 10.42.0.1) exists - binding to 10.42.0.1 right after "nmcli up"
        # failed on a slow Pi Zero 2 W (address not there yet): the first
        # phone / PC got an empty page (msftconnecttest.com/redirect) and
        # the service restarted 30 s later
        self.server = ThreadingHTTPServer(("0.0.0.0", 80), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

def watch():
    """Läuft, solange das Netz da ist. Kehrt zurück, wenn es LOST_AFTER
    Sekunden lang weg war - dann öffnet main() den Hotspot wieder."""
    log_status("online - ")
    gone_since = None
    last_status = time.time()
    while True:
        time.sleep(15)
        if online():
            gone_since = None
            if time.time() - last_status > 3600:
                log_status("online - ")
                last_status = time.time()
            continue
        if gone_since is None:
            gone_since = time.time()
            log_status("Netz weg - ")
        elif time.time() - gone_since > LOST_AFTER:
            log("Netz seit 3 Minuten weg - Hotspot wieder an")
            return


def main():

    if not has_wifi_device():
        log(f"No Wi-Fi device {IFACE} - nothing to do")
        return 0

    log(f"Start (Image {read_image_version()})")
    profiles = saved_wifi_profiles()
    wait = WAIT_WITH_PROFILE if profiles else WAIT_NO_PROFILE
    log(f"Waiting up to {wait} s for a network (saved Wi-Fi: {', '.join(profiles) or 'none'}) ...")

    if wait_online(wait):
        log("Network is up - no hotspot needed")
        watch()
    else:
        log_status("kein Netz - ")

    while True:
        hotspot_loop()
        watch()


def read_image_version():
    try:
        with open("/etc/voiceproc-image") as f:
            for line in f:
                if line.startswith("VOICEPROC_IMAGE_VERSION="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return "?"


def hotspot_loop():
    """Hotspot + Einrichtungsseite, bis das Netz da ist."""
    error = ""
    country = current_country() or "CH"

    while True:

        set_country(country)
        networks = scan()

        # the page first, then the hotspot: the first request of a phone /
        # PC (captive portal check) must already find it
        portal = None
        for attempt in range(10):
            try:
                portal = Portal(networks, error, country)
                break
            except OSError as failure:
                log(f"web page on port 80: {failure} - retrying")
                time.sleep(1)
        if portal is None:
            raise RuntimeError("web page on port 80 could not start")

        try:
            start_hotspot()
        except Exception:
            portal.close()
            raise

        request = None
        while request is None:
            try:
                request = portal.requests.get(timeout=10)
            except queue.Empty:
                pass
            if request is None and online():
                log("Network came up (cable?) - hotspot stops")
                portal.close()
                stop_hotspot()
                return
            if request is None and hotspot_has_clients():
                portal.last_activity = time.time()
            if (request is None and saved_wifi_profiles()
                    and time.time() - portal.last_activity > RETRY_IDLE):
                break

        time.sleep(3)  # let the answer reach the phone
        portal.close()
        stop_hotspot()

        if request is None:
            log("Hotspot unused - trying the saved Wi-Fi again")
            if wait_online(RETRY_WAIT):
                log("Network is up")
                return
            continue

        country = request["country"]
        set_country(country)
        log(f"Joining '{request['ssid']}' ...")
        ok, message = join(request["ssid"], request["password"], request["hidden"])

        if ok:
            log(f"Connected to '{request['ssid']}'")
            return

        error = f"{request['ssid']}: {message}"
        log(f"Failed: {error}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as failure:  # systemd restarts the service
        log(f"Error: {failure}")
        sys.exit(1)
