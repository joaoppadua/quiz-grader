"""Estatísticas de concordância entre dois modelos e seleção de itens para revisão.

Módulo puro: não depende de grade.py.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Tuple

Pair = Tuple[float, float]


@dataclass
class QuestionStats:
    n: int
    icc: Optional[float]
    mean_abs_gap_pct: float  # média de |a-b| / max_points (fração)
    bias: float  # média de (a-b); a = primeiro modelo
    flagged: bool


def icc_a1(pairs: List[Pair]) -> Optional[float]:
    """ICC(A,1) de McGraw & Wong (concordância absoluta, dois avaliadores).

    Retorna None se n < 2 ou se o denominador for 0.
    """
    n = len(pairs)
    k = 2
    if n < 2:
        return None
    g = sum(a + b for a, b in pairs) / (n * k)
    row_means = [(a + b) / k for a, b in pairs]
    col_means = [sum(p[j] for p in pairs) / n for j in range(k)]
    ssr = k * sum((r - g) ** 2 for r in row_means)
    ssc = n * sum((c - g) ** 2 for c in col_means)
    sst = sum((x - g) ** 2 for p in pairs for x in p)
    msr = ssr / (n - 1)
    msc = ssc / (k - 1)
    mse = (sst - ssr - ssc) / ((n - 1) * (k - 1))
    denom = msr + (k - 1) * mse + (k / n) * (msc - mse)
    if abs(denom) < 1e-12:
        return None
    return (msr - mse) / denom


def question_stats(
    pairs: List[Pair],
    max_points: float,
    icc_threshold: float = 0.75,
    min_gap_flag: float = 0.05,
) -> QuestionStats:
    """Estatísticas por questão. `pairs` só traz respostas em que ambos os modelos pontuaram."""
    n = len(pairs)
    if n == 0:
        return QuestionStats(0, None, 0.0, 0.0, False)
    gap = sum(abs(a - b) for a, b in pairs) / n / max_points
    bias = sum(a - b for a, b in pairs) / n
    icc = icc_a1(pairs)
    if icc is None:
        flagged = gap >= min_gap_flag
    else:
        flagged = icc < icc_threshold and gap >= min_gap_flag
    return QuestionStats(n, icc, gap, bias, flagged)


def round_half_up(x: float, places: int = 1) -> float:
    q = Decimal(1).scaleb(-places)
    return float(Decimal(str(x)).quantize(q, rounding=ROUND_HALF_UP))


def select_review_items(
    scores: Dict[str, Dict[int, Tuple[Optional[float], Optional[float]]]],
    max_points: Dict[int, float],
    stats: Dict[int, QuestionStats],
    gap: float = 0.15,
    outlier: float = 0.40,
    audit_per_question: int = 2,
    seed: int = 0,
) -> List[dict]:
    """Escolhe respostas para revisão do professor.

    Precedência: model_error > gap (questão sinalizada) > outlier > audit.
    A auditoria sorteia, por questão, entre respostas sem outro motivo.
    """
    rng = random.Random(seed)
    items: List[dict] = []
    questions = sorted({q for per_q in scores.values() for q in per_q})
    for q in questions:
        chosen: Dict[str, str] = {}
        candidates: List[str] = []
        flagged = stats[q].flagged if q in stats else False
        for student in sorted(scores):
            if q not in scores[student]:
                continue
            a, b = scores[student][q]
            if a is None or b is None:
                chosen[student] = "model_error"
                continue
            d = abs(a - b) / max_points[q]
            if flagged and d >= gap:
                chosen[student] = "gap"
            elif not flagged and d >= outlier:
                chosen[student] = "outlier"
            else:
                candidates.append(student)
        for student in rng.sample(candidates, min(audit_per_question, len(candidates))):
            chosen[student] = "audit"
        items.extend({"student": s, "q": q, "reason": r} for s, r in chosen.items())
    items.sort(key=lambda i: (i["q"], i["student"]))
    return items
