"""Fila de conferência: intimações, propostas e o que a controladoria decidiu (SQLite no PC da ponte)."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from datetime import date
from pathlib import Path

from . import calendario as C
from . import motor as M

EDITAVEIS = ("vencimento", "fatal", "hora", "responsavel", "comentario")
ESQUEMA = """
create table if not exists intimacoes(id text primary key, data text, processo text, dados text not null,
  status text not null default 'nova', triagem text, processo_id integer, criada text);
create table if not exists propostas(id integer primary key autoincrement, intimacao text not null, dados text not null,
  original text not null, status text not null default 'proposta', advbox_id text, erro text, quem text, quando text);
create table if not exists config(chave text primary key, valor text);
"""


class Fila:
    def __init__(self, arq: Path):
        self.arq = Path(arq)
        self.arq.parent.mkdir(parents=True, exist_ok=True)
        self.trava = threading.Lock()
        with closing(self._c()) as c, c:
            c.executescript(ESQUEMA)

    def _c(self):
        c = sqlite3.connect(self.arq, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    # ---------- configuração ----------
    def config(self, chave, valor=None):
        with closing(self._c()) as c, c:
            if valor is not None:
                c.execute("insert or replace into config values(?,?)", (chave, json.dumps(valor, ensure_ascii=False)))
                return valor
            r = c.execute("select valor from config where chave=?", (chave,)).fetchone()
            return json.loads(r[0]) if r else None

    # ---------- intimações ----------
    def guarda(self, itens: list[dict]) -> int:
        novas = 0
        with closing(self._c()) as c, c:
            for i in itens:
                C.le_data(i["data"])
                if not str(i.get("texto") or "").strip():
                    raise ValueError(f"intimação {i.get('id')} sem texto")
                novas += c.execute("insert or ignore into intimacoes(id,data,processo,dados,criada) values(?,?,?,?,?)",
                                   (i["id"], i["data"], i.get("processo", ""), json.dumps(i, ensure_ascii=False), M.agora())).rowcount
        return novas

    def intimacao(self, iid: str) -> dict:
        with closing(self._c()) as c:
            r = c.execute("select * from intimacoes where id=?", (iid,)).fetchone()
        if not r:
            raise ValueError(f"intimação não encontrada: {iid}")
        return {**json.loads(r["dados"]), "status": r["status"], "processo_id": r["processo_id"],
                "triagem": json.loads(r["triagem"]) if r["triagem"] else None}

    def novas(self, limite=30) -> list[dict]:
        with closing(self._c()) as c:
            rs = c.execute("select dados from intimacoes where status='nova' order by data, id limit ?", (limite,)).fetchall()
        return [json.loads(r[0]) for r in rs]

    def triar(self, iid: str, triagem: dict, cad, regras, hoje: date | None = None, processo_id: int | None = None) -> list[int]:
        """Grava a leitura do agente e refaz as propostas que ninguém tocou ainda."""
        i = self.intimacao(iid)
        pid = processo_id or i["processo_id"]
        props = M.propor(i, triagem, cad, regras, hoje, self.config("controladoria"), pid)
        ids = []
        with self.trava, closing(self._c()) as c, c:
            if c.execute("select 1 from propostas where intimacao=? and status in ('lancando','lancada','conferir')", (iid,)).fetchone():
                raise ValueError("esta intimação já teve tarefa lançada: corrija direto no ADVBOX")
            c.execute("delete from propostas where intimacao=? and status='proposta'", (iid,))
            so_nada = all(p["tipo"] == "nenhuma" for p in triagem["providencias"])
            c.execute("update intimacoes set status=?, triagem=?, processo_id=? where id=?",
                      ("sem_providencia" if so_nada else "triada", json.dumps(triagem, ensure_ascii=False), pid, iid))
            for p in props:
                d = json.dumps(p, ensure_ascii=False)
                ids.append(c.execute("insert into propostas(intimacao,dados,original) values(?,?,?)", (iid, d, d)).lastrowid)
        return ids

    # ---------- propostas ----------
    def lista(self, status=("proposta", "conferir", "lancando"), cad=None) -> list[dict]:
        with closing(self._c()) as c:
            rs = c.execute(f"select p.*, i.dados as idados, i.triagem as itri from propostas p join intimacoes i on i.id=p.intimacao "
                           f"where p.status in ({','.join('?' * len(status))}) order by i.data, i.id, p.id", tuple(status)).fetchall()
        saida: dict[str, dict] = {}
        for r in rs:
            g = saida.setdefault(r["intimacao"], {"intimacao": json.loads(r["idados"]),
                                                  "confianca": (json.loads(r["itri"] or "{}")).get("confianca"), "propostas": []})
            d = json.loads(r["dados"])
            if cad:
                d = M.acha_tipo(d, cad)
            g["propostas"].append({**d, "id": r["id"], "status": r["status"], "advbox_id": r["advbox_id"], "erro": r["erro"],
                                   "quem": r["quem"], "quando": r["quando"], "falta": falta(d)})
        return list(saida.values())

    def _pega(self, c, pid):
        r = c.execute("select * from propostas where id=?", (pid,)).fetchone()
        if not r:
            raise ValueError("proposta não encontrada")
        return r

    def vencimento_para(self, pid: int, fatal: str, hoje: date | None = None) -> str | None:
        """Vencimento interno quando a pessoa preenche ou corrige o prazo fatal (defesa em D-5, por exemplo)."""
        with closing(self._c()) as c:
            r = self._pega(c, pid)
        n = json.loads(r["dados"]).get("antes_do_fatal")
        if n is None:
            return None
        i = self.intimacao(r["intimacao"])
        trib, uf, _ = C.tribunal_do_cnj(i.get("processo", ""))
        cal, f, hoje = C.Calendario(i.get("tribunal") or trib, uf), C.le_data(fatal), hoje or date.today()
        v = cal.soma(f, -n) if n else f
        if v < hoje:
            v = cal.proximo(hoje, processual=False)
        return min(v, max(f, hoje)).isoformat()

    def descarta(self, pid: int, motivo: str, quem: str):
        if not str(motivo or "").strip():
            raise ValueError("diga o motivo do descarte")
        with self.trava, closing(self._c()) as c, c:
            if self._pega(c, pid)["status"] != "proposta":
                raise ValueError("esta proposta já foi tratada")
            c.execute("update propostas set status='descartada', erro=?, quem=?, quando=? where id=?",
                      (str(motivo).strip()[:300], quem, M.agora(), pid))

    def lanca(self, pid: int, mudancas: dict, backend, cad, quem: str, adv_id: int, mover: bool = False,
              repetida_ok: bool = False) -> dict:
        """Grava UMA tarefa conferida. Marca 'lancando' antes de chamar o ADVBOX, para nunca lançar duas vezes."""
        from ..utils.advbox_backend import AdvboxError
        with self.trava, closing(self._c()) as c, c:
            r = self._pega(c, pid)
            if r["status"] != "proposta":
                raise ValueError("esta proposta já foi tratada: atualize a tela")
            d = {**M.acha_tipo(json.loads(r["dados"]), cad), **{k: (mudancas[k] or None) for k in EDITAVEIS if k in mudancas}}
            valida(d, cad)
            c.execute("update propostas set status='lancando', dados=?, quem=?, quando=? where id=?",
                      (json.dumps(d, ensure_ascii=False), quem, M.agora(), pid))

        def fecha(status, advbox_id=None, erro=None):
            with closing(self._c()) as c, c:
                c.execute("update propostas set status=?, advbox_id=?, erro=? where id=?", (status, advbox_id, erro, pid))

        try:
            iguais = [t for t in backend.tasks(lawsuit_id=d["lawsuits_id"], status="pending")
                      if M.norm(t.get("task")) == M.norm(d["tarefa"])]
        except AdvboxError as e:  # nada foi gravado: pode tentar de novo
            fecha("proposta", erro=str(e))
            raise
        if iguais and not repetida_ok:
            fecha("proposta")
            raise Repetida(f"O processo já tem “{d['tarefa']}” pendente no ADVBOX.")
        br = lambda s: C.le_data(s).strftime("%d/%m/%Y") if s else None
        corpo = {"from": adv_id, "tasks_id": d["tasks_id"], "lawsuits_id": d["lawsuits_id"], "start_date": br(d["vencimento"]),
                 "guests": [int(d["responsavel"])], "date_deadline": br(d["fatal"]), "start_time": d.get("hora"),
                 "comments": d["comentario"], "display_schedule": True if d.get("agenda") else None}
        try:
            resp = backend.create_task(**corpo)
        except AdvboxError as e:
            # Recusa clara (4xx) volta para a fila; queda de conexão ou 5xx pode ter gravado: alguém confere.
            incerto = "Confira no ADVBOX" in str(e)
            fecha("conferir" if incerto else "proposta", erro=str(e))
            raise
        aid = str((resp or {}).get("posts_id") or (resp or {}).get("id") or "") if isinstance(resp, dict) else ""
        fecha("lancada", aid)
        out = {"advbox_id": aid, "movido": False}
        if mover and d.get("mover_para"):
            try:
                backend.update_lawsuit(d["lawsuits_id"], stages_id=d["mover_para"])
                out["movido"] = True
            except AdvboxError as e:
                out["aviso"] = f"A tarefa foi lançada, mas o card não mudou de coluna: {e}"
        return out

    def resolve_conferir(self, pid: int, gravou: bool, quem: str):
        """Depois de olhar no ADVBOX uma gravação incerta (ou interrompida)."""
        with self.trava, closing(self._c()) as c, c:
            if self._pega(c, pid)["status"] not in ("conferir", "lancando"):
                raise ValueError("esta proposta não está para conferir")
            c.execute("update propostas set status=?, quem=?, quando=? where id=?",
                      ("lancada" if gravou else "proposta", quem, M.agora(), pid))

    def correcoes(self) -> list[dict]:
        """O que a controladoria mudou ou descartou: é daqui que as regras e o agente melhoram."""
        saida = []
        with closing(self._c()) as c:
            for r in c.execute("select * from propostas where status in ('lancada','descartada') order by id"):
                o, d = json.loads(r["original"]), json.loads(r["dados"])
                dif = {k: [o.get(k), d.get(k)] for k in EDITAVEIS if o.get(k) != d.get(k)}
                if r["status"] == "descartada" or dif:
                    saida.append({"proposta": r["id"], "intimacao": r["intimacao"], "providencia": o["providencia"],
                                  "tarefa": o["tarefa"], "status": r["status"], "motivo": r["erro"] if r["status"] == "descartada" else None,
                                  "mudou": dif, "quem": r["quem"], "quando": r["quando"]})
        return saida


class Repetida(ValueError):
    """Já há tarefa pendente do mesmo tipo: a tela pergunta antes de lançar outra."""


def falta(d: dict) -> list[str]:
    f = []
    if not d.get("tarefa"):
        return ["tarefa"]
    if not d.get("lawsuits_id"):
        f.append("processo")
    if not d.get("tasks_id"):
        f.append("tipo de tarefa no ADVBOX")
    if not d.get("vencimento"):
        f.append("vencimento")
    if not d.get("responsavel"):
        f.append("responsável")
    if d.get("exige_fatal") and not d.get("fatal"):
        f.append("prazo fatal")
    if d.get("agenda") and not d.get("hora"):
        f.append("hora")
    return f


def valida(d: dict, cad):
    f = falta(d)
    if f:
        raise ValueError("falta preencher: " + ", ".join(f))
    if not str(d.get("comentario") or "").strip():
        raise ValueError("falta preencher: comentário")
    if int(d["responsavel"]) not in cad.usuarios:
        raise ValueError("o responsável não está no ADVBOX")
    v = C.le_data(d["vencimento"])
    if v < date.today():
        raise ValueError("o vencimento já passou")
    if d.get("fatal") and v > C.le_data(d["fatal"]):
        raise ValueError("o vencimento está depois do prazo fatal")
    if v.weekday() >= 5 and not d.get("agenda"):
        raise ValueError("o vencimento cai no fim de semana")
