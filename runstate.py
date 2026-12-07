"""Arquivo de estado de uma rodada de correção (state.json): único armazenamento persistente.

O estado é um dict serializável em JSON. Chaves de questão dentro de `gradings` são
strings ("1"); chaves de `rulings` são f"{aluno}:{q}". As APIs em memória usam q inteiro.
"""
from __future__ import annotations

import contextlib
import json
import os
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Iterator, List, Optional, Sequence, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover — Windows
    fcntl = None

from agreement import QuestionStats, question_stats, select_review_items

if TYPE_CHECKING:  # evita ciclos de importação
    from grade import Grading, Key

STATE_FILE = "state.json"
LOCK_FILE = ".state.lock"
FINAL_FILES = ("relatorio-final.md", "notas-finais.md")
# Rótulos dos motivos de revisão: os mesmos na página, no terminal e no relatório final.
REASON_LABELS = {
    "gap": "divergência",
    "outlier": "discrepância extrema",
    "model_error": "erro do modelo",
    "audit": "auditoria aleatória",
    "pendente": "correção pendente",
}
_TOL = 1e-9


def _fmt_br(x: float) -> str:
    """Número para mensagens ao professor: como grade.fmt, mas com vírgula decimal."""
    x = float(x)
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_state(
    key: "Key",
    students: List[dict],
    models: List[str],
    thresholds: dict,
    key_hash: str,
    answers_hash: str,
) -> dict:
    return {
        "version": 1,
        "created_at": _now(),
        "quiz": key.quiz,
        "scale": key.scale,
        "questions": [
            {"n": q.n, "text": q.text, "model_answer": q.model_answer, "max_points": q.max_points}
            for q in key.questions
        ],
        "models": list(models),
        "thresholds": dict(thresholds),
        "seed": int(answers_hash[:8], 16),
        "key_hash": key_hash,
        "answers_hash": answers_hash,
        "students": [
            {
                "id": s["id"],
                "name": s["name"],
                "email": s["email"],
                "matricula": s["matricula"],
                "answers": list(s["answers"]),
            }
            for s in students
        ],
        "gradings": {},
        "review_items": [],
        "rulings": {},
        "finalized_at": None,
    }


@contextlib.contextmanager
def state_lock(run_dir: Path) -> Iterator[None]:
    """Lock exclusivo entre processos sobre o estado da rodada (`run`, servidor de revisão,
    `finalize`). Quem lê-modifica-grava state.json o faz dentro deste bloco, para que uma
    gravação não apague a de outro processo. Não é reentrante: não aninhar."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    with open(run_dir / LOCK_FILE, "a") as f:
        if fcntl is None:  # Windows: sem flock; segue sem lock
            yield
            return
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def mean_points(pts: Sequence[Optional[float]]) -> Optional[float]:
    """Média exata das notas dos modelos (em Decimal: (0.7 + 0.2) / 2 em float dá
    0.44999…, que arredondaria o total para baixo). None se faltar alguma nota."""
    if not pts or any(p is None for p in pts):
        return None
    return float(sum(Decimal(str(p)) for p in pts) / len(pts))


def load_state(run_dir: Path) -> Optional[dict]:
    path = Path(run_dir) / STATE_FILE
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(run_dir: Path, state: dict) -> None:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    tmp = run_dir / (STATE_FILE + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, run_dir / STATE_FILE)


def sync_rulings_from_disk(run_dir: Path, state: dict) -> None:
    """Traz do disco `rulings` e `finalized_at` (o disco vence: só o servidor de revisão
    grava decisões, possivelmente enquanto `run` corrige)."""
    disk = load_state(run_dir)
    if disk is not None:
        state["rulings"] = disk.get("rulings", {})
        state["finalized_at"] = disk.get("finalized_at")


def save_state_preserving_rulings(run_dir: Path, state: dict) -> None:
    sync_rulings_from_disk(run_dir, state)
    save_state(run_dir, state)


def invalidate_final(run_dir: Path, state: dict) -> bool:
    """Apaga os documentos finais e desmarca a finalização. True se a rodada estava finalizada."""
    if not state.get("finalized_at"):
        return False
    for name in FINAL_FILES:
        f = Path(run_dir) / name
        if f.exists():
            f.unlink()
    state["finalized_at"] = None
    return True


def record_grading(state: dict, student_id: str, model: str, grading: "Grading") -> None:
    questions = {}
    for qr in grading.questions:
        failed = bool(qr.error) or bool(grading.error)
        questions[str(qr.n)] = {
            "points": None if failed else qr.suggested_points,
            "observation": qr.observation,
            "error": qr.error,
        }
    state["gradings"].setdefault(student_id, {})[model] = {
        "questions": questions,
        "overall": grading.overall,
        "error": grading.error,
    }


def pending_gradings(state: dict) -> List[Tuple[str, str]]:
    """(aluno, modelo) sem correção registrada ou com erro de chamada."""
    pending = []
    for s in state["students"]:
        for m in state["models"]:
            g = state["gradings"].get(s["id"], {}).get(m)
            if g is None or g.get("error"):
                pending.append((s["id"], m))
    return pending


def scores_table(state: dict) -> Dict[str, Dict[int, Tuple[Optional[float], Optional[float]]]]:
    """Notas por aluno e questão, na ordem de state["models"]; só alunos com ambos os modelos."""
    models = state["models"]
    table: Dict[str, Dict[int, Tuple[Optional[float], Optional[float]]]] = {}
    for s in state["students"]:
        per_model = state["gradings"].get(s["id"], {})
        if any(m not in per_model for m in models):
            continue
        row = {}
        for q in state["questions"]:
            pts = []
            for m in models:
                entry = per_model[m]["questions"].get(str(q["n"]))
                pts.append(entry["points"] if entry else None)
            row[q["n"]] = (pts[0], pts[1])
        table[s["id"]] = row
    return table


def _max_points(state: dict) -> Dict[int, float]:
    return {q["n"]: q["max_points"] for q in state["questions"]}


def compute_agreement(state: dict) -> Dict[int, QuestionStats]:
    table = scores_table(state)
    th = state["thresholds"]
    stats = {}
    for n, mx in _max_points(state).items():
        pairs = [
            (row[n][0], row[n][1])
            for row in table.values()
            if n in row and row[n][0] is not None and row[n][1] is not None
        ]
        stats[n] = question_stats(
            pairs, mx, icc_threshold=th["icc"], min_gap_flag=th["min_gap_flag"]
        )
    return stats


def refresh_review_items(state: dict) -> None:
    th = state["thresholds"]
    state["review_items"] = select_review_items(
        scores_table(state),
        _max_points(state),
        compute_agreement(state),
        gap=th["gap"],
        outlier=th["outlier"],
        audit_per_question=th["audit_per_question"],
        seed=state["seed"],
    )


def refresh_review_items_persisted(run_dir: Path, state: dict) -> None:
    """Recalcula a lista de revisão (determinística: semente fixa; não toca nas decisões)
    e grava o estado só se ela mudou."""
    before = state["review_items"]
    refresh_review_items(state)
    if state["review_items"] != before:
        save_state(run_dir, state)


def set_ruling(
    run_dir: Path,
    state: dict,
    student_id: str,
    q: int,
    points: Optional[float],
    note: str = "",
) -> None:
    if student_id not in {s["id"] for s in state["students"]}:
        raise ValueError(f"Aluno desconhecido: {student_id}")
    maxes = _max_points(state)
    if q not in maxes:
        raise ValueError(f"Questão desconhecida: {q}")
    key = f"{student_id}:{q}"
    if points is None:
        state["rulings"].pop(key, None)
    else:
        if points < 0 or points > maxes[q] + _TOL:
            raise ValueError(
                f"Nota {_fmt_br(points)} fora do intervalo 0 a {_fmt_br(maxes[q])} na questão {q}."
            )
        state["rulings"][key] = {"points": float(points), "note": note, "at": _now()}
    invalidate_final(run_dir, state)
    save_state(run_dir, state)


def undecided_required(state: dict) -> List[dict]:
    return [
        i
        for i in state["review_items"]
        if i["reason"] in ("gap", "outlier", "model_error")
        and f"{i['student']}:{i['q']}" not in state["rulings"]
    ]


def check_compatible(
    state: dict, key_hash: str, answers_hash: str, models: List[str], thresholds: dict
) -> None:
    if state["key_hash"] != key_hash:
        raise ValueError(
            "O gabarito mudou desde o início desta rodada; use outro diretório de rodada."
        )
    if state["answers_hash"] != answers_hash:
        raise ValueError(
            "As respostas dos alunos mudaram desde o início desta rodada; use outro diretório de rodada."
        )
    if list(state["models"]) != list(models):
        raise ValueError(
            f"Os modelos diferem dos da rodada ({', '.join(state['models'])}); use outro diretório de rodada."
        )
    if state["thresholds"] != thresholds:
        raise ValueError(
            "Os limiares de concordância diferem dos da rodada; use outro diretório de rodada."
        )
