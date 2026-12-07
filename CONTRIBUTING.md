# Como contribuir — Élie

Este documento descreve o fluxo de trabalho com **issues** e com o board do
GitHub Projects. A ideia é manter o processo leve: issues são a fonte da
verdade, o board é a visão do momento e os campos ajudam na triagem.

## Princípios

- **Issue é a fonte da verdade.** Contexto, reprodução, critérios de aceite e
  histórico ficam nela; o card do board apenas representa o estado atual.
- **Board é visão, não cópia.** Não duplique informação no card; use a issue.
- **Uma mudança por issue.** Se o escopo crescer, divida em issues menores.
- **Nada é commitado ou enviado sem aprovação explícita do mantenedor.**
  Alterações de código podem ser feitas e testadas; commit/push só depois do
  “ok”.
- **Teste antes de fechar.** `check-types`, testes unitários, e2e e snapshots
  visuais, conforme o tipo de mudança.

## Board

- **Board:** <https://github.com/users/mckatoo/projects/20>
- **Repositório:** <https://github.com/mckatoo/elie>
- **Campos:** `Área`, `Prioridade` (P0–P2) e `Tipo` (Bug/Melhoria/Tarefa).

### Colunas

| Coluna | Significado | Regra |
|---|---|---|
| **Backlog** | Ideia ou necessidade ainda não comprometida | Pode entrar vaga; ainda sem prazo ou critério fechado |
| **A fazer** | Comprometido para o curto prazo | Escopo, critério de aceite e prioridade definidos; manter no máximo ~3–5 itens |
| **Em andamento** | Alguém está trabalhando agora | No máximo **1 item por pessoa**; mover ao começar de verdade |
| **Em revisão** | Código pronto, aguardando teste/aprovação | Use para “pronto para testar”; não é depósito de dúvidas |
| **Concluído** | Aceito e finalizado | Só depois do “ok” e do commit; issue fechada |

### O que evitar

- Não renomeie nem remova as opções de `Status`; isso quebra filtros e a
  leitura do board.
- Não coloque cards direto em **Em revisão** ou **Concluído** sem passar pelo
  fluxo.
- Não use **Concluído** como arquivo; use **Archive** para itens antigos.
- Não crie colunas novas (ex.: “Urgente”, “Bloqueado”) sem combinar; use
  `Prioridade`, labels ou comentários.
- Não mova um card para trás sem comentar o motivo.

## Backlog ou A fazer?

**Backlog** — coloque quando:

- for uma ideia, dúvida ou problema ainda sem urgência;
- o escopo ou o benefício não estiver claro;
- não houver capacidade imediata para trabalhar nisso.

**A fazer** — promova do Backlog somente quando:

- o problema/benefício estiver claro;
- houver **critério de aceite** verificável;
- `Área`, `Prioridade` e `Tipo` estiverem preenchidos;
- houver espaço na frente de trabalho.

Regra prática: **Backlog é estacionamento; A fazer é fila do dia.** Se tudo é
“A fazer”, nada é prioridade.

## Fluxo de uma mudança

1. **Abrir a issue** com título acionável e corpo contendo contexto,
   reprodução (para bugs), comportamento esperado e critérios de aceite.
2. **Adicionar ao Project** e deixar em **Backlog**; preencher os campos aos
   poucos.
3. **Promover para A fazer** quando os critérios acima forem atendidos.
4. **Mover para Em andamento** ao começar; atribuir a si e comentar o plano.
5. **Mover para Em revisão** quando o código estiver pronto para teste;
   comentar “pronto para testar”.
6. **Concluir** após o “ok”: commit, fechar a issue (`Closes #N`) e mover para
   **Concluído**.
7. **Arquivar** o card depois de um tempo; não apagar o histórico.

### Bloqueios, duplicatas e descarte

- **Bloqueado:** mantenha em A fazer/Em andamento, adicione a label `blocked` e
  comente o motivo. Não crie uma coluna para isso.
- **Duplicado/descartado:** feche como *not planned* citando o item
  relacionado; não delete a issue.
- **Ideia descartada:** mova para Backlog e feche, ou feche como *not planned*.

## Rotina leve

1. **Uma vez por semana (10 min):** revise o Backlog, promova no máximo 3 itens
   para A fazer e feche o que perdeu sentido.
2. **Ao começar:** mantenha apenas 1 item em Em andamento.
3. **Ao terminar:** Em revisão → seu teste → Concluído.
4. **Periodicamente:** arquive os cards concluídos antigos.

## Estrutura de uma issue

- **Título:** acionável e específico (ex.: “Voz: gatilho ‘Élie’ não dispara
  pedidos”).
- **Contexto:** o que aconteceu e por quê.
- **Reprodução:** passos, frequência e ambiente.
- **Esperado × atual:** comportamento desejado e observado.
- **Critérios de aceite:** lista verificável.
- **Referências:** arquivos, logs, prints.

Labels úteis: `bug`, `enhancement`, `dashboard`, `review`.

## Commits e testes

- Commits convencionais (`feat`, `fix`, `test`, `docs`, `chore`).
- Referencie a issue: `Closes #12` ou `Refs #12`.
- Antes de pedir aprovação, rode o que existir no projeto:
  `check-types`, testes e snapshots.
- Não faça commit nem push sem o “ok” do mantenedor.
