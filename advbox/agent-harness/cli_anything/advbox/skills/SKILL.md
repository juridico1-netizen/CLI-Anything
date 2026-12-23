---
name: cli-anything-advbox
description: Operar o ADVBOX (software jurídico) pela linha de comando: clientes, processos, tarefas, prazos, mover card de etapa e gerar o espelho diário do Sistema PK.
---
# cli-anything-advbox

Use `cli-anything-advbox --json <comando>` e leia o JSON.

- Prazos do dia: `tasks list --status pending --deadline-from AAAA-MM-DD --deadline-to AAAA-MM-DD`
- Tarefas de um usuário: `tasks list --user-id <id>` (ids em `users`)
- Processo e tarefas: `lawsuits get <id>`, `lawsuits history <id> --status pending`
- Mover card: `lawsuits move <id> --stage <id da etapa>` (ids das etapas em `settings`)
- Lançar tarefa: `tasks create --from <id> --type-id <tipo> --lawsuit-id <id> --start-date <data> --guests <ids> [--deadline <data>] [--agenda] --comments "<objeto>"`
- Espelho do Sistema PK: `mirror --out <pasta dados>`

Regras do escritório: gravações (create, move, add-movement) só com o sim de quem pediu; prazo fatal vai no campo próprio (`--deadline`), objeto concreto no comentário.

- Prazos das intimações: siga `cli_anything/advbox/prazos/AGENTE.md` (coletar, ler, `prazos triar`). O agente só propõe; quem lança é a controladoria, em `prazos.html`.
