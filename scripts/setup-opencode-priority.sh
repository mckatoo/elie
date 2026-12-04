#!/usr/bin/env bash
# Cria a regra do ananicy para o OpenCode ficar abaixo do jogo em prioridade.
# Rode com: sudo bash scripts/setup-opencode-priority.sh
set -euo pipefail

RULE="/etc/ananicy.d/00-default/opencode.rules"
mkdir -p "$(dirname "$RULE")"

cat > "$RULE" <<'EOF'
{ "name": "ai.opencode", "type": "Heavy_CPU" }
{ "name": "OpenCode", "type": "Heavy_CPU" }
{ "name": "opencode-cli", "type": "Heavy_CPU" }
{ "name": "opencode-pty", "type": "Heavy_CPU" }
{ "name": "opencode", "type": "Heavy_CPU" }
EOF

systemctl restart ananicy-cpp
echo "Regra criada em $RULE"
echo "--- conteúdo:"
cat "$RULE"
echo "--- prioridades atuais:"
ps -eo pid,ni,comm | grep -E 'opencode|Genshin' || true
