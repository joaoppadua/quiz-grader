"""Notas finais (média dos modelos ou decisão do professor) e documentos finais."""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import List, Optional, Tuple

from grade import _cell, fmt
from runstate import (
    FINAL_FILES,
    REASON_LABELS,
    compute_agreement,
    load_state,
    mean_points,
    refresh_review_items_persisted,
    save_state,
    undecided_required,
)

# Ordem das seções de itens revisados no relatório final.
REPORT_REASONS = ("model_error", "gap", "outlier", "audit")


class NotReady(Exception):
    """Há itens de revisão obrigatórios sem decisão do professor."""

    def __init__(self, items: List[dict]):
        self.items = items
        super().__init__(f"{len(items)} item(ns) de revisão obrigatória sem decisão")


def _model_points(state: dict, student_id: str, model: str, q: int) -> Optional[float]:
    entry = state["gradings"].get(student_id, {}).get(model)
    if not entry:
        return None
    qe = entry["questions"].get(str(q))
    return qe["points"] if qe else None


def final_points(state: dict, student_id: str, q: int) -> Tuple[Optional[float], str]:
    ruling = state["rulings"].get(f"{student_id}:{q}")
    if ruling is not None:
        return ruling["points"], "professor"
    mean = mean_points([_model_points(state, student_id, m, q) for m in state["models"]])
    return (mean, "média") if mean is not None else (None, "pendente")


def final_total(state: dict, student_id: str) -> float:
    """Soma exata em Decimal (a soma em float erra o arredondamento: 1.25+0.8+1.3+1.1
    dá 4.4499…), limitada à escala e arredondada uma vez, meio para cima, a 0,1."""
    total = Decimal(0)
    for q in state["questions"]:
        p, _ = final_points(state, student_id, q["n"])
        if p is not None:
            total += Decimal(str(p))
    total = min(total, Decimal(str(state["scale"])))
    return float(total.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _ruled(state: dict, student_id: str) -> List[int]:
    return [q["n"] for q in state["questions"] if f"{student_id}:{q['n']}" in state["rulings"]]


def _final_cell(state: dict, sid: str, q: int, mark: bool = False) -> str:
    p, src = final_points(state, sid, q)
    if p is None:
        return "pendente"
    return fmt(p) + ("*" if mark and src == "professor" else "")


def _table(header: List[str], rows: List[List[str]]) -> List[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows]
    return lines


def render_final_report(state: dict) -> str:
    th = state["thresholds"]
    qs = [q["n"] for q in state["questions"]]
    L = [
        f"# Relatório final — {state['quiz']}",
        "",
        f"- Modelos: {', '.join(state['models'])}",
        f"- Gerado em: {datetime.now().isoformat(timespec='seconds')}",
        "- Limiares: " + ", ".join(f"{k}={v}" for k, v in th.items()),
        f"- Semente: {state['seed']}",
        "",
        "## Concordância entre os modelos",
        "",
    ]
    stats = compute_agreement(state)
    rows = []
    for n in qs:
        s = stats[n]
        rows.append(
            [
                f"Q{n}",
                str(s.n),
                "—" if s.icc is None else f"{s.icc:.2f}",
                f"{s.mean_abs_gap_pct * 100:.1f}%",
                f"{s.bias:+.2f}",
                "sinalizada" if s.flagged else "ok",
            ]
        )
    L += _table(["Questão", "n", "ICC", "|Δ| médio", "viés", "situação"], rows)
    L += ["", "## Notas finais", ""]
    rows = []
    for s in state["students"]:
        rows.append(
            [s["name"]]
            + [_final_cell(state, s["id"], n, mark=True) for n in qs]
            + [f"{final_total(state, s['id']):.1f}"]
        )
    L += _table(["Aluno"] + [f"Q{n}" for n in qs] + ["Total"], rows)
    L += ["", "\\* nota decidida pelo professor.", "", "## Detalhe por aluno", ""]
    for s in state["students"]:
        sid = s["id"]
        L += [f"### {s['name']} ({sid})", ""]
        for q in state["questions"]:
            n = q["n"]
            L.append(f"**Q{n}**")
            for m in state["models"]:
                p = _model_points(state, sid, m, n)
                entry = state["gradings"].get(sid, {}).get(m, {}).get("questions", {}).get(str(n), {})
                obs = entry.get("error") or entry.get("observation") or ""
                L.append(f"- {m}: {'—' if p is None else fmt(p)} — {_cell(obs)}")
            val, src = final_points(state, sid, n)
            L.append(f"- Final: {'pendente' if val is None else fmt(val)} ({src})")
            ruling = state["rulings"].get(f"{sid}:{n}")
            if ruling and ruling.get("note"):
                L.append(f"- Nota do professor: {_cell(ruling['note'])}")
            L.append("")
        L += [f"**Total: {final_total(state, sid):.1f}**", ""]
    L += ["## Itens revisados", ""]
    names = {s["id"]: s["name"] for s in state["students"]}
    for reason in REPORT_REASONS:
        items = [i for i in state["review_items"] if i["reason"] == reason]
        if not items:
            continue
        L.append(f"### {REASON_LABELS[reason]}")
        for i in items:
            decided = "decidido" if f"{i['student']}:{i['q']}" in state["rulings"] else "não decidido"
            L.append(f"- {names.get(i['student'], i['student'])} — Q{i['q']} ({decided})")
        L.append("")
    return "\n".join(L).rstrip() + "\n"


def render_agent_table(
    state: dict, run_dir: Optional[Path] = None, generated: Optional[str] = None
) -> str:
    qs = [q["n"] for q in state["questions"]]
    generated = generated or datetime.now().isoformat(timespec="seconds")
    L = [
        f"# Notas finais — {state['quiz']}",
        "",
        f"- Gerado em: {generated}",
    ]
    if run_dir is not None:
        L.append(f"- Diretório da rodada: {Path(run_dir).resolve()}")
    L += [
        "",
        "Tabela para lançar as notas na planilha da instituição.",
        "- Cada linha é um aluno; use `email` ou `matrícula` para localizá-lo.",
        "- Colunas Q1…Qn: nota final de cada questão (ponto decimal `.`).",
        "- `total`: a nota a ser lançada, com uma casa decimal.",
        "- `revisadas`: questões decididas pelo professor (vazio se nenhuma).",
        "",
    ]
    rows = []
    for s in state["students"]:
        sid = s["id"]
        rows.append(
            [sid, s["name"], s["email"], s["matricula"]]
            + [_final_cell(state, sid, n) for n in qs]
            + [f"{final_total(state, sid):.1f}", ", ".join(f"Q{n}" for n in _ruled(state, sid))]
        )
    header = ["id", "nome", "email", "matrícula"] + [f"Q{n}" for n in qs] + ["total", "revisadas"]
    lines = _table(header, rows)
    return "\n".join(L + lines) + "\n"


def finalize(run_dir: Path) -> Tuple[Path, Path]:
    """Gera os documentos finais. Quem chama segura `runstate.state_lock(run_dir)`."""
    run_dir = Path(run_dir)
    state = load_state(run_dir)
    if state is None:
        raise ValueError(f"Nenhum state.json em {run_dir}")
    # Uma rodada interrompida pode ter deixado a lista de revisão desatualizada.
    refresh_review_items_persisted(run_dir, state)
    items = undecided_required(state)
    for st in state["students"]:
        for q in state["questions"]:
            if final_points(state, st["id"], q["n"])[1] == "pendente":
                items.append({"student": st["id"], "q": q["n"], "reason": "pendente"})
    if items:
        raise NotReady(items)
    report_path, table_path = (run_dir / n for n in FINAL_FILES)
    report_path.write_text(render_final_report(state), encoding="utf-8")
    now = datetime.now().isoformat(timespec="seconds")
    table_path.write_text(render_agent_table(state, run_dir=run_dir, generated=now), encoding="utf-8")
    state["finalized_at"] = now
    save_state(run_dir, state)
    return report_path, table_path
