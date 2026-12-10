# Elie — escuta local para o OpenCode

Daemon que fica ouvindo o microfone e transcreve pedidos. Gatilhos:

- **Palavra de ativação:** dizer `Élie <pedido>` (ex.: “Élie, abra o arquivo X”).
- **Tecla F12:** pressionar F12 e falar o pedido (não precisa dizer “Élie”).
- **Texto (Fn+F12 / LaunchMail):** abre uma caixa de texto para digitar o pedido.
- **Script:** `~/.local/bin/elie-trigger` (mesmo efeito do F12).

O gatilho usa **templates da sua própria voz** (DTW + MFCC), então funciona
mesmo quando o Vosk não entende a pronúncia “Élie”. O pedido é enviado para a
sessão ativa do OpenCode e a resposta é falada (configurável).

## Entrada por texto (Fn+F12)

A tecla **Fn+F12**, que o sistema identifica como **LaunchMail**, abre uma
caixa de texto **multilinha** (PyQt) com o título “Élie — pedido”. Use:

- **Enter** para quebrar linha.
- **Ctrl+Enter** para enviar.
- **Esc** para cancelar.

O texto (com as quebras de linha) é enviado para a sessão ativa do OpenCode,
exatamente como no modo de voz. A caixa abre **centralizada no monitor onde o
ponteiro está** (usa `activeOutputName` do KWin; a opção `ActiveMouseScreen`
fica habilitada). Se o PyQt falhar, ele cai para uma caixa `zenity` editável
ou, por último, para o `kdialog` de uma linha.

- Atalho registrado no KGlobalAccel como `text=Launch Mail`.
- Se a tecla não abrir a caixa, verifique em **Configurações → Atalhos** se
  “Launch Mail” está livre ou use o atalho manual apontando para
  `~/.local/bin/elie-text` (também aceita o texto como argumento).

### Imagens

A caixa também aceita imagens:

- **Ctrl+V** cola um screenshot/imagem da área de transferência.
- **Arrastar e soltar** uma imagem no editor.
- Botão **Anexar imagem** para escolher arquivos.
- As imagens aparecem como miniaturas, cada uma com um **×** para remover só aquela; **Limpar imagens** remove todas.
- O pedido com anexos vai para o OpenCode com `files` (até 20 MB por imagem).
- Se você colar só a imagem, sem texto, o pedido vira “Analise a imagem.”.
- As imagens coladas ficam em `/tmp/elie-img-*.png` e são limpas após 24 h.


## Falar todas as respostas e silenciar

Por padrão (`speakAllReplies: true`), o Élie fala **toda** resposta nova da
sessão ativa — inclusive as que você digitou direto no OpenCode. Para não
repetir respostas de pedidos feitos por voz/texto, ele compartilha o controle
de mensagens já faladas.

Para desligar/ligar a voz (TTS e bipe):

- **F9** — alterna voz ligada/desligada.
- `elie-voice off` / `elie-voice on` / `elie-voice toggle` / `elie-voice status`.
- Por voz: “Élie, fique quieto” (desliga) ou “Élie, pode falar” (liga).

O estado fica no arquivo `~/.local/share/opencode-elie/muted` e persiste entre
reinícios. Enquanto está desligado, o Élie continua ouvindo e enviando pedidos,
mas não fala nada — e não repete respostas antigas ao religar.

### Pronúncia de termos técnicos

A voz padrão é `pt-BR-FranciscaNeural`. Como ela é pt-BR, usamos o mapa
`pronunciations` para aproximar termos ingleses:

```json
"pronunciations": {
  "gitignore": "guit ignore",
  "github": "guit hub",
  "stylesheet": "staileshit",
  "padding": "péding",
  "genshin": "Guenshin",
  "mckatoo": "m c cato o",
  "git": "guit"
}
```

Além do mapa manual, o Élie carrega `pronunciations-auto.json.gz` (gerado a
partir do CMUdict): são cerca de 110 mil palavras inglesas já convertidas para
uma grafia pt-BR, incluindo compostos (`watchdog` → `uátch dóg`). Palavras que
também existem em português (validado com o hunspell) ficam de fora.

Prioridade: **automático < manual** — o que estiver em `pronunciations`
sempre vence. Para ver o que seria aplicado a um texto:

```bash
elie.py --suggest-pronunciations "o watchdog do firewall"
elie.py --suggest-pronunciations < resposta.txt
```

Para regerar o dicionário automático (precisa de internet e do `hunspell`):

```bash
python3 tools/build_pronunciations.py
```

Para desligar o modo automático, use `"autoPronunciations": false` no
`config.json`.

Emojis (👍, ✅, ❌ etc.) são removidos apenas da fala; no texto continuam.

Para adicionar um termo, edite `pronunciations` no `config.json` (só o termo
novo; os padrões são mesclados), valide com `jq . ~/.config/opencode-elie/config.json`,
teste com `elie.py --test-tts "termo"` e reinicie o serviço.

## Indicador na bandeja do KDE

O autostart do KDE (`~/.config/autostart/elie-tray.desktop`) inicia um ponto no **system tray**:

- **verde** = voz ligada
- **vermelho** = voz desligada

Clique no ponto para alternar. O tooltip mostra o estado. Ele lê o mesmo arquivo
`muted`, então acompanha o F9, o `elie-voice` e os comandos de voz.

O serviço systemd `opencode-elie-tray` continua existindo, mas fica **desabilitado**
para não abrir dois ícones; quem inicia é o autostart do KDE.

```bash
# iniciar manualmente nesta sessão
systemctl --user start opencode-elie-tray
systemctl --user status opencode-elie-tray
```

## Painel no segundo monitor (PyQt)

O `elie-dashboard.py` mostra estado da voz, último pedido, última resposta e
CPU/RAM. Ele lê `status.json` e o arquivo `muted`.

```bash
elie-dashboard --screen 2                 # monitor 2
elie-dashboard --screen 2 --fullscreen    # tela cheia
elie-dashboard --screen 2 --always-on-top # acima das janelas
elie-dashboard --list-screens             # lista os monitores
```

**Zoom do texto:** `Ctrl + Scroll` aumenta/diminui **somente o texto da resposta**; `Ctrl+0` volta a 100%.
A janela e os cards permanecem do mesmo tamanho. O nível fica salvo em
`dashboard-zoom`. A posição/tamanho (incluindo a moldura da janela) e o
monitor ficam em `dashboard.ini` em pixels legíveis (`x`, `y`, `width`,
`height`, `screen`) e são restaurados no próximo login. O formato antigo
`@ByteArray` é migrado automaticamente. O campo `version=2` é interno e
indica que os valores já incluem a moldura da janela.


## Arquivos

| Caminho | O que é |
|---|---|
| `~/.config/opencode-elie/config.json` | configuração |
| `~/.local/share/opencode-elie/elie.py` | daemon |
| `~/.local/share/opencode-elie/elie-textbox.py` | caixa multilinha do Fn+F12 |
| `~/.local/share/opencode-elie/template_wake.py` | casamento por template |
| `~/.local/share/opencode-elie/templates/trigger-*.wav` | suas amostras de “Élie” |
| `~/.local/share/opencode-elie/templates/example.wav` | exemplo de uso |
| `~/.config/systemd/user/opencode-elie.service` | serviço de usuário |

## Gravar/regravar o gatilho

```bash
elie-record trigger    # 3 takes de "Élie"
elie-record example    # 1 frase completa: "Élie, abra o arquivo..."
```

O gravador para o serviço, grava, recorta o silêncio e reinicia o serviço.

## Comandos úteis

```bash
systemctl --user status opencode-elie
systemctl --user restart opencode-elie
journalctl --user -u opencode-elie -f      # ver transcrições ao vivo
~/.local/bin/elie-trigger                   # simular F12
```

## Configuração

```jsonc
{
  "wakeEngine": "template",    // "template" (sua voz) ou "vosk"
  "templateThreshold": 12.0,   // menor = mais rígido
  "templateVotes": 1,          // quantos templates precisam casar
  "templateConfirmations": 1,  // leituras seguidas
  "transcriber": "whisper",    // "whisper" (preciso) ou "vosk" (rápido)
  "sendToSession": false,      // true = envia o pedido para o OpenCode
  "speakReplies": true
}
```

Para enviar ao OpenCode, troque `sendToSession` para `true` (e, se quiser
respostas faladas, mantenha `speakReplies`).

O `config.json` é versionado na raiz do repositório. Os caminhos usam `$HOME`
em vez de caminhos absolutos; o serviço expande `$HOME`, `${HOME}` e `~` ao
carregar. Para ligar a configuração local ao arquivo do repositório:

```bash
scripts/link-config.sh
```

O script faz backup de um `config.json` local existente antes de criar o
symlink.

## Observações

- O F12 é registrado no KGlobalAccel (KDE) automaticamente. Se falhar, crie um
  atalho manual em **Configurações → Atalhos → Adicionar comando** apontando
  para `~/.local/bin/elie-trigger`.
- O microfone está captando bem baixo (pico por volta de -27 dBFS). O daemon
  normaliza o volume antes de transcrever.
- O whisper-small é mais preciso, mas leva ~10 s com a CPU disputada (jogo
  rodando) e ~2–3 s com a máquina livre.
- Enquanto a resposta estiver sendo falada, o microfone é ignorado para não
  escutar a própria voz.

## Como contribuir

O fluxo de issues, o board Kanban, os critérios de **Backlog × A fazer** e a
política de commits estão em [CONTRIBUTING.md](CONTRIBUTING.md).

- Board: <https://github.com/users/mckatoo/projects/20>
- Issues: <https://github.com/mckatoo/elie/issues>

## Licença

Este projeto é distribuído sob a **GNU GPL v3.0**. Veja [LICENSE](LICENSE).
