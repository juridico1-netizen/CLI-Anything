"""Coleta de intimações no DJEN (API pública de comunicações processuais do CNJ), por OAB."""
from __future__ import annotations

import html
import re
import time

import requests

URL = "https://comunicaapi.pje.jus.br/api/v1/comunicacao"


def limpa(texto: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", str(texto or ""))
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s)).replace("\xa0", " ")
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", s)).strip()


def normaliza(i: dict) -> dict:
    partes = [d.get("nome") for d in i.get("destinatarios") or [] if d.get("nome")]
    return {"id": f"djen-{i['id']}", "fonte": "DJEN", "data": str(i["data_disponibilizacao"])[:10],
            "tipo_data": "disponibilizacao",
            "processo": i.get("numeroprocessocommascara") or i.get("numero_processo") or "",
            "tribunal": i.get("siglaTribunal") or "", "orgao": i.get("nomeOrgao") or "",
            "tipo": " · ".join(x for x in (i.get("tipoComunicacao"), i.get("tipoDocumento"), i.get("nomeClasse")) if x),
            "destinatarios": partes, "link": i.get("link") or "", "texto": limpa(i.get("texto"))}


def coleta(uf: str, numero: str, de: str, ate: str, sessao=None, por_pagina: int = 100) -> list[dict]:
    s = sessao or requests.Session()
    saida, pagina = [], 1
    while True:
        params = {"ufOab": uf, "numeroOab": numero, "dataDisponibilizacaoInicio": de, "dataDisponibilizacaoFim": ate,
                  "itensPorPagina": por_pagina, "pagina": pagina}
        for n in range(4):
            r = s.get(URL, params=params, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(10 * (n + 1))
                continue
            break
        if r.status_code != 200:
            raise RuntimeError(f"DJEN respondeu {r.status_code} para a OAB {uf} {numero}")
        d = r.json()
        itens = d.get("items") or []
        saida += [normaliza(i) for i in itens]
        if len(itens) < por_pagina:
            break
        pagina += 1
    total = d.get("count")
    if isinstance(total, int) and total > len(saida):
        raise RuntimeError(f"DJEN informou {total} comunicações para a OAB {uf} {numero}, mas entregou {len(saida)}: rode de novo.")
    return saida
