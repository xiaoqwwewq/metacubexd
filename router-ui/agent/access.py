"""Source-address / Host based access control for the router-ui HTTP API.

The agent listens on 0.0.0.0:51890 inside a trusted LAN. This module keeps the
API reachable from the LAN (and from the router itself) while rejecting public
source addresses, and blocks DNS-rebinding style requests whose Host header is
an arbitrary public domain.

All checks are pure functions over an ``access`` config dict so they can be
unit tested without sockets. The only side effect is ``local_networks()`` which
reads the router's own interface addresses (cached) so LAN clients that reach
the router through its global IPv6 address are still recognised as LAN.
"""

import ipaddress
import re
import subprocess
import time
from urllib.parse import urlsplit

LOOPBACK_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
)

# RFC1918 / CGNAT / link-local / ULA. Kept explicit (instead of is_private) so
# behaviour is identical on Python 3.9 (router) and newer versions.
LAN_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)

PRIVATE_SUFFIXES = (".lan", ".local", ".home.arpa", ".internal", ".localdomain")

# Interfaces whose subnets must not be treated as LAN (upstream / tunnels).
WAN_IFACE_RE = re.compile(r"^(pppoe|wan|eth0$|6rd|wg\d*|tun\d*|sit\d*)")

DEFAULT_ACCESS = {
    "enabled": True,
    "allow_loopback": True,
    "allow_private": True,
    "allow_local_subnets": True,
    "allow_networks": [],
    "deny_networks": [],
    "allow_public": False,
    "host_check": True,
    "allowed_hosts": [],
    "cors_any_origin": False,
    "secret_export_local_only": True,
    "allow_secret_export_private": False,
}

_LOCAL_CACHE = {"ts": 0.0, "nets": []}


def parse_ip(value):
    """Parse an address string into an ip_address, unwrapping IPv4-mapped v6."""
    if value is None:
        return None
    text = str(value).strip()
    if text.startswith("["):
        end = text.find("]")
        text = text[1:end] if end > 0 else text[1:]
    if not text:
        return None
    if "%" in text:
        text = text.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        return mapped
    return ip


def valid_network(value):
    try:
        ipaddress.ip_network(str(value).strip(), strict=False)
        return True
    except (TypeError, ValueError):
        return False


def _networks(values):
    out = []
    for item in values or []:
        try:
            out.append(ipaddress.ip_network(str(item).strip(), strict=False))
        except (TypeError, ValueError):
            continue
    return out


def _in_nets(ip, nets):
    if ip is None:
        return False
    for net in nets:
        if ip.version == net.version and ip in net:
            return True
    return False


def is_local_ip(ip):
    return _in_nets(ip, LOOPBACK_NETS)


def is_lan_ip(ip):
    return _in_nets(ip, LAN_NETS)


def _read_local_networks():
    """Return subnets of non-WAN interfaces (Linux `ip`), best effort."""
    try:
        raw = subprocess.check_output(
            ["ip", "-o", "addr", "show"],
            timeout=3,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return []
    nets = []
    for line in raw.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        name = parts[1].rstrip(":")
        if WAN_IFACE_RE.match(name):
            continue
        for index, token in enumerate(parts):
            if token not in ("inet", "inet6") or index + 1 >= len(parts):
                continue
            try:
                nets.append(ipaddress.ip_network(parts[index + 1], strict=False))
            except ValueError:
                continue
    return nets


def local_networks(ttl=300):
    """Cached local interface subnets so global-IPv6 LAN clients still work."""
    now = time.time()
    if _LOCAL_CACHE["nets"] and now - _LOCAL_CACHE["ts"] < ttl:
        return _LOCAL_CACHE["nets"]
    nets = _read_local_networks()
    if nets:
        _LOCAL_CACHE["ts"] = now
        _LOCAL_CACHE["nets"] = nets
    return _LOCAL_CACHE["nets"]


def client_allowed(ip, cfg, local_nets=None):
    """Return (allowed, reason) for a source address."""
    cfg = cfg if isinstance(cfg, dict) else {}
    if cfg.get("enabled", True) is False:
        return True, "access disabled"
    if ip is None:
        return False, "无法识别来源地址"
    if _in_nets(ip, _networks(cfg.get("deny_networks"))):
        return False, "来源 %s 在拒绝网段中" % ip
    if _in_nets(ip, _networks(cfg.get("allow_networks"))):
        return True, "allow_networks"
    if is_local_ip(ip):
        if cfg.get("allow_loopback", True) is False:
            return False, "本机访问已被禁用"
        return True, "loopback"
    if is_lan_ip(ip):
        if cfg.get("allow_private", True) is False:
            return False, "局域网访问已被禁用"
        return True, "lan"
    if cfg.get("allow_local_subnets", True) is not False and local_nets:
        # LAN clients reaching the router via its global IPv6 address have a
        # global source address; match them against the router's own subnets.
        if _in_nets(ip, local_nets):
            return True, "local_subnet"
    if cfg.get("allow_public"):
        return True, "allow_public"
    return False, "来源 %s 不是局域网地址（仅允许内网访问）" % ip


def _host_name(host):
    raw = str(host or "").strip()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        return raw[1:end] if end > 0 else raw[1:]
    if raw.count(":") == 1:
        return raw.rsplit(":", 1)[0]
    return raw


def host_allowed(host, cfg):
    """Reject requests whose Host header is an arbitrary public domain.

    A DNS-rebinding attack points attacker.example.com at the LAN address, so
    the browser sends ``Host: attacker.example.com`` with a LAN source address.
    Accepting only IP literals, single-label names and known private suffixes
    blocks it while keeping normal LAN access (IP, ``router.lan``, ``qwrt``).
    """
    cfg = cfg if isinstance(cfg, dict) else {}
    if cfg.get("host_check", True) is False:
        return True
    name = _host_name(host)
    if not name:
        # No Host header (HTTP/1.0): not a rebinding vector; source ACL applies.
        return True
    if parse_ip(name) is not None:
        return True
    name = name.lower().rstrip(".")
    if name in ("localhost", "localhost.localdomain"):
        return True
    if "." not in name:
        # Single-label names resolve through the local search domain only.
        return True
    allowed = [
        str(item).strip().lower().rstrip(".")
        for item in (cfg.get("allowed_hosts") or [])
        if str(item).strip()
    ]
    if name in allowed:
        return True
    for suffix in PRIVATE_SUFFIXES:
        if name.endswith(suffix):
            return True
    return False


def origin_allowed(origin, cfg):
    """CORS echo decision: only reflect origins whose host passes host_allowed."""
    cfg = cfg if isinstance(cfg, dict) else {}
    raw = str(origin or "").strip()
    if not raw or raw == "null":
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    if not parsed.hostname:
        return False
    return host_allowed(parsed.hostname, cfg)


def secret_export_allowed(ip, cfg):
    """Secrets (Telegram token, mihomo secret, CF tokens) stay on the router."""
    cfg = cfg if isinstance(cfg, dict) else {}
    if cfg.get("secret_export_local_only", True) is False:
        return True, "allowed"
    if is_local_ip(ip):
        return True, "loopback"
    if cfg.get("allow_secret_export_private"):
        return True, "private_allowed"
    return (
        False,
        "含密钥的配置导出仅允许在路由器本机（127.0.0.1）执行；"
        "如确需在内网导出，请在设置 → 访问控制里显式开启“允许内网导出密钥”",
    )
