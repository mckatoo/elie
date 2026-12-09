#!/bin/bash
# OSD de volume próprio para XFCE: muda o volume via PipeWire/PulseAudio e
# exibe uma notificação substituta (mesma ID) para não acumular balões.
set -euo pipefail

ACTION="${1:-}"
STEP="${2:-5%}"
SINK="@DEFAULT_SINK@"
REPLACE_ID_FILE="/tmp/opencode-elie-volume-notify-id"

# Ícone simples do tema breeze-dark (já instalado no sistema).
ICON_VOLUME="audio-volume-high-symbolic"
ICON_MUTED="audio-volume-muted-symbolic"

get_volume() {
    pactl get-sink-volume "$SINK" | head -1 | grep -o '[0-9]*%' | head -1 | tr -d '%'
}

is_muted() {
    pactl get-sink-mute "$SINK" | grep -q 'sim\|yes'
}

show_osd() {
    local vol icon title
    vol="$(get_volume)"
    if is_muted || [ "${vol:-0}" -eq 0 ]; then
        icon="$ICON_MUTED"
        title="Mudo"
    elif [ "$vol" -le 30 ]; then
        icon="$ICON_VOLUME"
        title="Volume ${vol}%"
    elif [ "$vol" -le 70 ]; then
        icon="$ICON_VOLUME"
        title="Volume ${vol}%"
    else
        icon="$ICON_VOLUME"
        title="Volume ${vol}%"
    fi

    local replace_id=0
    if [ -f "$REPLACE_ID_FILE" ]; then
        replace_id="$(cat "$REPLACE_ID_FILE" 2>/dev/null || echo 0)"
    fi

    local new_id
    new_id="$(notify-send -a "Xfce volume control" -i "$icon" -t 1800 -r "$replace_id" \
        "$title" " " 2>/dev/null | tail -1 | grep -o '[0-9]*$' || echo "$replace_id")"
    echo "${new_id:-$replace_id}" > "$REPLACE_ID_FILE"
}

case "$ACTION" in
    up)
        pactl set-sink-volume "$SINK" "+${STEP}" >/dev/null
        show_osd
        ;;
    down)
        pactl set-sink-volume "$SINK" "-${STEP}" >/dev/null
        show_osd
        ;;
    mute)
        pactl set-sink-mute "$SINK" toggle >/dev/null
        show_osd
        ;;
    *)
        echo "Uso: $0 {up|down|mute} [step]" >&2
        exit 2
        ;;
esac
