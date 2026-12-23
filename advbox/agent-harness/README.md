# cli-anything-advbox

CLI para a API REST do [ADVBOX](https://advbox.com.br/api) (software de gestão jurídica), no padrão CLI-Anything: subcomandos, saída `--json` para agentes e modo interativo.

## Instalação (Windows, no computador com IP liberado no ADVBOX)

```
cd advbox\agent-harness
pip install -e .
cli-anything-advbox config set-token     # o token fica só em %USERPROFILE%\.cli-anything-advbox\config.env
cli-anything-advbox config test
```

A API do ADVBOX só aceita chamadas de IPs liberados pelo suporte: rode no computador do escritório.

## Comandos

| Comando | O que faz |
|---|---|
| `users`, `settings` | usuários, etapas, tipos de tarefa e origens da conta |
| `customers list/get/create/birthdays` | clientes |
| `lawsuits list/get/create/history/movements/add-movement` | processos (cards) |
| `lawsuits move <id> --stage <etapa>` | muda a coluna do card (PUT `stages_id`) |
| `tasks list/get/create` | tarefas; `--status pending`, `--deadline-from/--deadline-to` para prazos |
| `mirror --out <pasta>` | espelho diário para o Sistema PK (`espelho.js` + histórico) |
| `report deadlines --days 5 --csv prazos.csv` | prazos pendentes em planilha |

## Espelho às 19h (Agendador de Tarefas)

```
schtasks /Create /F /SC DAILY /ST 19:00 /TN "Espelho ADVBOX 19h" /TR "cli-anything-advbox mirror --out \"\\\\servidor\\pasta\\Sistema PK\\dados\""
```

## Testes

`pytest cli_anything/advbox/tests` (sem rede; o HTTP é simulado).

Rotas mapeadas a partir do conector oficial `n8n-nodes-advbox` 1.0.54; o formato exato das respostas deve ser conferido com `--json` na primeira execução real.
