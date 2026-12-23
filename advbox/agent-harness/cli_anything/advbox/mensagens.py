"""Mensagens internas do Sistema PK (conversa individual, por equipe e geral).

Fica em SQLite no PC da ponte (fora da pasta compartilhada). Quem fala é sempre o login
da sessão aberta em POST /entrar, nunca um nome mandado pela tela.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from . import acessos as A

SESSAO_HORAS = 12
MAX_TEXTO = 2000


class Sessoes:
    """Login com a mesma senha do Sistema PK (dados/acessos.js) e token em memória."""

    def __init__(self, pasta_dados: Path):
        self.pasta = Path(pasta_dados)
        self.tok: dict[str, dict] = {}
        self.falhas: dict[str, list] = {}
        self.visto: dict[str, float] = {}
        self.trava = threading.Lock()

    def acessos(self) -> list:
        return [r for r in A.ler(self.pasta / "acessos.js").get("usuarios", []) if r.get("ativo", True)]

    def diretoria(self, s: dict) -> bool:
        """Sem dados/equipes.js, os sócios do ADVBOX (role OWNER) são a diretoria, como na tela."""
        if s["master"]:
            return True
        if not (self.pasta / "equipes.js").exists():
            return s.get("socio", False)
        return s.get("advId") in (self.equipes().get("diretoria") or [])

    def equipes(self) -> dict:
        arq = self.pasta / "equipes.js"
        if not arq.exists():
            return {"diretoria": [], "equipes": []}
        import json
        txt = arq.read_text(encoding="utf-8")
        m = re.search(r"=\s*(\{.*\})\s*;?\s*$", txt, re.S)
        return json.loads(m.group(1)) if m else {"diretoria": [], "equipes": []}

    def entrar(self, ip: str, login: str, senha: str) -> dict | None:
        agora = time.time()
        with self.trava:
            f = [t for t in self.falhas.get(ip, []) if agora - t < 60]
            self.falhas[ip] = f
            if len(f) >= 8:
                raise PermissionError("muitas tentativas; espere um minuto")
        t = A.sem_acento(login)
        r = next((x for x in self.acessos() if x["login"] == t or x.get("email") == t), None)
        if not r or not A.confere(senha or "", r):
            with self.trava:
                self.falhas[ip].append(agora)
            return None
        tok = secrets.token_urlsafe(24)
        s = {"login": r["login"], "nome": r.get("nome") or r["login"], "advId": r.get("advId"), "socio": bool(r.get("socio")),
             "master": bool(r.get("master") or r["login"] == "master"), "ate": agora + SESSAO_HORAS * 3600}
        with self.trava:
            self.tok[tok] = s
        return {"token": tok, **{k: s[k] for k in ("login", "nome", "advId")}}

    def quem(self, token: str | None) -> dict | None:
        s = self.tok.get(token or "")
        if not s or s["ate"] < time.time():
            return None
        self.visto[s["login"]] = time.time()
        return s


class Caixa:
    def __init__(self, arq: Path, sess: Sessoes):
        self.arq = Path(arq)
        self.arq.parent.mkdir(parents=True, exist_ok=True)
        self.sess = sess
        self.trava = threading.Lock()
        with self._c() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS msg(id INTEGER PRIMARY KEY AUTOINCREMENT, conversa TEXT NOT NULL,
                autor TEXT NOT NULL, nome TEXT, texto TEXT NOT NULL, quando REAL NOT NULL);
              CREATE INDEX IF NOT EXISTS msg_conv ON msg(conversa, id);
              CREATE TABLE IF NOT EXISTS lido(login TEXT, conversa TEXT, ate INTEGER, PRIMARY KEY(login, conversa));""")

    def _c(self):
        c = sqlite3.connect(self.arq, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    # -------- quem pode ver cada conversa --------
    def _equipes_de(self, s: dict) -> list:
        E = self.sess.equipes()
        dire = self.sess.diretoria(s)
        return [e for e in (E.get("equipes") or []) if dire or s.get("advId") in (e.get("coord") or []) + (e.get("membros") or [])]

    def conversas_de(self, s: dict) -> list:
        pessoas = [r for r in self.sess.acessos() if r["login"] != s["login"]]
        out = [{"id": "geral", "nome": "Todo o escritório", "tipo": "geral"}]
        out += [{"id": "e:" + e["id"], "nome": e["nome"], "tipo": "equipe"} for e in self._equipes_de(s)]
        agora = time.time()
        out += [{"id": "d:" + "|".join(sorted([s["login"], r["login"]])), "nome": r.get("nome") or r["login"], "tipo": "pessoa",
                 "login": r["login"], "online": agora - self.sess.visto.get(r["login"], 0) < 45} for r in pessoas]
        return out

    def pode(self, s: dict, conversa: str) -> bool:
        if conversa == "geral":
            return True
        if conversa.startswith("d:"):
            par = conversa[2:].split("|")
            logins = {r["login"] for r in self.sess.acessos()}
            return len(par) == 2 and s["login"] in par and all(p in logins for p in par) and par == sorted(par)
        if conversa.startswith("e:"):
            return any("e:" + e["id"] == conversa for e in self._equipes_de(s))
        return False

    # -------- leitura e escrita --------
    def resumo(self, s: dict) -> list:
        cs = self.conversas_de(s)
        with self._c() as c:
            for x in cs:
                u = c.execute("SELECT id, nome, texto, quando, autor FROM msg WHERE conversa=? ORDER BY id DESC LIMIT 1", (x["id"],)).fetchone()
                lido = c.execute("SELECT ate FROM lido WHERE login=? AND conversa=?", (s["login"], x["id"])).fetchone()
                x["ultima"] = dict(u) if u else None
                x["nao_lidas"] = c.execute("SELECT COUNT(*) FROM msg WHERE conversa=? AND id>? AND autor<>?",
                                           (x["id"], lido["ate"] if lido else 0, s["login"])).fetchone()[0]
        return cs

    def ler(self, s: dict, conversa: str, depois: int = 0, limite: int = 200) -> list:
        if not self.pode(s, conversa):
            raise PermissionError("conversa não permitida")
        with self._c() as c:
            if depois:
                rs = c.execute("SELECT id, autor, nome, texto, quando FROM msg WHERE conversa=? AND id>? ORDER BY id LIMIT ?",
                               (conversa, int(depois), limite)).fetchall()
            else:
                rs = c.execute("SELECT * FROM (SELECT id, autor, nome, texto, quando FROM msg WHERE conversa=? ORDER BY id DESC LIMIT ?) ORDER BY id",
                               (conversa, limite)).fetchall()
        return [dict(r) for r in rs]

    def enviar(self, s: dict, conversa: str, texto: str) -> dict:
        if not self.pode(s, conversa):
            raise PermissionError("conversa não permitida")
        texto = str(texto or "").strip()[:MAX_TEXTO]
        if not texto:
            raise ValueError("mensagem vazia")
        with self.trava, self._c() as c:
            cur = c.execute("INSERT INTO msg(conversa, autor, nome, texto, quando) VALUES(?,?,?,?,?)",
                            (conversa, s["login"], s["nome"], texto, time.time()))
            mid = cur.lastrowid
            c.execute("INSERT INTO lido(login, conversa, ate) VALUES(?,?,?) ON CONFLICT(login, conversa) DO UPDATE SET ate=excluded.ate",
                      (s["login"], conversa, mid))
        return {"id": mid}

    def marcar_lido(self, s: dict, conversa: str, ate: int) -> None:
        if not self.pode(s, conversa):
            raise PermissionError("conversa não permitida")
        with self.trava, self._c() as c:
            c.execute("INSERT INTO lido(login, conversa, ate) VALUES(?,?,?) ON CONFLICT(login, conversa) DO UPDATE SET ate=MAX(ate, excluded.ate)",
                      (s["login"], conversa, int(ate)))
