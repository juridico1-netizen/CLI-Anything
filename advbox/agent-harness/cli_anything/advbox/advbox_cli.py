#!/usr/bin/env python3
"""cli-anything-advbox: opera o ADVBOX (software jurídico) pela linha de comando.

Exemplos:
  cli-anything-advbox config test
  cli-anything-advbox --json tasks list --status pending --deadline-from 2026-12-21 --deadline-to 2026-12-21
  cli-anything-advbox lawsuits move 123456 --stage 4551188
  cli-anything-advbox mirror --out "C:/SISTEMA PK/dados"        # espelho diário do Sistema PK
  cli-anything-advbox report deadlines --days 5 --csv prazos.csv
"""
from __future__ import annotations

import csv
import json
import os
import shlex
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import click

from .utils.advbox_backend import (CONFIG_DIR, AdvboxBackend, AdvboxError, items, load_config, pending_tasks)

_state = {"json": False, "config": None, "backend": None}


def backend() -> AdvboxBackend:
    if _state["backend"] is None:
        cfg = load_config(_state["config"])
        _state["backend"] = AdvboxBackend(cfg.get("ADVBOX_TOKEN", ""), cfg["ADVBOX_URL"])
    return _state["backend"]


def out(data, cols: list[str] | None = None):
    if _state["json"]:
        click.echo(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return
    rows = data if isinstance(data, list) else items(data) or None
    if rows is None:
        if isinstance(data, dict):
            for k, v in data.items():
                click.echo(f"{k}: {v if not isinstance(v, (dict, list)) else json.dumps(v, ensure_ascii=False)[:120]}")
        else:
            click.echo(str(data))
        return
    if not rows:
        click.echo("(nada)")
        return
    cols = cols or [c for c in ("id", "name", "title", "task", "process_number", "date", "date_deadline") if c in rows[0]] or list(rows[0])[:5]
    for r in rows:
        click.echo("  ".join(str(r.get(c, ""))[:40] for c in cols))
    click.echo(f"({len(rows)} itens)")


def run(fn):
    try:
        return fn()
    except AdvboxError as e:
        click.echo(f"Erro: {e}", err=True)
        sys.exit(1)


@click.group(invoke_without_command=True)
@click.option("--json", "use_json", is_flag=True, help="Saída em JSON (para agentes e scripts).")
@click.option("--config", type=click.Path(), help="Arquivo config.env com ADVBOX_TOKEN.")
@click.pass_context
def cli(ctx, use_json, config):
    """ADVBOX pela linha de comando (CLI-Anything)."""
    _state.update(json=use_json, config=config)
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ---------------- config ----------------
@cli.group()
def config():
    """Token e conexão."""


@config.command("set-token")
@click.option("--token", prompt=True, hide_input=True, help="Token da API do ADVBOX.")
def config_set_token(token):
    """Grava o token em ~/.cli-anything-advbox/config.env (só neste computador)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    arq = CONFIG_DIR / "config.env"
    arq.write_text(f"ADVBOX_TOKEN={token.strip()}\n", encoding="utf-8")
    try:
        os.chmod(arq, 0o600)
    except OSError:
        pass
    click.echo(f"Token gravado em {arq}")


@config.command("test")
def config_test():
    """Confere token e IP liberado (GET /settings)."""
    s = run(lambda: backend().settings()) or {}
    out({"ok": True, "usuarios": len(s.get("users", []) or []), "chaves": sorted(s)[:20]})


@cli.command()
def settings():
    """Configurações da conta: usuários, etapas, tipos de tarefa, origens."""
    out(run(lambda: backend().settings()))


@cli.command()
def users():
    """Usuários do escritório (id e nome)."""
    s = run(lambda: backend().settings()) or {}
    out(s.get("users", []) or [], ["id", "name"])


# ---------------- clientes ----------------
@cli.group()
def customers():
    """Clientes."""


@customers.command("list")
@click.option("--name")
@click.option("--identification", help="CPF ou CNPJ")
def customers_list(name, identification):
    out(run(lambda: backend().customers(name=name, identification=identification)))


@customers.command("get")
@click.argument("customer_id")
def customers_get(customer_id):
    out(run(lambda: backend().customer(customer_id)))


@customers.command("birthdays")
def customers_birthdays():
    out(run(lambda: backend().birthdays()))


@customers.command("create")
@click.option("--name", required=True)
@click.option("--users-id", required=True, type=int, help="Usuário responsável")
@click.option("--origin-id", "customers_origins_id", required=True, type=int, help="Origem do cliente (settings)")
@click.option("--identification", help="CPF ou CNPJ")
@click.option("--email")
@click.option("--cellphone")
@click.option("--phone")
@click.option("--city")
@click.option("--state")
@click.option("--notes", help="Anotações (tags #mensal, #avulso...)")
def customers_create(**kw):
    """Cadastra cliente."""
    out(run(lambda: backend().create_customer(**kw)))


# ---------------- processos ----------------
@cli.group()
def lawsuits():
    """Processos (cards do CRM)."""


@lawsuits.command("list")
@click.option("--customer-id")
@click.option("--process-number")
@click.option("--group")
@click.option("--type")
@click.option("--responsible")
@click.option("--stage", help="Fase")
@click.option("--step", help="Etapa (coluna)")
def lawsuits_list(customer_id, process_number, group, type, responsible, stage, step):
    out(run(lambda: backend().lawsuits(customer_id=customer_id, process_number=process_number, group=group,
                                       type=type, responsible=responsible, stage=stage, step=step)))


@lawsuits.command("get")
@click.argument("lawsuit_id")
def lawsuits_get(lawsuit_id):
    out(run(lambda: backend().lawsuit(lawsuit_id)))


@lawsuits.command("create")
@click.option("--users-id", required=True, type=int, help="Responsável")
@click.option("--customers-id", required=True, help="Id(s) do cliente, separados por vírgula")
@click.option("--stages-id", required=True, type=int, help="Etapa (coluna) inicial")
@click.option("--type-id", "type_lawsuits_id", required=True, type=int, help="Tipo de ação")
@click.option("--process-number")
@click.option("--folder", help="Pasta, ex.: BL 02 UNI 304")
@click.option("--notes")
def lawsuits_create(customers_id, **kw):
    ids = [int(x) for x in str(customers_id).split(",") if x.strip()]
    out(run(lambda: backend().create_lawsuit(customers_id=ids, **kw)))


@lawsuits.command("move")
@click.argument("lawsuit_id")
@click.option("--stage", "stages_id", required=True, type=int, help="Id da etapa de destino")
def lawsuits_move(lawsuit_id, stages_id):
    """Move o card para outra etapa (PUT stages_id). Teste T12 do manual."""
    out(run(lambda: backend().update_lawsuit(lawsuit_id, stages_id=stages_id)))


@lawsuits.command("history")
@click.argument("lawsuit_id")
@click.option("--status", type=click.Choice(["all", "pending", "completed"]), default="all")
def lawsuits_history(lawsuit_id, status):
    """Tarefas do processo."""
    out(run(lambda: backend().history(lawsuit_id, status)))


@lawsuits.command("movements")
@click.argument("lawsuit_id")
def lawsuits_movements(lawsuit_id):
    out(run(lambda: backend().movements(lawsuit_id)))


@lawsuits.command("add-movement")
@click.argument("lawsuit_id", type=int)
@click.option("--date", "date_", required=True, help="Data do andamento")
@click.option("--description", required=True)
def lawsuits_add_movement(lawsuit_id, date_, description):
    """Registra andamento manual."""
    out(run(lambda: backend().add_movement(lawsuit_id, date_, description)))


# ---------------- tarefas ----------------
@cli.group()
def tasks():
    """Tarefas e compromissos (posts)."""


@tasks.command("list")
@click.option("--status", type=click.Choice(["all", "pending", "completed"]), default="pending")
@click.option("--user-id")
@click.option("--lawsuit-id")
@click.option("--from", "date_start", help="Data da tarefa a partir de (aaaa-mm-dd)")
@click.option("--to", "date_end")
@click.option("--deadline-from", "deadline_start", help="Prazo fatal a partir de")
@click.option("--deadline-to", "deadline_end")
def tasks_list(status, user_id, lawsuit_id, date_start, date_end, deadline_start, deadline_end):
    out(run(lambda: backend().tasks(status=None if status == "all" else status, user_id=user_id, lawsuit_id=lawsuit_id,
                                    date_start=date_start, date_end=date_end,
                                    deadline_start=deadline_start, deadline_end=deadline_end)))


@tasks.command("get")
@click.argument("task_id")
def tasks_get(task_id):
    out(run(lambda: backend().task(task_id)))


@tasks.command("create")
@click.option("--from", "from_", required=True, type=int, help="Id de quem lança")
@click.option("--type-id", "tasks_id", required=True, type=int, help="Tipo de tarefa (catálogo)")
@click.option("--lawsuit-id", "lawsuits_id", required=True, type=int)
@click.option("--start-date", required=True)
@click.option("--guests", required=True, help="Ids dos responsáveis, separados por vírgula")
@click.option("--deadline", "date_deadline", help="Prazo fatal")
@click.option("--start-time")
@click.option("--comments", help="Objeto concreto da tarefa")
@click.option("--agenda", "display_schedule", is_flag=True, help="Lançar na agenda")
@click.option("--urgent", is_flag=True)
def tasks_create(from_, guests, display_schedule, urgent, **kw):
    """Lança tarefa no processo."""
    body = dict(kw, guests=[int(g) for g in guests.split(",") if g.strip()])
    body["from"] = from_
    if display_schedule:
        body["display_schedule"] = True
    if urgent:
        body["urgent"] = True
    out(run(lambda: backend().create_task(**body)))


# ---------------- espelho e relatórios ----------------
@cli.command()
@click.option("--out", "out_dir", required=True, type=click.Path(file_okay=False), help="Pasta dados do Sistema PK")
@click.option("--past", default=0, help="Limitar a N dias para trás (0 = todas as pendentes, sem limite)")
@click.option("--future", default=0, help="Limitar a N dias para frente (0 = sem limite)")
def mirror(out_dir, past, future):
    """Espelho diário do ADVBOX para o Sistema PK (rodar às 19h).

    Grava espelho.js (lido pelo HTML aberto direto da pasta) e historico/AAAA-MM-DD.json."""
    def _go():
        b = backend()
        hoje = date.today()
        if past or future:
            ini = (hoje - timedelta(days=past or 36500)).isoformat()
            fim = (hoje + timedelta(days=future or 36500)).isoformat()
            tarefas = pending_tasks(b, ini, fim)
        else:
            ini = fim = None
            tarefas = b.tasks(status="pending")  # todas as pendentes, inclusive sem data e audiências futuras
        data = {"gerado_em": datetime.now().isoformat(timespec="seconds"), "janela": [ini, fim],
                "settings": b.settings(), "clientes": b.customers(), "processos": b.lawsuits(),
                "tarefas": tarefas}
        pasta = Path(out_dir)
        (pasta / "historico").mkdir(parents=True, exist_ok=True)
        data["etapa_desde"] = etapa_desde(pasta / "etapas.json", data["processos"], hoje.isoformat())
        data["atendimentos"] = atendimentos(b, data["processos"], hoje)
        texto = json.dumps(data, ensure_ascii=False, default=str)
        (pasta / "historico" / f"{hoje.isoformat()}.json").write_text(texto, encoding="utf-8")
        tmp = pasta / "espelho.js.tmp"
        tmp.write_text("window.ADVBOX_ESPELHO=" + texto + ";", encoding="utf-8")
        os.replace(tmp, pasta / "espelho.js")
        return {"ok": True, "pasta": str(pasta), "clientes": len(data["clientes"]),
                "processos": len(data["processos"]), "tarefas_pendentes": len(data["tarefas"])}
    out(run(_go))


def atendimentos(b, processos: list, hoje: date, dias: int = 400) -> dict:
    """Andamentos dos cards da coluna Atendimentos (Consultoria): é onde o consultivo registra cada atendimento.
    Um GET por card, só nessa coluna, e só o último ano e pouco, para o espelho não crescer demais."""
    corte = (hoje - timedelta(days=dias)).isoformat()
    out = {}
    for p in processos:
        if str(p.get("stage", "")).strip().lower() != "atendimentos":
            continue
        try:
            ms = items(b.movements(p["id"]))
        except AdvboxError:
            continue
        out[str(p["id"])] = [{"date": str(m.get("date") or m.get("created_at") or "")[:10],
                              "description": m.get("description") or m.get("title") or m.get("text") or ""}
                             for m in ms if str(m.get("date") or m.get("created_at") or "")[:10] >= corte]
    return out


def etapa_desde(arq: Path, processos: list, hoje: str) -> dict:
    """O ADVBOX não informa desde quando o card está na etapa: guardamos isso a cada espelho.

    etapas.json = {id: [stages_id, data em que o espelho viu o card nessa etapa pela 1ª vez]}.
    Devolve {id: data}, usado no alerta de estagnado."""
    try:
        antes = json.loads(arq.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        antes = {}
    agora = {}
    for p in processos:
        lid, st = str(p.get("id")), p.get("stages_id")
        prev = antes.get(lid)
        agora[lid] = prev if prev and prev[0] == st else [st, hoje]
    arq.write_text(json.dumps(agora), encoding="utf-8")
    return {k: v[1] for k, v in agora.items()}


@cli.group()
def report():
    """Relatórios."""


@report.command("deadlines")
@click.option("--days", default=5, help="Janela em dias corridos a partir de hoje (atrasadas sempre entram)")
@click.option("--user-id", help="Só de um usuário (painel do advogado)")
@click.option("--csv", "csv_path", type=click.Path(dir_okay=False), help="Grava planilha CSV (; e UTF-8 para o Excel)")
def report_deadlines(days, user_id, csv_path):
    """Prazos e tarefas pendentes."""
    def _go():
        hoje = date.today()
        rows = pending_tasks(backend(), (hoje - timedelta(days=365)).isoformat(), (hoje + timedelta(days=days)).isoformat())
        if user_id:
            rows = [t for t in rows if user_id in json.dumps(t.get("users") or t.get("guests") or t.get("user_id") or "")]
        return rows
    rows = run(_go)
    if csv_path and rows:
        cols = sorted({k for r in rows for k, v in r.items() if not isinstance(v, (dict, list))})
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=cols, delimiter=";", extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        click.echo(f"{len(rows)} linhas em {csv_path}")
    else:
        out(rows)


# ---------------- ponte para o Sistema PK ----------------
@cli.command()
@click.option("--porta", default=8765, help="Porta na rede do escritório")
@click.option("--host", default="127.0.0.1", help="127.0.0.1 = só este PC (padrão); 0.0.0.0 = rede do escritório (exige PONTE_CHAVE)")
@click.option("--dados", "pasta_dados", type=click.Path(file_okay=False), help="Pasta dados do Sistema PK (grava ponte.js)")
@click.option("--log", "log_path", default=str(Path.home() / "SistemaPK" / "gravacoes.log"), help="Registro das gravações")
def serve(porta, host, pasta_dados, log_path):
    """Ponte local: o Sistema PK grava no ADVBOX por aqui (o token fica neste PC)."""
    from .ponte import FORMATO_DATA, criar_servidor, escrever_config_tela, ip_local
    cfg = load_config(_state["config"])
    FORMATO_DATA["v"] = cfg.get("DATA_FORMATO", "br").lower()
    chave = cfg.get("PONTE_CHAVE", "")
    if host not in ("127.0.0.1", "localhost") and not chave:
        click.echo("Erro: para abrir a ponte na rede, defina PONTE_CHAVE no config.env.", err=True)
        sys.exit(1)
    b = run(backend)
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    url = f"http://{ip_local() if host == '0.0.0.0' else host}:{porta}"
    if pasta_dados:
        escrever_config_tela(Path(pasta_dados), url, chave)
    srv = criar_servidor(b, host, porta, Path(log_path), chave, Path(pasta_dados) if pasta_dados else None)
    click.echo(f"Ponte do Sistema PK em {url}  (registro: {log_path})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


# ---------------- REPL ----------------
# ---------------- logins do Sistema PK ----------------
@cli.group()
def acessos():
    """Logins individuais do Sistema PK (um por usuário do ADVBOX)."""


def _arq_acessos(pasta):
    return Path(pasta) / "acessos.js"


def _lista_senhas(linhas, lista):
    lista = Path(lista).expanduser()
    lista.parent.mkdir(parents=True, exist_ok=True)
    novo = not lista.exists()
    with open(lista, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        if novo:
            w.writerow(["data", "login", "nome", "senha inicial"])
        for login, nome, senha in linhas:
            w.writerow([date.today().isoformat(), login, nome, senha])
    return lista


@acessos.command("sincronizar")
@click.option("--dados", "pasta", required=True, help="Pasta dados do Sistema PK (onde fica espelho.js)")
@click.option("--master", "masters", multiple=True, help="Login ou e-mail que também entra como master")
@click.option("--lista", default=str(CONFIG_DIR.parent / "SistemaPK" / "senhas-iniciais.csv"),
              show_default=True, help="Arquivo local com as senhas novas (não use a pasta compartilhada)")
def acessos_sincronizar(pasta, masters, lista):
    """Cria login e senha para quem está no ADVBOX e ainda não tem; mantém as senhas existentes."""
    from . import acessos as A
    s = run(lambda: backend().settings()) or {}
    arq = _arq_acessos(pasta)
    try:
        dados, novos = A.sincronizar(s.get("users", []) or [], A.ler(arq), set(masters))
    except ValueError as e:
        raise click.ClickException(str(e))
    A.gravar(arq, dados)
    onde = _lista_senhas(novos, lista) if novos else None
    out({"acessos": str(arq), "ativos": sum(1 for r in dados["usuarios"] if r.get("ativo", True)),
         "novos": [n[0] for n in novos], "senhas_em": str(onde) if onde else None})


@acessos.command("redefinir")
@click.option("--dados", "pasta", required=True)
@click.argument("login")
@click.option("--lista", default=str(CONFIG_DIR.parent / "SistemaPK" / "senhas-iniciais.csv"), show_default=True)
def acessos_redefinir(pasta, login, lista):
    """Gera senha nova para um login (esqueceu a senha)."""
    from . import acessos as A
    arq = _arq_acessos(pasta)
    dados = A.ler(arq)
    try:
        senha = A.redefinir(dados, login)
    except KeyError:
        raise click.ClickException(f"Login não encontrado: {login}")
    A.gravar(arq, dados)
    _lista_senhas([(A.sem_acento(login), "", senha)], lista)
    out({"login": login, "senha_nova": senha})


@acessos.command("listar")
@click.option("--dados", "pasta", required=True)
def acessos_listar(pasta):
    """Logins cadastrados (sem senha)."""
    from . import acessos as A
    out([{k: r.get(k) for k in ("login", "nome", "email", "master", "ativo")} for r in A.ler(_arq_acessos(pasta))["usuarios"]],
        ["login", "nome", "email", "master", "ativo"])


from .prazos.comandos import registra as _registra_prazos  # noqa: E402
_registra_prazos(cli, backend, out)


@cli.command()
def repl():
    """Modo interativo (digite comandos sem o prefixo; 'sair' encerra)."""
    click.echo("ADVBOX CLI · digite 'help' ou 'sair'")
    while True:
        try:
            linha = input("advbox> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if linha in ("sair", "exit", "quit"):
            break
        if not linha:
            continue
        args = ["--help"] if linha == "help" else shlex.split(linha)
        try:
            cli.main(args=(["--json"] if _state["json"] else []) + args, standalone_mode=False)
        except SystemExit:
            pass
        except click.ClickException as e:
            e.show()


def main():
    cli()


if __name__ == "__main__":
    main()
