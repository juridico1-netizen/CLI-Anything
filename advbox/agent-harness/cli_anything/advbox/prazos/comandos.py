"""Comandos ``prazos``: coleta, leitura pelo agente, propostas e regras. Lançar no ADVBOX é só pela tela, com login."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path

import click

from . import calendario as C
from . import djen
from . import motor as M
from .fila import Fila

PASTA = Path.home() / "SistemaPK"


def registra(cli, backend, out):
    @cli.group()
    @click.option("--db", default=str(PASTA / "prazos.db"), show_default=True, help="Fila de conferência")
    @click.pass_context
    def prazos(ctx, db):
        """Agente de prazos: intimação, leitura, proposta e conferência."""
        ctx.obj = Fila(Path(db))

    def cadastro(dados):
        try:
            return M.Cadastro(M.le_espelho(Path(dados) / "espelho.js"))
        except (OSError, ValueError) as e:
            raise click.ClickException(f"Não li o espelho em {dados}: {e}")

    @prazos.command("oab")
    @click.argument("oabs", nargs=-1)
    @click.pass_obj
    def oab(fila, oabs):
        """OABs acompanhadas, no formato RS12345 (sem argumento, mostra as atuais)."""
        for o in oabs:
            if not re.fullmatch(r"[A-Z]{2}\d{2,7}[A-Z]?", o.upper()):
                raise click.ClickException(f"OAB inválida: {o} (use, por exemplo, RS12345)")
        out({"oabs": fila.config("oabs", [o.upper() for o in oabs]) if oabs else fila.config("oabs") or []})

    @prazos.command("conferentes")
    @click.argument("logins", nargs=-1)
    @click.pass_obj
    def conferentes(fila, logins):
        """Logins do Sistema PK que podem conferir e lançar, além da diretoria."""
        out({"conferentes": fila.config("conferentes", list(logins)) if logins else fila.config("conferentes") or []})

    @prazos.command("controladoria")
    @click.argument("usuario_id", type=int)
    @click.pass_obj
    def controladoria(fila, usuario_id):
        """Usuário do ADVBOX que recebe as tarefas da própria controladoria (guias)."""
        out({"controladoria": fila.config("controladoria", usuario_id)})

    @prazos.command("coletar")
    @click.option("--dias", default=3, show_default=True, help="Dias para trás, contando hoje")
    @click.pass_obj
    def coletar(fila, dias):
        """Busca no DJEN as intimações das OABs cadastradas. Repetir não duplica."""
        oabs = fila.config("oabs") or []
        if not oabs:
            raise click.ClickException("Cadastre as OABs: prazos oab RS12345")
        hoje = date.today()
        achadas = novas = 0
        falhas = []
        for o in oabs:
            try:
                itens = djen.coleta(o[:2], o[2:], (hoje - timedelta(days=dias - 1)).isoformat(), hoje.isoformat())
                achadas += len(itens)
                novas += fila.guarda(itens)
            except Exception as e:  # uma OAB com erro não derruba as outras, mas precisa aparecer
                falhas.append(f"{o}: {e}")
        out({"achadas": achadas, "novas": novas, "falhas": falhas})
        if falhas:
            raise click.ClickException("Coleta incompleta: " + "; ".join(falhas))

    @prazos.command("incluir")
    @click.argument("arquivo", type=click.File("r", encoding="utf-8"))
    @click.option("--processo", required=True, help="Número CNJ")
    @click.option("--data", required=True, help="AAAA-MM-DD ou DD/MM/AAAA")
    @click.option("--tipo-data", type=click.Choice(["disponibilizacao", "intimacao"]), required=True,
                  help="disponibilizacao = data do diário; intimacao = ciência no sistema ou pessoal")
    @click.option("--orgao", default="")
    @click.pass_obj
    def incluir(fila, arquivo, processo, data, tipo_data, orgao):
        """Inclui uma intimação à mão (eproc, PJe, e-mail)."""
        texto = arquivo.read().strip()
        d = C.le_data(data).isoformat()
        iid = "manual-" + hashlib.sha256(f"{M.so_digitos(processo)}|{d}|{texto}".encode()).hexdigest()[:12]
        n = fila.guarda([{"id": iid, "fonte": "manual", "data": d, "tipo_data": tipo_data, "processo": processo,
                          "tribunal": C.tribunal_do_cnj(processo)[0], "orgao": orgao, "tipo": "", "texto": texto}])
        out({"id": iid, "nova": bool(n)})

    @prazos.command("novas")
    @click.option("--limite", default=30, show_default=True)
    @click.pass_obj
    def novas(fila, limite):
        """Intimações que o agente ainda não leu."""
        out(fila.novas(limite), ["id", "data", "processo", "orgao"])

    @prazos.command("triar")
    @click.argument("arquivo", type=click.File("r", encoding="utf-8"))
    @click.option("--dados", required=True, help="Pasta dados do Sistema PK (espelho.js)")
    @click.pass_obj
    def triar(fila, arquivo, dados):
        """Recebe a leitura do agente, {id da intimação: triagem}, e monta as propostas."""
        cad, regras, res = cadastro(dados), M.carrega_regras(), []
        for iid, t in json.load(arquivo).items():
            try:
                res.append({"intimacao": iid, "propostas": len(fila.triar(iid, t, cad, regras)), "erro": ""})
            except ValueError as e:
                res.append({"intimacao": iid, "propostas": 0, "erro": str(e)})
        out(res, ["intimacao", "propostas", "erro"])

    @prazos.command("lista")
    @click.pass_obj
    def lista(fila):
        """Propostas à espera da controladoria."""
        out([{"id": p["id"], "processo": g["intimacao"]["processo"], "tarefa": p["tarefa"], "vencimento": p["vencimento"],
              "fatal": p["fatal"], "falta": ", ".join(p["falta"]), "alertas": p["alertas"], "status": p["status"]}
             for g in fila.lista() for p in g["propostas"]], ["id", "processo", "tarefa", "vencimento", "fatal", "falta"])

    @prazos.command("correcoes")
    @click.pass_obj
    def correcoes(fila):
        """O que a controladoria mudou ou descartou, para melhorar as regras."""
        out(fila.correcoes(), ["proposta", "providencia", "tarefa", "status", "motivo", "mudou"])

    @prazos.command("contar")
    @click.argument("data")
    @click.argument("dias", type=int)
    @click.option("--processo", default="", help="Número CNJ: identifica o tribunal")
    @click.option("--tipo-data", type=click.Choice(["disponibilizacao", "intimacao"]), default="disponibilizacao")
    def contar(data, dias, processo, tipo_data):
        """Conta um prazo em dias úteis e mostra a memória do cálculo."""
        trib, uf, _ = C.tribunal_do_cnj(processo)
        r = C.conta(C.Calendario(trib, uf), C.le_data(data), dias, tipo_data)
        out({"fatal": r.fatal.isoformat(), "memoria": r.memoria, "alertas": r.alertas})

    @prazos.command("regras")
    @click.option("--dados", help="Pasta dados: confere também os nomes das tarefas no ADVBOX")
    def regras(dados):
        """Confere regras.json depois de incluir um POP."""
        r = M.carrega_regras()
        erros = M.confere_regras(r, cadastro(dados) if dados else None)
        out({"versao": r["versao"], "providencias": len(r["providencias"]), "erros": erros})
        if erros:
            raise click.ClickException(f"{len(erros)} problema(s) nas regras.")
