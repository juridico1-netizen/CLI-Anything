"""Agente de prazos: contagem, propostas, fila e rotas. Sem rede."""
import json
import threading
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

import pytest

from cli_anything.advbox.prazos import calendario as C
from cli_anything.advbox.prazos import djen, fila as F, motor as M
from cli_anything.advbox.utils.advbox_backend import AdvboxError

REGRAS = M.carrega_regras()
CASOS = json.loads(Path(__file__).with_name("casos_prazos.json").read_text(encoding="utf-8"))["casos"]
HOJE = date(2027, 2, 1)


def espelho():
    nomes = sorted({t["tarefa"] for r in REGRAS["providencias"].values() for l in r["tarefas"].values() for t in l})
    etapas, n = [], 100
    for fase in ("JUDICIAL", "RECURSAL", "EXECUÇÃO/COBRANÇA"):
        for col in ("Aguardando escritório", "Aguardando terceiro ou tribunal"):
            n += 1
            etapas.append({"id": n, "stage": col.upper(), "step": fase})
    procs = [{"id": 1000 + i, "process_number": c["processo"], "stages_id": 102, "step": "JUDICIAL", "responsible_id": 7,
              "group": "TRABALHISTA" if ".5.04." in c["processo"] else "DIFERENCIADAS CIVIL"} for i, c in enumerate(CASOS)]
    return {"settings": {"users": [{"id": 7, "name": "ADV"}, {"id": 9, "name": "CTRL"}], "stages": etapas,
                         "tasks": [{"id": 500 + i, "task": x.upper()} for i, x in enumerate(nomes)]},
            "processos": procs, "tarefas": []}


def inti(cid, data="2027-02-01"):
    c = next(x for x in CASOS if x["id"] == cid)
    return {"id": cid, "data": data, "tipo_data": "disponibilizacao", "processo": c["processo"], "orgao": c["orgao"], "texto": c["texto"]}


def tri(tipo, trecho, n=None, **k):
    return {"confianca": "alta", "duvida": k.pop("duvida", ""), "providencias": [
        {"tipo": tipo, "objeto": "Objeto concreto", "trecho": trecho, "prazo": {"n": n, "unidade": "dias_uteis"} if n else None, **k}]}


# valores conferidos com a calculadora de prazos do PromptJus em 23/12/2026
@pytest.mark.parametrize("trib,uf,data,n,tipo,fatal", [
    ("TJRS", "RS", "2026-12-22", 15, "disponibilizacao", "2027-02-12"),
    ("TRT4", "RS", "2026-12-17", 8, "disponibilizacao", "2027-02-01"),
    ("TJRS", "RS", "2027-02-04", 5, "disponibilizacao", "2027-02-16"),
    ("TJRS", "RS", "2026-12-18", 10, "intimacao", "2027-02-03"),
    ("TJRS", "RS", "2027-04-14", 15, "disponibilizacao", "2027-05-07"),
    ("TRT4", "RS", "2027-05-19", 8, "disponibilizacao", "2027-06-02")])
def test_contagem(trib, uf, data, n, tipo, fatal):
    assert C.conta(C.Calendario(trib, uf), C.le_data(data), n, tipo).fatal.isoformat() == fatal


def test_tribunal_do_cnj():
    assert C.tribunal_do_cnj("0020123-15.2026.5.04.0201") == ("TRT4", "RS", "trabalhista")
    assert C.tribunal_do_cnj("5001234-10.2026.8.21.0008") == ("TJRS", "RS", "civel")
    assert C.tribunal_do_cnj("x") == ("", "", "")


def test_regras_integras():
    assert M.confere_regras(REGRAS, M.Cadastro(espelho())) == []
    cad = M.Cadastro({"settings": {"tasks": []}})
    assert any("não existe" in e for e in M.confere_regras(REGRAS, cad))


def test_manifestacao_civel_d5():
    t = tri("manifestacao", "no prazo de 15 (quinze) dias, manifestar-se sobre a contestação", 15)
    p, = M.propor(inti("c01"), t, M.Cadastro(espelho()), REGRAS, HOJE)
    assert p["tarefa"] == "[Processual] Elaboração de manifestação"
    assert p["fatal"] == "2027-02-25" and p["vencimento"] == "2027-02-18"
    assert p["responsavel"] == 7 and p["mover_para"] == 101 and not p["bloqueios"]
    assert p["comentario"] == "Objeto concreto. Intimação disponibilizada em 01/02/2027."


def test_trabalhista_d4_por_extenso():
    t = tri("calculos_impugnar", "no prazo comum de oito dias", 8)
    ps = M.propor(inti("c09"), t, M.Cadastro(espelho()), REGRAS, HOJE)
    assert [p["tarefa"] for p in ps] == ["[Trabalhista] Solicitação de cálculo", "[Trabalhista] Impugnação de cálculos"]
    cal = C.Calendario("TRT4", "RS")
    assert ps[1]["vencimento"] == cal.soma(C.le_data(ps[1]["fatal"]), -4).isoformat()
    assert not any("não aparece no trecho" in a for a in ps[1]["alertas"])


def test_decisao_escolhe_verificacoes_e_prazos_da_lei():
    cad = M.Cadastro(espelho())
    ps = M.propor(inti("c08"), tri("decisao", "Julgo PROCEDENTES EM PARTE", desfavoravel=True), cad, REGRAS, HOJE)
    assert [p["tarefa"].split("] ")[1] for p in ps] == ["Verificar necessidade | Opor embargos de declaração",
                                                       "Comunicação de decisão ao cliente", "Verificar necessidade | Recurso"]
    cal = C.Calendario("TRT4", "RS")
    assert ps[2]["fatal"] == C.conta(cal, date(2027, 2, 1), 8).fatal.isoformat() and ps[1]["fatal"] is None
    ps = M.propor(inti("c10"), tri("decisao", "nego provimento", desfavoravel=True, monocratica=True), cad, REGRAS, HOJE)
    assert "Agravo interno".lower() in ps[2]["tarefa"].lower() and len(ps) == 3
    ps = M.propor(inti("c17"), tri("decisao", "Rejeito os embargos à execução", desfavoravel=True, execucao=True), cad, REGRAS, HOJE)
    assert ps[0]["tarefa"] == "[Trabalhista] Verificação de agravo de petição" and len(ps) == 2
    ps = M.propor(inti("c15"), tri("decisao", "JULGO PROCEDENTE", desfavoravel=True), cad, REGRAS, HOJE)
    assert ps[2]["fatal"] == C.conta(C.Calendario("TJRS", "RS"), date(2027, 2, 1), 10).fatal.isoformat()


def test_audiencia_agenda_e_preparacao():
    t = tri("audiencia", "Designo audiência de instrução", evento={"data": "2027-03-18", "hora": "14:30"})
    ps = M.propor(inti("c06"), t, M.Cadastro(espelho()), REGRAS, HOJE)
    assert ps[0]["agenda"] and ps[0]["hora"] == "14:30" and ps[0]["vencimento"] == "2027-03-18"
    assert ps[1]["vencimento"] == "2027-03-11" and ps[1]["hora"] is None and len(ps) == 3
    sem = M.propor(inti("c06"), tri("audiencia", "Designo audiência de instrução"), M.Cadastro(espelho()), REGRAS, HOJE)
    assert all(p["bloqueios"] for p in sem)


def test_citacao_nao_inventa_inicio():
    p, = M.propor(inti("c16"), tri("citacao", "no prazo de 15 dias úteis", 15), M.Cadastro(espelho()), REGRAS, HOJE)
    assert p["fatal"] is None and p["exige_fatal"] and "prazo fatal" in F.falta(p)


def test_avisos_de_leitura_suspeita():
    cad = M.Cadastro(espelho())
    p, = M.propor(inti("c01"), tri("manifestacao", "prazo inventado de 15 dias", 10), cad, REGRAS, HOJE)
    assert any("não está igual" in a for a in p["alertas"]) and any("não aparece no trecho" in a for a in p["alertas"])
    p, = M.propor(inti("c12"), tri("peticao", "em 15 dias, emendar a inicial", 15), cad, REGRAS, HOJE)
    assert any("recolher custas" in a for a in p["alertas"])


def test_prazo_curto_e_vencido():
    cad = M.Cadastro(espelho())
    t = tri("peticao", "no prazo de 10 dias", 10)
    p, = M.propor(inti("c02"), t, cad, REGRAS, date(2027, 2, 17))
    assert p["fatal"] == "2027-02-18" and p["vencimento"] == "2027-02-17"
    p, = M.propor(inti("c02"), t, cad, REGRAS, date(2027, 3, 1))
    assert any("já passou" in a for a in p["alertas"])


def test_processo_ausente_ou_duplicado_bloqueia():
    e = espelho()
    t = tri("ciencia", "Ficam as partes cientificadas")
    p, = M.propor({**inti("c14"), "processo": "9999999-99.2026.8.21.0001"}, t, M.Cadastro(e), REGRAS, HOJE)
    assert "processo" in F.falta(p)
    e["processos"].append({**e["processos"][13], "id": 5000})
    p, = M.propor(inti("c14"), t, M.Cadastro(e), REGRAS, HOJE)
    assert p["lawsuits_id"] is None
    p, = M.propor(inti("c14"), t, M.Cadastro(e), REGRAS, HOJE, processo_id=5000)
    assert p["lawsuits_id"] == 5000


@pytest.mark.parametrize("ruim", [
    {}, {"confianca": "alta", "providencias": []}, {"confianca": "alta", "providencias": [{"tipo": "xyz"}]},
    {"confianca": "alta", "providencias": [{"tipo": "manifestacao", "objeto": "x", "trecho": "y", "prazo": {"n": "15", "unidade": "dias_uteis"}}]},
    {"confianca": "alta", "providencias": [{"tipo": "nao_identificada"}]}])
def test_triagem_invalida(ruim):
    assert M.valida_triagem(ruim, REGRAS)


class B:
    """ADVBOX de mentira: guarda o que recebeu."""

    def __init__(self, erro=None, pendentes=()):
        self.erro, self.pend, self.criadas, self.movidas = erro, list(pendentes), [], []

    def tasks(self, **f):
        return self.pend

    def create_task(self, **k):
        self.criadas.append(k)
        if self.erro:
            raise AdvboxError(self.erro)
        return {"success": True, "posts_id": 77}

    def update_lawsuit(self, lid, **k):
        self.movidas.append((lid, k))


@pytest.fixture
def pronta(tmp_path, monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return HOJE
    monkeypatch.setattr(F, "date", D)
    fl, cad = F.Fila(tmp_path / "p.db"), M.Cadastro(espelho())
    assert fl.guarda([inti("c01")]) == 1 and fl.guarda([inti("c01")]) == 0
    pid, = fl.triar("c01", tri("manifestacao", "no prazo de 15 (quinze) dias", 15), cad, REGRAS, HOJE)
    return fl, cad, pid


def test_delegacao_trabalhista(tmp_path):
    """Procedimento de 11/11/2026: despacho também pede a verificação de embargos, com o prazo dela; defesa em D-5."""
    c = next(x["id"] for x in CASOS if ".5.04." in x["processo"])
    cad = M.Cadastro(espelho())
    ps = M.propor(inti(c), tri("manifestacao", "x", 15), cad, REGRAS, HOJE)
    assert [p["tarefa"] for p in ps] == ["[Trabalhista] Elaboração de manifestação",
                                         "[Trabalhista] Verificar necessidade | Opor embargos de declaração"]
    assert ps[1]["fatal"] < ps[0]["fatal"]
    dois = tri("manifestacao", "x", 15)
    dois["providencias"] += tri("decisao", "x")["providencias"]
    assert sum("embargos" in p["tarefa"] for p in M.propor(inti(c), dois, cad, REGRAS, HOJE)) == 1
    fl = F.Fila(tmp_path / "p.db")
    fl.guarda([inti(c)])
    ids = fl.triar(c, tri("citacao", "x", 15), cad, REGRAS, HOJE)
    d = fl.lista()[0]["propostas"][1]
    assert d["tarefa"] == "[Trabalhista] Elaboração de defesa" and {"vencimento", "prazo fatal"} <= set(d["falta"])
    assert fl.vencimento_para(ids[1], "2027-03-12", HOJE) == "2027-03-05"
    assert fl.vencimento_para(ids[0], "2027-03-12", HOJE) is None


def test_coluna_do_card():
    e = espelho()
    def move(*tipos):
        t = tri(tipos[0], "x", 15)
        for x in tipos[1:]:
            t["providencias"] += tri(x, "x", 15)["providencias"]
        return {p["mover_para"] for p in M.propor(inti("c01"), t, M.Cadastro(e), REGRAS, HOJE)}
    for p in e["processos"]:
        p["stages_id"] = 103  # outra fase, mesma lógica
    assert move("prazo_adverso") == {104}
    assert move("prazo_adverso", "manifestacao") == {None}  # já está em Aguardando escritório
    pid = next(p["id"] for p, c in zip(e["processos"], CASOS) if c["id"] == "c01")
    e["tarefas"] = [{"lawsuits_id": pid, "task": "Outra", "date_deadline": "2027-02-20"}]
    assert move("prazo_adverso") == {None}


def test_tipo_criado_depois_da_proposta(tmp_path):
    e = espelho()
    tipos, e["settings"]["tasks"] = e["settings"]["tasks"], []
    fl = F.Fila(tmp_path / "p.db")
    fl.guarda([inti("c14")])
    fl.triar("c14", tri("ciencia", "Ficam as partes cientificadas"), M.Cadastro(e), REGRAS)
    antes = fl.lista(cad=M.Cadastro(e))[0]["propostas"][0]
    assert antes["tasks_id"] is None and "tipo de tarefa no ADVBOX" in antes["falta"]
    # como está hoje no catálogo do escritório, com o erro de digitação
    e["settings"]["tasks"] = [{**t, "task": t["task"].replace("RENÚNCIA", "RENÚNICIA")} for t in tipos]
    p = fl.lista(cad=M.Cadastro(e))[0]["propostas"][0]
    assert p["tasks_id"] and "tipo de tarefa no ADVBOX" not in p["falta"] and not any("não existe" in b for b in p["bloqueios"])


def test_lanca_uma_vez(pronta):
    fl, cad, pid = pronta
    b = B()
    r = fl.lanca(pid, {"vencimento": "2027-02-17"}, b, cad, "Ana", 9, mover=True)
    assert r == {"advbox_id": "77", "movido": True} and b.movidas == [(1000, {"stages_id": 101})]
    assert b.criadas[0]["start_date"] == "17/02/2027" and b.criadas[0]["date_deadline"] == "25/02/2027"
    assert b.criadas[0]["from"] == 9 and b.criadas[0]["guests"] == [7]
    with pytest.raises(ValueError, match="já foi tratada"):
        fl.lanca(pid, {}, b, cad, "Ana", 9)
    with pytest.raises(ValueError, match="já teve tarefa lançada"):
        fl.triar("c01", tri("ciencia", "x"), cad, REGRAS, HOJE)
    assert len(b.criadas) == 1
    assert fl.correcoes()[0]["mudou"] == {"vencimento": ["2027-02-18", "2027-02-17"]}


def test_erros_do_advbox(pronta):
    fl, cad, pid = pronta
    with pytest.raises(AdvboxError):
        fl.lanca(pid, {}, B("POST /posts -> HTTP 422: data"), cad, "Ana", 9)
    assert fl.lista()[0]["propostas"][0]["status"] == "proposta"
    with pytest.raises(AdvboxError):
        fl.lanca(pid, {}, B("Sem conexão. Confira no ADVBOX se gravou antes de tentar de novo."), cad, "Ana", 9)
    assert fl.lista()[0]["propostas"][0]["status"] == "conferir"
    with pytest.raises(ValueError):
        fl.lanca(pid, {}, B(), cad, "Ana", 9)
    fl.resolve_conferir(pid, False, "Ana")
    assert fl.lista()[0]["propostas"][0]["status"] == "proposta"


def test_repetida_pede_confirmacao(pronta):
    fl, cad, pid = pronta
    b = B(pendentes=[{"task": "[PROCESSUAL] ELABORAÇÃO DE MANIFESTAÇÃO"}])
    with pytest.raises(F.Repetida):
        fl.lanca(pid, {}, b, cad, "Ana", 9)
    assert not b.criadas
    fl.lanca(pid, {}, b, cad, "Ana", 9, repetida_ok=True)
    assert len(b.criadas) == 1


@pytest.mark.parametrize("mud,msg", [({"vencimento": "2027-02-26"}, "depois do prazo fatal"), ({"vencimento": "2027-01-15"}, "já passou"),
                                     ({"vencimento": "2027-02-06"}, "fim de semana"), ({"responsavel": 999}, "responsável"),
                                     ({"comentario": ""}, "comentário"), ({"vencimento": ""}, "vencimento")])
def test_validacao_final(pronta, mud, msg):
    fl, cad, pid = pronta
    b = B()
    with pytest.raises(ValueError, match=msg):
        fl.lanca(pid, mud, b, cad, "Ana", 9)
    assert not b.criadas and fl.lista()[0]["propostas"][0]["status"] == "proposta"


def test_djen_pagina_e_limpa():
    class R:
        status_code = 200

        def __init__(s, itens, n):
            s.d = {"count": n, "items": itens}

        def json(s):
            return s.d
    it = lambda i: {"id": i, "data_disponibilizacao": "2027-02-01", "siglaTribunal": "TJRS", "numeroprocessocommascara": "1",
                    "texto": "<p>Intime-se&nbsp;a parte</p><script>x</script>"}

    class S:
        def get(s, u, params, timeout):
            return R([it(1), it(2)] if params["pagina"] == 1 else [it(3)], 3)
    r = djen.coleta("RS", "1", "2027-02-01", "2027-02-01", S(), por_pagina=2)
    assert [x["id"] for x in r] == ["djen-1", "djen-2", "djen-3"] and r[0]["texto"] == "Intime-se a parte"


def test_rotas_da_ponte(tmp_path):
    from cli_anything.advbox import acessos as A
    from cli_anything.advbox.ponte import criar_servidor
    dados = tmp_path / "dados"
    dados.mkdir()
    (dados / "espelho.js").write_text("window.ADVBOX_ESPELHO=" + json.dumps(espelho()) + ";", encoding="utf-8")
    ac, novos = A.sincronizar([{"id": 7, "name": "Ana Lima", "email": "a@x"}, {"id": 9, "name": "Bia Reis", "email": "b@x"}], {"usuarios": []}, set())
    A.gravar(dados / "acessos.js", ac)
    senhas = {l: s for l, _, s in novos}
    fl = F.Fila(tmp_path / "prazos.db")
    fl.guarda([inti("c14", date.today().isoformat())])
    fl.triar("c14", tri("ciencia", "Ficam as partes cientificadas"), M.Cadastro(espelho()), REGRAS)
    login = next(l for l in senhas if l.startswith("ana"))
    outro = next(l for l in senhas if l.startswith("bia"))
    fl.config("conferentes", [login])
    b = B()
    srv = criar_servidor(b, "127.0.0.1", 0, tmp_path / "g.log", "ch", dados)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def ch(m, c, corpo=None, tok=None):
        h = {"Content-Type": "application/json", **({"X-PK-Token": tok} if tok else {})}
        q = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}{c}", json.dumps(corpo or {}).encode() if m == "POST" else None, h, method=m)
        try:
            with urllib.request.urlopen(q) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    try:
        assert ch("GET", "/prazos/lista")[0] == 401
        tk = lambda l: ch("POST", "/entrar", {"login": l, "senha": senhas[l]})[1]["token"]
        assert ch("GET", "/prazos/lista", tok=tk(outro))[0] == 403
        t = tk(login)
        cod, r = ch("GET", "/prazos/lista", tok=t)
        assert cod == 200 and r["grupos"][0]["propostas"][0]["tarefa"] == "[Processual] Ciência com renúncia"
        pid = r["grupos"][0]["propostas"][0]["id"]
        assert ch("POST", "/prazos/descartar", {"id": pid, "motivo": ""}, t)[0] == 400
        cod, r = ch("POST", "/prazos/lancar", {"id": pid}, t)
        assert cod == 200 and b.criadas[0]["from"] == 7
        assert ch("POST", "/prazos/lancar", {"id": pid}, t)[0] == 400 and len(b.criadas) == 1
    finally:
        srv.shutdown()
