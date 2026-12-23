"""Logins individuais do Sistema PK, a partir dos usuários do ADVBOX.

Gera dados/acessos.js (window.PK_ACESSOS) com o login de cada pessoa e a senha
em PBKDF2-SHA256 com sal próprio. A senha em texto só sai na lista local que o
master entrega a cada um (nunca na pasta compartilhada).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import unicodedata
from pathlib import Path

ITER = 150_000
PARTICULAS = {"de", "da", "do", "das", "dos", "e"}


def sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s or ""))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower().strip()


def login_de(nome: str, usados: set) -> str:
    """nome.ultimosobrenome; se já existir, nome.outrosobrenome; por fim nome.sobrenome2."""
    p = [w for w in re.split(r"\s+", sem_acento(nome)) if w]
    p = [re.sub(r"[^a-z0-9]", "", w) for w in p]
    p = [w for w in p if w]
    if not p:
        return ""
    sobrenomes = [w for w in p[1:] if w not in PARTICULAS]
    cand = [f"{p[0]}.{w}" for w in reversed(sobrenomes)] or [p[0]]
    for c in cand:
        if c not in usados:
            return c
    n = 2
    while f"{cand[0]}{n}" in usados:
        n += 1
    return f"{cand[0]}{n}"


def senha_nova() -> str:
    """Fácil de ditar: três sílabas, hífen, três sílabas, dois dígitos (ex.: bado-rimuta-47)."""
    cons, vog = "bcdfgjlmnprstvz", "aeiou"
    sil = lambda k: "".join(secrets.choice(cons) + secrets.choice(vog) for _ in range(k))
    return f"{sil(2)}-{sil(3)}-{secrets.randbelow(90) + 10}"


def hash_senha(senha: str, sal: bytes | None = None, it: int = ITER) -> dict:
    sal = sal or os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", senha.encode(), sal, it)
    return {"sal": base64.b64encode(sal).decode(), "hash": base64.b64encode(h).decode(), "iter": it}


def confere(senha: str, reg: dict) -> bool:
    h = hashlib.pbkdf2_hmac("sha256", senha.encode(), base64.b64decode(reg["sal"]), int(reg["iter"]))
    return secrets.compare_digest(base64.b64encode(h).decode(), reg["hash"])


def ler(arq: Path) -> dict:
    if not arq.exists():
        return {"usuarios": []}
    txt = arq.read_text(encoding="utf-8")
    m = re.search(r"=\s*(\{.*\})\s*;?\s*$", txt, re.S)
    if not m:
        raise ValueError(f"{arq} existe mas não foi lido; nada foi alterado (confira o arquivo ou a cópia .bak)")
    return json.loads(m.group(1))


def gravar(arq: Path, dados: dict) -> None:
    arq.parent.mkdir(parents=True, exist_ok=True)
    if arq.exists():
        bak = arq.with_name(arq.name + ".bak")
        bak.write_bytes(arq.read_bytes())
    tmp = arq.with_suffix(".tmp")
    tmp.write_text("window.PK_ACESSOS = " + json.dumps(dados, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    os.replace(tmp, arq)


def sincronizar(usuarios_adv: list, atual: dict, masters: set | None = None) -> tuple[dict, list]:
    """Inclui quem entrou no ADVBOX (com senha nova), mantém a senha de quem já tinha e
    desativa quem saiu. Devolve (acessos, [(login, nome, senha)] só dos novos)."""
    if not [u for u in usuarios_adv if u.get("id")]:
        raise ValueError("O ADVBOX não devolveu usuários; logins mantidos como estavam")
    masters = {sem_acento(m) for m in (masters or set())}
    regs = {("master" if r.get("login") == "master" else str(r.get("advId"))): r for r in atual.get("usuarios", [])}
    usados = {r["login"] for r in regs.values()}
    novos, saida = [], []
    ativos = set()
    if "master" not in regs:
        s = senha_nova()
        regs["master"] = {"advId": None, "login": "master", "nome": "Acesso master", "master": True, **hash_senha(s)}
        usados.add("master")
        novos.append(("master", "Acesso master", s))
    ativos.add("master")
    for u in usuarios_adv:
        if re.search(r"suporte advbox", u.get("name", ""), re.I):
            continue
        k = str(u["id"])
        ativos.add(k)
        r = regs.get(k)
        if r is None:
            login = login_de(u.get("name", ""), usados)
            if not login:
                continue
            s = senha_nova()
            r = {"advId": u["id"], "login": login, **hash_senha(s)}
            usados.add(login)
            novos.append((login, u.get("name", ""), s))
            regs[k] = r
        r["nome"] = u.get("name", "")
        r["socio"] = str(u.get("role", "")).upper() == "OWNER"
        if u.get("email"):
            r["email"] = sem_acento(u["email"])
        r["ativo"] = True
        if masters:
            r["master"] = r["login"] in masters or r.get("email") in masters
    for k, r in regs.items():
        if k not in ativos:
            r["ativo"] = False
        saida.append(r)
    saida.sort(key=lambda r: (r["login"] != "master", r["login"]))
    return {"versao": 1, "usuarios": saida}, novos


def redefinir(acessos: dict, login: str) -> str:
    login = sem_acento(login)
    for r in acessos["usuarios"]:
        if r["login"] == login or r.get("email") == login:
            s = senha_nova()
            r.update(hash_senha(s))
            return s
    raise KeyError(login)
