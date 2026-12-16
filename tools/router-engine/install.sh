#!/bin/sh
# Install the smart-switch engine on the router.
#
# Scope of changes (all additive):
#   /opt/metacubexd-switch/            new directory (code + config + sqlite)
#   /etc/init.d/metacubexd-switch      NEW procd service file (not enabled)
#
# It does not touch /etc/config, mihomo's config.yaml, firewall, mosdns, cron,
# or any existing init script. Autostart is left disabled on purpose.
set -eu

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
DEST="${DEST:-/opt/metacubexd-switch}"
INIT=/etc/init.d/metacubexd-switch

if [ "$(id -u)" != "0" ]; then
	echo "run as root" >&2
	exit 1
fi

command -v python3 >/dev/null 2>&1 || {
	echo "python3 missing on this router" >&2
	exit 1
}

SAFE_DEST=$(printf '%s' "$DEST" | tr -cd 'A-Za-z0-9/._-')
if [ "$SAFE_DEST" != "$DEST" ] || [ -z "$DEST" ] || [ "$DEST" = "/" ]; then
	echo "refusing unsafe DEST: $DEST" >&2
	exit 1
fi

echo "== installing to $DEST"
mkdir -p "$DEST/smartswitch"
cp -f "$SRC_DIR/engine.py" "$DEST/engine.py"
cp -f "$SRC_DIR"/smartswitch/*.py "$DEST/smartswitch/"
if [ ! -f "$DEST/config.json" ]; then
	cp -f "$SRC_DIR/config.example.json" "$DEST/config.json"
	echo "   wrote default config.json"
else
	echo "   kept existing config.json"
fi
chmod 755 "$DEST" "$DEST/engine.py"

if [ -f "$INIT" ]; then
	echo "   init script already exists, leaving it as is"
else
	cp -f "$SRC_DIR/metacubexd-switch.init" "$INIT"
	chmod 755 "$INIT"
	echo "   created $INIT (autostart NOT enabled)"
fi

python3 - <<'PY'
import json, os, sys
path = os.environ.get("DEST", "/opt/metacubexd-switch") + "/config.json"
with open(path, encoding="utf-8") as fh:
    cfg = json.load(fh)
print("   controller=%s listen=%s:%s dry_run=%s" % (
    cfg.get("controller"), cfg.get("listen_host"), cfg.get("listen_port"), cfg.get("dry_run")))
PY

cat <<'EOF'

== done (service NOT started, autostart NOT enabled)

Verify read-only collection first:
  /etc/init.d/metacubexd-switch start
  sleep 3
  curl -s http://127.0.0.1:9095/api/health
  curl -s http://127.0.0.1:9095/api/diagnostics
  curl -s 'http://127.0.0.1:9095/api/metrics/groups?scope=switchable'

Stop / remove:
  /etc/init.d/metacubexd-switch stop
  sh uninstall.sh
EOF
