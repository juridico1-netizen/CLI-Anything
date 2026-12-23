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
| `serve --dados <pasta dados>` | ponte local: o Sistema PK grava clientes, processos, tarefas, andamentos e mudança de etapa; registro em `~/SistemaPK/gravacoes.log` |

## Espelho às 19h (Agendador de Tarefas)

```
schtasks /Create /F /SC DAILY /ST 19:00 /TN "Espelho ADVBOX 19h" /TR "cli-anything-advbox mirror --out \"\\\\servidor\\pasta\\Sistema PK\\dados\""
```

## Testes

`pytest cli_anything/advbox/tests` (sem rede; o HTTP é simulado).

Rotas mapeadas a partir do conector oficial `n8n-nodes-advbox` 1.0.54; o formato exato das respostas deve ser conferido com `--json` na primeira execução real.

## Ponte de gravação

`cli-anything-advbox serve --dados "\\servidor\pasta\Sistema PK\dados"` sobe a ponte na porta 8765 e grava `dados/ponte.js`, que a tela lê para saber onde gravar. Opcional no `config.env`: `PONTE_CHAVE=` (exige a chave nas gravações) e `DATA_FORMATO=iso` (o padrão é br: o ADVBOX exige DD/MM/AAAA).

## Logins do Sistema PK

`cli-anything-advbox acessos sincronizar --dados <pasta dados>` cria um login para cada usuário do ADVBOX
(nome.sobrenome, ou o e-mail do ADVBOX) e um login `master`, com senha própria em PBKDF2 em `dados/acessos.js`.
As senhas novas vão só para `~/SistemaPK/senhas-iniciais.csv`, no PC local. Rodar de novo mantém as senhas
existentes, cria as de quem entrou e desativa quem saiu do ADVBOX. Esqueceu a senha:
`acessos redefinir --dados <pasta dados> <login>`.

## Mensagens internas

A ponte guarda as mensagens em `~/SistemaPK/mensagens.db` (SQLite, fora da pasta compartilhada).
A tela abre uma sessão em `POST /entrar` com a mesma senha do Sistema PK e usa o token em todas as
chamadas: quem escreve e quem grava no ADVBOX é sempre o login da sessão. Da rede, a ponte só aceita
pedidos com token; a chave `PONTE_CHAVE` sozinha vale só no próprio PC. Para os outros computadores
usarem, rode a ponte com `--host 0.0.0.0` e libere a porta 8765 no firewall só para a rede local.

## Agente de prazos

Intimação (DJEN por OAB, ou incluída à mão) → leitura pelo agente (`prazos/AGENTE.md`) → proposta de tarefa pelas regras do
escritório (`prazos/regras.json`, hoje o Manual V3) → conferência em `sistema-pk/prazos.html` → gravação no ADVBOX.
O agente nunca calcula data nem grava: a contagem é do código (`prazos/calendario.py`) e o lançamento exige login liberado.

```
cli-anything-advbox prazos oab RS12345 RS67890          # OABs acompanhadas
cli-anything-advbox prazos conferentes nome.sobrenome    # quem lança, além da diretoria
cli-anything-advbox prazos controladoria <id do usuário> # quem recebe as guias
cli-anything-advbox prazos coletar --dias 3
cli-anything-advbox --json prazos novas                  # o agente lê
cli-anything-advbox prazos triar triagem.json --dados "<pasta dados>"
cli-anything-advbox prazos correcoes                     # o que a controladoria mudou
```

POP novo: edite `prazos/regras.json` e rode `prazos regras --dados "<pasta dados>"`, que também confere se os nomes das tarefas
existem no ADVBOX. Feriados e suspensões por tribunal ficam em `prazos/calendario.json`, sempre com a fonte.
A fila fica em `~/SistemaPK/prazos.db`, no PC da ponte.
