"""Contagem de prazo em dias úteis (CPC 219, 220 e 224; CLT 775 e 775-A; Lei 11.419/2006, art. 4º).

Duas noções de dia útil:
- processual: pula também a suspensão de 20/12 a 20/01;
- expediente: pula só o recesso de 20/12 a 06/01. Vale para a data de publicação e para os vencimentos internos (D-5, D-3).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

ARQ = Path(__file__).with_name("calendario.json")
FIXOS = {(1, 1): "Confraternização Universal", (4, 21): "Tiradentes", (5, 1): "Dia do Trabalho",
         (9, 7): "Independência", (10, 12): "Nossa Senhora Aparecida", (11, 2): "Finados",
         (11, 15): "Proclamação da República", (11, 20): "Consciência Negra", (12, 25): "Natal"}
UF_POR_TR = {4: "RS", 12: "SC", 2: "SP", 15: "SP", 9: "PR"}  # TRTs de interesse do escritório
TJ = {21: "RS", 24: "SC", 26: "SP", 16: "PR", 19: "RJ", 13: "MG"}


def pascoa(ano: int) -> date:
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    mes, dia = divmod(h + m - 7 * n + 114, 31)
    return date(ano, mes, dia + 1)


def le_data(v) -> date:
    if isinstance(v, date):
        return v
    s = str(v).strip()
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})", s)
    return date(int(m[3]), int(m[2]), int(m[1])) if m else date.fromisoformat(s[:10])


def tribunal_do_cnj(numero: str) -> tuple[str, str, str]:
    """(sigla, UF, ramo) a partir do número CNJ. Ramo: trabalhista, civel ou ''."""
    d = re.sub(r"\D", "", numero or "")
    if len(d) != 20:
        return "", "", ""
    j, tr = int(d[13]), int(d[14:16])
    if j == 5:
        return ("TST" if tr == 0 else f"TRT{tr}"), UF_POR_TR.get(tr, ""), "trabalhista"
    if j == 8:
        uf = TJ.get(tr, "")
        return (f"TJ{uf}" if uf else f"TJ{tr}"), uf, "civel"
    if j == 4:
        return f"TRF{tr}", "", "civel"
    return "", "", "civel" if j in (1, 3) else ""


class Calendario:
    def __init__(self, tribunal: str = "", uf: str = "", extras: dict | None = None, arq: Path | None = None):
        dados = json.loads(Path(arq or ARQ).read_text(encoding="utf-8"))
        t = dados["tribunais"].get(tribunal) or {}
        self.tribunal, self.uf = tribunal, uf
        self.cadastrado = bool(t)
        self.ate = date.fromisoformat(t["ate"]) if t else None
        self.dias = dict(t.get("dias", {}))
        self.dias.update(extras or {})
        self.anuais = dados["estados"].get(uf, {})

    def feriado(self, d: date) -> str:
        if (d.month, d.day) in FIXOS:
            return FIXOS[(d.month, d.day)]
        n = (d - pascoa(d.year)).days
        movel = {-48: "Carnaval", -47: "Carnaval", -2: "Sexta-feira Santa", 60: "Corpus Christi"}.get(n)
        return movel or self.dias.get(d.isoformat()) or self.anuais.get(d.strftime("%m-%d")) or ""

    def util(self, d: date, processual: bool = True) -> bool:
        if d.weekday() >= 5 or self.feriado(d):
            return False
        md = (d.month, d.day)
        fim = (1, 20) if processual else (1, 6)
        return not (md >= (12, 20) or md <= fim)

    def proximo(self, d: date, processual: bool = True) -> date:
        while not self.util(d, processual):
            d += timedelta(days=1)
        return d

    def soma(self, d: date, n: int, processual: bool = False) -> date:
        """n dias úteis depois (n > 0) ou antes (n < 0) de d."""
        passo = 1 if n > 0 else -1
        while n:
            d += timedelta(days=passo)
            if self.util(d, processual):
                n -= passo
        return d


@dataclass
class Contagem:
    fatal: date
    publicacao: date
    inicio: date
    memoria: str
    alertas: list = field(default_factory=list)


def conta(cal: Calendario, marco: date, dias: int, tipo_marco: str = "disponibilizacao",
          unidade: str = "dias_uteis") -> Contagem:
    """marco = disponibilização no diário (publicação no dia útil seguinte) ou data da intimação/publicação."""
    if dias < 1:
        raise ValueError("prazo precisa ter ao menos 1 dia")
    pub = cal.proximo(marco + timedelta(days=1), processual=False) if tipo_marco == "disponibilizacao" else marco
    ini = cal.proximo(pub + timedelta(days=1))
    if unidade == "dias_uteis":
        fatal = cal.soma(ini, dias - 1, processual=True)
    elif unidade == "dias_corridos":
        fatal = cal.proximo(ini + timedelta(days=dias - 1))
    else:
        raise ValueError(f"unidade não contada automaticamente: {unidade}")
    f = lambda d: d.strftime("%d/%m/%Y")
    partes = [f"disponibilizado em {f(marco)}, publicação em {f(pub)}" if tipo_marco == "disponibilizacao"
              else f"intimação em {f(pub)}",
              f"contagem a partir de {f(ini)}", f"{dias} dias {'úteis' if unidade == 'dias_uteis' else 'corridos'}"]
    pulados = []
    d = pub + timedelta(days=1)
    while d <= fatal:
        if d.weekday() < 5 and cal.feriado(d):
            pulados.append(f"{f(d)} ({cal.feriado(d)})")
        d += timedelta(days=1)
    if pulados:
        partes.append("feriados: " + ", ".join(pulados))
    alertas = []
    if unidade == "dias_corridos":
        alertas.append("Prazo em dias corridos: confira se a suspensão de 20/12 a 20/01 se aplica ao caso.")
    if not cal.cadastrado:
        alertas.append(f"Calendário do tribunal {cal.tribunal or 'não identificado'} não cadastrado: só feriados nacionais"
                       + (" e estaduais" if cal.anuais else "") + " foram considerados.")
    elif fatal > cal.ate:
        alertas.append(f"O calendário cadastrado do {cal.tribunal} vai só até {f(cal.ate)}: confira feriados e suspensões depois dessa data.")
    if (fatal - pascoa(fatal.year)).days == -46:
        alertas.append("O prazo fatal cai na Quarta-feira de Cinzas: confira o horário do expediente.")
    return Contagem(fatal, pub, ini, "; ".join(partes) + ".", alertas)
