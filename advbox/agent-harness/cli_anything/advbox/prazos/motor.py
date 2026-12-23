"""Transforma a leitura de uma intimação (triagem feita pelo agente) em propostas de tarefa do ADVBOX.

O agente só lê e classifica. Datas, nomes de tarefa e responsável saem daqui, das regras e do cadastro.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

from . import calendario as C

REGRAS = Path(__file__).with_name("regras.json")
CONFIANCA = ("alta", "media", "baixa")
UNIDADES = ("dias_uteis", "dias_corridos", "horas")
EXTENSO = {w: i for i, w in enumerate(
    "zero um dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze quinze".split())}
EXTENSO.update({"vinte": 20, "trinta": 30, "quarenta": 40, "sessenta": 60})
# Sinais grosseiros no texto: servem só para avisar quando a leitura do agente destoa.
SINAIS = {
    "audiencia": r"audiencia[^.]{0,60}(designad|redesignad|marcad|agendad)|(designo|redesigno|designad)[^.]{0,40}audiencia",
    "pauta": r"(incluid|inclusao)[^.]{0,40}pauta|sessao (virtual )?de julgamento",
    "custas": r"(recolh|comprov|complement)[^.]{0,40}(custas|preparo|deposito recursal)|(custas|preparo)[^.]{0,30}recolh",
    "contrarrazoes": r"contrarrazo|contraminuta",
    "citacao": r"\bcitacao de\b|fica[^.]{0,20}citad",
}


def norm(s) -> str:
    s = unicodedata.normalize("NFD", str(s or "").lower())
    s = re.sub(r"\s+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip()
    return s.replace("renunicia", "renuncia")  # o catálogo do ADVBOX tem "CIÊNCIA COM RENÚNICIA"


def carrega_regras(arq=None) -> dict:
    return json.loads(Path(arq or REGRAS).read_text(encoding="utf-8"))


def so_digitos(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


# ---------------- triagem ----------------
def valida_triagem(t: dict, regras: dict) -> list[str]:
    erros = []
    if not isinstance(t, dict):
        return ["a triagem precisa ser um objeto"]
    if t.get("confianca") not in CONFIANCA:
        erros.append("confianca deve ser alta, media ou baixa")
    ps = t.get("providencias")
    if not isinstance(ps, list) or not ps:
        return erros + ["informe ao menos uma providência (use nenhuma ou nao_identificada)"]
    for i, p in enumerate(ps, 1):
        r = regras["providencias"].get(p.get("tipo"))
        if not r:
            erros.append(f"providência {i}: tipo desconhecido ({p.get('tipo')})")
            continue
        if p["tipo"] in ("nenhuma", "nao_identificada"):
            if not t.get("duvida"):
                erros.append(f"providência {i}: explique em duvida")
            continue
        if not str(p.get("objeto") or "").strip():
            erros.append(f"providência {i}: falta o objeto (vira o comentário da tarefa)")
        if not str(p.get("trecho") or "").strip():
            erros.append(f"providência {i}: falta o trecho literal da intimação")
        pr = p.get("prazo")
        if pr is not None and (not isinstance(pr.get("n"), int) or isinstance(pr.get("n"), bool)
                               or not 1 <= pr["n"] <= 365 or pr.get("unidade") not in UNIDADES):
            erros.append(f"providência {i}: prazo deve ter n inteiro e unidade {', '.join(UNIDADES)}")
        ev = p.get("evento")
        if ev is not None:
            try:
                C.le_data(ev.get("data"))
                if ev.get("hora") and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", ev["hora"]):
                    raise ValueError
            except (ValueError, AttributeError, TypeError):
                erros.append(f"providência {i}: evento precisa de data AAAA-MM-DD e hora HH:MM")
    return erros


def _numero_no_trecho(n: int, trecho: str) -> bool:
    x = norm(trecho)
    nomes = [w for w, v in EXTENSO.items() if v == n]
    return bool(re.search(rf"(?<!\d)0?{n}(?!\d)", x)) or any(re.search(rf"\b{w}\b", x) for w in nomes)


# ---------------- cadastro do ADVBOX ----------------
class Cadastro:
    """Settings e processos do espelho das 19h (ou da API)."""

    def __init__(self, espelho: dict):
        s = espelho.get("settings") or {}
        self.tarefas = {norm(t.get("task")): t for t in s.get("tasks") or []}
        self.usuarios = {u["id"]: u.get("name") for u in s.get("users") or []}
        self.etapas = {e["id"]: e for e in s.get("stages") or []}
        self.processos = {p["id"]: p for p in espelho.get("processos") or []}
        self.por_cnj: dict[str, list] = {}
        for p in self.processos.values():
            d = so_digitos(p.get("process_number"))
            if len(d) == 20:
                self.por_cnj.setdefault(d, []).append(p)
        self.pendentes: dict[int, list] = {}
        for t in espelho.get("tarefas") or []:
            self.pendentes.setdefault(t.get("lawsuits_id"), []).append(t)

    def tarefa_id(self, nome):
        t = self.tarefas.get(norm(nome))
        return t["id"] if t else None

    def acha(self, cnj) -> list:
        """Mais de um processo com o mesmo número: prefere os que não estão arquivados."""
        ps = self.por_cnj.get(so_digitos(cnj), [])
        ativos = [p for p in ps if "ARQUIV" not in str(p.get("step", "")).upper()]
        return ativos or ps

    def etapa_da_fase(self, processo: dict, coluna: str):
        """Id da coluna pedida dentro da fase atual do processo."""
        atual = self.etapas.get(processo.get("stages_id")) or {}
        fase = norm(atual.get("step"))
        for e in self.etapas.values():
            if norm(e.get("step")) == fase and norm(e.get("stage")) == norm(coluna):
                return e["id"]
        return None


# ---------------- propostas ----------------
ESCRITORIO = "Aguardando escritório"


def ramo(intimacao: dict, processo: dict | None) -> tuple[str, str, str]:
    trib, uf, r = C.tribunal_do_cnj(intimacao.get("processo", ""))
    trib = intimacao.get("tribunal") or trib
    if processo and "TRABALH" in str(processo.get("group", "")).upper():
        r = "trabalhista"
    return trib, uf, r or "civel"


def _cond(tarefa: dict, p: dict) -> bool:
    nao = tarefa.get("se_nao") or []
    nao = [nao] if isinstance(nao, str) else nao
    return (not tarefa.get("se") or bool(p.get(tarefa["se"]))) and not any(p.get(k) for k in nao)


def _vencimento(v: dict, cal, hoje: date, fatal, evento):
    if "dias_uteis" in v:
        return cal.soma(hoje, v["dias_uteis"])
    if "antes_do_evento" in v:
        if not evento:
            return None
        return cal.soma(evento, -v["antes_do_evento"]) if v["antes_do_evento"] else evento
    if fatal:
        return cal.soma(fatal, -v["antes_do_fatal"]) if v["antes_do_fatal"] else fatal
    return cal.soma(hoje, v["sem_prazo"]) if v.get("sem_prazo") else None


def propor(intimacao: dict, triagem: dict, cad: Cadastro, regras: dict, hoje: date | None = None,
           controladoria: int | None = None, processo_id: int | None = None) -> list[dict]:
    """Uma proposta por tarefa. ``bloqueios`` impede lançar até alguém corrigir; ``alertas`` só avisa."""
    hoje = hoje or date.today()
    erros = valida_triagem(triagem, regras)
    if erros:
        raise ValueError("; ".join(erros))
    achados = [cad.processos[processo_id]] if processo_id in cad.processos else cad.acha(intimacao.get("processo"))
    proc = achados[0] if len(achados) == 1 else None
    trib, uf, rm = ramo(intimacao, proc)
    cal = C.Calendario(trib, uf)
    texto = norm(intimacao.get("texto"))
    comuns = []
    if triagem["confianca"] == "baixa":
        comuns.append("O agente teve pouca certeza na leitura.")
    if triagem.get("duvida"):
        comuns.append("Dúvida do agente: " + triagem["duvida"])
    tipos = {p["tipo"] for p in triagem["providencias"]}
    for tipo, rx in SINAIS.items():
        if tipo not in tipos and re.search(rx, texto):
            comuns.append(f"O texto parece tratar também de “{regras['providencias'][tipo]['nome'].lower()}”, que o agente não apontou.")
    # O card fica numa coluna só: havendo trabalho do escritório na intimação, é Aguardando escritório.
    colunas = [c for p in triagem["providencias"] if (c := regras["providencias"][p["tipo"]].get("coluna"))]
    coluna = ESCRITORIO if ESCRITORIO in colunas else next(iter(colunas), None)
    if coluna != ESCRITORIO and proc and any(t.get("date_deadline") for t in cad.pendentes.get(proc["id"], [])):
        coluna = None  # ainda há prazo aberto no processo: não tira o card da coluna atual
    saida = []
    for p in triagem["providencias"]:
        regra = regras["providencias"][p["tipo"]]
        alertas, bloqueios = list(comuns), []
        if regra.get("alerta"):
            alertas.append(regra["alerta"])
        if not proc:
            bloqueios.append("Processo não encontrado no ADVBOX: informe o código do processo." if not achados
                             else "Há mais de um processo com este número no ADVBOX: escolha qual.")
        base = {"providencia": p["tipo"], "providencia_nome": regra["nome"], "fonte": regra.get("fonte", ""),
                "lawsuits_id": proc["id"] if proc else None, "trecho": p.get("trecho", "")}
        if not regra["tarefas"]["civel"]:
            saida.append({**base, "tarefa": None, "tasks_id": None, "vencimento": None, "fatal": None, "hora": None,
                          "responsavel": None, "comentario": triagem.get("duvida", ""), "agenda": False, "mover_para": None,
                          "memoria": "", "alertas": alertas, "bloqueios": ["Sem tarefa a lançar."]})
            continue
        if norm(p["trecho"]) not in texto:
            alertas.append("O trecho citado pelo agente não está igual no texto da intimação: leia o original.")
        ev = p.get("evento") or {}
        evento = C.le_data(ev["data"]) if ev.get("data") else None
        if regra.get("exige_evento") and not (evento and ev.get("hora")):
            bloqueios.append("Falta a data ou a hora: preencha antes de lançar.")
        if evento and evento < hoje:
            bloqueios.append("A data do evento já passou.")
        lei = regras["prazos_legais"]["juizado" if rm == "civel" and "juizado" in
                                      norm(f"{intimacao.get('orgao', '')} {intimacao.get('texto', '')[:600]}") else rm]
        ordem = [t for t in regra["tarefas"][rm] if _cond(t, p)]
        for t in ordem:
            if t.get("prazo_legal") == "embargos" and any(x["tarefa"] == t["tarefa"] for x in saida):
                continue  # despacho e decisão na mesma intimação: uma verificação basta
            al, bl = list(alertas), list(bloqueios)
            exige_fatal = False
            fatal, memoria = None, ""
            pr = p.get("prazo")
            # Numa decisão cada recurso tem o seu prazo; o do texto (se houver) é o de cumprir, não o de recorrer.
            usa_lei = t.get("prazo_legal") and (p["tipo"] == "decisao" or t.get("prazo_proprio") or not pr)
            if t.get("fatal") and usa_lei:
                n, artigo = lei[t["prazo_legal"]]
                pr = {"n": n, "unidade": "dias_uteis"}
                al.append(f"Prazo de {n} dias úteis tirado da lei ({artigo}), sem indicação na intimação: confira.")
            elif t.get("fatal") and pr and not _numero_no_trecho(pr["n"], p["trecho"]):
                al.append(f"O prazo de {pr['n']} dias não aparece no trecho citado: confira.")
            if t.get("fatal") and pr and p["tipo"] != "citacao":
                if pr["unidade"] == "horas":
                    exige_fatal = True
                    bl.append(f"Prazo de {pr['n']} horas: preencha o prazo fatal à mão.")
                else:
                    marco, tm = intimacao.get("data"), intimacao.get("tipo_data", "disponibilizacao")
                    c = C.conta(cal, C.le_data(marco), pr["n"], tm, pr["unidade"])
                    fatal, memoria = c.fatal, c.memoria
                    al += c.alertas
            elif t.get("fatal") and p["tipo"] == "citacao":
                exige_fatal = True
                bl.append("Prazo de defesa: preencha o prazo fatal depois de conferir quando ele começa.")
            elif t.get("fatal"):
                al.append("A intimação não fixa prazo: o prazo fatal ficou em branco."
                          + (" No cível, sem prazo fixado, a lei manda praticar o ato em 5 dias (CPC, art. 218, § 3º)." if rm == "civel" else ""))
            venc = _vencimento(t["vencimento"], cal, hoje, fatal, evento)
            if fatal and fatal < hoje:
                al.append("ATENÇÃO: o prazo fatal calculado já passou.")
            if venc and venc < hoje:
                venc = cal.proximo(hoje, processual=False)
                al.append("A data interna já tinha passado: o vencimento ficou para o próximo dia útil.")
            if fatal and venc and venc > fatal:
                venc = max(fatal, hoje)
                al.append("Prazo curto: o vencimento ficou igual ao prazo fatal.")
            tid = cad.tarefa_id(t["tarefa"])
            if not tid:
                bl.append(sem_tipo(t["tarefa"]))
            resp = controladoria if t.get("quem") == "controladoria" else (proc or {}).get("responsible_id")
            if not resp:
                bl.append("Defina o responsável.")
            elif resp not in cad.usuarios:
                bl.append("O responsável do processo não está ativo no ADVBOX: escolha outro.")
            if not venc:
                bl.append("Defina o vencimento.")
            iguais = [x for x in cad.pendentes.get(base["lawsuits_id"], []) if norm(x.get("task")) == norm(t["tarefa"])
                      ] if proc else []
            if iguais:
                al.append("Já existe tarefa pendente deste tipo no processo: veja se não é a mesma.")
            destino = cad.etapa_da_fase(proc, coluna) if proc and coluna else None
            saida.append({**base, "tarefa": t["tarefa"], "tasks_id": tid,
                          "vencimento": venc.isoformat() if venc else None, "fatal": fatal.isoformat() if fatal else None,
                          "hora": ev.get("hora") if t.get("agenda") else None, "responsavel": resp,
                          "comentario": comentario(p["objeto"], intimacao), "agenda": bool(t.get("agenda")),
                          "antes_do_fatal": t["vencimento"].get("antes_do_fatal"), "exige_fatal": exige_fatal, "mover_para": destino if proc and destino != proc.get("stages_id") else None,
                          "memoria": memoria, "alertas": al, "bloqueios": bl})
    return saida


def sem_tipo(tarefa: str) -> str:
    return f"O tipo de tarefa “{tarefa}” não existe no ADVBOX."


def acha_tipo(d: dict, cad: Cadastro) -> dict:
    """A proposta pode ser mais antiga que o tipo de tarefa: procura de novo no espelho atual."""
    if d.get("tarefa") and not d.get("tasks_id") and (tid := cad.tarefa_id(d["tarefa"])):
        return {**d, "tasks_id": tid, "bloqueios": [b for b in d.get("bloqueios") or [] if b != sem_tipo(d["tarefa"])]}
    return d


def comentario(objeto: str, intimacao: dict) -> str:
    d = C.le_data(intimacao["data"]).strftime("%d/%m/%Y")
    verbo = "disponibilizada" if intimacao.get("tipo_data", "disponibilizacao") == "disponibilizacao" else "recebida"
    return f"{objeto.strip().rstrip('.')}. Intimação {verbo} em {d}."


def confere_regras(regras: dict, cad: Cadastro | None = None) -> list[str]:
    """Para depois de editar regras.json (POP novo): estrutura e nomes de tarefa que o ADVBOX não tem."""
    erros = []
    for k, r in regras["providencias"].items():
        for lado in ("civel", "trabalhista"):
            for t in r.get("tarefas", {}).get(lado, []):
                v = t.get("vencimento") or {}
                if not {"dias_uteis", "antes_do_fatal", "antes_do_evento"} & set(v):
                    erros.append(f"{k}/{lado}: {t.get('tarefa')} sem regra de vencimento")
                if t.get("prazo_legal") and t["prazo_legal"] not in regras["prazos_legais"][lado]:
                    erros.append(f"{k}/{lado}: prazo legal desconhecido ({t['prazo_legal']})")
                if cad and not cad.tarefa_id(t.get("tarefa")):
                    erros.append(f"{k}/{lado}: “{t.get('tarefa')}” não existe no ADVBOX")
        if not {"civel", "trabalhista"} <= set(r.get("tarefas", {})):
            erros.append(f"{k}: faltam as tarefas do cível ou do trabalhista")
    return sorted(set(erros))


def le_espelho(arq: Path) -> dict:
    txt = Path(arq).read_text(encoding="utf-8")
    return json.loads(txt[txt.index("{"):txt.rindex("}") + 1])


def agora() -> str:
    return datetime.now().isoformat(timespec="seconds")
