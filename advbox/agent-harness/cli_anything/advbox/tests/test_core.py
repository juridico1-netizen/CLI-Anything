"""Testes sem rede: o transporte HTTP é simulado."""
import json

import pytest
from click.testing import CliRunner

from cli_anything.advbox.utils import advbox_backend as ab
from cli_anything.advbox import advbox_cli


class FakeResp:
    def __init__(self, status, data):
        self.status_code = status
        self._d = data
        self.content = json.dumps(data).encode()
        self.text = self.content.decode()

    def json(self):
        return self._d


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.headers = {}
        self.calls = []

    def request(self, method, url, params=None, json=None, timeout=None):
        self.calls.append((method, url, dict(params or {}), json))
        path = url.split("/api/v1")[1]
        h = self.routes.get((method, path))
        if callable(h):
            return h(params or {}, json)
        return h or FakeResp(404, {"error": "nf"})


def make(routes):
    s = FakeSession(routes)
    return ab.AdvboxBackend("tok", ab.DEFAULT_URL, session=s, retries=1), s


def test_items_accepts_list_and_data():
    assert ab.items([1]) == [1]
    assert ab.items({"data": [2]}) == [2]
    assert ab.items({"x": 1}) == []


def test_auth_header_and_settings():
    b, s = make({("GET", "/settings"): FakeResp(200, {"users": [{"id": 1, "name": "A"}]})})
    assert b.settings()["users"][0]["name"] == "A"
    assert s.headers["Authorization"] == "Bearer tok"


def test_pagination_stops_on_short_page():
    def h(p, _):
        off = p["offset"]
        return FakeResp(200, {"totalCount": 2500, "data": [{"id": i} for i in range(off, min(off + 1000, 2500))]})
    b, s = make({("GET", "/customers"): h})
    assert len(b.customers()) == 2500
    assert [c[2]["offset"] for c in s.calls] == [0, 1000, 2000]


def test_no_x_agent_header():
    b, s = make({})
    assert "x-agent" not in s.headers


def test_403_message_mentions_ip():
    b, _ = make({("GET", "/settings"): FakeResp(403, {})})
    with pytest.raises(ab.AdvboxError, match="IP"):
        b.settings()


def test_pending_tasks_dedup():
    def h(p, _):
        if "deadline_start" in p:
            return FakeResp(200, [{"id": 2}, {"id": 3}])
        return FakeResp(200, [{"id": 1}, {"id": 2}])
    b, _ = make({("GET", "/posts"): h})
    assert sorted(t["id"] for t in ab.pending_tasks(b, "2026-01-01", "2026-12-31")) == [1, 2, 3]


def test_move_sends_stage(monkeypatch):
    b, s = make({("PUT", "/lawsuits/9"): FakeResp(200, {"ok": True})})
    b.update_lawsuit(9, stages_id=4551188)
    assert s.calls[-1][3] == {"stages_id": 4551188}


def test_mirror_writes_js(tmp_path, monkeypatch):
    routes = {("GET", "/settings"): FakeResp(200, {"users": []}), ("GET", "/customers"): FakeResp(200, [{"id": 1}]),
              ("GET", "/lawsuits"): FakeResp(200, [{"id": 5}]), ("GET", "/posts"): FakeResp(200, [{"id": 7}])}
    b, _ = make(routes)
    monkeypatch.setitem(advbox_cli._state, "backend", b)
    r = CliRunner().invoke(advbox_cli.cli, ["--json", "mirror", "--out", str(tmp_path)])
    assert r.exit_code == 0, r.output
    js = (tmp_path / "espelho.js").read_text(encoding="utf-8")
    assert js.startswith("window.ADVBOX_ESPELHO=")
    data = json.loads(js[len("window.ADVBOX_ESPELHO="):-1])
    assert data["tarefas"] == [{"id": 7}] and data["processos"] == [{"id": 5}]


def test_etapa_desde_keeps_date_until_stage_changes(tmp_path):
    arq = tmp_path / "etapas.json"
    assert advbox_cli.etapa_desde(arq, [{"id": 1, "stages_id": 10}], "2026-12-23") == {"1": "2026-12-23"}
    assert advbox_cli.etapa_desde(arq, [{"id": 1, "stages_id": 10}], "2026-12-28") == {"1": "2026-12-23"}
    assert advbox_cli.etapa_desde(arq, [{"id": 1, "stages_id": 11}], "2026-12-29") == {"1": "2026-12-29"}


def test_ponte_grava_tarefa_e_registra(tmp_path):
    import threading, urllib.request
    from cli_anything.advbox.ponte import criar_servidor
    b, s = make({("POST", "/posts"): FakeResp(200, {"id": 77}), ("PUT", "/lawsuits/5"): FakeResp(200, {"ok": 1})})
    log = tmp_path / "g.log"
    srv = criar_servidor(b, "127.0.0.1", 0, log, chave="k")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"

    import urllib.error

    def chama(met, rota, corpo, chave="k"):
        req = urllib.request.Request(url + rota, data=json.dumps(corpo).encode(), method=met,
                                     headers={"Content-Type": "application/json", "X-PK-Usuario": "u1", "X-PK-Chave": chave})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    import urllib.error
    assert chama("POST", "/tarefas", {"from": 1}, chave="x")[0] == 401
    req = urllib.request.Request(url + "/tarefas", data=b"{}", method="POST",
                                 headers={"Origin": "https://site-qualquer.com", "X-PK-Chave": "k"})
    try:
        urllib.request.urlopen(req)
        assert False
    except urllib.error.HTTPError as e:
        assert e.code == 403
    assert chama("POST", "/tarefas", {"from": 1})[0] == 400
    cod, r = chama("POST", "/tarefas", {"from": 1, "tasks_id": 2, "lawsuits_id": 3, "start_date": "2026-12-23", "guests": [1], "lixo": 9})
    assert cod == 200 and r["advbox"] == {"id": 77}
    assert "lixo" not in s.calls[-1][3]
    assert chama("PUT", "/processos/5/etapa", {"stages_id": 4551188})[0] == 200
    linhas = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert [l["acao"] for l in linhas] == ["tarefa", "mover"] and linhas[0]["usuario"] == "u1"
    srv.shutdown()


def test_write_is_not_retried_on_5xx_or_drop():
    calls = []
    def h(p, j):
        calls.append(1)
        return FakeResp(502, {})
    s = FakeSession({("POST", "/posts"): h})
    b = ab.AdvboxBackend("tok", ab.DEFAULT_URL, session=s, retries=4)
    with pytest.raises(ab.AdvboxError, match="Confira no ADVBOX"):
        b.create_task(**{"from": 1})
    assert len(calls) == 1


def test_read_is_retried_on_5xx(monkeypatch):
    monkeypatch.setattr(ab.time, "sleep", lambda *_: None)
    seq = [FakeResp(502, {}), FakeResp(200, {"users": []})]
    s = FakeSession({("GET", "/settings"): lambda p, j: seq.pop(0)})
    b = ab.AdvboxBackend("tok", ab.DEFAULT_URL, session=s, retries=4)
    assert b.settings() == {"users": []}


def test_acessos_sincronizar_mantem_senha_e_desativa(tmp_path):
    from cli_anything.advbox import acessos as A
    us = [{"id": 1, "name": "GABRIEL MANGANELLI DE LIMA", "email": "Gabriel@x.adv.br"},
          {"id": 2, "name": "Gabriel Souza Lima"}, {"id": 9, "name": "SUPORTE ADVBOX"}]
    d, novos = A.sincronizar(us, {"usuarios": []})
    logins = {r["login"]: r for r in d["usuarios"]}
    assert set(logins) == {"master", "gabriel.lima", "gabriel.souza"}
    senha = dict((l, s) for l, _, s in novos)
    assert A.confere(senha["gabriel.lima"], logins["gabriel.lima"])
    assert logins["gabriel.lima"]["email"] == "gabriel@x.adv.br"
    arq = tmp_path / "acessos.js"; A.gravar(arq, d)
    d2, novos2 = A.sincronizar(us[:1], A.ler(arq))
    assert novos2 == []
    l2 = {r["login"]: r for r in d2["usuarios"]}
    assert A.confere(senha["gabriel.lima"], l2["gabriel.lima"]) and l2["gabriel.souza"]["ativo"] is False
    assert all(s not in arq.read_text() for s in senha.values())


def test_acessos_protege_contra_lista_vazia_e_arquivo_ilegivel(tmp_path):
    import pytest
    from cli_anything.advbox import acessos as A
    d, _ = A.sincronizar([{"id": 1, "name": "Ana Souza"}], {"usuarios": []})
    with pytest.raises(ValueError):
        A.sincronizar([], d)
    arq = tmp_path / "acessos.js"; arq.write_text("lixo")
    with pytest.raises(ValueError):
        A.ler(arq)
    A.gravar(arq, d)
    assert (tmp_path / "acessos.js.bak").read_text() == "lixo"


def test_ponte_grava_equipes_validadas(tmp_path):
    import threading, urllib.request
    from cli_anything.advbox.ponte import criar_servidor
    b, s = make({})
    srv = criar_servidor(b, "127.0.0.1", 0, tmp_path / "g.log", chave="k", pasta_dados=tmp_path)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    corpo = {"diretoria": ["1", 2], "equipes": [{"nome": "Cível <script>", "coord": [3], "membros": [3, 4, "4"]}]}
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/equipes", data=json.dumps(corpo).encode(),
                                 method="POST", headers={"Content-Type": "application/json", "X-PK-Chave": "k"})
    with urllib.request.urlopen(req) as r:
        assert r.status == 200
    txt = (tmp_path / "equipes.js").read_text()
    d = json.loads(txt.split("=", 1)[1].rstrip().rstrip(";"))
    assert d["diretoria"] == [1, 2] and d["equipes"][0]["membros"] == [3, 4] and "<" not in d["equipes"][0]["nome"]
    srv.shutdown()


def test_ponte_login_e_mensagens(tmp_path):
    import threading, urllib.request, urllib.error
    from cli_anything.advbox import acessos as A
    from cli_anything.advbox.ponte import criar_servidor
    us = [{"id": 1, "name": "Ana Souza"}, {"id": 2, "name": "Bia Lima"}, {"id": 3, "name": "Caio Dias"}]
    d, novos = A.sincronizar(us, {"usuarios": []}); A.gravar(tmp_path / "acessos.js", d)
    senha = {l: s for l, _, s in novos}
    (tmp_path / "equipes.js").write_text('window.PK_EQUIPES = {"diretoria": [], "equipes": [{"id": "e1", "nome": "Cível", "coord": [1], "membros": [2]}]};')
    b, _ = make({})
    srv = criar_servidor(b, "127.0.0.1", 0, tmp_path / "g.log", chave="k", pasta_dados=tmp_path)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"

    def chama(met, rota, corpo=None, tok=None):
        h = {"Content-Type": "application/json", **({"X-PK-Token": tok} if tok else {})}
        req = urllib.request.Request(url + rota, data=json.dumps(corpo).encode() if corpo is not None else None, method=met, headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    assert chama("POST", "/entrar", {"login": "ana.souza", "senha": "x"})[0] == 401
    ana = chama("POST", "/entrar", {"login": "ana.souza", "senha": senha["ana.souza"]})[1]["token"]
    caio = chama("POST", "/entrar", {"login": "caio.dias", "senha": senha["caio.dias"]})[1]["token"]
    assert chama("GET", "/msg/conversas")[0] == 401
    cs = {c["id"] for c in chama("GET", "/msg/conversas", tok=ana)[1]["conversas"]}
    assert {"geral", "e:e1", "d:ana.souza|bia.lima"} <= cs
    assert "e:e1" not in {c["id"] for c in chama("GET", "/msg/conversas", tok=caio)[1]["conversas"]}
    assert chama("POST", "/msg/enviar", {"c": "d:ana.souza|bia.lima", "texto": "oi"}, tok=ana)[0] == 200
    assert chama("GET", "/msg/ler?c=d:ana.souza|bia.lima", tok=caio)[0] == 403
    assert chama("POST", "/msg/enviar", {"c": "e:e1", "texto": "x"}, tok=caio)[0] == 403
    bia = chama("POST", "/entrar", {"login": "bia.lima", "senha": senha["bia.lima"]})[1]["token"]
    c = next(x for x in chama("GET", "/msg/conversas", tok=bia)[1]["conversas"] if x["id"] == "d:ana.souza|bia.lima")
    assert c["nao_lidas"] == 1
    m = chama("GET", "/msg/ler?c=d:ana.souza|bia.lima", tok=bia)[1]["msgs"]
    assert m[0]["texto"] == "oi" and m[0]["autor"] == "ana.souza"
    chama("POST", "/msg/lido", {"c": "d:ana.souza|bia.lima", "ate": m[-1]["id"]}, tok=bia)
    c = next(x for x in chama("GET", "/msg/conversas", tok=bia)[1]["conversas"] if x["id"] == "d:ana.souza|bia.lima")
    assert c["nao_lidas"] == 0
    # gravação no ADVBOX com token identifica a pessoa; sem token nem chave, recusa
    assert chama("POST", "/equipes", {"equipes": []}, tok=caio)[0] == 403
    srv.shutdown()


def test_mirror_atendimentos_so_coluna_atendimentos():
    from datetime import date
    from cli_anything.advbox import advbox_cli
    class B:
        chamadas = []
        def movements(self, lid):
            self.chamadas.append(lid)
            return {"data": [{"date": "2026-12-20 10:00:00", "description": "[Atendimento · WhatsApp · 15 min] x"}, {"date": "2020-01-01", "description": "velho"}]}
    b = B()
    r = advbox_cli.atendimentos(b, [{"id": 1, "stage": "ATENDIMENTOS"}, {"id": 2, "stage": "Aguardando escritório"}], date(2026, 12, 23))
    assert b.chamadas == [1] and r == {"1": [{"date": "2026-12-20", "description": "[Atendimento · WhatsApp · 15 min] x"}]}
