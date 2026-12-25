"""Node identity shared by the scheduler DB and the long-term stats DB.

One canonical id: ``uid`` = sha1(provider + "|" + node_fingerprint(provider, node))[:24],
where ``node_fingerprint`` hashes the whole node definition (minus the name).
``endpoint_fp`` keeps the older 16-hex fingerprint (provider|type|server|port)
that agent.db already stores in samples.fp for endpoint-change detection.
"""

import hashlib
import json


def node_fingerprint(provider, node):
    """Full-node fingerprint (20 hex), sensitive to all node parameters."""
    clean = {}
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key) == "name":
                continue
            clean[str(key)] = value
    raw = json.dumps(
        [str(provider or ""), clean],
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def node_uid(provider, node):
    """Canonical identity derived from provider + full-node fingerprint."""
    fp = node_fingerprint(provider, node)
    return uid_from_fingerprint(provider, fp)


def uid_from_fingerprint(provider, fp):
    return hashlib.sha1(
        ("%s|%s" % (str(provider or ""), str(fp or ""))).encode("utf-8")
    ).hexdigest()[:24]


def endpoint_fp(provider, node):
    """Endpoint fingerprint (16 hex): provider|type|server|port."""
    raw = "|".join(
        [
            str(provider or ""),
            str((node or {}).get("type", "")),
            str((node or {}).get("server", "")),
            str((node or {}).get("port", "")),
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
