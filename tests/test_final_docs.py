"""Testes das notas finais e dos documentos finais."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import final_docs  # noqa: E402
import runstate  # noqa: E402
from grade import Grading, QResult  # noqa: E402

M_A, M_B = "model-a", "model-b"
THRESHOLDS = {"icc": 0.75, "min_gap_flag": 0.05, "gap": 0.15, "outlier": 0.40, "audit_per_question": 0}


def make_state(scale=10.0):
    key = SimpleNamespace(
        quiz="Prova",
        scale=scale,
        questions=[
            SimpleNamespace(n=1, text="q1", model_answer="r1", max_points=5.0),
            SimpleNamespace(n=2, text="q2", model_answer="r2", max_points=5.0),
        ],
    )
    students = [
        {"id": "S01", "name": "Ana", "email": "a@x", "matricula": "1", "answers": ["x", "y"]},
        {"id": "S02", "name": "Bia", "email": "b@x", "matricula": "2", "answers": ["x", "y"]},
        {"id": "S03", "name": "Caio", "email": "c@x", "matricula": "3", "answers": ["x", "y"]},
    ]
    return runstate.new_state(key, students, [M_A, M_B], dict(THRESHOLDS), "kh", "abcdef0123")


def grading(sid, p1, p2):
    return Grading(sid, [QResult(1, p1, 5.0, "o1"), QResult(2, p2, 5.0, "o2")], "ok", p1 + p2, 10.0, None)


def fill(state, rows):
    for sid, (a, b) in rows.items():
        runstate.record_grading(state, sid, M_A, grading(sid, *a))
        runstate.record_grading(state, sid, M_B, grading(sid, *b))
    runstate.refresh_review_items(state)


def divergent_state():
    state = make_state()
    # S01 q2 diverge muito (0 x 5); demais concordam
    fill(state, {"S01": ((4, 0), (4, 5)), "S02": ((3, 4), (3, 4)), "S03": ((5, 5), (5, 5))})
    return state


def test_final_points_mean_and_ruling(tmp_path):
    state = make_state()
    runstate.record_grading(state, "S01", M_A, grading("S01", 2, 3))
    runstate.record_grading(state, "S01", M_B, grading("S01", 3, 3))
    assert final_docs.final_points(state, "S01", 1) == (2.5, "média")
    runstate.record_grading(state, "S02", M_A, grading("S02", 1, 1))
    assert final_docs.final_points(state, "S02", 1) == (None, "pendente")
    runstate.set_ruling(tmp_path, state, "S01", 1, 1.5)
    assert final_docs.final_points(state, "S01", 1) == (1.5, "professor")


def test_final_total_rounds_once_half_up():
    state = make_state()
    runstate.record_grading(state, "S01", M_A, grading("S01", 3.25, 4.25))
    runstate.record_grading(state, "S01", M_B, grading("S01", 3.0, 4.0))
    # médias 3.125 + 4.125 = 7.25 -> 7.3
    assert final_docs.final_total(state, "S01") == 7.3


def test_final_total_capped_at_scale():
    state = make_state(scale=7.0)
    fill(state, {"S01": ((5, 5), (5, 5))})
    assert final_docs.final_total(state, "S01") == 7.0


def test_agent_table_has_names_and_one_decimal_total(tmp_path):
    state = divergent_state()
    runstate.set_ruling(tmp_path, state, "S01", 2, 4.5, "ok")
    out = final_docs.render_agent_table(state)
    assert "| id | nome | email | matrícula | Q1 | Q2 | total | revisadas |" in out
    row = [l for l in out.splitlines() if l.startswith("| S01 ")][0]
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells == ["S01", "Ana", "a@x", "1", "4", "4.5", "8.5", "Q2"]
    row2 = [l for l in out.splitlines() if l.startswith("| S03 ")][0]
    assert "| 10.0 |" in row2 and row2.rstrip().endswith("|  |")


def test_report_marks_professor_cells(tmp_path):
    state = divergent_state()
    runstate.set_ruling(tmp_path, state, "S01", 2, 4.5, "nota do prof")
    out = final_docs.render_final_report(state)
    assert "Ana" in out and "4.5*" in out and "nota do prof" in out
    assert "model-a" in out and "ICC" in out


def test_finalize_refuses_when_required_undecided(tmp_path):
    state = divergent_state()
    runstate.save_state(tmp_path, state)
    with pytest.raises(final_docs.NotReady) as ei:
        final_docs.finalize(tmp_path)
    assert ei.value.items
    assert not (tmp_path / "relatorio-final.md").exists()
    assert not (tmp_path / "notas-finais.md").exists()


def test_finalize_writes_both_files(tmp_path):
    state = divergent_state()
    runstate.save_state(tmp_path, state)
    for i in state["review_items"]:
        runstate.set_ruling(tmp_path, state, i["student"], i["q"], 2.5)
    report, table = final_docs.finalize(tmp_path)
    assert report.name == "relatorio-final.md" and report.exists()
    assert table.name == "notas-finais.md" and table.exists()
    assert runstate.load_state(tmp_path)["finalized_at"]


def test_finalize_refuses_when_a_grading_is_missing(tmp_path):
    state = make_state()
    fill(state, {"S01": ((4, 4), (4, 4)), "S02": ((3, 3), (3, 3))})
    runstate.record_grading(state, "S03", M_A, grading("S03", 5, 5))
    runstate.save_state(tmp_path, state)
    with pytest.raises(final_docs.NotReady) as ei:
        final_docs.finalize(tmp_path)
    assert {"student": "S03", "q": 1, "reason": "pendente"} in ei.value.items
    assert not (tmp_path / "relatorio-final.md").exists()
    assert not (tmp_path / "notas-finais.md").exists()


def _state_with_finals(finals, scale=10.0):
    """Estado de um aluno em que ambos os modelos dão `finals` (média = o próprio valor)."""
    key = SimpleNamespace(
        quiz="Prova",
        scale=scale,
        questions=[SimpleNamespace(n=i, text=f"q{i}", model_answer="r", max_points=5.0)
                   for i in range(1, len(finals) + 1)],
    )
    students = [{"id": "S01", "name": "Ana", "email": "a@x", "matricula": "1",
                 "answers": ["x"] * len(finals)}]
    state = runstate.new_state(key, students, [M_A, M_B], dict(THRESHOLDS), "kh", "abcdef0123")
    qs = [QResult(i, p, 5.0, "o") for i, p in enumerate(finals, start=1)]
    for m in (M_A, M_B):
        runstate.record_grading(state, "S01", m, Grading("S01", qs, "ok", sum(finals), scale, None))
    return state


@pytest.mark.parametrize("finals,expected", [
    ([1.25, 0.8, 1.3, 1.1], 4.5),  # soma em float: 4.449999999999999
    ([0.05, 2.3], 2.4),            # soma em float: 2.3499999999999996
])
def test_final_total_exact_decimal_sum(finals, expected):
    assert final_docs.final_total(_state_with_finals(finals), "S01") == expected


def test_finalize_refreshes_stale_review_items(tmp_path):
    state = divergent_state()
    expected = list(state["review_items"])
    assert any(i["reason"] == "gap" or i["reason"] == "outlier" for i in expected)
    state["review_items"] = []  # rodada interrompida antes de atualizar a lista
    runstate.save_state(tmp_path, state)
    with pytest.raises(final_docs.NotReady):
        final_docs.finalize(tmp_path)
    assert runstate.load_state(tmp_path)["review_items"] == expected
    assert not (tmp_path / "notas-finais.md").exists()


def test_agent_table_header_has_generation_time_and_run_dir(tmp_path):
    state = divergent_state()
    out = final_docs.render_agent_table(state, run_dir=tmp_path / "rodada", generated="2026-12-07T10:30:00")
    head = out.split("| id |")[0]
    assert "2026-12-07T10:30:00" in head
    assert str(tmp_path / "rodada") in head


def test_finalize_agent_table_records_run_dir(tmp_path):
    state = divergent_state()
    runstate.save_state(tmp_path, state)
    for i in state["review_items"]:
        runstate.set_ruling(tmp_path, state, i["student"], i["q"], 2.5)
    _, table = final_docs.finalize(tmp_path)
    head = table.read_text(encoding="utf-8").split("| id |")[0]
    assert str(tmp_path) in head
    assert runstate.load_state(tmp_path)["finalized_at"] in head


def test_reason_labels_shared_with_review_page_and_cli():
    import grade
    import review_server
    expected = {
        "gap": "divergência",
        "outlier": "discrepância extrema",
        "model_error": "erro do modelo",
        "audit": "auditoria aleatória",
        "pendente": "correção pendente",
    }
    assert runstate.REASON_LABELS == expected
    assert final_docs.REASON_LABELS is runstate.REASON_LABELS
    assert review_server.REASON_LABELS is runstate.REASON_LABELS
    assert grade.REASON_LABELS is runstate.REASON_LABELS


def test_final_report_uses_page_labels(tmp_path):
    state = make_state()
    # S01 Q1: só um modelo pontuou (erro do modelo); S02 Q1: divergência; demais: auditoria
    runstate.record_grading(state, "S01", M_A, grading("S01", 4, 4))
    g = grading("S01", 4, 4)
    g.questions[0].error = "ilegível"
    runstate.record_grading(state, "S01", M_B, g)
    fill(state, {"S02": ((5, 4), (0, 4)), "S03": ((3, 3), (3, 3))})
    state["thresholds"]["audit_per_question"] = 1
    runstate.refresh_review_items(state)
    out = final_docs.render_final_report(state)
    reasons = {i["reason"] for i in state["review_items"]}
    assert {"model_error", "gap", "audit"} <= reasons
    for reason in reasons:
        assert f"### {runstate.REASON_LABELS[reason]}" in out
    assert "### erro do modelo" in out and "### auditoria aleatória" in out


def test_model_mean_is_exact_decimal():
    # (0.7 + 0.2) / 2 em float = 0.44999999999999996, que arredondaria para 0,4
    state = make_state()
    runstate.record_grading(state, "S01", M_A, grading("S01", 0.7, 0))
    runstate.record_grading(state, "S01", M_B, grading("S01", 0.2, 0))
    assert final_docs.final_points(state, "S01", 1) == (0.45, "média")
    assert final_docs.final_total(state, "S01") == 0.5
