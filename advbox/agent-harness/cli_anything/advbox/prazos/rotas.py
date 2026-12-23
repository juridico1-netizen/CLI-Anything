"""Rotas /prazos/... da ponte. Só entra quem tem sessão e está liberado para conferir prazos."""
from __future__ import annotations

from pathlib import Path

from . import motor as M
from .fila import Fila, Repetida


class Rotas:
    def __init__(self, backend, pasta_dados: Path, arq: Path, sess, registra):
        self.b, self.pasta, self.sess, self.registra = backend, Path(pasta_dados), sess, registra
        self.fila = Fila(arq)
        self._cad = (None, None)

    def cadastro(self):
        arq = self.pasta / "espelho.js"
        m = arq.stat().st_mtime
        if self._cad[0] != m:
            self._cad = (m, M.Cadastro(M.le_espelho(arq)))
        return self._cad[1]

    def pode(self, s: dict) -> bool:
        return self.sess.diretoria(s) or s["login"] in (self.fila.config("conferentes") or [])

    def atende(self, metodo: str, caminho: str, corpo: dict, s: dict) -> tuple[int, dict]:
        from ..utils.advbox_backend import AdvboxError
        if not self.pode(s):
            return 403, {"erro": "seu login não está liberado para conferir prazos"}
        quem = f"{s['nome']} ({s['login']})"
        try:
            if metodo == "GET" and caminho == "/prazos/lista":
                cad = self.cadastro()
                grupos = self.fila.lista(cad=cad)
                for g in grupos:
                    ids = {p["lawsuits_id"] for p in g["propostas"] if p["lawsuits_id"]}
                    g["processos"] = [resumo(p) for p in ([cad.processos[i] for i in ids if i in cad.processos]
                                                          or cad.acha(g["intimacao"].get("processo")))]
                    for p in g["propostas"]:
                        e = cad.etapas.get(p.get("mover_para")) or {}
                        p["mover_nome"] = e.get("stage")
                return 200, {"ok": True, "grupos": grupos, "novas": len(self.fila.novas(1000)),
                             "usuarios": [{"id": k, "nome": v} for k, v in cad.usuarios.items()]}
            if metodo != "POST":
                return 404, {"erro": "rota não existe"}
            if caminho == "/prazos/vincular":
                i = self.fila.intimacao(corpo.get("intimacao", ""))
                cad, lid = self.cadastro(), int(corpo.get("lawsuits_id") or 0)
                if lid not in cad.processos:
                    raise ValueError("código de processo não encontrado no espelho do ADVBOX")
                self.fila.triar(i["id"], i["triagem"], cad, M.carrega_regras(), processo_id=lid)
                return 200, {"ok": True}
            pid = int(corpo.get("id") or 0)
            if caminho == "/prazos/vencimento":
                return 200, {"ok": True, "vencimento": self.fila.vencimento_para(pid, corpo.get("fatal", ""))}
            if caminho == "/prazos/descartar":
                self.fila.descarta(pid, corpo.get("motivo", ""), quem)
                return 200, {"ok": True}
            if caminho == "/prazos/conferido":
                self.fila.resolve_conferir(pid, bool(corpo.get("gravou")), quem)
                return 200, {"ok": True}
            if caminho == "/prazos/lancar":
                if not s.get("advId"):
                    raise ValueError("este login não está ligado a um usuário do ADVBOX: entre com o seu")
                r = self.fila.lanca(pid, corpo.get("mudancas") or {}, self.b, self.cadastro(), quem, s["advId"],
                                    bool(corpo.get("mover")), bool(corpo.get("repetida_ok")))
                self.registra(quem, "prazo", {"proposta": pid, **(corpo.get("mudancas") or {})}, r)
                return 200, {"ok": True, **r}
        except Repetida as e:
            return 409, {"erro": str(e), "repetida": True}
        except AdvboxError as e:
            self.registra(quem, caminho, corpo, {"erro": str(e)})
            return 502, {"erro": str(e)}
        except (ValueError, TypeError) as e:
            return 400, {"erro": str(e)}
        except OSError:
            return 503, {"erro": "não consegui ler o espelho do ADVBOX (a pasta do sistema está acessível?)"}
        return 404, {"erro": "rota não existe"}


def resumo(p: dict) -> dict:
    return {"id": p["id"], "numero": p.get("process_number"), "tipo": p.get("type"), "grupo": p.get("group"),
            "fase": p.get("step"), "etapa": p.get("stage"), "responsavel": p.get("responsible"),
            "clientes": [c.get("name") for c in p.get("customers") or [] if c.get("name")]}
