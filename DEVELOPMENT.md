# Desenvolvimento

Guia rápido para quem vem de JavaScript/TypeScript.

## O que reiniciar quando muda um arquivo

| Arquivo | Como aplicar |
|---|---|
| `elie-dashboard.py` | Matar e reabrir o painel (`elie-dashboard-dev`) |
| `elie.py` | `systemctl --user restart opencode-elie` |
| `elie-textbox.py` | Nada: cada Fn+F12 carrega de novo |
| `elie-tray.py` | `systemctl --user restart opencode-elie-tray` |

## Painel em desenvolvimento

O painel tem lock de instância única. O script `elie-dashboard-dev` mata a
instância antiga e abre a nova em foreground (com tracebacks no terminal):

```bash
elie-dashboard-dev
```

Ele usa por padrão `--screen-name DP-2 --screen 2 --screen-wait 5`.
Para passar outras opções:

```bash
elie-dashboard-dev --screen-name DP-1 --screen-wait 10
```

Se o autostart atrapalhar durante o desenvolvimento:

```bash
mv ~/.config/autostart/elie-dashboard.desktop{,.disabled}
# voltar depois
mv ~/.config/autostart/elie-dashboard.desktop{.disabled,}
```

## Watchers (tipo nodemon)

Qt não tem hot reload: o processo precisa ser reiniciado. Opções:

```bash
# watchexec (recomendado)
sudo pacman -S watchexec
cd ~/Projetos/elie
watchexec --restart --watch elie-dashboard.py -- elie-dashboard-dev

# entr
sudo pacman -S entr
cd ~/Projetos/elie
ls elie-dashboard.py | entr -r ./venv/bin/python elie-dashboard.py \
  --screen-name DP-2 --screen 2 --screen-wait 5

# nodemon (já conhecido)
npm install -g nodemon
cd ~/Projetos/elie
nodemon --watch elie-dashboard.py --delay 0.5 --exec \
  "./venv/bin/python elie-dashboard.py --screen-name DP-2 --screen 2 --screen-wait 5"
```

Antes de usar um watcher, garanta que não há instância do autostart rodando.

## Configuração versionada

O `config.json` fica na raiz do repositório e é o único arquivo de configuração
do serviço e da caixa de texto. Os caminhos usam `$HOME` (ou `~`), então não há
caminhos absolutos de usuário no repositório.

Para usar o arquivo do repositório no local padrão
(`~/.config/opencode-elie/config.json`):

```bash
scripts/link-config.sh
```

O script:

- faz backup de um `config.json` existente antes de substituí-lo;
- cria um symlink para `config.json` do repositório;
- respeita `XDG_CONFIG_HOME`.

Depois de editar o config, reinicie o serviço (`systemctl --user restart
opencode-elie`); a caixa de texto recarrega a cada Fn+F12.

## Git

O fluxo é o mesmo de JS/TS:

```bash
git status
git add -A
git commit -m "mensagem"
git switch -c minha-branch
git push
```

O que é diferente:

- `venv/` é o `node_modules` — fica no `.gitignore`.
- `requirements.txt` é o manifesto de dependências (equivalente ao
  `package.json`/lockfile).
- `templates/`, `model/`, `cue.wav`, `status.json`, `muted`, `dashboard.ini`,
  `dashboard-zoom` e `dashboard.lock` ficam fora do Git.
- `templates/` contém suas amostras de voz; não versionar em repositório público.

Repositório atual: `~/Projetos/elie` (symlink para
`~/.local/share/opencode-elie`).

## Python/Qt para quem vem de JS/TS

- `QWidget` ≈ componente; `QVBoxLayout`/`QHBoxLayout` ≈ flexbox.
- Signal/slot ≈ `addEventListener`: `botao.clicked.connect(self.funcao)`.
- `QTimer` ≈ `setInterval`; no painel: `self.timer.timeout.connect(self.refresh)`.
- `self` é explícito; indentação define blocos.
- Entrypoint: `if __name__ == "__main__":`.
- Rode sempre com o Python do venv: `./venv/bin/python arquivo.py`.
- `python -m py_compile arquivo.py` valida a sintaxe rapidamente.

## Estado do painel

O painel lê:

- `status.json` — estado atual, último pedido/resposta.
- `muted` — voz ligada/desligada.
- `dashboard-zoom` — tamanho do texto da resposta.
- `dashboard.ini` — posição/tamanho da janela.

Para testar com dados falsos, edite `status.json`:

```json
{"state":"working","prompt":"teste","reply":"resposta","session":"ses_teste"}
```

Para resetar tamanho/posição, pare o painel e apague `dashboard.ini`.

## Dependências

```bash
cd ~/Projetos/elie
./venv/bin/python -m pip freeze > requirements.txt
```

Para recriar o ambiente em outra máquina:

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```
