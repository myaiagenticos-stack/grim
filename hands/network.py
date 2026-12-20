"""Grim network hands 📶🌐 Wi-Fi, DNS, firewall, VPN, diagnostics.

One entry point: action(action, target="", text="") -> str.
Contract (same as hands/system_api.py):
- ACTIONS / READ_ONLY / CONFIRM_ACTIONS / needs_confirm(action).
  CONFIRM = dns_set, firewall_allow, firewall_deny, vpn_up,
  proxy_set; Grim's single permission gate must confirm first.
- Absent tool: read-only -> "SKIP: ... not available ...",
  mutating -> "ERROR: ... not available ...". Never fake success;
  mutations are read back and verified where feasible.
- Every command is an argv list, no shell. Hosts / SSIDs / ports /
  IPs / interface / connection names are validated by strict regex
  (and ipaddress) BEFORE any command runs; injection is rejected.
- Wi-Fi password (text of wifi_connect) is NEVER logged, echoed, or
  stored: it only rides in the nmcli argv, and every output string
  is scrubbed of it before returning. Empty text = use the saved
  NetworkManager profile (`nmcli connection up id <ssid>`).
- Firewall goes ONLY through the root-owned grim-helper
  (`sudo -n /usr/local/bin/grim-helper ufw-status|ufw-allow|
  ufw-deny ...`). If the helper is absent / has no such verb, the
  result is an exact honest ERROR with the manual `sudo ufw ...`
  command -- Grim never types a sudo password.
- Output capped at 1200 chars. _runner(cmd, timeout) ->
  (rc, out, err) is patchable for tests.
"""
import ipaddress
import json
import os
import re
import subprocess

ACTIONS = (
    "net_status", "wifi_scan", "wifi_list", "wifi_connect",
    "wifi_disconnect", "ethernet_status", "ip_info", "dns_info",
    "dns_set", "route_info", "firewall_status", "firewall_allow",
    "firewall_deny", "vpn_list", "vpn_up", "vpn_down", "proxy_info",
    "proxy_set", "ping", "traceroute", "dns_lookup",
    "bandwidth_info", "interfaces", "ports_list", "ssh_status",
    "mac_info", "hotspot_status",
    "dns", "ip_addresses", "ip_routes",
)

READ_ONLY = frozenset({
    "net_status", "wifi_scan", "wifi_list", "ethernet_status",
    "ip_info", "dns_info", "route_info", "firewall_status",
    "vpn_list", "proxy_info", "ping", "traceroute", "dns_lookup",
    "bandwidth_info", "interfaces", "ports_list", "ssh_status",
    "mac_info", "hotspot_status", "dns", "ip_addresses",
    "ip_routes",
})

CONFIRM_ACTIONS = frozenset({
    "dns_set", "firewall_allow", "firewall_deny", "vpn_up",
    "proxy_set",
})

HELPER_PATH = "/usr/local/bin/grim-helper"
_MAX_LEN = 1200
_MAX_ITEMS = 20


_ALIASES = {
    "status": "net_status", "network_status": "net_status",
    "wifi": "wifi_scan", "scan_wifi": "wifi_scan",
    "saved_wifi": "wifi_list", "connect_wifi": "wifi_connect",
    "disconnect_wifi": "wifi_disconnect",
    "ethernet": "ethernet_status", "ip": "ip_info",
    "my_ip": "ip_info", "addresses": "ip_addresses",
    "dns": "dns_info", "set_dns": "dns_set",
    "routes": "route_info", "gateway": "route_info",
    "firewall": "firewall_status", "vpn": "vpn_list",
    "proxy": "proxy_info", "ports": "ports_list",
    "open_ports": "ports_list", "interfaces": "interfaces",
    "mac": "mac_info", "hotspot": "hotspot_status",
    "lookup": "dns_lookup", "bandwidth": "bandwidth_info",
    "ssh": "ssh_status",
}


def _canon(action) -> str:
    a = str(action or "").strip().lower().replace("-", "_") \
        .replace(" ", "_")
    return _ALIASES.get(a, a)


def needs_confirm(action) -> bool:
    """True if the caller must get user confirmation first."""
    return _canon(action) in CONFIRM_ACTIONS


# --- injectable runner -------------------------------------------------
def _default_runner(cmd, timeout):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"
    except OSError as e:
        return 126, "", f"{cmd[0]}: {e}"
    return r.returncode, r.stdout or "", r.stderr or ""


_runner = _default_runner  # patchable in tests


def _run(cmd, timeout=15):
    rc, out, err = _runner(list(cmd), timeout)
    return int(rc), out or "", err or ""


# --- helpers -----------------------------------------------------------
def _cap(s, limit=_MAX_LEN):
    s = (s or "").strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


_ABSENT = re.compile(
    r"command not found|no such file or directory|"
    r"failed to connect|connection refused|"
    r"networkmanager is not running|no such interface|"
    r"unknown interface|not supported|"
    r"error: (?:no|unknown) (?:wi-fi|wifi) device",
    re.I)


def _is_absent(rc, out, err):
    return rc == 127 or bool(_ABSENT.search(f"{out}\n{err}"))


def _fail(label, rc, out, err, read_only):
    detail = _cap((err or out or "").strip().splitlines()[0]
                  if (err or out or "").strip() else f"exit {rc}", 300)
    if _is_absent(rc, out, err):
        if read_only:
            return f"SKIP: {label} not available on this system ({detail})"
        return f"ERROR: {label} not available on this system ({detail})"
    return f"ERROR: {label} failed (exit {rc}): {detail}"


def _items(lines, total=None):
    lines = list(lines)
    total = len(lines) if total is None else total
    body = "\n".join(lines[:_MAX_ITEMS])
    if total > _MAX_ITEMS:
        body += f"\n… and {total - _MAX_ITEMS} more"
    return body


def _bad(kind, target):
    return f"ERROR: invalid {kind} target {target!r} (rejected, nothing run)"


def _terse(line):
    """Split nmcli -t output on unescaped ':' (\\: and \\\\ escapes)."""
    fields, cur, i = [], "", 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur += line[i + 1]
            i += 2
        elif c == ":":
            fields.append(cur)
            cur = ""
            i += 1
        else:
            cur += c
            i += 1
    fields.append(cur)
    return fields


def _human_bytes(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


# --- target validation -------------------------------------------------
_HOST = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*")
_IFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,15}")
# SSID / connection name: printable, no shell/option tricks, no
# leading '-' (would parse as an nmcli option), max 32 for SSID.
_SSID = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-+@!#%()'&]{0,31}")
_CONN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-+@!#%()'&]{0,63}")
_SERVICE = re.compile(r"[a-z][a-z0-9\-]{1,30}")


def _host(target):
    t = str(target or "").strip()
    if not t or len(t) > 253 or not _HOST.fullmatch(t):
        return None
    try:  # reject malformed dotted-quads like 999.1.1.1
        if re.fullmatch(r"[0-9.]+", t):
            ipaddress.ip_address(t)
    except ValueError:
        return None
    return t


def _iface(target):
    t = str(target or "").strip()
    return t if _IFACE.fullmatch(t) else None


def _ip_list(text):
    """'1.1.1.1, 8.8.8.8' -> ['1.1.1.1','8.8.8.8'] or None."""
    parts = [p for p in re.split(r"[,\s]+", str(text or "").strip()) if p]
    if not parts or len(parts) > 4:
        return None
    for p in parts:
        try:
            ipaddress.ip_address(p)
        except ValueError:
            return None
    return parts


# --- status / devices --------------------------------------------------
def _devices():
    """(rc, [(device,type,state,connection)], err) via nmcli."""
    rc, out, err = _run(["nmcli", "-t", "-f",
                         "DEVICE,TYPE,STATE,CONNECTION",
                         "device", "status"], timeout=30)
    rows = []
    for line in out.splitlines():
        f = _terse(line)
        if len(f) >= 4:
            rows.append(tuple(f[:4]))
    if rc == 0 and rows:
        return rc, rows, err
    # Structured fallback: ip -brief link (nmcli absent/down).
    rc2, out2, err2 = _run(["ip", "-brief", "link", "show"],
                           timeout=15)
    if rc2 == 0:
        rows2 = []
        for line in out2.splitlines():
            f = line.split()
            if len(f) < 2 or f[0] == "lo":
                continue
            name = f[0].split("@")[0]
            typ = ("wifi" if re.match(r"(wl|wlan)", name)
                   else "ethernet" if re.match(r"(en|eth)", name)
                   else "unknown")
            state = ("connected" if f[1].upper() == "UP"
                     else "disconnected")
            rows2.append((name, typ, state, "--"))
        if rows2:
            return 0, rows2, ""
    return rc, rows, err


# --- structured IP / route / DNS parsing (live fix 2026-12-19) --
# NET-01/04/05/06 return dict-like key=value text and fall back
# nmcli -> ip -> resolvectl/resolv.conf. The journal is NEVER a
# substitute for network state; an absent tool is an exact SKIP.
def parse_ip_addr_json(out):
    """`ip -j addr` JSON -> [{interface,state,ipv4:[],ipv6:[]}],
    loopback excluded. None if not JSON."""
    try:
        data = json.loads(out or "")
    except (ValueError, TypeError):
        return None
    if not isinstance(data, list):
        return None
    rows = []
    for dev in data:
        if not isinstance(dev, dict):
            continue
        name = str(dev.get("ifname") or "")
        if not name or name == "lo":
            continue
        row = {"interface": name,
               "state": str(dev.get("operstate") or "UNKNOWN"),
               "ipv4": [], "ipv6": []}
        for a in dev.get("addr_info") or ():
            if not isinstance(a, dict) or not a.get("local"):
                continue
            cidr = f"{a['local']}/{a.get('prefixlen', '')}".rstrip("/")
            fam = "ipv6" if a.get("family") == "inet6" else "ipv4"
            row[fam].append(cidr)
        rows.append(row)
    return rows


def parse_ip_addr_brief(out):
    """`ip -brief address` text -> same shape as the JSON parser."""
    rows = []
    for line in (out or "").splitlines():
        f = line.split()
        if len(f) < 2 or f[0] == "lo":
            continue
        row = {"interface": f[0], "state": f[1], "ipv4": [],
               "ipv6": []}
        for addr in f[2:]:
            fam = "ipv6" if ":" in addr.split("/")[0] else "ipv4"
            row[fam].append(addr)
        rows.append(row)
    return rows


def parse_ip_route_json(out):
    """`ip -j route` JSON -> [{dst,gateway,dev,prefsrc,metric}].
    None if not JSON."""
    try:
        data = json.loads(out or "")
    except (ValueError, TypeError):
        return None
    if not isinstance(data, list):
        return None
    rows = []
    for r in data:
        if not isinstance(r, dict):
            continue
        rows.append({"dst": str(r.get("dst") or ""),
                     "gateway": str(r.get("gateway") or ""),
                     "dev": str(r.get("dev") or ""),
                     "prefsrc": str(r.get("prefsrc") or ""),
                     "metric": r.get("metric")})
    return rows


def parse_ip_route_text(out):
    """`ip route show` text -> same shape as the JSON parser."""
    rows = []
    for line in (out or "").splitlines():
        f = line.split()
        if not f:
            continue
        row = {"dst": f[0], "gateway": "", "dev": "",
               "prefsrc": "", "metric": None}
        for key, field in (("via", "gateway"), ("dev", "dev"),
                           ("src", "prefsrc")):
            if key in f and f.index(key) + 1 < len(f):
                row[field] = f[f.index(key) + 1]
        if "metric" in f and f.index("metric") + 1 < len(f) \
                and f[f.index("metric") + 1].isdigit():
            row["metric"] = int(f[f.index("metric") + 1])
        rows.append(row)
    return rows


def _ip_addresses_data():
    """(rows, source, fail_tuple) via ip -j addr, text fallback."""
    rc, out, err = _run(["ip", "-j", "addr"], timeout=15)
    if rc == 0:
        rows = parse_ip_addr_json(out)
        if rows is not None:
            return rows, "ip -j addr", None
    rc2, out2, err2 = _run(["ip", "-brief", "address"], timeout=15)
    if rc2 == 0:
        return parse_ip_addr_brief(out2), "ip -brief address", None
    # Prefer the plain-ip failure: it names the exact absent tool.
    return [], "", (rc2, out2, err2)


def _ip_routes_data():
    """(rows, source, fail_tuple) via ip -j route, text fallback."""
    rc, out, err = _run(["ip", "-j", "route"], timeout=15)
    if rc == 0:
        rows = parse_ip_route_json(out)
        if rows is not None:
            return rows, "ip -j route", None
    rc2, out2, err2 = _run(["ip", "route", "show"], timeout=15)
    if rc2 == 0:
        return parse_ip_route_text(out2), "ip route show", None
    return [], "", (rc2, out2, err2)


def _default_route(rows):
    defaults = [r for r in rows if r.get("dst") == "default"]
    if not defaults:
        return None
    return min(defaults,
               key=lambda r: r["metric"] if isinstance(
                   r.get("metric"), int) else 10 ** 9)


def _net_status():
    rc, out, err = _run(["nmcli", "-t", "-f", "STATE,CONNECTIVITY",
                         "general", "status"], timeout=30)
    lines = []
    if rc == 0:
        f = _terse(out.strip().splitlines()[0]) if out.strip() else []
        head = (f"🌐 Network: {f[0]} (connectivity: {f[1]})"
                if len(f) >= 2 else "🌐 Network status:")
        lines.append(head)
        if len(f) >= 2:
            lines.append(f"state={f[0]} connectivity={f[1]}")
        _rc2, rows, _ = _devices()
        active = [f"{d} ({t}) connected to {c}"
                  for d, t, s, c in rows
                  if s.startswith("connected")]
        lines += active or ["— no active connection."]
    # Structured facts with nmcli -> ip -> resolvectl fallback;
    # appended when available, and the whole answer when nmcli
    # itself is absent (never a journal substitute).
    addrs, _src, addr_fail = _ip_addresses_data()
    routes, _rsrc, _route_fail = _ip_routes_data()
    default = _default_route(routes)
    servers, dns_source, _search = _dns_data()
    up = [r for r in addrs if r["ipv4"] or r["ipv6"]]
    for r in up[:6]:
        lines.append(
            f"interface={r['interface']} state={r['state']} "
            f"ipv4={','.join(r['ipv4']) or 'none'} "
            f"ipv6={','.join(r['ipv6']) or 'none'}")
    if default:
        lines.append(f"gateway={default['gateway'] or 'none'} "
                     f"dev={default['dev'] or 'unknown'} "
                     f"prefsrc={default['prefsrc'] or 'unknown'}")
    if servers:
        lines.append(f"dns={','.join(servers)} "
                     f"dns_source={dns_source}")
    lines.append("public_ip=unknown (not fetched)")
    if rc != 0:
        if not up and not default and not servers:
            if addr_fail is not None:
                return _fail("network status (nmcli/ip)",
                             *addr_fail, True)
            return _fail("network status (nmcli)", rc, out, err,
                         True)
        lines.insert(0, "🌐 Network status (nmcli unavailable; "
                        "structured ip/resolvectl data):")
    return _cap("\n".join(lines))


def _wifi_scan():
    rc, out, err = _run(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY",
                         "device", "wifi", "list", "--rescan", "yes"],
                        timeout=45)
    if rc != 0:
        # Fallbacks: cached nmcli list, then iw scan (structured).
        rc_c, out_c, _e = _run(
            ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY",
             "device", "wifi", "list"], timeout=30)
        if rc_c == 0 and out_c.strip():
            rc, out, err = rc_c, out_c, ""
        else:
            iw = _wifi_scan_iw()
            if iw:
                return iw
            if re.search(r"no wi-?fi device|wifi.*disabled|radio.*off",
                         f"{out}{err}", re.I):
                return ("SKIP: Wi-Fi scan not available on this "
                        "system (no Wi-Fi device, or radio is off; "
                        "tried nmcli rescan/cache + iw scan)")
            return _fail("Wi-Fi scan (nmcli/iw)", rc, out, err, True)
    best = {}
    for line in out.splitlines():
        f = _terse(line)
        if len(f) < 3 or not f[0]:
            continue  # hidden SSID
        try:
            signal = int(f[1])
        except ValueError:
            signal = 0
        if f[0] not in best or signal > best[f[0]][0]:
            best[f[0]] = (signal, f[2] or "open")
    if not best:
        return "📶 Wi-Fi scan: no networks found."
    rows = [f"{ssid} — signal {sig}%, {sec} "
            f"(signal={sig} security={sec})"
            for ssid, (sig, sec) in
            sorted(best.items(), key=lambda kv: -kv[1][0])]
    return _cap(f"📶 Wi-Fi networks ({len(rows)}):\n" + _items(rows))


def _wifi_scan_iw():
    """iw dev <wl*> scan -> structured rows, or None."""
    rc, out, _ = _run(["iw", "dev"], timeout=15)
    ifaces = re.findall(r"Interface\s+(\S+)", out or "") \
        if rc == 0 else []
    if not ifaces:
        _rc, rows, _e = _devices()
        ifaces = [d for d, t, _s, _c in rows if t == "wifi"]
    for iface in ifaces[:2]:
        if not _iface(iface):
            continue
        rc, out, _ = _run(["iw", "dev", iface, "scan"],
                          timeout=45)
        if rc != 0 or not out.strip():
            continue
        found, sig = {}, None
        for line in out.splitlines():
            m = re.search(r"signal:\s*(-[\d.]+) dBm", line)
            if m:
                sig = max(0, min(100, int(2 * (float(m.group(1))
                                                + 100))))
            m = re.search(r"^\s*SSID:\s*(.+)$", line)
            if m and m.group(1).strip():
                ssid = m.group(1).strip()
                if ssid not in found or (sig or 0) > found[ssid]:
                    found[ssid] = sig or 0
        if found:
            rows = [f"{ssid} — signal {v}% "
                    f"(signal={v} source=iw)"
                    for ssid, v in sorted(found.items(),
                                          key=lambda kv: -kv[1])]
            return _cap(f"📶 Wi-Fi networks ({len(rows)}, via iw "
                        f"scan on {iface}):\n" + _items(rows))
    return None


def _saved_connections():
    """(rc, [(name,type)], err)"""
    rc, out, err = _run(["nmcli", "-t", "-f", "NAME,TYPE",
                         "connection", "show"], timeout=30)
    rows = []
    for line in out.splitlines():
        f = _terse(line)
        if len(f) >= 2:
            rows.append((f[0], f[1]))
    return rc, rows, err


def _wifi_list():
    rc, rows, err = _saved_connections()
    if rc != 0:
        return _fail("saved Wi-Fi profiles (nmcli)", rc, out="", err=err,
                     read_only=True)
    wifi = [n for n, t in rows if t == "802-11-wireless"]
    if not wifi:
        return "📶 Saved Wi-Fi profiles: none."
    return _cap(f"📶 Saved Wi-Fi profiles ({len(wifi)}):\n"
                + _items(wifi))


def _active_connections():
    rc, out, _ = _run(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE",
                       "connection", "show", "--active"], timeout=30)
    rows = []
    if rc == 0:
        for line in out.splitlines():
            f = _terse(line)
            if len(f) >= 3:
                rows.append(tuple(f[:3]))
    return rows


def _wifi_connect(target, text):
    ssid = str(target or "").strip()
    if not _SSID.fullmatch(ssid):
        return _bad("Wi-Fi SSID", target)
    password = str(text or "")
    if password and (len(password) > 63
                     or re.search(r"[\x00-\x1f\x7f]", password)):
        # Never echo the password, even in an error about it.
        return ("ERROR: invalid Wi-Fi password (rejected, nothing "
                "run; passwords are never echoed)")
    if password:
        cmd = ["nmcli", "--wait", "45", "device", "wifi", "connect",
               ssid, "password", password]
    else:
        # Saved profile only; no password handled at all.
        cmd = ["nmcli", "--wait", "45", "connection", "up", "id", ssid]
    rc, out, err = _run(cmd, timeout=60)
    if rc != 0:
        # Structured fallback form: saved-profile connect <-> up.
        alt = (["nmcli", "--wait", "45", "connection", "up", "id",
                ssid] if password else
               ["nmcli", "--wait", "45", "device", "wifi",
                "connect", ssid])
        if alt != cmd:
            rc2, out2, err2 = _run(alt, timeout=60)
            if rc2 == 0:
                rc, out, err = rc2, out2, err2
    # Scrub: nmcli errors must never leak the password back.
    if password:
        out, err = out.replace(password, "***"), err.replace(password, "***")
    if rc != 0:
        if not password and re.search(r"unknown connection|no such|"
                                      r"not found", f"{out}{err}", re.I):
            return (f"ERROR: no saved Wi-Fi profile for {ssid!r}; "
                    "provide the password once to connect and save it")
        if re.search(r"secrets were required|password|802-1x|"
                     r"authentication", f"{out}{err}", re.I) and password:
            return (f"ERROR: Wi-Fi connect to {ssid!r} failed — "
                    "wrong password or authentication rejected "
                    "(password not echoed)")
        return _fail(f"Wi-Fi connect to {ssid!r}", rc, out, err, False)
    active = [n for n, t, d in _active_connections()
              if t == "802-11-wireless"]
    if ssid in active:
        return f"📶 Connected to Wi-Fi {ssid!r} (verified: active)."
    return (f"📶 Wi-Fi connect to {ssid!r} reported success but it "
            "is not in the active list yet — check net_status.")


def _wifi_disconnect(target):
    iface = str(target or "").strip()
    if iface and not _iface(iface):
        return _bad("interface name", target)
    if not iface:
        rc, rows, err = _devices()
        if rc != 0:
            return _fail("Wi-Fi disconnect (nmcli)", rc, "", err, False)
        wifi = [d for d, t, s, c in rows
                if t == "wifi" and s.startswith("connected")]
        if not wifi:
            return "📶 Wi-Fi: not connected; nothing to disconnect."
        iface = wifi[0]
    rc, out, err = _run(["nmcli", "device", "disconnect", iface],
                        timeout=30)
    if rc != 0:
        rc2, out2, err2 = _run(["ip", "link", "set", iface, "down"],
                               timeout=15)
        if rc2 != 0:
            return _fail(f"Wi-Fi disconnect {iface} (nmcli/ip)",
                         rc, out, err, False)
        rc, out, err = rc2, out2, err2
    rc2, rows, _ = _devices()  # verify
    state = next((s for d, t, s, c in rows if d == iface), "")
    if state.startswith("connected"):
        return f"ERROR: disconnect {iface} did not stick — still {state}"
    return (f"📶 Wi-Fi disconnected ({iface}"
            + (f", verified: {state}" if state else "") + ").")


def _ethernet_status():
    rc, rows, err = _devices()
    if rc != 0:
        return _fail("ethernet status (nmcli)", rc, "", err, True)
    eth = [f"{d} — {s}" + (f" ({c})" if c and c != "--" else "")
           for d, t, s, c in rows if t == "ethernet"]
    if not eth:
        return "🔌 Ethernet: no ethernet device reported."
    return _cap("🔌 Ethernet:\n" + _items(eth))


# --- IP / DNS / routes -------------------------------------------------
def _ip_info():
    rows, source, fail = _ip_addresses_data()
    if fail is not None:
        # Fallbacks: nmcli device show, then hostname -I.
        rc, out, _ = _run(["nmcli", "-t", "-f",
                           "GENERAL.DEVICE,IP4.ADDRESS,IP4.GATEWAY,"
                           "IP6.ADDRESS", "device", "show"],
                          timeout=30)
        lines = []
        if rc == 0:
            for line in out.splitlines():
                if ":" in line and any(k in line for k in
                                       ("IP4.ADDRESS", "IP4.GATEWAY",
                                        "IP6.ADDRESS",
                                        "GENERAL.DEVICE")):
                    lines.append(line.strip())
        if lines:
            return _cap("🌐 IP addresses (source: nmcli device "
                        "show):\n" + _items(lines)
                        + "\npublic_ip=unknown (not fetched)")
        rc, out, _ = _run(["hostname", "-I"], timeout=15)
        if rc == 0 and out.strip():
            addrs = out.split()
            return _cap("🌐 IP addresses (source: hostname -I): "
                        + ", ".join(addrs)
                        + f"\nipv4={','.join(a for a in addrs if ':' not in a) or 'none'}"
                        + "\npublic_ip=unknown (not fetched)")
        return _fail("IP info (ip/nmcli/hostname)", *fail, True)
    if not rows:
        return "🌐 IP: no non-loopback interfaces reported."
    routes, _rs, _rf = _ip_routes_data()
    default = _default_route(routes)
    lines = [f"🌐 IP addresses (source: {source}):"]
    for r in rows:
        lines.append(
            f"interface={r['interface']} state={r['state']} "
            f"ipv4={','.join(r['ipv4']) or 'none'} "
            f"ipv6={','.join(r['ipv6']) or 'none'}")
    if default:
        lines.append(f"gateway={default['gateway'] or 'none'} "
                     f"dev={default['dev'] or 'unknown'}")
    lines.append("public_ip=unknown (not fetched)")
    return _cap("\n".join(lines))


def parse_resolvectl_status(out):
    """resolvectl status -> (servers, search_domains, interfaces)."""
    servers, search, ifaces = [], [], []
    for m in re.finditer(r"Link \d+ \(([^)]+)\)", out or ""):
        if m.group(1) not in ifaces:
            ifaces.append(m.group(1))
    for m in re.finditer(r"(?:Current )?DNS Servers?:\s*(.+)",
                         out or ""):
        for tok in m.group(1).split():
            try:
                ipaddress.ip_address(tok)
                if tok not in servers:
                    servers.append(tok)
            except ValueError:
                pass
    for m in re.finditer(r"DNS Domain:\s*(.+)", out or ""):
        for tok in m.group(1).split():
            if tok not in search and tok != "~.":
                search.append(tok)
    return servers, search, ifaces


def parse_resolv_conf(out):
    """resolv.conf text -> (servers, search_domains)."""
    servers = []
    for tok in re.findall(r"^nameserver\s+(\S+)", out or "", re.M):
        try:
            ipaddress.ip_address(tok)
            if tok not in servers:
                servers.append(tok)
        except ValueError:
            pass
    search = []
    for m in re.finditer(r"^(?:search|domain)\s+(.+)$", out or "",
                         re.M):
        for tok in m.group(1).split():
            if tok not in search:
                search.append(tok)
    return servers, search


def _dns_data():
    """(servers, source, search_domains): resolvectl structured
    first, /etc/resolv.conf fallback. Never the journal."""
    rc, out, _ = _run(["resolvectl", "status"], timeout=30)
    if rc == 0 and out.strip():
        servers, search, _ifaces = parse_resolvectl_status(out)
        if servers:
            return servers, "resolvectl", search
    rc, out, _ = _run(["nmcli", "-t", "-f", "IP4.DNS,IP6.DNS",
                       "device", "show"], timeout=30)
    if rc == 0:
        servers = []
        for tok in re.findall(r"IP[46]\.DNS\[\d+\]:([0-9a-fA-F.:]+)",
                              out or ""):
            try:
                ipaddress.ip_address(tok)
            except ValueError:
                continue
            if tok not in servers:
                servers.append(tok)
        if servers:
            return servers, "nmcli", []
    rc, out, _ = _run(["cat", "/etc/resolv.conf"], timeout=15)
    if rc == 0:
        servers, search = parse_resolv_conf(out)
        if servers:
            return servers, "/etc/resolv.conf", search
    return [], "", []


def _dns_servers():
    """(servers list, source) — back-compat wrapper."""
    servers, source, _search = _dns_data()
    return servers, source


def _dns_info():
    servers, source, search = _dns_data()
    if not servers:
        rc, out, err = _run(["resolvectl", "status"], timeout=30)
        if rc != 0:
            return _fail("DNS info (resolvectl/resolv.conf)",
                         rc, out, err, True)
        return ("SKIP: DNS info not available on this system "
                "(no DNS servers in resolvectl or "
                "/etc/resolv.conf)")
    lines = [f"🌐 DNS servers ({source}): " + ", ".join(servers),
             f"dns_servers={','.join(servers)} source={source}"]
    if search:
        lines.append(f"search_domains={','.join(search)}")
    return _cap("\n".join(lines))


def _default_iface():
    rc, out, _ = _run(["ip", "route", "show", "default"], timeout=15)
    m = re.search(r"\bdev\s+(\S+)", out or "")
    return m.group(1) if rc == 0 and m else None


def _dns_set(target, text):
    """target=interface (empty = default-route iface), text=DNS IPs."""
    iface = str(target or "").strip()
    if iface and not _iface(iface):
        return _bad("interface name", target)
    servers = _ip_list(text)
    if not servers:
        return _bad("DNS server IP list (e.g. 1.1.1.1,8.8.8.8)", text)
    if not iface:
        iface = _default_iface()
        if not iface:
            return ("ERROR: no default-route interface found; "
                    "name the interface to set DNS on")
    rc, out, err = _run(["resolvectl", "dns", iface, *servers],
                        timeout=30)
    if rc != 0:
        # Structured fallback: NetworkManager profile for iface.
        conn = next((n for n, _t, d in _active_connections()
                     if d == iface), None)
        if conn:
            rc2, out2, err2 = _run(
                ["nmcli", "connection", "modify", conn,
                 "ipv4.dns", " ".join(servers),
                 "ipv4.ignore-auto-dns", "yes"], timeout=30)
            if rc2 == 0:
                _run(["nmcli", "connection", "up", conn],
                     timeout=45)
                rc3, out3, _ = _run(
                    ["nmcli", "-g", "ipv4.dns", "connection",
                     "show", conn], timeout=30)
                now = [t for t in re.split(r"[,\s]+", out3 or "")
                       if _ip_list(t)]
                if rc3 == 0 and set(servers) <= set(now):
                    return (f"🌐 DNS on {iface} set to "
                            f"{', '.join(servers)} via nmcli "
                            f"profile {conn!r} (verified).")
                return (f"🌐 DNS on {iface} set to "
                        f"{', '.join(servers)} via nmcli profile "
                        f"{conn!r} (read-back: "
                        f"{', '.join(now) or 'unavailable'}).")
        if re.search(r"permission|authentication|access denied",
                     f"{out}{err}", re.I):
            return ("ERROR: setting DNS needs admin authentication "
                    "(resolvectl refused, no nmcli profile for "
                    f"{iface}). Run manually: sudo resolvectl dns "
                    f"{iface} {' '.join(servers)}")
        return _fail(f"set DNS on {iface} (resolvectl/nmcli)",
                     rc, out, err, False)
    rc2, out2, _ = _run(["resolvectl", "dns", iface], timeout=30)
    now = [t for t in re.split(r"[\s:]+", out2 or "")
           if _ip_list(t)]
    if rc2 == 0 and now and not set(servers) <= set(now):
        return (f"ERROR: DNS on {iface} did not stick — wanted "
                f"{', '.join(servers)}, reports {', '.join(now)}")
    return (f"🌐 DNS on {iface} set to {', '.join(servers)}"
            + (" (verified)." if now else " (could not read back)."))


def _route_info():
    rows, source, fail = _ip_routes_data()
    if fail is not None:
        rc, out, _ = _run(["nmcli", "-t", "-f",
                           "GENERAL.DEVICE,IP4.GATEWAY,IP4.ROUTE",
                           "device", "show"], timeout=30)
        lines = [l.strip() for l in (out or "").splitlines()
                 if "IP4.GATEWAY" in l or "IP4.ROUTE" in l
                 or "GENERAL.DEVICE" in l]
        if rc == 0 and lines:
            gw = next((l.split(":", 1)[1] for l in lines
                       if "IP4.GATEWAY" in l and ":" in l), "")
            return _cap("🌐 Routes (source: nmcli device show):\n"
                        + (f"gateway={gw}\n" if gw else "")
                        + _items(lines))
        return _fail("routes (ip route/nmcli)", *fail, True)
    if not rows:
        return "🌐 Routes: none (no network?)."
    rows = sorted(rows, key=lambda r: 0 if r["dst"] == "default"
                  else 1)
    default = _default_route(rows)
    lines = [f"🌐 Routes ({len(rows)}, source: {source}):"]
    if default:
        lines.append(f"gateway={default['gateway'] or 'none'} "
                     f"dev={default['dev'] or 'unknown'} "
                     f"prefsrc={default['prefsrc'] or 'unknown'}")
    for r in rows:
        lines.append(
            f"dst={r['dst']} gateway={r['gateway'] or 'none'} "
            f"dev={r['dev'] or 'unknown'}"
            + (f" prefsrc={r['prefsrc']}" if r["prefsrc"] else "")
            + (f" metric={r['metric']}"
               if isinstance(r.get("metric"), int) else ""))
    return _cap("\n".join(lines[:_MAX_ITEMS + 2])
                + (f"\n… and {len(rows) - _MAX_ITEMS} more"
                   if len(rows) > _MAX_ITEMS else ""))


# --- firewall (grim-helper only, honest failure) -----------------------
def _ufw_rule(target, text):
    """-> (helper_args, manual_rule, label) or (None,None,error)."""
    t = str(target or "").strip().lower()
    m = re.fullmatch(r"([0-9]{1,5})(?:/(tcp|udp))?", t)
    if m:
        if not 1 <= int(m.group(1)) <= 65535:
            return None, None, _bad("port (1-65535)", target)
        rule = m.group(1) + (f"/{m.group(2)}" if m.group(2) else "")
    elif _SERVICE.fullmatch(t):
        rule = t
    else:
        return None, None, _bad("port[/tcp|udp] or service name", target)
    src = str(text or "").strip()
    args = [rule]
    manual = rule
    if src:
        try:
            net = ipaddress.ip_network(src, strict=False)
        except ValueError:
            return None, None, _bad("source IP/CIDR", text)
        args += ["from", str(net)]
        manual = f"from {net} to any port {rule}"
    return args, manual, rule


def _firewall_status():
    # Plain read first (works unprivileged on some setups), then the
    # helper; permission failure is reported honestly, never faked.
    rc, out, err = _run(["ufw", "status"], timeout=30)
    if rc != 0 and re.search(r"need to be root|permission",
                             f"{out}{err}", re.I):
        rc, out, err = _run(["sudo", "-n", HELPER_PATH, "ufw-status"],
                            timeout=30)
        if rc != 0:
            detail = _cap((err or out or "").strip().splitlines()[0]
                          if (err or out or "").strip()
                          else f"exit {rc}", 200)
            return ("ERROR: firewall status needs root and "
                    "grim-helper has no ufw-status verb or is not "
                    f"installed ({detail}). Run manually: "
                    "sudo ufw status")
    if rc != 0:
        return _fail("firewall status (ufw)", rc, out, err, True)
    lines = [l.strip()[:160] for l in out.splitlines() if l.strip()]
    return _cap("🧱 Firewall:\n" + _items(lines))


def _firewall_change(target, text, verb):
    args, manual, label_or_err = _ufw_rule(target, text)
    if args is None:
        return label_or_err
    rc, out, err = _run(["sudo", "-n", HELPER_PATH, f"ufw-{verb}",
                         *args], timeout=60)
    if rc != 0:
        detail = _cap((err or out or "").strip().splitlines()[0]
                      if (err or out or "").strip() else f"exit {rc}",
                      200)
        return (f"ERROR: firewall {verb} not available: grim-helper "
                f"has no ufw-{verb} verb or is not installed "
                f"({detail}). Rule NOT applied. Run manually: "
                f"sudo ufw {verb} {manual}")
    status = _firewall_status()  # verify read-back where possible
    port = args[0].split("/")[0]
    if status.startswith("🧱") and port in status:
        return (f"🧱 Firewall {verb} rule applied: {manual} "
                "(verified in ufw status).")
    if status.startswith("🧱"):
        return (f"🧱 Firewall {verb} sent for {manual}, but it is "
                "not visible in ufw status — check before trusting.")
    return (f"🧱 Firewall {verb} rule applied per grim-helper: "
            f"{manual} (could not verify: status unreadable).")


# --- VPN ----------------------------------------------------------------
def _vpn_list():
    rc, rows, err = _saved_connections()
    if rc != 0:
        return _cap("SKIP: VPN profiles need NetworkManager "
                    f"(nmcli failed: {(err or '').strip()[:120]}). "
                    "Interfaces now:\n" + _interfaces())
    vpns = [f"{n} ({t})" for n, t in rows
            if t in ("vpn", "wireguard")]
    active = {n for n, t, d in _active_connections()}
    if not vpns:
        return "🔐 VPN profiles: none saved."
    rows_out = [v + (" — ACTIVE" if v.rsplit(" (", 1)[0] in active
                     else "") for v in vpns]
    return _cap(f"🔐 VPN profiles ({len(rows_out)}):\n"
                + _items(rows_out))


def _vpn_change(target, up):
    name = str(target or "").strip()
    if not _CONN.fullmatch(name):
        return _bad("VPN connection name", target)
    verb = "up" if up else "down"
    rc, out, err = _run(["nmcli", "--wait", "45", "connection", verb,
                         "id", name], timeout=60)
    if rc != 0 and not re.search(r"unknown connection|no such|"
                                 r"not found|not active",
                                 f"{out}{err}", re.I):
        rc2, out2, err2 = _run(["nmcli", "--wait", "45",
                                "connection", verb, name],
                               timeout=60)
        if rc2 == 0:
            rc, out, err = rc2, out2, err2
    if rc != 0:
        if re.search(r"unknown connection|no such|not found",
                     f"{out}{err}", re.I):
            return f"ERROR: no saved VPN/connection named {name!r}"
        if not up and re.search(r"not active", f"{out}{err}", re.I):
            return f"🔐 VPN {name!r} was not active; nothing to do."
        return _fail(f"VPN {verb} {name!r}", rc, out, err, False)
    active = {n for n, t, d in _active_connections()}
    if up and name not in active:
        return (f"🔐 VPN {name!r} up reported success but it is not "
                "in the active list yet — check net_status.")
    if not up and name in active:
        return f"ERROR: VPN {name!r} down did not stick — still active"
    return (f"🔐 VPN {name!r} {'connected' if up else 'disconnected'} "
            "(verified).")


# --- proxy (gsettings) ---------------------------------------------------
_PROXY_SCHEMA = "org.gnome.system.proxy"


def _gsettings_get(key, schema=_PROXY_SCHEMA):
    rc, out, _ = _run(["gsettings", "get", schema, key], timeout=15)
    return out.strip().strip("'") if rc == 0 else None


def _proxy_info():
    mode = _gsettings_get("mode")
    env_set = [k for k in ("http_proxy", "https_proxy", "HTTP_PROXY",
                           "HTTPS_PROXY", "all_proxy")
               if os.environ.get(k)]
    if mode is None:
        rc, out, err = _run(["gsettings", "get", _PROXY_SCHEMA, "mode"],
                            timeout=15)
        if not env_set:
            return _fail("proxy info (gsettings)", rc, out, err, True)
        return ("🌐 Proxy: gsettings unavailable; environment proxy "
                "variables are set (" + ", ".join(env_set)
                + ") — values never shown (may contain passwords).")
    parts = [f"mode {mode}"]
    if mode == "manual":
        host = _gsettings_get("host", _PROXY_SCHEMA + ".http")
        port = _gsettings_get("port", _PROXY_SCHEMA + ".http")
        if host:
            parts.append(f"http {host}:{port or '?'}")
    if env_set:
        parts.append("env proxy vars set: " + ", ".join(env_set)
                     + " (values hidden)")
    return _cap("🌐 Proxy: " + "; ".join(parts))


def _proxy_set(target):
    t = str(target or "").strip().lower()
    if t in ("none", "auto"):
        rc, out, err = _run(["gsettings", "set", _PROXY_SCHEMA,
                             "mode", t], timeout=15)
        if rc != 0:
            return _fail("proxy set (gsettings)", rc, out, err, False)
        now = _gsettings_get("mode")
        if now is not None and now != t:
            return (f"ERROR: proxy mode did not stick — wanted {t}, "
                    f"reports {now}")
        return f"🌐 Proxy mode set to {t} (verified)."
    m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9.\-]{0,252}):([0-9]{1,5})", t)
    if not m or not _host(m.group(1)) or not 1 <= int(m.group(2)) <= 65535:
        return _bad("proxy (none/auto/host:port)", target)
    host, port = m.group(1), m.group(2)
    for schema in (_PROXY_SCHEMA + ".http", _PROXY_SCHEMA + ".https"):
        for key, val in (("host", host), ("port", port)):
            rc, out, err = _run(["gsettings", "set", schema, key, val],
                                timeout=15)
            if rc != 0:
                return _fail("proxy set (gsettings)", rc, out, err,
                             False)
    rc, out, err = _run(["gsettings", "set", _PROXY_SCHEMA, "mode",
                         "manual"], timeout=15)
    if rc != 0:
        return _fail("proxy set (gsettings)", rc, out, err, False)
    now_mode = _gsettings_get("mode")
    now_host = _gsettings_get("host", _PROXY_SCHEMA + ".http")
    now_port = _gsettings_get("port", _PROXY_SCHEMA + ".http")
    if now_mode == "manual" and now_host == host \
            and str(now_port) == port:
        return f"🌐 Proxy set to {host}:{port} (manual, verified)."
    return (f"ERROR: proxy did not stick — mode {now_mode}, "
            f"http {now_host}:{now_port}, wanted {host}:{port}")


# --- diagnostics ---------------------------------------------------------
def _ping(target):
    host = _host(target)
    if not host and not str(target or "").strip():
        routes, _src, _f = _ip_routes_data()
        default = _default_route(routes)
        host = _host(default["gateway"]) if default else "1.1.1.1"
    if not host:
        return _bad("host name or IP", target)
    attempts = [["ping", "-c", "3", "-W", "2", host]]
    if ":" in host:
        attempts.insert(0, ["ping", "-6", "-c", "3", "-W", "2", host])
        attempts.append(["ping6", "-c", "3", "-W", "2", host])
    else:
        attempts.append(["ping", "-4", "-c", "3", "-W", "2", host])
    rc = out = err = None
    for cmd in attempts:
        rc, out, err = _run(cmd, timeout=20)
        if rc != 127:
            break
    if rc == 127:
        # ICMP tool absent: structured DNS check still answers
        # whether the name resolves (never fake reachability).
        dns = _dns_lookup(host)
        return _cap(f"SKIP: ping not available on this system; "
                    f"host={host} reachable=unknown. {dns}")
    if re.search(r"operation not permitted|permission denied",
                 f"{out}{err}", re.I):
        return (f"ERROR: ping not permitted on this system "
                f"(host={host} reachable=unknown; ICMP socket "
                "blocked, not proven unreachable)")
    loss = re.search(r"(\d+)% packet loss", out)
    rtt = re.search(r"(?:rtt|round-trip).*?=\s*[\d.]+/([\d.]+)/", out)
    if rc != 0 or (loss and loss.group(1) == "100"):
        dns_note = ""
        if not re.fullmatch(r"[0-9.]+", host):
            dns_note = " " + _dns_lookup(host)
        return _cap(f"📡 Ping {host}: unreachable "
                    f"({loss.group(1) if loss else '?'}% packet "
                    f"loss). host={host} reachable=no "
                    f"loss={loss.group(1) if loss else '?'}%"
                    + dns_note)
    return _cap(f"📡 Ping {host}: reachable, "
                f"{loss.group(1) if loss else '?'}% loss"
                + (f", avg {rtt.group(1)} ms" if rtt else "")
                + f". host={host} reachable=yes "
                f"loss={loss.group(1) if loss else '?'}%"
                + (f" rtt_ms={rtt.group(1)}" if rtt else ""))

def _traceroute(target):
    host = _host(target)
    if not host:
        return _bad("host name or IP", target)
    rc, out, err = _run(["traceroute", "-m", "15", "-w", "2", host],
                        timeout=60)
    if rc != 0:
        rc2, out2, err2 = _run(["tracepath", "-m", "15", host],
                               timeout=60)
        if rc2 == 0 and out2.strip():
            hops = [l.strip()[:160] for l in out2.splitlines()
                    if l.strip()]
            return _cap(f"📡 Traceroute to {host} ({len(hops)} "
                        f"hops, via tracepath):\n"
                        + _items(hops, total=len(hops)))
        return _cap(_fail("traceroute (traceroute/tracepath)",
                          rc, out, err, True)
                    + f" host={host}. " + _ping(host))
    hops = [l.strip()[:160] for l in out.splitlines()[1:] if l.strip()]
    if not hops:
        return f"📡 Traceroute to {host}: no hops reported."
    return _cap(f"📡 Traceroute to {host} ({len(hops)} hops):\n"
                + _items(hops, total=len(hops)))


def _dns_lookup(target):
    host = _host(target)
    if not host:
        return _bad("host name", target)
    rc, out, err = _run(["dig", "+short", "+time=3", "+tries=1", host],
                        timeout=20)
    answers = [l.strip() for l in out.splitlines() if l.strip()] \
        if rc == 0 else []
    if answers:
        return _cap(f"🌐 DNS {host}: " + ", ".join(answers[:10])
                    + f" host={host} addresses="
                    + ",".join(answers[:10]) + " source=dig")
    rc2, out2, err2 = _run(["getent", "ahosts", host], timeout=20)
    if rc2 == 0 and out2.strip():
        addrs = []
        for line in out2.splitlines():
            ip = line.split()[0] if line.split() else ""
            if ip and ip not in addrs:
                addrs.append(ip)
        if addrs:
            return _cap(f"🌐 DNS {host}: " + ", ".join(addrs[:10])
                        + f" host={host} addresses="
                        + ",".join(addrs[:10]) + " source=getent")
    rc3, out3, err3 = _run(["resolvectl", "query", host],
                           timeout=20)
    if rc3 == 0 and out3.strip():
        addrs = []
        for tok in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|"
                              r"\b[0-9a-fA-F:]{3,}:[0-9a-fA-F:]+\b",
                              out3):
            try:
                ipaddress.ip_address(tok)
            except ValueError:
                continue
            if tok not in addrs:
                addrs.append(tok)
        if addrs:
            return _cap(f"🌐 DNS {host}: " + ", ".join(addrs[:10])
                        + f" host={host} addresses="
                        + ",".join(addrs[:10])
                        + " source=resolvectl")
    if rc == 127 and rc2 == 127 and rc3 == 127:
        return _fail("DNS lookup (dig/getent/resolvectl)",
                     rc3, out3, err3, True)
    return (f"🌐 DNS {host}: no records found (NXDOMAIN or no "
            f"answer). host={host} addresses=none")


def _bandwidth_info():
    rc, out, err = _run(["ip", "-s", "link", "show"], timeout=15)
    if rc != 0:
        rc2, out2, _ = _run(["cat", "/proc/net/dev"], timeout=15)
        if rc2 == 0:
            pretty = []
            for line in out2.splitlines()[2:]:
                if ":" not in line:
                    continue
                name, rest = line.split(":", 1)
                f = rest.split()
                if name.strip() == "lo" or len(f) < 9:
                    continue
                pretty.append(
                    f"{name.strip()}: down "
                    f"{_human_bytes(int(f[0]))}, up "
                    f"{_human_bytes(int(f[8]))} "
                    f"(interface={name.strip()} rx_bytes={f[0]} "
                    f"tx_bytes={f[8]})")
            if pretty:
                return _cap("📊 Bandwidth (cumulative, via "
                            "/proc/net/dev):\n" + _items(pretty))
        return _fail("bandwidth counters (ip -s link//proc/net/dev)",
                     rc, out, err, True)
    rows, current = [], None
    lines = out.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"\d+:\s+(\S+?)(?:@\S+)?:", line)
        if m:
            current = m.group(1)
            continue
        if current and current != "lo":
            rx = re.match(r"\s*RX:\s+bytes", line)
            tx = re.match(r"\s*TX:\s+bytes", line)
            nxt = lines[i + 1].split() if i + 1 < len(lines) else []
            if (rx or tx) and nxt and nxt[0].isdigit():
                rows.append((current, "down" if rx else "up",
                             int(nxt[0])))
    by_iface = {}
    for iface, direction, n in rows:
        by_iface.setdefault(iface, {})[direction] = n
    if not by_iface:
        return "📊 Bandwidth: no non-loopback counters reported."
    pretty = [f"{i}: down {_human_bytes(v.get('down', 0))}, "
              f"up {_human_bytes(v.get('up', 0))}"
              for i, v in sorted(by_iface.items())]
    return _cap("📊 Bandwidth (cumulative since link up):\n"
                + _items(pretty))


def _interfaces():
    rc, out, err = _run(["ip", "-brief", "link", "show"], timeout=15)
    rows = []
    if rc == 0:
        for line in out.splitlines():
            f = line.split()
            if len(f) >= 2:
                mac = f[2] if len(f) > 2 else ""
                rows.append(f"{f[0]} — {f[1]}"
                            + (f", mac {mac}" if mac else "")
                            + f" (interface={f[0].split('@')[0]} "
                            f"state={f[1]}"
                            + (f" mac={mac}" if mac else "") + ")")
    if not rows:
        rc2, devs, _e = _devices()  # nmcli, itself ip-fallbacked
        if rc2 == 0 and devs:
            rows = [f"{d} — {st} ({typ}) (interface={d} "
                    f"state={st} type={typ})"
                    for d, typ, st, _c in devs]
        else:
            rc3, out3, err3 = _run(["ip", "link", "show"],
                                   timeout=15)
            if rc3 == 0:
                for m in re.finditer(
                        r"^\d+:\s+(\S+?)(?:@\S+)?:\s+<[^>]*>"
                        r".*?state\s+(\S+)", out3, re.M):
                    rows.append(f"{m.group(1)} — {m.group(2)} "
                                f"(interface={m.group(1)} "
                                f"state={m.group(2)})")
            if not rows:
                return _fail("interfaces (ip/nmcli)", rc, out, err,
                             True)
    return _cap(f"🌐 Interfaces ({len(rows)}):\n" + _items(rows))

def _ports_list(target):
    proto = str(target or "").strip().lower()
    if proto and proto not in ("tcp", "udp", "all"):
        return _bad("protocol (tcp/udp/all)", target)
    flag = {"tcp": "-tlnp", "udp": "-ulnp"}.get(proto, "-tulnp")
    rc, out, err = _run(["ss", flag], timeout=30)
    if rc != 0:
        # Fallbacks: ss without process column, then netstat.
        rc, out, err = _run(["ss", flag.replace("p", "")],
                            timeout=30)
    if rc != 0:
        rc2, out2, err2 = _run(["netstat", "-tuln"], timeout=30)
        if rc2 == 0:
            rows = []
            for line in out2.splitlines():
                f = line.split()
                if len(f) >= 4 and f[0] in ("tcp", "tcp6", "udp",
                                            "udp6"):
                    if proto and not f[0].startswith(proto):
                        continue
                    rows.append(f"{f[0]} {f[3]} (proto={f[0]} "
                                f"listen={f[3]} source=netstat)")
            if rows:
                return _cap(f"🔌 Listening ports ({len(rows)}, "
                            "via netstat):\n" + _items(rows))
        return _fail("listening ports (ss/netstat)", rc, out, err,
                     True)
    rows = []
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) < 5:
            continue
        proc = ""
        m = re.search(r'users:\(\("([^"]+)",pid=(\d+)', line)
        if m:
            proc = f" ({m.group(1)} pid {m.group(2)})"
        rows.append(f"{f[0]} {f[4]}{proc} (proto={f[0]} "
                    f"listen={f[4]})")
    if not rows:
        return "🔌 Listening ports: none reported."
    return _cap(f"🔌 Listening ports ({len(rows)}):\n" + _items(rows))


def _ssh_status():
    states = []
    for unit in ("ssh", "sshd"):
        rc, out, err = _run(["systemctl", "is-active", unit],
                            timeout=15)
        state = out.strip().splitlines()[0] if out.strip() else ""
        if rc == 127:
            states.append(f"{unit}: unknown (systemctl absent)")
            continue
        if state and state != "inactive":
            states.append(f"{unit}: {state}")
        elif state:
            states.append(f"{unit}: inactive")
    rc, out, _ = _run(["ss", "-tln"], timeout=15)
    listening = bool(rc == 0 and re.search(r":22\s", out))
    active = any(s.endswith(": active") for s in states)
    return _cap("🔐 SSH server: "
                + ("running" if active else "not running")
                + f" ({'; '.join(states) or 'no ssh unit'}; "
                + ("port 22 listening" if listening
                   else "port 22 not listening") + ").")


def _mac_info(target):
    iface = str(target or "").strip()
    if iface and not _iface(iface):
        return _bad("interface name", target)
    cmd = ["ip", "link", "show"] + ([iface] if iface else [])
    rc, out, err = _run(cmd, timeout=15)
    if rc != 0:
        if iface and re.search(r"does not exist|no such",
                               f"{out}{err}", re.I):
            return f"ERROR: interface {iface!r} does not exist"
        return _fail("MAC info (ip link)", rc, out, err, True)
    rows, current = [], None
    for line in out.splitlines():
        m = re.match(r"\d+:\s+(\S+?)(?:@\S+)?:\s+<([^>]*)>", line)
        if m:
            current = (m.group(1), m.group(2))
            continue
        m = re.search(r"link/ether\s+([0-9a-f:]{17})", line, re.I)
        if m and current and current[0] != "lo":
            rows.append(f"{current[0]}: {m.group(1).lower()} "
                        f"({'UP' if 'UP' in current[1] else 'DOWN'}) "
                        f"(interface={current[0]} "
                        f"mac={m.group(1).lower()})")
    if not rows:
        rc2, out2, _ = _run(["nmcli", "-t", "-f",
                             "GENERAL.DEVICE,GENERAL.HWADDR",
                             "device", "show"], timeout=30)
        if rc2 == 0:
            dev = None
            for line in out2.splitlines():
                if "GENERAL.DEVICE:" in line:
                    dev = line.split(":", 1)[1].strip()
                elif "GENERAL.HWADDR:" in line and dev \
                        and dev != "lo" \
                        and (not iface or dev == iface):
                    mac = line.split(":", 1)[1].strip().lower()
                    if re.fullmatch(r"[0-9a-f:]{17}", mac):
                        rows.append(f"{dev}: {mac} "
                                    f"(interface={dev} mac={mac} "
                                    "source=nmcli)")
    if not rows:
        return "🌐 MAC addresses: none reported."
    return _cap("🌐 MAC addresses:\n" + _items(rows))


def _hotspot_status():
    rc, out, err = _run(["iw", "dev"], timeout=15)
    if rc == 0 and out.strip():
        aps = re.findall(r"Interface\s+(\S+).*?type\s+AP", out, re.S)
        if aps:
            return (f"📶 Hotspot: ACTIVE (AP mode on "
                    f"{', '.join(aps)}).")
    active = _active_connections()
    hot = [n for n, t, d in active
           if t == "802-11-wireless" and "hotspot" in n.lower()]
    if hot:
        return f"📶 Hotspot: ACTIVE ({', '.join(hot)})."
    rc2, rows, err2 = _devices()
    if rc2 != 0 and rc == 127:
        return _cap("SKIP: hotspot status needs iw or nmcli "
                    "(both unavailable). Interfaces now:\n"
                    + _interfaces())
    return ("📶 Hotspot: not active (no AP-mode interface or active "
            "hotspot connection found).")


# --- dispatch ----------------------------------------------------------
def action(action, target="", text="") -> str:
    a = _canon(action)
    t = str(target or "").strip()
    if a == "net_status":
        return _cap(_net_status())
    if a == "wifi_scan":
        return _cap(_wifi_scan())
    if a == "wifi_list":
        return _cap(_wifi_list())
    if a == "wifi_connect":
        result = _wifi_connect(t, text)
        if text:  # final scrub, belt and braces
            result = result.replace(str(text), "***")
        return _cap(result)
    if a == "wifi_disconnect":
        return _cap(_wifi_disconnect(t))
    if a == "ethernet_status":
        return _cap(_ethernet_status())
    if a in ("ip_info", "ip_addresses"):
        return _cap(_ip_info())
    if a in ("dns_info", "dns"):
        return _cap(_dns_info())
    if a == "dns_set":
        return _cap(_dns_set(t, text))
    if a in ("route_info", "ip_routes"):
        return _cap(_route_info())
    if a == "firewall_status":
        return _cap(_firewall_status())
    if a == "firewall_allow":
        return _cap(_firewall_change(t, text, "allow"))
    if a == "firewall_deny":
        return _cap(_firewall_change(t, text, "deny"))
    if a == "vpn_list":
        return _cap(_vpn_list())
    if a == "vpn_up":
        return _cap(_vpn_change(t, True))
    if a == "vpn_down":
        return _cap(_vpn_change(t, False))
    if a == "proxy_info":
        return _cap(_proxy_info())
    if a == "proxy_set":
        return _cap(_proxy_set(t))
    if a == "ping":
        return _cap(_ping(t))
    if a == "traceroute":
        return _cap(_traceroute(t))
    if a == "dns_lookup":
        return _cap(_dns_lookup(t))
    if a == "bandwidth_info":
        return _cap(_bandwidth_info())
    if a == "interfaces":
        return _cap(_interfaces())
    if a == "ports_list":
        return _cap(_ports_list(t))
    if a == "ssh_status":
        return _cap(_ssh_status())
    if a == "mac_info":
        return _cap(_mac_info(t))
    if a == "hotspot_status":
        return _cap(_hotspot_status())
    return _cap(f"ERROR: unknown network action {a!r}. Use: "
                + "/".join(ACTIONS))
