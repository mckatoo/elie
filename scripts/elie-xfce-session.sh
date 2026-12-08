#!/bin/sh
# elie-xfce-session.sh — integra o Élie à sessão Xfce (X11).
#
# Chamado por ~/.config/xfce4/xinitrc. Faz três coisas:
#   1. registra os atalhos do Xfce (F12, Fn+F12 e F9);
#   2. inicia o painel no monitor DP-2;
#   3. inicia o ícone da bandeja.
#
# Os atalhos chamam `elie.py --trigger|--textbox|--toggle-mute`, que falam
# com o daemon pelo socket em $XDG_RUNTIME_DIR — sem depender do KGlobalAccel.

set -u

EF="$HOME/.local/share/opencode-elie"
PY="$EF/venv/bin/python"
LOG="${XDG_CACHE_HOME:-$HOME/.cache}/elie-xfce-session.log"
XFCONF=/usr/bin/xfconf-query
SETSID=/usr/bin/setsid

mkdir -p "$(dirname "$LOG")" 2>/dev/null
log() { printf '%s %s\n' "$(date '+%F %T')" "$*" >>"$LOG" 2>/dev/null; }

# Chamado apenas pelo ~/.config/xfce4/xinitrc; exige um servidor X ativo.
# Não checar XDG_CURRENT_DESKTOP aqui: no xinitrc ele ainda pode conter o
# valor da sessão anterior (ex.: KDE).
[ -n "${DISPLAY:-}" ] || exit 0

# Uma execução por sessão.
RUNTIME="${XDG_RUNTIME_DIR:-/tmp}"
if [ -x /usr/bin/flock ]; then
    exec 9>"$RUNTIME/elie-xfce-session.lock"
    /usr/bin/flock -n 9 || exit 0
fi

log "==== inicio ===="

# Dá tempo ao xfconfd/xfsettingsd.
sleep 2

set_key() {
    _path="$1"
    _value="$2"
    if "$XFCONF" -c xfce4-keyboard-shortcuts -p "$_path" >/dev/null 2>&1; then
        "$XFCONF" -c xfce4-keyboard-shortcuts -p "$_path" -s "$_value" >>"$LOG" 2>&1 \
            || log "falha ao definir $_path"
    else
        "$XFCONF" -c xfce4-keyboard-shortcuts -p "$_path" -n -t string -s "$_value" >>"$LOG" 2>&1 \
            || log "falha ao criar $_path"
    fi
}

set_key "/commands/custom/F12"      "$PY $EF/elie.py --trigger"
set_key "/commands/custom/XF86Mail" "$PY $EF/elie.py --textbox"
set_key "/commands/custom/F9"       "$PY $EF/elie.py --toggle-mute"
log "atalhos: F12=ouvir  Fn+F12=caixa de pedido  F9=voz on/off"

start_once() {
    _name="$1"
    shift
    _pidfile="$RUNTIME/elie-$_name.pid"
    if [ -f "$_pidfile" ]; then
        _pid=$(cat "$_pidfile" 2>/dev/null)
        if [ -n "$_pid" ] && kill -0 "$_pid" 2>/dev/null; then
            log "$_name já em execução (pid $_pid)"
            return 0
        fi
    fi
    "$SETSID" "$@" 9>&- >>"$LOG" 2>&1 &
    echo $! >"$_pidfile"
    log "$_name iniciado (pid $!)"
}

start_once dashboard "$PY" "$EF/elie-dashboard.py" --screen-name "DP-2,DisplayPort-1" --screen 2 --screen-wait 30
start_once tray "$PY" "$EF/elie-tray.py"

log "==== fim ===="
