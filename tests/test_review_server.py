"""Testes do servidor da página de revisão."""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import grade  # noqa: E402
import review_server  # noqa: E402
import runstate  # noqa: E402
from grade import Grading, QResult  # noqa: E402

M_A, M_B = "gemini/gemini-4-carbon", "openai/gpt-6.2-astra"
THRESHOLDS = {"icc": 0.75, "min_gap_flag": 0.05, "gap": 0.15, "outlier": 0.40, "audit_per_question": 1}

STUDENTS = [
    ("S01", "Mariana Albuquerque Teixeira", "mariana.teixeira@alunos.uff.br", "2023104587"),
    ("S02", "Rodrigo Nogueira Bastos", "rodrigo.bastos@alunos.uff.br", "2023109921"),
    ("S03", "Camila Fernandes Rocha", "camila.rocha@alunos.uff.br", "2023117364"),
    ("S04", "Thiago Moreira Lima", "thiago.lima@alunos.uff.br", "2023120558"),
    ("S05", "Beatriz Cavalcanti Duarte", "beatriz.duarte@alunos.uff.br", "2023131842"),
    ("S06", "Lucas Pereira Antunes", "lucas.antunes@alunos.uff.br", "2023146630"),
]
# Notas (Q1, Q2) por aluno: modelo A, modelo B. S06 só tem o modelo A (correção pendente).
SCORES = {
    "S01": ((5, 4), (1, 4)),
    "S02": ((4, 3), (4, 3)),
    "S03": ((0, 2), (4, 2)),
    "S04": ((3, 5), (3, 5)),
    "S05": ((2, 1), (2, 1)),
}


def _grading(sid, p1, p2):
    qs = [QResult(1, p1, 5.0, f"obs q1 {sid}"), QResult(2, p2, 5.0, f"obs q2 {sid}")]
    return Grading(sid, qs, "ok", p1 + p2, 10.0)


def make_state():
    key = SimpleNamespace(
        quiz="Processo Penal 2",
        scale=10.0,
        questions=[
            SimpleNamespace(n=1, text="Enunciado 1", model_answer="Resposta-modelo 1", max_points=5.0),
            SimpleNamespace(n=2, text="Enunciado 2", model_answer="Resposta-modelo 2", max_points=5.0),
        ],
    )
    students = [
        {"id": sid, "name": name, "email": email, "matricula": mat,
         "answers": [f"Resposta de {sid} à Q1\nsegunda linha", f"Resposta de {sid} à Q2"]}
        for sid, name, email, mat in STUDENTS
    ]
    state = runstate.new_state(key, students, [M_A, M_B], dict(THRESHOLDS), "kh", "abcdef0123")
    for sid, (a, b) in SCORES.items():
        runstate.record_grading(state, sid, M_A, _grading(sid, *a))
        runstate.record_grading(state, sid, M_B, _grading(sid, *b))
    runstate.record_grading(state, "S06", M_A, _grading("S06", 3, 3))
    runstate.refresh_review_items(state)
    return state


@pytest.fixture
def run_dir(tmp_path):
    runstate.save_state(tmp_path, make_state())
    return tmp_path


@pytest.fixture
def server(run_dir):
    srv = review_server.make_server(run_dir, 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _url(srv, path):
    return f"http://127.0.0.1:{srv.server_address[1]}{path}"


def _get(srv, path):
    with urllib.request.urlopen(_url(srv, path)) as r:
        return r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8")


def _post(srv, path, payload=None):
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        _url(srv, path), data=data, method="POST", headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _required(view):
    return [i for qv in view["questions"] for i in qv["items"] if i["required"]]


def test_view_contains_no_identity(run_dir, server):
    view = review_server.build_review_view(runstate.load_state(run_dir))
    _, _, body = _get(server, "/api/view")
    for text in (json.dumps(view, ensure_ascii=False), body):
        for _sid, name, email, mat in STUDENTS:
            assert name not in text
            assert email not in text
            assert mat not in text
            assert name.split()[0] not in text
    assert "S01" in json.dumps(view)


def test_view_shape_and_pending_items(run_dir):
    view = review_server.build_review_view(runstate.load_state(run_dir))
    assert view["quiz"] == "Processo Penal 2"
    assert [m["short"] for m in view["models"]] == ["gemini-4-carbon", "gpt-6.2-astra"]
    assert [r["q"] for r in view["agreement"]] == [1, 2]
    assert view["finalized"] is False
    items = {(i["student"], i["q"]): i for qv in view["questions"] for i in qv["items"]}
    # S06 não tem a correção do modelo B: aparece como pendente obrigatória, sem média.
    assert items[("S06", 1)]["reason"] == "pendente"
    assert items[("S06", 1)]["required"] and items[("S06", 1)]["mean"] is None
    assert items[("S06", 1)]["b"]["points"] is None
    gap = items[("S01", 1)]
    assert gap["reason"] in ("gap", "outlier") and gap["required"]
    assert gap["a"]["points"] == 5 and gap["b"]["points"] == 1 and gap["mean"] == 3
    assert gap["answer"] == "Resposta de S01 à Q1\nsegunda linha"
    assert gap["ruling"] is None
    required = _required(view)
    assert view["progress"] == {"decided": 0, "required": len(required)}
    assert any(i["reason"] == "audit" and not i["required"] for i in items.values())


def test_get_page_html(server):
    status, ctype, body = _get(server, "/")
    assert status == 200 and ctype.startswith("text/html")
    assert "Finalizar" in body


def test_parse_points_comma_and_range(run_dir, server):
    assert review_server.parse_points("7,5") == 7.5
    assert review_server.parse_points("7.5") == 7.5
    assert review_server.parse_points(" 8 ") == 8.0
    for bad in ("", "  ", "abc", "nan", "inf", "-inf", "7,5,1"):
        with pytest.raises(ValueError):
            review_server.parse_points(bad)
    before = runstate.load_state(run_dir)
    for pts in ("-1", "6", 6, "abc", float("nan")):
        status, body = _post(server, "/api/ruling", {"student": "S01", "q": 1, "points": pts, "note": ""})
        assert status == 400 and body["erro"]
    status, body = _post(server, "/api/ruling", {"student": "S99", "q": 1, "points": "1"})
    assert status == 400 and body["erro"]
    assert runstate.load_state(run_dir) == before


def test_post_ruling_persists_and_updates_progress(run_dir, server):
    status, view = _post(
        server, "/api/ruling", {"student": "S01", "q": 1, "points": "2,5", "note": "faltou X"}
    )
    assert status == 200
    assert view["progress"]["decided"] == 1
    item = next(i for i in _required(view) if (i["student"], i["q"]) == ("S01", 1))
    assert item["ruling"] == {"points": 2.5, "note": "faltou X"}
    saved = runstate.load_state(run_dir)["rulings"]["S01:1"]
    assert saved["points"] == 2.5 and saved["note"] == "faltou X"
    # Recarregar a página mostra a decisão.
    _, _, body = _get(server, "/api/view")
    assert json.loads(body)["progress"]["decided"] == 1
    # points null remove a decisão.
    status, view = _post(server, "/api/ruling", {"student": "S01", "q": 1, "points": None})
    assert status == 200 and view["progress"]["decided"] == 0
    assert "S01:1" not in runstate.load_state(run_dir)["rulings"]


def test_finalize_409_then_200(run_dir, server):
    status, body = _post(server, "/api/finalize")
    assert status == 409 and body["erro"]
    _, _, raw = _get(server, "/api/view")
    required = _required(json.loads(raw))
    assert {(p["student"], p["q"]) for p in body["pendentes"]} == {
        (i["student"], i["q"]) for i in required
    }
    for i in required:
        status, view = _post(server, "/api/ruling", {"student": i["student"], "q": i["q"], "points": 3})
        assert status == 200
    assert view["progress"]["decided"] == view["progress"]["required"]
    status, body = _post(server, "/api/finalize")
    assert status == 200
    assert sorted(Path(p).name for p in body["arquivos"]) == ["notas-finais.md", "relatorio-final.md"]
    assert all(Path(p).exists() for p in body["arquivos"])
    _, _, raw = _get(server, "/api/view")
    assert json.loads(raw)["finalized"] is True
    # Alterar uma decisão depois de finalizar apaga os documentos.
    i = required[0]
    status, view = _post(server, "/api/ruling", {"student": i["student"], "q": i["q"], "points": 4})
    assert status == 200 and view["finalized"] is False
    assert not (run_dir / "notas-finais.md").exists()


def test_two_servers_get_distinct_ports(run_dir):
    a = review_server.make_server(run_dir, 0)
    b = review_server.make_server(run_dir, 0)
    try:
        assert a.server_address[1] != b.server_address[1]
    finally:
        a.server_close()
        b.server_close()


def test_bound_to_localhost(server):
    assert server.server_address[0] == "127.0.0.1"


def test_cmd_review_without_state(tmp_path, capsys):
    assert grade.main(["review", str(tmp_path), "--no-browser"]) == 1
    assert f"Nenhuma rodada encontrada em {tmp_path}" in capsys.readouterr().err


def test_post_from_other_origin_rejected(run_dir, server):
    before = runstate.load_state(run_dir)
    req = urllib.request.Request(
        _url(server, "/api/ruling"), method="POST",
        data=json.dumps({"student": "S01", "q": 1, "points": 1}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 403
    assert runstate.load_state(run_dir) == before


def test_negative_content_length_rejected(run_dir, server):
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("POST", "/api/ruling")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", "-1")
    conn.endheaders()
    resp = conn.getresponse()
    assert resp.status == 400 and json.loads(resp.read().decode("utf-8"))["erro"]
    conn.close()


def test_view_refreshes_stale_review_items(run_dir, server):
    state = runstate.load_state(run_dir)
    expected = list(state["review_items"])
    assert expected
    state["review_items"] = []
    runstate.save_state(run_dir, state)
    status, _, body = _get(server, "/api/view")
    assert status == 200
    assert _required(json.loads(body))
    assert runstate.load_state(run_dir)["review_items"] == expected


def test_view_mean_is_exact_decimal(run_dir):
    state = runstate.load_state(run_dir)
    for m, p in ((M_A, 0.7), (M_B, 0.2)):
        runstate.record_grading(state, "S02", m, _grading("S02", p, 3))
    state["review_items"] = [{"student": "S02", "q": 1, "reason": "audit"}]
    view = review_server.build_review_view(state)
    item = [i for qv in view["questions"] for i in qv["items"]][0]
    assert item["mean"] == 0.45


def test_ruling_waits_for_state_lock(run_dir, server):
    """Enquanto outro processo (ex.: `run`) segura o lock do estado, a decisão espera."""
    result = {}
    with runstate.state_lock(run_dir):
        t = threading.Thread(target=lambda: result.update(
            r=_post(server, "/api/ruling", {"student": "S01", "q": 1, "points": 2})))
        t.start()
        t.join(0.5)
        assert t.is_alive() and "r" not in result
    t.join(5)
    assert result["r"][0] == 200
    assert runstate.load_state(run_dir)["rulings"]["S01:1"]["points"] == 2.0
