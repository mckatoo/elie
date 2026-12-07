#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DEST_DIR="$CONFIG_HOME/opencode-elie"
DEST="$DEST_DIR/config.json"

mkdir -p "$DEST_DIR"

if [ -e "$DEST" ] && [ ! -L "$DEST" ]; then
    BACKUP="$DEST.bak.$(date +%Y%m%d%H%M%S)"
    mv "$DEST" "$BACKUP"
    echo "Backup do config antigo: $BACKUP"
fi

ln -sfn "$ROOT/config.json" "$DEST"
echo "Config: $DEST -> $ROOT/config.json"
