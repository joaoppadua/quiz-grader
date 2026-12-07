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
