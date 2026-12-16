#!/bin/sh
# Remove the smart-switch engine. Only removes what install.sh created.
# Your mihomo config, /etc/config, firewall and cron entries are untouched.
set -eu

DEST="${DEST:-/opt/metacubexd-switch}"
INIT=/etc/init.d/metacubexd-switch

if [ "$(id -u)" != "0" ]; then
	echo "run as root" >&2
	exit 1
fi

if [ -f "$INIT" ]; then
	echo "== stopping and disabling service"
	"$INIT" stop 2>/dev/null || true
	"$INIT" disable 2>/dev/null || true
	rm -f "$INIT"
fi

case "$DEST" in
/opt/metacubexd-switch*|/tmp/metacubexd-switch*) ;;
*)
	echo "refusing to delete $DEST (unexpected path)" >&2
	exit 1
	;;
esac

if [ -d "$DEST" ]; then
	echo "== removing $DEST (history/traffic database included)"
	rm -rf "$DEST"
fi

echo "== done. mihomo config and network settings were never modified."
