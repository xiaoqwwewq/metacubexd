from .identity import endpoint_fp, node_uid
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime

ISO_RE = re.compile(r"^(.*\.)(\d+)([+-]\d{2}:\d{2})$")


def parse_ts(value):
    """Parse mihomo RFC3339 timestamps (nanoseconds included) to epoch seconds."""
    if not value:
        return 0
    s = str(value).strip().replace("Z", "+00:00")
    m = ISO_RE.match(s)
    if m:
        s = m.group(1) + m.group(2)[:6].ljust(6, "0") + m.group(3)
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except Exception:
        return 0


class MihomoError(Exception):
    pass


class Mihomo:
    def __init__(self, base_url, secret="", timeout=10):
        self.base = base_url.rstrip("/")
        self.secret = secret or ""
        self.timeout = timeout

    def _request(self, method, path, body=None, timeout=None):
        url = self.base + path
        data = None
        headers = {}
        if self.secret:
            headers["Authorization"] = "Bearer " + self.secret
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise MihomoError("%s %s failed: %s" % (method, path, exc))

    def get_proxies(self):
        return self._request("GET", "/proxies").get("proxies", {})

    def get_providers(self):
        return self._request("GET", "/providers/proxies").get("providers", {})

    def get_connections(self):
        return self._request("GET", "/connections")

    def delay(self, group_or_proxy, url, timeout_ms=5000):
        """Test a proxy or a selector group's current member (single node)."""
        query = urllib.parse.urlencode({"url": url, "timeout": int(timeout_ms)})
        path = "/proxies/%s/delay?%s" % (
            urllib.parse.quote(group_or_proxy, safe=""),
            query,
        )
        try:
            data = self._request(
                "GET", path, timeout=max(5, timeout_ms / 1000.0 + 3)
            )
            return int(data.get("delay", 0) or 0)
        except Exception:
            return 0

    def group_delay(self, group, url, timeout_ms=5000):
        """Test all selectable members of a group; works for provider nodes."""
        query = urllib.parse.urlencode({"url": url, "timeout": int(timeout_ms)})
        path = "/group/%s/delay?%s" % (
            urllib.parse.quote(group, safe=""),
            query,
        )
        data = self._request(
            "GET", path, timeout=max(20, timeout_ms / 1000.0 + 25)
        )
        return data or {}

    def select(self, group, node):
        self._request(
            "PUT",
            "/proxies/" + urllib.parse.quote(group, safe=""),
            {"name": node},
            timeout=10,
        )

    def version(self):
        return self._request("GET", "/version", timeout=5)


# ---------------------------------------------------------------------------
# Sample extraction
# ---------------------------------------------------------------------------


def _append_history(rows, node, fp, provider, url, history, source="kernel"):
    for item in history or []:
        try:
            ts = parse_ts(item.get("time"))
            delay = int(item.get("delay") or 0)
        except Exception:
            continue
        if not ts:
            continue
        rows.append((node, fp, provider, url, ts, delay, 1 if delay > 0 else 0, source))


def collect_samples(proxies, providers, default_url):
    """Extract every latency observation the kernel exposes."""
    rows = []
    provider_of = {}
    for pname, provider in (providers or {}).items():
        for node in provider.get("proxies") or []:
            provider_of[node.get("name")] = pname

    for name, proxy in (proxies or {}).items():
        if proxy.get("all"):
            continue  # group row, not a leaf
        provider = provider_of.get(name, "")
        extra = proxy.get("extra") or {}
        if isinstance(extra, dict):
            for url, obj in extra.items():
                if isinstance(obj, dict):
                    _append_history(
                        rows, name, "", provider, url, obj.get("history")
                    )
        url = proxy.get("testUrl") or default_url
        _append_history(rows, name, "", provider, url, proxy.get("history"))

    for pname, provider in (providers or {}).items():
        for node in provider.get("proxies") or []:
            name = node.get("name")
            if not name:
                continue
            extra = node.get("extra") or {}
            if isinstance(extra, dict):
                for url, obj in extra.items():
                    if isinstance(obj, dict):
                        _append_history(
                            rows, name, "", pname, url, obj.get("history")
                        )
            url = node.get("testUrl") or default_url
            _append_history(rows, name, "", pname, url, node.get("history"))

    # De-duplicate inside the batch; SQLite also enforces the primary key.
    seen = set()
    unique = []
    for row in rows:
        key = (row[0], row[3], row[4], row[6])
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return unique


# ---------------------------------------------------------------------------
# Provider files -> node fingerprints
# ---------------------------------------------------------------------------


def _strip(value):
    return value.strip().strip('"').strip("'")


def provider_file_map(config_path):
    """Parse config.yaml proxy-providers: name -> {path, prefix}."""
    out = {}
    if not os.path.exists(config_path):
        return out
    base = os.path.dirname(config_path)
    in_block = False
    current = None
    with open(config_path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = len(line) - len(line.lstrip(" "))
            text = line.strip()
            if indent == 0:
                in_block = text == "proxy-providers:"
                current = None
                continue
            if not in_block:
                continue
            if indent == 2 and text.endswith(":"):
                current = _strip(text[:-1])
                out.setdefault(current, {"path": "", "prefix": ""})
                continue
            if current is None or indent < 4 or ":" not in text:
                continue
            key, value = text.split(":", 1)
            key = key.strip()
            value = _strip(value)
            if key == "path":
                out[current]["path"] = (
                    value if os.path.isabs(value) else os.path.normpath(os.path.join(base, value))
                )
            elif key == "additional-prefix":
                out[current]["prefix"] = value
    return out


def _parse_inline(text):
    node = {}
    for part in text.split(","):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        node[_strip(key)] = _strip(value)
    return node


def parse_provider_file(path):
    nodes = []
    current = {}

    def flush():
        if current.get("name"):
            nodes.append(dict(current))
        current.clear()

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            if text.startswith("- "):
                flush()
                rest = text[2:].strip()
                if rest.startswith("{") and rest.endswith("}"):
                    current.update(_parse_inline(rest[1:-1]))
                elif ":" in rest:
                    key, value = rest.split(":", 1)
                    current[_strip(key)] = _strip(value)
                continue
            if current and ":" in text:
                key, value = text.split(":", 1)
                key = _strip(key)
                if key in ("name", "type", "server", "port"):
                    current[key] = _strip(value)
    flush()
    return nodes


def fingerprint(provider, node):
    """Endpoint fingerprint; delegates to the shared identity helper."""
    return endpoint_fp(provider, node)


def build_fingerprint_map(config_path, provider_dir):
    """API node name -> stable fingerprint, using provider files + prefixes."""
    mapping = {}
    providers = provider_file_map(config_path)
    for provider, meta in providers.items():
        path = meta.get("path") or os.path.join(provider_dir, provider + ".yaml")
        if not os.path.exists(path):
            continue
        prefix = meta.get("prefix") or ""
        for node in parse_provider_file(path):
            name = node.get("name")
            if not name:
                continue
            fp = fingerprint(provider, node)
            mapping[prefix + name] = fp
            mapping.setdefault(name, fp)
    return mapping


def build_uid_map(config_path, provider_dir):
    """API node name -> canonical uid, matching nodestats identities."""
    mapping = {}
    providers = provider_file_map(config_path)
    for provider, meta in providers.items():
        path = meta.get("path") or os.path.join(provider_dir, provider + ".yaml")
        if not os.path.exists(path):
            continue
        prefix = meta.get("prefix") or ""
        for node in parse_provider_file(path):
            name = node.get("name")
            if not name:
                continue
            uid = node_uid(provider, node)
            mapping[prefix + name] = uid
            mapping.setdefault(name, uid)
    return mapping
