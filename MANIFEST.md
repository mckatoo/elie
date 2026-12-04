# Mapa do código do Élie

Tudo o que foi escrito para o Élie está em:

```
~/.local/share/opencode-elie
```

O diretório de projetos (`~/Projetos`) agora tem um link simbólico
`elie` apontando para a pasta acima.

## Fontes (código nosso)

| Arquivo | Linhas | Função |
|---|---:|---|
| `elie.py` | 1269 | Daemon principal: escuta, template, whisper, socket, atalhos, mute, monitor global, envio ao OpenCode |
| `elie-textbox.py` | 647 | Caixa de pedido do Fn+F12 no estilo do composer do OpenCode, com ditado, imagens e botão × por anexo |
| `elie-dashboard.py` | 581 | Painel PyQt no segundo monitor (status, prompt, resposta, CPU/RAM, zoom) |
| `elie-tray.py` | 182 | Ícone verde/vermelho no system tray (StatusNotifierItem) |
| `template_wake.py` | 155 | Casamento do gatilho “Élie” por MFCC + DTW |
| `record.py` | 171 | Gravação dos templates do gatilho |
| `README.md` | — | Documentação de uso |
| `DEVELOPMENT.md` | — | Guia de desenvolvimento (reload, watchers, Git) |
| `requirements.txt` | — | Dependências Python do projeto |

## Configuração, serviços e atalhos

| Caminho | Função |
|---|---|
| `~/.config/opencode-elie/config.json` | Configuração do Élie |
| `~/.config/systemd/user/opencode-elie.service` | Serviço do daemon |
| `~/.config/systemd/user/opencode-elie-tray.service` | Serviço opcional do ícone (desabilitado; o autostart usa o .desktop) |
| `~/.config/autostart/elie-tray.desktop` | Autostart do ícone da bandeja no KDE |
| `~/.config/autostart/elie-dashboard.desktop` | Autostart do painel no KDE |
| `~/.local/bin/elie-trigger` | Simula F12 (voz) |
| `~/.local/bin/elie-text` | Envia texto direto/abre a caixa |
| `~/.local/bin/elie-voice` | Liga/desliga a voz |
| `~/.local/bin/elie-record` | Grava templates do gatilho |
| `~/.local/bin/elie-dashboard` | Abre o painel PyQt |
| `scripts/elie-dashboard-dev` | Mata/abre o painel em foreground para desenvolvimento |

## Dados e estado

| Caminho | Função |
|---|---|
| `templates/trigger-*.wav` | Amostras da sua voz para o gatilho |
| `templates/example.wav` | Exemplo de uso |
| `model/` | Modelo Vosk português (offline) |
| `venv/` | Python + Vosk + Edge TTS + PyQt6 + psutil |
| `status.json` | Estado atual lido pelo painel |
| `muted` | Marcador de voz desligada |
| `dashboard.ini` | Tamanho/posição salvos do painel |
| `dashboard-zoom` | Zoom do texto da resposta |
| `cue.wav` | Bipe de ativação |

## Componentes de terceiros (não são código nosso)

| Caminho | O que é |
|---|---|
| `~/.local/share/opencode-voice-dictation/whisper.cpp/` | Binário/modelo do whisper.cpp |
| `~/.cache/opencode/npm/opencode-voice-dictation@latest/` | Plugin de ditado do OpenCode (npm) |
| `github:psygreg/prompt-blocker` | Plugin de segurança do OpenCode |
| `~/.config/opencode/opencode.json` | Lista de plugins do OpenCode |

## Como inspecionar

```bash
# abrir a pasta no VS Code
code ~/.local/share/opencode-elie

# ou no gerenciador de arquivos
xdg-open ~/.local/share/opencode-elie

# ler os fontes
less ~/.local/share/opencode-elie/elie.py
less ~/.local/share/opencode-elie/elie-textbox.py
less ~/.local/share/opencode-elie/elie-dashboard.py

# ver os serviços
systemctl --user cat opencode-elie.service opencode-elie-tray.service

# ver a configuração
cat ~/.config/opencode-elie/config.json

# ver o autostart
cat ~/.config/autostart/elie-dashboard.desktop
```

Se quiser, posso inicializar um repositório Git nessa pasta (com `.gitignore`
para `venv/`, `model/`, `__pycache__/` e áudios) para você acompanhar as
mudanças com `git diff`/`git log`.
