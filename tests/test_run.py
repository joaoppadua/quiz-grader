"""Testes do comando run (correção por dois modelos, retomada) e do CLI."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import grade  # noqa: E402
from grade import Grading, QResult  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
KEY = str(ROOT / "examples" / "grading_key.yaml")
ANSWERS = str(ROOT / "examples" / "answers.csv")
PROMPT = str(ROOT / "system_prompt.md")
M_A, M_B = "fake/a", "fake/b"


def make_fake(calls, fail=None, errored=None):
    """Fake de grade_student: A dá metade, B dá 40%. `fail` levanta; `errored` devolve Grading com erro."""
    fail = fail or set()
    errored = errored or set()

    def fake(model, system_prompt, key, answers, student_id="?"):
        calls.append((student_id, model))
        if (student_id, model) in fail:
            raise RuntimeError("falha simulada")
        if (student_id, model) in errored:
            return Grading(student_id, [], "", 0.0, key.scale, error="erro simulado")
        frac = 0.5 if model == M_A else 0.4
        qs = [QResult(q.n, round(q.max_points * frac, 4), q.max_points, "ok") for q in key.questions]
        return Grading(student_id, qs, "geral", sum(r.suggested_points for r in qs), key.scale)

    return fake


def run_args(out_dir, *extra):
    return ["run", "--key", KEY, "--answers", ANSWERS, "--system-prompt", PROMPT,
            "--models", M_A, M_B, "--out-dir", str(out_dir), *extra]


def load(out_dir):
    return json.loads((Path(out_dir) / "state.json").read_text(encoding="utf-8"))


def test_run_creates_state_and_review_items(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(grade, "grade_student", make_fake(calls))
    assert grade.main(run_args(tmp_path / "r")) == 0
    st = load(tmp_path / "r")
    assert st["models"] == [M_A, M_B]
    assert len(st["students"]) > 0
    for s in st["students"]:
        assert set(st["gradings"][s["id"]]) == {M_A, M_B}
    assert len(calls) == 2 * len(st["students"])
    assert st["review_items"]  # ao menos a auditoria
    assert st["students"][0]["name"]


def test_run_resume_only_grades_missing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(grade, "grade_student", make_fake(calls, fail={("S02", M_B)}))
    grade.main(run_args(tmp_path / "r"))
    first = len(calls)
    calls.clear()
    monkeypatch.setattr(grade, "grade_student", make_fake(calls))
    assert grade.main(run_args(tmp_path / "r")) == 0
    assert calls == [("S02", M_B)]
    assert first > 1
    assert load(tmp_path / "r")["gradings"]["S02"][M_B]["error"] is None


def test_run_refuses_unmatched_roster_before_api(tmp_path, monkeypatch, capsys):
    # CSV sem nome nem e-mail casando com a lista: usa um CSV só com e-mail
    answers = tmp_path / "a.csv"
    answers.write_text("Email,Q1,Q2,Q3\nx@y.com,a,b,c\n", encoding="utf-8")
    roster = tmp_path / "r.csv"
    roster.write_text("email,nome\nother@y.com,Fulano\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(grade, "grade_student", make_fake(calls))
    argv = ["run", "--key", KEY, "--answers", str(answers), "--roster", str(roster),
            "--system-prompt", PROMPT, "--models", M_A, M_B, "--out-dir", str(tmp_path / "r")]
    assert grade.main(argv) == 1
    assert calls == []
    assert "[erro]" in capsys.readouterr().err
    assert not (tmp_path / "r" / "state.json").exists()


def test_run_prompt_has_no_identity(tmp_path, monkeypatch):
    answers = tmp_path / "a.csv"
    answers.write_text("Nome,Email,Q1,Q2,Q3\nZeferina Quixote,zef@ex.com,a,b,c\n", encoding="utf-8")
    seen = []
    real = grade.build_messages

    def spy(system_prompt, key, ans):
        msgs = real(system_prompt, key, ans)
        seen.append(json.dumps(msgs))
        return msgs

    monkeypatch.setattr(grade, "build_messages", spy)
    monkeypatch.setattr(grade, "grade_student", lambda model, sp, key, ans, sid="?": (
        spy(sp, key, ans), make_fake([])(model, sp, key, ans, sid))[1])
    argv = ["run", "--key", KEY, "--answers", str(answers), "--system-prompt", PROMPT,
            "--models", M_A, M_B, "--out-dir", str(tmp_path / "r")]
    assert grade.main(argv) == 0
    assert seen
    for blob in seen:
        assert "Zeferina" not in blob and "zef@ex.com" not in blob


def test_no_subcommand_is_run(tmp_path, capsys):
    argv = ["--key", KEY, "--answers", ANSWERS, "--system-prompt", PROMPT, "--dry-run"]
    assert grade.main(argv) == 0
    assert "MAPEAMENTO" in capsys.readouterr().out


def test_single_model_flag_keeps_legacy_report(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(grade, "grade_student", make_fake(calls))
    out = tmp_path / "rep.md"
    argv = ["--key", KEY, "--answers", ANSWERS, "--system-prompt", PROMPT,
            "--model", M_A, "--out", str(out)]
    assert grade.main(argv) == 0
    assert out.exists() and "Relatório de correção" in out.read_text(encoding="utf-8")
    assert {m for _, m in calls} == {M_A}


def test_model_and_models_together_is_error(tmp_path, capsys):
    argv = run_args(tmp_path / "r") + ["--model", "x"]
    assert grade.main(argv) == 1
    assert "[erro]" in capsys.readouterr().err


def test_threshold_flag_conflicting_with_state_is_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(grade, "grade_student", make_fake([]))
    assert grade.main(run_args(tmp_path / "r")) == 0
    capsys.readouterr()
    assert grade.main(run_args(tmp_path / "r", "--gap-threshold", "0.3")) == 1
    assert "[erro]" in capsys.readouterr().err


def test_finalize_cli_refuses_with_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(grade, "grade_student", make_fake([], errored={("S01", M_B)}))
    grade.main(run_args(tmp_path / "r"))
    capsys.readouterr()
    assert grade.main(["finalize", str(tmp_path / "r")]) == 1
    err = capsys.readouterr().err
    assert "Ainda há itens sem decisão" in err
    assert "S01 Q1 (erro do modelo)" in err


def test_finalize_cli_missing_state(tmp_path, capsys):
    assert grade.main(["finalize", str(tmp_path / "nada")]) == 1
    assert "Nenhuma rodada encontrada" in capsys.readouterr().err


def test_interrupt_saves_progress_and_hints_out_dir(tmp_path, monkeypatch, capsys):
    base = make_fake([])

    def fake(model, system_prompt, key, answers, student_id="?"):
        if student_id == "S02":
            raise KeyboardInterrupt
        return base(model, system_prompt, key, answers, student_id)

    monkeypatch.setattr(grade, "grade_student", fake)
    out_dir = tmp_path / "r"
    assert grade.main(run_args(out_dir)) == 130
    st = load(out_dir)
    assert set(st["gradings"]["S01"]) == {M_A, M_B}
    assert "S02" not in st["gradings"]
    err = capsys.readouterr().err
    assert "--out-dir" in err and str(out_dir) in err


def test_failed_gradings_hint_has_out_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(grade, "grade_student", make_fake([], errored={("S01", M_B)}))
    out_dir = tmp_path / "r"
    assert grade.main(run_args(out_dir)) == 0
    err = capsys.readouterr().err
    assert "--out-dir" in err and str(out_dir) in err


def _mark_finalized(out_dir):
    import runstate
    st = runstate.load_state(out_dir)
    st["finalized_at"] = "2026-12-07T10:00:00"
    runstate.save_state(out_dir, st)
    for name in runstate.FINAL_FILES:
        (Path(out_dir) / name).write_text("antigo", encoding="utf-8")


def test_rerun_with_new_gradings_invalidates_final_files(tmp_path, monkeypatch, capsys):
    import runstate
    out_dir = tmp_path / "r"
    monkeypatch.setattr(grade, "grade_student", make_fake([], errored={("S01", M_B)}))
    assert grade.main(run_args(out_dir)) == 0
    _mark_finalized(out_dir)
    capsys.readouterr()
    monkeypatch.setattr(grade, "grade_student", make_fake([]))
    assert grade.main(run_args(out_dir)) == 0
    assert load(out_dir)["finalized_at"] is None
    for name in runstate.FINAL_FILES:
        assert not (out_dir / name).exists()
    assert "documentos finais foram removidos" in capsys.readouterr().err


def test_rerun_with_changed_review_items_invalidates_final_files(tmp_path, monkeypatch):
    import runstate
    out_dir = tmp_path / "r"
    monkeypatch.setattr(grade, "grade_student", make_fake([]))
    assert grade.main(run_args(out_dir)) == 0
    _mark_finalized(out_dir)
    st = load(out_dir)
    st["review_items"] = []  # lista desatualizada (ex.: rodada interrompida)
    runstate.save_state(out_dir, st)
    assert grade.main(run_args(out_dir)) == 0
    assert load(out_dir)["finalized_at"] is None
    assert not (out_dir / "notas-finais.md").exists()


def test_rerun_without_changes_keeps_final_files(tmp_path, monkeypatch):
    out_dir = tmp_path / "r"
    monkeypatch.setattr(grade, "grade_student", make_fake([]))
    assert grade.main(run_args(out_dir)) == 0
    _mark_finalized(out_dir)
    calls = []
    monkeypatch.setattr(grade, "grade_student", make_fake(calls))
    assert grade.main(run_args(out_dir)) == 0
    assert calls == []
    assert load(out_dir)["finalized_at"] == "2026-12-07T10:00:00"
    assert (out_dir / "notas-finais.md").read_text(encoding="utf-8") == "antigo"


def test_run_keeps_rulings_saved_meanwhile_by_review_server(tmp_path, monkeypatch):
    import runstate
    out_dir = tmp_path / "r"
    base = make_fake([])

    def fake(model, system_prompt, key, answers, student_id="?"):
        if (student_id, model) == ("S02", M_A):
            # o servidor de revisão grava uma decisão enquanto a correção continua
            other = runstate.load_state(out_dir)
            runstate.set_ruling(out_dir, other, "S01", 1, 1.0, "decidido durante a rodada")
        return base(model, system_prompt, key, answers, student_id)

    monkeypatch.setattr(grade, "grade_student", fake)
    assert grade.main(run_args(out_dir)) == 0
    ruling = load(out_dir)["rulings"].get("S01:1")
    assert ruling and ruling["points"] == 1.0 and ruling["note"] == "decidido durante a rodada"


def test_interrupt_refreshes_review_items(tmp_path, monkeypatch):
    import runstate
    base = make_fake([])

    def fake(model, system_prompt, key, answers, student_id="?"):
        if student_id == "S02":
            raise KeyboardInterrupt
        return base(model, system_prompt, key, answers, student_id)

    monkeypatch.setattr(grade, "grade_student", fake)
    out_dir = tmp_path / "r"
    assert grade.main(run_args(out_dir)) == 130
    st = load(out_dir)
    assert st["review_items"]  # S01 corrigido pelos dois modelos entra na auditoria
    expected = json.loads(json.dumps(st))
    runstate.refresh_review_items(expected)
    assert st["review_items"] == expected["review_items"]


def test_identical_models_are_rejected(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(grade, "grade_student", make_fake(calls))
    argv = ["run", "--key", KEY, "--answers", ANSWERS, "--system-prompt", PROMPT,
            "--models", M_A, M_A, "--out-dir", str(tmp_path / "r")]
    assert grade.main(argv) == 1
    assert "[erro]" in capsys.readouterr().err
    monkeypatch.setenv("QUIZ_GRADER_MODELS", f"{M_B}, {M_B}")
    argv = ["run", "--key", KEY, "--answers", ANSWERS, "--system-prompt", PROMPT,
            "--out-dir", str(tmp_path / "r")]
    assert grade.main(argv) == 1
    assert "[erro]" in capsys.readouterr().err
    assert calls == []
    assert not (tmp_path / "r" / "state.json").exists()


def _guard_saves_with_lock(monkeypatch):
    """Faz save_state falhar se chamado fora do lock do estado."""
    import contextlib
    import runstate
    held = {"n": 0}
    real_lock, real_save = runstate.state_lock, runstate.save_state

    @contextlib.contextmanager
    def lock(run_dir):
        with real_lock(run_dir):
            held["n"] += 1
            try:
                yield
            finally:
                held["n"] -= 1

    def save(run_dir, state):
        assert held["n"] > 0, "save_state fora do lock"
        real_save(run_dir, state)

    monkeypatch.setattr(runstate, "state_lock", lock)
    monkeypatch.setattr(runstate, "save_state", save)


def test_run_saves_only_under_state_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(grade, "grade_student", make_fake([]))
    _guard_saves_with_lock(monkeypatch)
    assert grade.main(run_args(tmp_path / "r")) == 0


def test_interrupted_run_saves_under_state_lock(tmp_path, monkeypatch):
    base = make_fake([])

    def fake(model, system_prompt, key, answers, student_id="?"):
        if student_id == "S02":
            raise KeyboardInterrupt
        return base(model, system_prompt, key, answers, student_id)

    monkeypatch.setattr(grade, "grade_student", fake)
    _guard_saves_with_lock(monkeypatch)
    assert grade.main(run_args(tmp_path / "r")) == 130
