"""Testes da estatística de concordância e seleção de itens para revisão."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agreement import (  # noqa: E402
    QuestionStats,
    icc_a1,
    question_stats,
    round_half_up,
    select_review_items,
)


def test_icc_identical_is_one():
    assert icc_a1([(1, 1), (5, 5), (3, 3)]) == pytest.approx(1.0)


def test_icc_constant_offset_penalized_absolute_agreement():
    assert icc_a1([(1, 2), (2, 3), (3, 4), (4, 5)]) == pytest.approx(0.769231, abs=1e-5)


def test_icc_noisy_reference_value():
    assert icc_a1([(8, 7), (5, 6), (9, 9), (3, 5), (6, 4)]) == pytest.approx(0.775281, abs=1e-5)


def test_icc_undefined_zero_variance_and_small_n():
    assert icc_a1([(10, 10), (10, 10), (10, 10)]) is None
    assert icc_a1([(3, 4)]) is None


def test_question_stats_zero_variance_not_flagged():
    s = question_stats([(10, 10)] * 5, max_points=10)
    assert s.icc is None and s.flagged is False and s.mean_abs_gap_pct == 0


def test_question_stats_low_icc_but_tiny_gap_not_flagged():
    s = question_stats([(10, 9.8), (9.8, 10), (10, 10), (9.9, 10)], max_points=10)
    assert s.icc is not None and s.icc < 0.75 and s.flagged is False


def test_question_stats_low_icc_and_real_gap_flagged():
    s = question_stats([(8, 3), (2, 7), (9, 4), (5, 9)], max_points=10)
    assert s.flagged is True and s.bias == pytest.approx(0.25)


def test_question_stats_few_pairs_flagged_only_by_gap():
    assert question_stats([], max_points=10).mean_abs_gap_pct == 0
    assert question_stats([(10, 5)], max_points=10).flagged is True
    assert question_stats([(10, 9.8)], max_points=10).flagged is False


def test_round_half_up():
    assert round_half_up(7.25) == 7.3 and round_half_up(7.24) == 7.2 and round_half_up(2.65) == 2.7


def test_select_review_items_reasons_and_audit_reproducible():
    scores = {f"S{i:02d}": {1: (5.0, 5.0), 2: (5.0, 5.0)} for i in range(1, 9)}
    scores["S01"][1] = (9.0, 2.0)
    scores["S02"][1] = (5.0, 4.0)
    scores["S03"][2] = (9.0, 4.0)
    scores["S04"][2] = (None, 6.0)
    stats = {1: QuestionStats(8, 0.3, 0.1, 0.0, True), 2: QuestionStats(8, 0.9, 0.08, 0.0, False)}
    items = select_review_items(scores, {1: 10, 2: 10}, stats, seed=42)
    reasons = {(i["student"], i["q"]): i["reason"] for i in items}
    assert reasons[("S01", 1)] == "gap"
    assert reasons.get(("S02", 1)) in (None, "audit")
    assert reasons[("S03", 2)] == "outlier"
    assert reasons[("S04", 2)] == "model_error"
    assert sum(1 for i in items if i["reason"] == "audit" and i["q"] == 1) == 2
    assert items == select_review_items(scores, {1: 10, 2: 10}, stats, seed=42)
    assert items == sorted(items, key=lambda i: (i["q"], i["student"]))
    assert len({(i["student"], i["q"]) for i in items}) == len(items)


def test_select_review_items_both_none_is_model_error():
    scores = {"S01": {1: (None, None)}}
    stats = {1: QuestionStats(0, None, 0.0, 0.0, False)}
    items = select_review_items(scores, {1: 10}, stats, audit_per_question=0)
    assert items == [{"student": "S01", "q": 1, "reason": "model_error"}]
