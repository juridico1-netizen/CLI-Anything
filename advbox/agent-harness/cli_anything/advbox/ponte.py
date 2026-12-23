"""Ponte local: deixa o Sistema PK (HTML aberto da pasta) gravar no ADVBOX.

O navegador não pode chamar a API do ADVBOX direto (token, IP liberado e CORS).
A ponte roda no PC com IP liberado, guarda o token e expõe poucas rotas de gravação
na rede do escritório. Toda gravação vai para gravacoes.log com o usuário da tela.

Rotas (JSON):
  GET  /saude
  POST /tarefas                  {from, tasks_id, lawsuits_id, start_date, guests[], date_deadline?, start_time?, comments?, display_schedule?, urgent?}
  POST /clientes                 {name, users_id, customers_origins_id, identification?, cellphone?, phone?, email?, city?, state?, notes?}
  POST /processos                {users_id, customers_id[], stages_id, type_lawsuits_id, process_number?, folder?, notes?}
  PUT  /processos/<id>/etapa     {stages_id}
  POST /andamentos               {lawsuit_id, date, description}
  POST /equipes                  {diretoria[], equipes[{nome, coord[], membros[]}]} -> grava dados/equipes.js
  POST /entrar                   {login, senha} -> {token}: mesma senha do Sistema PK (dados/acessos.js)
  GET  /msg/conversas            conversas do login, com não lidas e quem está online
  GET  /msg/ler?c=<id>&depois=<n>
  POST /msg/enviar               {c, texto}
  POST /msg/lido                 {c, ate}
  GET  /prazos/lista, POST /prazos/{lancar,descartar,vincular,conferido,vencimento}: conferência dos prazos propostos (prazos/rotas.py)
Header X-PK-Token: sessão aberta em /entrar. Identifica quem grava e quem escreve mensagem.
Header X-PK-Chave: aceito só neste PC (127.0.0.1), para uso sem login; da rede, só com token.
"""
from __future__ import annotations

import json
import re
import socket
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .utils.advbox_backend import AdvboxBackend, AdvboxError

CAMPOS = {
    "tarefas": ({"from", "tasks_id", "lawsuits_id", "start_date", "guests"},
                {"date_deadline", "start_time", "end_date", "end_time", "comments", "local", "display_schedule", "urgent", "important"}),
    "clientes": ({"name", "users_id", "customers_origins_id"},
                 {"identification", "document", "cellphone", "phone", "email", "city", "state", "notes", "birthdate", "occupation", "postalcode"}),
    "processos": ({"users_id", "customers_id", "stages_id", "type_lawsuits_id"},
                  {"process_number", "protocol_number", "folder", "date", "notes"}),
    "andamentos": ({"lawsuit_id", "date", "description"}, set()),
    "etapa": ({"stages_id"}, set()),
}


DATAS = ("start_date", "date_deadline", "end_date", "date")
FORMATO_DATA = {"v": "br"}  # o ADVBOX recusa AAAA-MM-DD ("Informe uma data válida"), conferido em 23/12/2026


def filtra(tipo: str, corpo: dict) -> dict:
    obrig, opc = CAMPOS[tipo]
    if FORMATO_DATA["v"] == "br":
        corpo = {k: (re.sub(r"^(\d{4})-(\d{2})-(\d{2})", r"\3/\2/\1", v) if k in DATAS and isinstance(v, str) else v)
                 for k, v in corpo.items()}
    falta = [c for c in obrig if corpo.get(c) in (None, "", [])]
    if falta:
        raise ValueError("faltam campos: " + ", ".join(sorted(falta)))
    return {k: v for k, v in corpo.items() if k in obrig | opc and v not in (None, "")}


def ip_local() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.0.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def valida_equipes(corpo: dict) -> dict:
    """Só ids inteiros e nomes curtos: nada de HTML ou script vai para o arquivo que a tela carrega."""
    ids = lambda xs: sorted({int(x) for x in (xs or [])})
    eqs = []
    for i, e in enumerate(corpo.get("equipes") or []):
        nome = re.sub(r"[<>\"'`\\]", "", str(e.get("nome", ""))).strip()[:60]
        if not nome:
            raise ValueError(f"equipe {i + 1} sem nome")
        eqs.append({"id": re.sub(r"[^a-z0-9-]", "", str(e.get("id") or f"e{i + 1}"))[:30] or f"e{i + 1}",
                    "nome": nome, "coord": ids(e.get("coord")), "membros": ids(e.get("membros"))})
    if len(eqs) > 50:
        raise ValueError("equipes demais")
    return {"versao": 1, "diretoria": ids(corpo.get("diretoria")), "equipes": eqs,
            "atualizado_em": datetime.now().isoformat(timespec="seconds")}


def gravar_equipes(pasta_dados: Path, dados: dict) -> None:
    import os
    arq = pasta_dados / "equipes.js"
    if arq.exists():
        (pasta_dados / "equipes.js.bak").write_bytes(arq.read_bytes())
    tmp = pasta_dados / "equipes.js.tmp"
    tmp.write_text("window.PK_EQUIPES = " + json.dumps(dados, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    os.replace(tmp, arq)


def criar_servidor(b: AdvboxBackend, host: str, porta: int, log: Path, chave: str = "",
                   pasta_dados: Path | None = None, msg_db: Path | None = None) -> ThreadingHTTPServer:
    from urllib.parse import parse_qs, urlparse
    from .mensagens import Caixa, Sessoes
    trava = threading.Lock()
    sess = Sessoes(pasta_dados) if pasta_dados else None
    caixa = Caixa(msg_db or Path(log).parent / "mensagens.db", sess) if sess else None

    def registra(usuario, acao, corpo, resultado):
        linha = json.dumps({"quando": datetime.now().isoformat(timespec="seconds"), "usuario": usuario, "acao": acao,
                            "dados": corpo, "resultado": resultado}, ensure_ascii=False, default=str)
        with trava, open(log, "a", encoding="utf-8") as f:
            f.write(linha + "\n")

    prazos = None
    if sess:
        from .prazos.rotas import Rotas
        prazos = Rotas(b, Path(pasta_dados), Path(log).parent / "prazos.db", sess, registra)

    class H(BaseHTTPRequestHandler):
        server_version = "PontePK/0.1"

        def _origem_ok(self):
            # A tela é aberta da pasta (file://), que manda Origin "null". Site da internet manda o próprio
            # endereço: recusado, para uma página aberta no navegador não conseguir gravar no ADVBOX.
            o = self.headers.get("Origin")
            return o in (None, "null")

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "null")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-PK-Usuario, X-PK-Chave, X-PK-Token")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _resp(self, cod, dados):
            corpo = json.dumps(dados, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(cod)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def log_message(self, *a):  # silencioso no console
            pass

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def _sessao(self):
            return sess.quem(self.headers.get("X-PK-Token")) if sess else None

        def _local(self):
            return self.client_address[0] in ("127.0.0.1", "::1")

        def _corpo(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 64_000:
                raise ValueError("pedido grande demais")
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            u = urlparse(self.path)
            if u.path.rstrip("/") == "/saude":
                return self._resp(200, {"ok": True, "ponte": "Sistema PK", "chave": bool(chave), "mensagens": bool(caixa)})
            if u.path.startswith("/prazos/"):
                return self._prazos("GET", u.path.rstrip("/"), {})
            if u.path.startswith("/msg/"):
                if not self._origem_ok():
                    return self._resp(403, {"erro": "origem não permitida"})
                s = self._sessao()
                if not s or not caixa:
                    return self._resp(401, {"erro": "entre de novo no Sistema PK"})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                try:
                    if u.path == "/msg/conversas":
                        return self._resp(200, {"ok": True, "eu": s["login"], "conversas": caixa.resumo(s)})
                    if u.path == "/msg/ler":
                        return self._resp(200, {"ok": True, "msgs": caixa.ler(s, q.get("c", ""), int(q.get("depois") or 0))})
                except PermissionError as e:
                    return self._resp(403, {"erro": str(e)})
            self._resp(404, {"erro": "rota não existe"})

        def _prazos(self, metodo, caminho, corpo):
            if not self._origem_ok():
                return self._resp(403, {"erro": "origem não permitida"})
            s = self._sessao()
            if not s or not prazos:
                return self._resp(401, {"erro": "entre de novo no Sistema PK"})
            return self._resp(*prazos.atende(metodo, caminho, corpo, s))

        def _sem_advbox(self, caminho, corpo):
            """Rotas que não falam com o ADVBOX: login e mensagens."""
            if caminho == "/entrar":
                if not sess:
                    return self._resp(503, {"erro": "ponte sem pasta de dados"})
                try:
                    r = sess.entrar(self.client_address[0], corpo.get("login", ""), corpo.get("senha", ""))
                except PermissionError as e:
                    return self._resp(429, {"erro": str(e)})
                return self._resp(200, {"ok": True, **r}) if r else self._resp(401, {"erro": "usuário ou senha incorretos"})
            s = self._sessao()
            if not s or not caixa:
                return self._resp(401, {"erro": "entre de novo no Sistema PK"})
            try:
                if caminho == "/msg/enviar":
                    return self._resp(200, {"ok": True, **caixa.enviar(s, corpo.get("c", ""), corpo.get("texto", ""))})
                if caminho == "/msg/lido":
                    caixa.marcar_lido(s, corpo.get("c", ""), int(corpo.get("ate") or 0))
                    return self._resp(200, {"ok": True})
            except PermissionError as e:
                return self._resp(403, {"erro": str(e)})
            except ValueError as e:
                return self._resp(400, {"erro": str(e)})
            return self._resp(404, {"erro": "rota não existe"})

        def _grava(self, metodo):
            if not self._origem_ok():
                return self._resp(403, {"erro": "origem não permitida"})
            caminho = self.path.rstrip("/")
            try:
                corpo = self._corpo()
            except ValueError:
                return self._resp(400, {"erro": "JSON inválido"})
            if metodo == "POST" and (caminho == "/entrar" or caminho.startswith("/msg/")):
                return self._sem_advbox(caminho, corpo)
            if caminho.startswith("/prazos/"):
                return self._prazos(metodo, caminho, corpo)
            s = self._sessao()
            if s:
                usuario = s["nome"] + " (" + s["login"] + ")"
            elif self._local() and (not chave or self.headers.get("X-PK-Chave") == chave):
                usuario = self.headers.get("X-PK-Usuario", "?")
            else:
                return self._resp(401, {"erro": "chave da ponte inválida" if self._local() else "entre de novo no Sistema PK"})
            if caminho == "/equipes" and s and not sess.diretoria(s):
                return self._resp(403, {"erro": "só a diretoria altera as equipes"})
            try:
                if metodo == "POST" and caminho == "/tarefas":
                    acao, r = "tarefa", b.create_task(**filtra("tarefas", corpo))
                elif metodo == "POST" and caminho == "/clientes":
                    acao, r = "cliente", b.create_customer(**filtra("clientes", corpo))
                elif metodo == "POST" and caminho == "/processos":
                    acao, r = "processo", b.create_lawsuit(**filtra("processos", corpo))
                elif metodo == "POST" and caminho == "/andamentos":
                    d = filtra("andamentos", corpo)
                    acao, r = "andamento", b.add_movement(d["lawsuit_id"], d["date"], d["description"])
                elif metodo == "POST" and caminho == "/equipes":
                    if not pasta_dados:
                        return self._resp(503, {"erro": "ponte sem pasta de dados"})
                    d = valida_equipes(corpo)
                    with trava:
                        gravar_equipes(Path(pasta_dados), d)
                    acao, r, corpo = "equipes", {"success": True, "equipes": len(d["equipes"])}, d
                elif metodo == "PUT" and (m := re.fullmatch(r"/processos/(\d+)/etapa", caminho)):
                    acao, r = "mover", b.update_lawsuit(int(m.group(1)), **filtra("etapa", corpo))
                    corpo = dict(corpo, lawsuit_id=int(m.group(1)))
                else:
                    return self._resp(404, {"erro": "rota não existe"})
            except ValueError as e:
                return self._resp(400, {"erro": str(e)})
            except AdvboxError as e:
                registra(usuario, caminho, corpo, {"erro": str(e)})
                return self._resp(502, {"erro": str(e)})
            registra(usuario, acao, corpo, r)
            self._resp(200, {"ok": True, "advbox": r})

        def do_POST(self):
            self._grava("POST")

        def do_PUT(self):
            self._grava("PUT")

    return ThreadingHTTPServer((host, porta), H)


def escrever_config_tela(pasta_dados: Path, url: str, chave: str):
    """dados/ponte.js: a tela descobre sozinha onde está a ponte."""
    pasta_dados.mkdir(parents=True, exist_ok=True)
    (pasta_dados / "ponte.js").write_text(
        "window.PK_PONTE=" + json.dumps({"url": url, "chave": chave}) + ";", encoding="utf-8")
