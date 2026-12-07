"""Testes do arquivo de estado da rodada."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import runstate  # noqa: E402
from grade import Grading, QResult  # noqa: E402

M_A, M_B = "model-a", "model-b"
THRESHOLDS = {"icc": 0.75, "min_gap_flag": 0.05, "gap": 0.15, "outlier": 0.40, "audit_per_question": 2}


def make_state():
    key = SimpleNamespace(
        quiz="Prova",
        scale=10.0,
        questions=[
            SimpleNamespace(n=1, text="q1", model_answer="r1", max_points=5.0),
            SimpleNamespace(n=2, text="q2", model_answer="r2", max_points=5.0),
        ],
    )
    students = [
        {"id": "S01", "name": "Ana", "email": "a@x", "matricula": "1", "answers": ["x", "y"]},
        {"id": "S02", "name": "Bia", "email": "b@x", "matricula": "2", "answers": ["x", "y"]},
    ]
    return runstate.new_state(key, students, [M_A, M_B], dict(THRESHOLDS), "kh", "abcdef0123")


def grading(sid, p1, p2, error=None):
    qs = [QResult(1, p1, 5.0, "o1"), QResult(2, p2, 5.0, "o2")]
    return Grading(sid, qs, "ok", p1 + p2, 10.0, error)


def test_save_load_roundtrip_atomic(tmp_path):
    state = make_state()
    runstate.save_state(tmp_path, state)
    assert runstate.load_state(tmp_path) == state
    assert not (tmp_path / "state.json.tmp").exists()
    assert runstate.load_state(tmp_path / "nada") is None
    assert state["seed"] == int("abcdef01", 16)


def test_record_grading_error_points_none():
    state = make_state()
    g = grading("S01", 3, 4)
    g.questions[1].error = "ilegível"
    runstate.record_grading(state, "S01", M_A, g)
    qs = state["gradings"]["S01"][M_A]["questions"]
    assert qs["1"]["points"] == 3 and qs["2"]["points"] is None and qs["2"]["error"] == "ilegível"
    runstate.record_grading(state, "S01", M_B, grading("S01", 3, 4, error="timeout"))
    assert state["gradings"]["S01"][M_B]["questions"]["1"]["points"] is None


def test_pending_gradings_resume():
    state = make_state()
    runstate.record_grading(state, "S01", M_A, grading("S01", 3, 4))
    runstate.record_grading(state, "S01", M_B, grading("S01", 3, 4))
    runstate.record_grading(state, "S02", M_B, grading("S02", 0, 0, error="falha"))
    assert runstate.pending_gradings(state) == [("S02", M_A), ("S02", M_B)]


def test_scores_table_and_agreement():
    state = make_state()
    runstate.record_grading(state, "S01", M_A, grading("S01", 3, 4))
    runstate.record_grading(state, "S01", M_B, grading("S01", 2, 4))
    runstate.record_grading(state, "S02", M_A, grading("S02", 1, 1))
    assert runstate.scores_table(state) == {"S01": {1: (3, 2), 2: (4, 4)}}
    stats = runstate.compute_agreement(state)
    assert stats[1].n == 1


def test_set_ruling_validates_range(tmp_path):
    state = make_state()
    with pytest.raises(ValueError):
        runstate.set_ruling(tmp_path, state, "S01", 1, 5.5)
    with pytest.raises(ValueError):
        runstate.set_ruling(tmp_path, state, "S01", 1, -1)
    with pytest.raises(ValueError):
        runstate.set_ruling(tmp_path, state, "S99", 1, 1)
    with pytest.raises(ValueError):
        runstate.set_ruling(tmp_path, state, "S01", 9, 1)
    runstate.set_ruling(tmp_path, state, "S01", 1, 5.0, "ok")
    assert state["rulings"]["S01:1"]["points"] == 5.0
    assert runstate.load_state(tmp_path)["rulings"]["S01:1"]["note"] == "ok"
    runstate.set_ruling(tmp_path, state, "S01", 1, None)
    assert "S01:1" not in state["rulings"]


def test_set_ruling_range_message_uses_decimal_comma(tmp_path):
    state = make_state()
    state["questions"][0]["max_points"] = 3.0
    with pytest.raises(ValueError) as ei:
        runstate.set_ruling(tmp_path, state, "S01", 1, 7.5)
    assert str(ei.value) == "Nota 7,5 fora do intervalo 0 a 3 na questão 1."
    state["questions"][0]["max_points"] = 2.5
    with pytest.raises(ValueError) as ei:
        runstate.set_ruling(tmp_path, state, "S01", 1, -0.25)
    assert str(ei.value) == "Nota -0,25 fora do intervalo 0 a 2,5 na questão 1."


def test_set_ruling_after_finalize_deletes_final_files(tmp_path):
    state = make_state()
    (tmp_path / "relatorio-final.md").write_text("x")
    (tmp_path / "notas-finais.md").write_text("y")
    state["finalized_at"] = "2026-01-01T00:00:00"
    runstate.set_ruling(tmp_path, state, "S01", 1, 2.0)
    assert not (tmp_path / "relatorio-final.md").exists()
    assert not (tmp_path / "notas-finais.md").exists()
    assert state["finalized_at"] is None


def test_refresh_review_items_keeps_rulings():
    state = make_state()
    runstate.record_grading(state, "S01", M_A, grading("S01", 5, 0))
    runstate.record_grading(state, "S01", M_B, grading("S01", 0, 0))
    runstate.record_grading(state, "S02", M_A, grading("S02", 5, 0))
    runstate.record_grading(state, "S02", M_B, grading("S02", 5, 0, error="x"))
    state["rulings"]["S01:1"] = {"points": 2.0, "note": "", "at": "t"}
    runstate.refresh_review_items(state)
    assert state["rulings"] == {"S01:1": {"points": 2.0, "note": "", "at": "t"}}
    assert state["review_items"]
    undecided = runstate.undecided_required(state)
    assert all(f"{i['student']}:{i['q']}" != "S01:1" for i in undecided)
    assert {"student": "S02", "q": 1, "reason": "model_error"} in undecided


def test_check_compatible_rejects_changed_thresholds():
    state = make_state()
    runstate.check_compatible(state, "kh", "abcdef0123", [M_A, M_B], dict(THRESHOLDS))
    with pytest.raises(ValueError):
        runstate.check_compatible(state, "kh", "abcdef0123", [M_A, M_B], {**THRESHOLDS, "gap": 0.2})
    with pytest.raises(ValueError):
        runstate.check_compatible(state, "other", "abcdef0123", [M_A, M_B], dict(THRESHOLDS))
    with pytest.raises(ValueError):
        runstate.check_compatible(state, "kh", "zzz", [M_A, M_B], dict(THRESHOLDS))
    with pytest.raises(ValueError):
        runstate.check_compatible(state, "kh", "abcdef0123", [M_B, M_A], dict(THRESHOLDS))


def test_mean_points_exact():
    assert runstate.mean_points([0.7, 0.2]) == 0.45
    assert runstate.mean_points([0.7, None]) is None


def test_state_lock_excludes_other_holders(tmp_path):
    import fcntl
    lock_path = tmp_path / runstate.LOCK_FILE
    with runstate.state_lock(tmp_path):
        with open(lock_path, "a") as f:
            with pytest.raises(BlockingIOError):
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with open(lock_path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # liberado ao sair do bloco


def test_state_lock_creates_run_dir(tmp_path):
    with runstate.state_lock(tmp_path / "nova"):
        pass
    assert (tmp_path / "nova" / runstate.LOCK_FILE).exists()
