"""Cliente da API REST do ADVBOX (https://app.advbox.com.br/api/v1).

Autenticação: header ``Authorization: Bearer <token>``. A API só responde a IPs
liberados pelo suporte do ADVBOX, então o CLI precisa rodar num computador do
escritório com IP autorizado.

Rotas mapeadas a partir do conector oficial do n8n (n8n-nodes-advbox 1.0.54):
GET /settings, /customers, /customers/{id}, /customers/birthdays, /lawsuits,
/lawsuits/{id}, /history/{lawsuit_id}, /movements/{lawsuit_id}, /posts,
/posts/{id}, /transactions; POST /customers, /lawsuits, /posts,
/lawsuits/movement; PUT /lawsuits/{id}.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Iterable

import requests

DEFAULT_URL = "https://app.advbox.com.br/api/v1"
CONFIG_DIR = Path(os.environ.get("ADVBOX_CONFIG_DIR", Path.home() / ".cli-anything-advbox"))


class AdvboxError(RuntimeError):
    """Erro legível devolvido ao usuário do CLI."""


def load_config(path: str | None = None) -> dict[str, str]:
    """Lê token e URL: variáveis de ambiente > --config > ~/.cli-anything-advbox/config.env."""
    cfg: dict[str, str] = {}
    candidates = [Path(path)] if path else [Path.cwd() / "config.env", CONFIG_DIR / "config.env"]
    for arq in candidates:
        if arq.exists():
            for linha in arq.read_text(encoding="utf-8").splitlines():
                linha = linha.strip()
                if linha and not linha.startswith("#") and "=" in linha:
                    k, v = linha.split("=", 1)
                    cfg[k.strip()] = v.strip().strip('"')
            break
    for k in ("ADVBOX_TOKEN", "ADVBOX_URL"):
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    cfg.setdefault("ADVBOX_URL", DEFAULT_URL)
    return cfg


def items(resp: Any) -> list:
    """A API devolve lista pura ou objeto com a lista dentro: aceita os dois."""
    if isinstance(resp, list):
        return resp
    if isinstance(resp, dict):
        for k in ("data", "items", "results", "lawsuits", "customers", "posts", "tasks"):
            if isinstance(resp.get(k), list):
                return resp[k]
    return []


def clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", ())}


class AdvboxBackend:
    def __init__(self, token: str, base_url: str = DEFAULT_URL,
                 session: requests.Session | None = None, retries: int = 5):
        if not token:
            raise AdvboxError("Token do ADVBOX ausente. Defina ADVBOX_TOKEN ou rode: cli-anything-advbox config set-token")
        self.base = base_url.rstrip("/")
        self.retries = retries
        self.s = session or requests.Session()
        # Sem o header x-agent: com ele a API responde 401 (conferido em 23/12/2026).
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/json"})

    # ---------- transporte ----------
    def request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> Any:
        url = self.base + path
        leitura = method.upper() == "GET"
        for n in range(self.retries):
            try:
                r = self.s.request(method, url, params=clean(params or {}), json=body, timeout=60)
            except requests.RequestException as e:
                # Gravação não se repete sozinha: o ADVBOX pode ter gravado antes de a conexão cair.
                if leitura and n < self.retries - 1:
                    time.sleep(3 * (n + 1))
                    continue
                raise AdvboxError(f"Sem conexão com o ADVBOX ({path}): {e}"
                                  + ("" if leitura else ". Confira no ADVBOX se gravou antes de tentar de novo.")) from e
            # 429 = recusado antes de processar: pode repetir. 5xx só em leitura.
            if (r.status_code == 429 or (leitura and r.status_code >= 500)) and n < self.retries - 1:
                espera = str(r.headers.get("Retry-After", "")) if hasattr(r, "headers") else ""
                time.sleep(min(int(espera) + 1, 90) if espera.isdigit() else 3 * (n + 1))
                continue
            if r.status_code in (401, 403):
                raise AdvboxError(f"ADVBOX recusou {method} {path} ({r.status_code}): token inválido, IP deste computador não liberado ou rota sem permissão para o token.")
            if r.status_code >= 400:
                aviso = "" if leitura or r.status_code < 500 else " Confira no ADVBOX se gravou antes de tentar de novo."
                raise AdvboxError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}{aviso}")
            return r.json() if r.content else None
        raise AdvboxError(f"{method} {path}: sem resposta")

    def get(self, path, **params):
        return self.request("GET", path, params)

    def paginate(self, path: str, params: dict | None = None, page: int = 1000, max_items: int = 50000) -> list:
        params = dict(params or {})
        out: list = []
        offset = 0
        while offset < max_items:
            params.update(limit=page, offset=offset)
            resp = self.get(path, **params)  # {offset, limit, totalCount, data[]}; limite de 30 req/min
            batch = items(resp)
            out.extend(batch)
            total = resp.get("totalCount") if isinstance(resp, dict) else None
            if len(batch) < page or (isinstance(total, int) and len(out) >= total):
                break
            offset += page
        return out

    # ---------- recursos ----------
    def settings(self):
        return self.get("/settings")

    def customers(self, **f):
        return self.paginate("/customers", f)

    def customer(self, cid):
        return self.get(f"/customers/{cid}")

    def birthdays(self):
        return self.get("/customers/birthdays")

    def create_customer(self, **body):
        return self.request("POST", "/customers", body=clean(body))

    def lawsuits(self, **f):
        return self.paginate("/lawsuits", f)

    def lawsuit(self, lid):
        return self.get(f"/lawsuits/{lid}")

    def create_lawsuit(self, **body):
        return self.request("POST", "/lawsuits", body=clean(body))

    def update_lawsuit(self, lid, **body):
        """PUT /lawsuits/{id}. ``stages_id`` muda a etapa (coluna do Kanban)."""
        return self.request("PUT", f"/lawsuits/{lid}", body=clean(body))

    def history(self, lid, status=None):
        return self.get(f"/history/{lid}", status=status)

    def movements(self, lid):
        return self.get(f"/movements/{lid}")

    def add_movement(self, lawsuit_id, date, description):
        return self.request("POST", "/lawsuits/movement", body={"lawsuit_id": lawsuit_id, "date": date, "description": description})

    def tasks(self, **f):
        return self.paginate("/posts", f)

    def task(self, tid):
        # GET /posts/{id} responde 401 mesmo com token válido (conferido em 23/12/2026).
        raise AdvboxError("O ADVBOX não abre tarefa pelo número. Use: tasks list --lawsuit-id <processo>.")

    def create_task(self, **body):
        """POST /posts. Obrigatórios: from (id de quem lança), tasks_id (tipo), lawsuits_id,
        start_date (dd/mm/aaaa ou aaaa-mm-dd, conforme a conta), guests (ids dos responsáveis)."""
        return self.request("POST", "/posts", body=clean(body))

    def transactions(self, **f):
        return self.paginate("/transactions", f)


def pending_tasks(b: AdvboxBackend, start: str, end: str) -> list:
    """Tarefas pendentes cuja data OU prazo fatal cai na janela, sem repetição."""
    por_data = b.tasks(status="pending", date_start=start, date_end=end)
    por_prazo = b.tasks(status="pending", deadline_start=start, deadline_end=end)
    vistos = {str(t.get("id")) for t in por_data}
    return por_data + [t for t in por_prazo if str(t.get("id")) not in vistos]
