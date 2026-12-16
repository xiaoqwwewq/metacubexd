#!/bin/sh
# Restore the mihomo external-ui from the backup made before the smart-switch
# panel was copied in. Only touches /cus/mihomo/ui — never the mihomo config.
set -eu

BACKUP=/opt/metacubexd-switch/backups/cus-mihomo-ui-20261216.tar.gz
TARGET=/cus/mihomo/ui

if [ "$(id -u)" != "0" ]; then
	echo "run as root" >&2
	exit 1
fi
if [ ! -f "$BACKUP" ]; then
	echo "backup not found: $BACKUP" >&2
	exit 1
fi

echo "== restoring $TARGET from $BACKUP"
rm -rf "$TARGET"
mkdir -p "$TARGET"
tar xzf "$BACKUP" -C /cus/mihomo
echo "== done. Reload http://10.10.10.1:9090/ui/ (hard refresh)."
