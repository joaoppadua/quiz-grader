"""Servidor local da página de revisão (stdlib apenas, preso a 127.0.0.1).

O professor decide as respostas em que os modelos divergem e a amostra de auditoria;
cada decisão é gravada no state.json na hora. O estado é relido do disco a cada
requisição (um único usuário: simples e sempre consistente).
"""
from __future__ import annotations

import json
import math
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional

import final_docs
from runstate import compute_agreement, load_state, refresh_review_items_persisted, set_ruling

PAGE = Path(__file__).resolve().parent / "review_page.html"
HOST = "127.0.0.1"
REQUIRED_REASONS = ("gap", "outlier", "model_error", "pendente")
REASON_LABELS = {
    "gap": "divergência",
    "outlier": "discrepância extrema",
    "model_error": "erro do modelo",
    "audit": "auditoria aleatória",
    "pendente": "correção pendente",
}


def parse_points(raw: str) -> float:
    """Nota digitada pelo professor: aceita vírgula ou ponto decimal."""
    text = str(raw).strip().replace(",", ".")
    if not text:
        raise ValueError("Informe a nota.")
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"Nota inválida: {str(raw).strip()!r} (use um número, ex.: 7,5).") from None
    if not math.isfinite(value):
        raise ValueError(f"Nota inválida: {str(raw).strip()!r}.")
    return value


def _short(model: str) -> str:
    return model.split("/", 1)[-1]


def _model_entry(state: dict, sid: str, model: str, q: int) -> dict:
    g = state["gradings"].get(sid, {}).get(model)
    if g is None:
        return {"points": None, "observation": "", "error": "correção não realizada"}
    qe = g["questions"].get(str(q)) or {}
    return {
        "points": qe.get("points"),
        "observation": qe.get("observation") or "",
        "error": qe.get("error") or g.get("error") or "",
    }


def _review_items(state: dict) -> List[dict]:
    """Itens selecionados + respostas sem a correção de algum modelo (pendentes)."""
    items = [dict(i) for i in state["review_items"]]
    seen = {(i["student"], i["q"]) for i in items}
    for s in state["students"]:
        for q in state["questions"]:
            if (s["id"], q["n"]) in seen:
                continue
            if any(_model_entry(state, s["id"], m, q["n"])["points"] is None for m in state["models"]):
                items.append({"student": s["id"], "q": q["n"], "reason": "pendente"})
    items.sort(key=lambda i: (i["q"], i["student"]))
    return items


def build_review_view(state: dict) -> dict:
    """Tudo o que a página precisa — sem nome, e-mail ou matrícula (alunos só por id)."""
    models = state["models"]
    answers = {s["id"]: s["answers"] for s in state["students"]}
    q_index = {q["n"]: i for i, q in enumerate(state["questions"])}
    items = _review_items(state)

    by_q = {q["n"]: [] for q in state["questions"]}
    decided = required = 0
    for it in items:
        sid, n = it["student"], it["q"]
        a = _model_entry(state, sid, models[0], n)
        b = _model_entry(state, sid, models[1], n)
        pts = [a["points"], b["points"]]
        ruling = state["rulings"].get(f"{sid}:{n}")
        is_required = it["reason"] in REQUIRED_REASONS
        if is_required:
            required += 1
            decided += ruling is not None
        ans = answers.get(sid, [])
        idx = q_index[n]
        by_q[n].append({
            "student": sid,
            "q": n,
            "reason": it["reason"],
            "label": REASON_LABELS.get(it["reason"], it["reason"]),
            "required": is_required,
            "answer": ans[idx] if idx < len(ans) else "",
            "a": a,
            "b": b,
            "mean": None if None in pts else sum(pts) / 2,
            "ruling": None if ruling is None else {"points": ruling["points"], "note": ruling.get("note", "")},
        })

    stats = compute_agreement(state)
    agreement = []
    for q in state["questions"]:
        s = stats[q["n"]]
        agreement.append({
            "q": q["n"],
            "n": s.n,
            "icc": s.icc,
            "mean_abs_gap_pct": s.mean_abs_gap_pct,
            "bias": s.bias,
            "flagged": s.flagged,
            "items": len(by_q[q["n"]]),
        })

    return {
        "quiz": state["quiz"],
        "students": len(state["students"]),
        "models": [{"name": m, "short": _short(m)} for m in models],
        "thresholds": dict(state["thresholds"]),
        "progress": {"decided": decided, "required": required},
        "agreement": agreement,
        "questions": [
            {
                "n": q["n"],
                "text": q["text"],
                "model_answer": q["model_answer"],
                "max_points": q["max_points"],
                "items": by_q[q["n"]],
            }
            for q in state["questions"]
        ],
        "finalized": bool(state.get("finalized_at")),
    }


class _Handler(BaseHTTPRequestHandler):
    server: "_ReviewServer"

    def log_message(self, format, *args):  # noqa: A002 — silencia o log por requisição
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _state(self) -> Optional[dict]:
        """Estado do disco, com a lista de revisão atualizada (chamar com o lock)."""
        state = load_state(self.server.run_dir)
        if state is None:
            self._json(404, {"erro": f"Nenhuma rodada encontrada em {self.server.run_dir}."})
            return None
        refresh_review_items_persisted(self.server.run_dir, state)
        return state

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/view":
            with self.server.lock:
                state = self._state()
            if state is not None:
                self._json(200, build_review_view(state))
        else:
            self._json(404, {"erro": "Página não encontrada."})

    def do_POST(self) -> None:  # noqa: N802
        # Outra página aberta no navegador não pode alterar notas (porta local adivinhável).
        origin = self.headers.get("Origin")
        if origin and origin not in self.server.origins:
            self._json(403, {"erro": "Origem não permitida."})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0:
                raise ValueError
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self._json(400, {"erro": "Requisição inválida (JSON esperado)."})
            return
        path = self.path.split("?", 1)[0]
        with self.server.lock:
            if path == "/api/ruling":
                self._ruling(body)
            elif path == "/api/finalize":
                self._finalize()
            else:
                self._json(404, {"erro": "Página não encontrada."})

    def _ruling(self, body: dict) -> None:
        state = self._state()
        if state is None:
            return
        try:
            sid = str(body.get("student", ""))
            q = body.get("q")
            if isinstance(q, bool) or not isinstance(q, int):
                raise ValueError(f"Questão inválida: {q!r}")
            raw = body.get("points")
            if raw is None:
                points = None
            elif isinstance(raw, bool):
                raise ValueError(f"Nota inválida: {raw!r}.")
            elif isinstance(raw, (int, float)):
                points = parse_points(repr(raw))
            else:
                points = parse_points(raw)
            note = str(body.get("note") or "").strip()
            set_ruling(self.server.run_dir, state, sid, q, points, note)
        except ValueError as e:
            self._json(400, {"erro": str(e)})
            return
        self._json(200, build_review_view(state))

    def _finalize(self) -> None:
        if self._state() is None:
            return
        try:
            paths = final_docs.finalize(self.server.run_dir)
        except final_docs.NotReady as e:
            pendentes = [
                {"student": i["student"], "q": i["q"], "reason": i["reason"],
                 "label": REASON_LABELS.get(i["reason"], i["reason"])}
                for i in e.items
            ]
            self._json(409, {"erro": f"Ainda há {len(pendentes)} item(ns) sem decisão.",
                             "pendentes": pendentes})
            return
        self._json(200, {"arquivos": [str(p) for p in paths]})


class _ReviewServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, run_dir: Path, port: int):
        super().__init__((HOST, port), _Handler)
        self.run_dir = Path(run_dir)
        self.lock = threading.Lock()
        port = self.server_address[1]
        self.origins = {f"http://{HOST}:{port}", f"http://localhost:{port}"}


def make_server(run_dir: Path, port: int = 0) -> ThreadingHTTPServer:
    return _ReviewServer(run_dir, port)


def serve(run_dir: Path, open_browser: bool = True) -> None:
    srv = make_server(run_dir)
    url = f"http://{HOST}:{srv.server_address[1]}/"
    print(f"Página de revisão: {url}", flush=True)
    print("Deixe este terminal aberto; Ctrl-C encerra o servidor.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")
    finally:
        srv.server_close()
