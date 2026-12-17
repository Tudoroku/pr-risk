"""Pure, deterministic evaluation metrics for the pr-risk v0.9.1 benchmark harness.

Implements all metrics locked in benchmarks/METHODOLOGY.md Section 7 without
third-party ML dependencies:
- Tie-aware exact PR-AUC (Average Precision) and ROC-AUC
- Tie-averaged Precision@k, Top-k Recall, and top-10% / top-20% alert budgets
- Binary threshold classification metrics (Precision, Recall, F1, FPR, FNR, 2x2 matrix)
- Ordinal 3-class (low/medium/high) confusion matrix and summary metrics
- Calibration-derived alert-budget threshold selection for deterministic baselines
- 100-score saturation rates and uncapped_score quantiles
- Per-EvidenceItem.rule contribution and noise diagnostics
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any, Mapping, Sequence

ORDINAL_LEVELS: tuple[str, str, str] = ("low", "medium", "high")
DEFAULT_TOP_KS: tuple[int, ...] = (5, 10, 15, 20)
DEFAULT_TOP_PCTS: tuple[float, ...] = (0.10, 0.20)

TIE_BREAKING_POLICY = (
    "PR-AUC and ROC-AUC aggregate tied scores exactly as score groups (order-invariant, "
    "matching scikit-learn). Precision@k and Top-k Recall compute exact tie-averaged "
    "expectations when a tie group straddles rank k (avoiding arbitrary ID-order bias "
    "under score saturation), with tie splits explicitly flagged."
)


@dataclass(frozen=True)
class BaselineThresholds:
    """Deterministic alert-budget thresholds fit strictly on the calibration partition."""

    feature: str
    source_partition: str
    medium_plus_threshold: int | None
    high_threshold: int | None
    target_medium_plus_rate: float | None
    achieved_medium_plus_rate: float | None
    target_high_rate: float | None
    achieved_high_rate: float | None
    calibration_size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "feature": self.feature,
            "source_partition": self.source_partition,
            "rule": "predict positive when value >= threshold (null threshold never triggers)",
            "medium_plus_threshold": self.medium_plus_threshold,
            "high_threshold": self.high_threshold,
            "target_medium_plus_rate": self.target_medium_plus_rate,
            "achieved_medium_plus_rate": self.achieved_medium_plus_rate,
            "target_high_rate": self.target_high_rate,
            "achieved_high_rate": self.achieved_high_rate,
            "calibration_size": self.calibration_size,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> BaselineThresholds:
        return cls(
            feature=str(data["feature"]),
            source_partition=str(data["source_partition"]),
            medium_plus_threshold=(
                int(data["medium_plus_threshold"])
                if data.get("medium_plus_threshold") is not None
                else None
            ),
            high_threshold=(
                int(data["high_threshold"])
                if data.get("high_threshold") is not None
                else None
            ),
            target_medium_plus_rate=(
                float(data["target_medium_plus_rate"])
                if data.get("target_medium_plus_rate") is not None
                else None
            ),
            achieved_medium_plus_rate=(
                float(data["achieved_medium_plus_rate"])
                if data.get("achieved_medium_plus_rate") is not None
                else None
            ),
            target_high_rate=(
                float(data["target_high_rate"])
                if data.get("target_high_rate") is not None
                else None
            ),
            achieved_high_rate=(
                float(data["achieved_high_rate"])
                if data.get("achieved_high_rate") is not None
                else None
            ),
            calibration_size=int(data["calibration_size"]),
        )


def _group_scores_desc(
    y_true: Sequence[int],
    scores: Sequence[float | int],
) -> list[tuple[float, int, int]]:
    """Return [(score, pos_count, neg_count), ...] sorted strictly descending by score."""
    if len(y_true) != len(scores):
        raise ValueError(f"Length mismatch: y_true ({len(y_true)}) != scores ({len(scores)})")

    grouped: dict[float, list[int]] = {}
    for label, raw_score in zip(y_true, scores):
        if label not in (0, 1):
            raise ValueError(f"Binary label must be 0 or 1, got {label!r}")
        score = float(raw_score)
        if not math.isfinite(score):
            raise ValueError(f"Score must be finite, got {raw_score!r}")
        bucket = grouped.get(score)
        if bucket is None:
            bucket = [0, 0]
            grouped[score] = bucket
        if label == 1:
            bucket[0] += 1
        else:
            bucket[1] += 1

    return [
        (score, counts[0], counts[1])
        for score, counts in sorted(grouped.items(), key=lambda item: item[0], reverse=True)
    ]


def average_precision(y_true: Sequence[int], scores: Sequence[float | int]) -> float | None:
    """Compute exact tie-aware PR-AUC (Average Precision).

    Returns None when the slice is empty or contains zero positive labels.
    """
    groups = _group_scores_desc(y_true, scores)
    total_pos = sum(pos for _, pos, _ in groups)
    if total_pos == 0:
        return None

    cum_tp = 0
    cum_fp = 0
    prev_recall = 0.0
    ap = 0.0

    for _score, pos_in_group, neg_in_group in groups:
        cum_tp += pos_in_group
        cum_fp += neg_in_group
        recall = cum_tp / total_pos
        precision = cum_tp / (cum_tp + cum_fp)
        ap += (recall - prev_recall) * precision
        prev_recall = recall

    return ap


def roc_auc(y_true: Sequence[int], scores: Sequence[float | int]) -> float | None:
    """Compute exact tie-aware ROC-AUC (equivalent to Mann-Whitney U statistic).

    Returns None when either the positive or negative class is absent.
    """
    groups = _group_scores_desc(y_true, scores)
    total_pos = sum(pos for _, pos, _ in groups)
    total_neg = sum(neg for _, _, neg in groups)
    if total_pos == 0 or total_neg == 0:
        return None

    cum_tp = 0
    concordant = 0.0
    for _score, pos_in_group, neg_in_group in groups:
        # Negatives in this group lose to all strictly higher positives (cum_tp)
        # and tie with all positives in the same score group (0.5 * pos_in_group).
        concordant += neg_in_group * (cum_tp + 0.5 * pos_in_group)
        cum_tp += pos_in_group

    return concordant / (total_pos * total_neg)


def precision_recall_at_k(
    y_true: Sequence[int],
    scores: Sequence[float | int],
    k: int,
) -> dict[str, Any]:
    """Compute tie-averaged Precision@k and Top-k Recall.

    When a tied score group straddles rank k, computes the exact expected
    positive count under uniform random tie-breaking within the boundary group
    (order-invariant and deterministic) and flags `boundary_tie_split=True`.
    """
    if k <= 0:
        raise ValueError(f"k must be positive, got {k}")

    groups = _group_scores_desc(y_true, scores)
    n = len(y_true)
    total_pos = sum(pos for _, pos, _ in groups)

    if n == 0:
        return {
            "requested_k": k,
            "effective_k": 0,
            "expected_tp": 0.0,
            "precision": None,
            "recall": None,
            "cutoff_score": None,
            "boundary_tie_split": False,
            "boundary_tie_group_size": 0,
        }

    effective_k = min(k, n)
    taken = 0
    expected_tp = 0.0
    cutoff_score: float | None = None
    boundary_tie_split = False
    boundary_tie_group_size = 0

    for score, pos_in_group, neg_in_group in groups:
        group_size = pos_in_group + neg_in_group
        remaining = effective_k - taken
        if remaining <= 0:
            break
        cutoff_score = score
        if group_size <= remaining:
            expected_tp += pos_in_group
            taken += group_size
            boundary_tie_group_size = group_size
        else:
            expected_tp += remaining * (pos_in_group / group_size)
            taken += remaining
            boundary_tie_split = True
            boundary_tie_group_size = group_size
            break

    precision = expected_tp / effective_k
    recall = (expected_tp / total_pos) if total_pos > 0 else None

    return {
        "requested_k": k,
        "effective_k": effective_k,
        "expected_tp": expected_tp,
        "precision": precision,
        "recall": recall,
        "cutoff_score": cutoff_score,
        "boundary_tie_split": boundary_tie_split,
        "boundary_tie_group_size": boundary_tie_group_size,
    }


def ranking_metrics(
    y_true: Sequence[int],
    scores: Sequence[float | int],
    *,
    top_ks: Sequence[int] = DEFAULT_TOP_KS,
    top_pcts: Sequence[float] = DEFAULT_TOP_PCTS,
) -> dict[str, Any]:
    """Compute all locked threshold-free ranking metrics for a binary target."""
    n = len(y_true)
    at_k: dict[str, dict[str, Any]] = {}
    for k in top_ks:
        at_k[str(k)] = precision_recall_at_k(y_true, scores, k)

    at_pct: dict[str, dict[str, Any]] = {}
    for pct in top_pcts:
        pct_key = f"{int(round(pct * 100))}%"
        if n == 0:
            entry = {
                "budget_fraction": pct,
                "requested_k": 0,
                "effective_k": 0,
                "expected_tp": 0.0,
                "precision": None,
                "recall": None,
                "cutoff_score": None,
                "boundary_tie_split": False,
                "boundary_tie_group_size": 0,
            }
        else:
            k_budget = max(1, math.ceil(Fraction(str(pct)) * n))
            entry = {
                "budget_fraction": pct,
                **precision_recall_at_k(y_true, scores, k_budget),
            }
        at_pct[pct_key] = entry

    return {
        "pr_auc": average_precision(y_true, scores),
        "roc_auc": roc_auc(y_true, scores),
        "at_k": at_k,
        "at_budget_pct": at_pct,
    }


def binary_classification_metrics(
    y_true: Sequence[int],
    y_pred: Sequence[int],
) -> dict[str, Any]:
    """Compute binary classification metrics and 2x2 confusion matrix."""
    if len(y_true) != len(y_pred):
        raise ValueError(f"Length mismatch: y_true ({len(y_true)}) != y_pred ({len(y_pred)})")

    tp = fp = tn = fn = 0
    for truth, pred in zip(y_true, y_pred):
        if truth not in (0, 1) or pred not in (0, 1):
            raise ValueError(f"Binary labels/predictions must be 0 or 1, got ({truth!r}, {pred!r})")
        if truth == 1 and pred == 1:
            tp += 1
        elif truth == 0 and pred == 1:
            fp += 1
        elif truth == 0 and pred == 0:
            tn += 1
        else:
            fn += 1

    support = tp + fp + tn + fn
    positives = tp + fn
    negatives = tn + fp
    predicted_positives = tp + fp

    predicted_positive_rate = (predicted_positives / support) if support > 0 else None
    precision = (tp / predicted_positives) if predicted_positives > 0 else None
    recall = (tp / positives) if positives > 0 else None
    if positives == 0:
        f1: float | None = None
    else:
        denom = 2 * tp + fp + fn
        f1 = (2 * tp / denom) if denom > 0 else 0.0

    fpr = (fp / negatives) if negatives > 0 else None
    fnr = (fn / positives) if positives > 0 else None

    return {
        "support": support,
        "positives": positives,
        "negatives": negatives,
        "predicted_positives": predicted_positives,
        "predicted_positive_rate": predicted_positive_rate,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "fpr": fpr,
        "fnr": fnr,
        "confusion_matrix": {
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
        },
    }


def ordinal_confusion_metrics(
    y_true: Sequence[str],
    y_pred: Sequence[str],
) -> dict[str, Any]:
    """Compute 3x3 ordinal confusion matrix and classification metrics for low/medium/high."""
    if len(y_true) != len(y_pred):
        raise ValueError(f"Length mismatch: y_true ({len(y_true)}) != y_pred ({len(y_pred)})")

    level_to_idx = {level: idx for idx, level in enumerate(ORDINAL_LEVELS)}
    matrix: dict[str, dict[str, int]] = {
        actual: {predicted: 0 for predicted in ORDINAL_LEVELS}
        for actual in ORDINAL_LEVELS
    }

    exact_matches = 0
    adjacent_or_exact = 0
    over_predictions = 0
    under_predictions = 0
    abs_error_sum = 0

    for raw_actual, raw_pred in zip(y_true, y_pred):
        actual = raw_actual.lower()
        pred = raw_pred.lower()
        if actual not in level_to_idx or pred not in level_to_idx:
            raise ValueError(f"Invalid ordinal level pair: ({raw_actual!r}, {raw_pred!r})")
        matrix[actual][pred] += 1
        a_idx = level_to_idx[actual]
        p_idx = level_to_idx[pred]
        diff = p_idx - a_idx
        if diff == 0:
            exact_matches += 1
        elif diff > 0:
            over_predictions += 1
        else:
            under_predictions += 1
        if abs(diff) <= 1:
            adjacent_or_exact += 1
        abs_error_sum += abs(diff)

    n = len(y_true)
    per_class: dict[str, dict[str, Any]] = {}
    defined_f1s: list[float] = []
    weighted_f1_num = 0.0
    weighted_f1_den = 0

    for level in ORDINAL_LEVELS:
        tp = matrix[level][level]
        actual_count = sum(matrix[level].values())
        pred_count = sum(matrix[a][level] for a in ORDINAL_LEVELS)
        precision = (tp / pred_count) if pred_count > 0 else None
        recall = (tp / actual_count) if actual_count > 0 else None
        if actual_count == 0:
            f1 = None
        else:
            denom = pred_count + actual_count
            f1 = (2 * tp / denom) if denom > 0 else 0.0
            defined_f1s.append(f1)
            weighted_f1_num += f1 * actual_count
            weighted_f1_den += actual_count

        per_class[level] = {
            "support": actual_count,
            "predicted": pred_count,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }

    return {
        "support": n,
        "labels": list(ORDINAL_LEVELS),
        "confusion_matrix": matrix,
        "exact_accuracy": (exact_matches / n) if n > 0 else None,
        "adjacent_or_exact_accuracy": (adjacent_or_exact / n) if n > 0 else None,
        "mean_absolute_ordinal_error": (abs_error_sum / n) if n > 0 else None,
        "over_prediction_rate": (over_predictions / n) if n > 0 else None,
        "under_prediction_rate": (under_predictions / n) if n > 0 else None,
        "macro_f1": (sum(defined_f1s) / len(defined_f1s)) if defined_f1s else None,
        "weighted_f1": (weighted_f1_num / weighted_f1_den) if weighted_f1_den > 0 else None,
        "per_class": per_class,
    }


def _select_alert_budget_threshold(
    values: Sequence[int],
    target_count: int,
) -> tuple[int | None, int]:
    """Select threshold t (predict positive when x >= t) matching target_count on calibration.

    Candidate set is all distinct integer values in `values` plus `None` (0 alerts).
    Selects the candidate minimizing |predicted_count(t) - target_count|.
    Deterministic tie-breaking: prefer smaller predicted_count (higher/more conservative
    threshold) so monotonicity in target_count is guaranteed.
    """
    n = len(values)
    if n == 0 or target_count <= 0:
        return None, 0
    if target_count >= n:
        return min(0, min(values)), n

    sorted_vals = sorted(values)
    distinct_vals: list[int] = []
    counts_ge: list[int] = []

    idx = 0
    while idx < n:
        val = sorted_vals[idx]
        distinct_vals.append(val)
        counts_ge.append(n - idx)
        while idx < n and sorted_vals[idx] == val:
            idx += 1

    # Candidate list: (threshold, predicted_count)
    candidates: list[tuple[int | None, int]] = list(zip(distinct_vals, counts_ge))
    candidates.append((None, 0))

    best_threshold, best_count = min(
        candidates,
        key=lambda item: (abs(item[1] - target_count), item[1]),
    )
    return best_threshold, best_count


def fit_baseline_thresholds(
    feature_name: str,
    calibration_values: Sequence[int],
    calibration_pr_risk_levels: Sequence[str],
    *,
    source_partition: str = "calibration",
) -> BaselineThresholds:
    """Fit label-free MEDIUM+ and HIGH baseline thresholds on the calibration partition.

    Matches pr-risk's calibration alert budget (predicted positive rate) at MEDIUM+
    and HIGH without inspecting any ground-truth labels.
    """
    if len(calibration_values) != len(calibration_pr_risk_levels):
        raise ValueError("calibration_values and calibration_pr_risk_levels must have equal length")

    n = len(calibration_values)
    if n == 0:
        return BaselineThresholds(
            feature=feature_name,
            source_partition=source_partition,
            medium_plus_threshold=None,
            high_threshold=None,
            target_medium_plus_rate=None,
            achieved_medium_plus_rate=None,
            target_high_rate=None,
            achieved_high_rate=None,
            calibration_size=0,
        )

    normalized_levels = [lvl.upper() for lvl in calibration_pr_risk_levels]
    med_plus_count = sum(1 for lvl in normalized_levels if lvl in {"MEDIUM", "HIGH"})
    high_count = sum(1 for lvl in normalized_levels if lvl == "HIGH")

    med_threshold, med_achieved = _select_alert_budget_threshold(calibration_values, med_plus_count)
    high_threshold, high_achieved = _select_alert_budget_threshold(calibration_values, high_count)

    # Guarantee high threshold is never looser than medium+ threshold.
    if med_threshold is None:
        high_threshold, high_achieved = None, 0
    elif high_threshold is not None and high_threshold < med_threshold:
        high_threshold, high_achieved = med_threshold, med_achieved

    return BaselineThresholds(
        feature=feature_name,
        source_partition=source_partition,
        medium_plus_threshold=med_threshold,
        high_threshold=high_threshold,
        target_medium_plus_rate=med_plus_count / n,
        achieved_medium_plus_rate=med_achieved / n,
        target_high_rate=high_count / n,
        achieved_high_rate=high_achieved / n,
        calibration_size=n,
    )


def apply_baseline_threshold(values: Sequence[int], threshold: int | None) -> list[int]:
    """Apply a discrete baseline threshold (`value >= threshold`, None never triggers)."""
    if threshold is None:
        return [0 for _ in values]
    return [1 if val >= threshold else 0 for val in values]


def apply_baseline_ordinal_levels(
    values: Sequence[int],
    thresholds: BaselineThresholds,
) -> list[str]:
    """Map continuous baseline feature values into ordinal low/medium/high levels."""
    levels: list[str] = []
    for val in values:
        if thresholds.high_threshold is not None and val >= thresholds.high_threshold:
            levels.append("high")
        elif (
            thresholds.medium_plus_threshold is not None
            and val >= thresholds.medium_plus_threshold
        ):
            levels.append("medium")
        else:
            levels.append("low")
    return levels


def percentile(values: Sequence[float | int], q: float) -> float | None:
    """Compute linear-interpolation quantile (R-7 method) for q in [0, 1]."""
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"Quantile q must be in [0, 1], got {q}")
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    weight = pos - lo
    return ordered[lo] * (1.0 - weight) + ordered[hi] * weight


def summarize_quantiles(values: Sequence[float | int]) -> dict[str, float | None]:
    """Compute summary quantiles (min, mean, p50, p75, p90, max) for uncapped_score."""
    if not values:
        return {
            "min": None,
            "mean": None,
            "p50": None,
            "p75": None,
            "p90": None,
            "max": None,
        }
    floats = [float(v) for v in values]
    return {
        "min": min(floats),
        "mean": sum(floats) / len(floats),
        "p50": percentile(floats, 0.50),
        "p75": percentile(floats, 0.75),
        "p90": percentile(floats, 0.90),
        "max": max(floats),
    }


def _saturation_subset(
    capped_scores: Sequence[int],
    uncapped_scores: Sequence[int],
) -> dict[str, Any]:
    n = len(capped_scores)
    saturated = sum(1 for score in capped_scores if score >= 100)
    return {
        "count": n,
        "saturated_count": saturated,
        "saturation_rate": (saturated / n) if n > 0 else None,
        "uncapped_score_quantiles": summarize_quantiles(uncapped_scores),
    }


def saturation_diagnostics(
    capped_scores: Sequence[int],
    uncapped_scores: Sequence[int],
    y_true: Sequence[int],
) -> dict[str, Any]:
    """Compute 100-score saturation rate overall and by positive/negative class."""
    if not (len(capped_scores) == len(uncapped_scores) == len(y_true)):
        raise ValueError("capped_scores, uncapped_scores, and y_true must have equal length")

    for label in y_true:
        if label not in (0, 1):
            raise ValueError(f"Binary label must be 0 or 1, got {label!r}")

    pos_capped = [s for s, y in zip(capped_scores, y_true) if y == 1]
    pos_uncapped = [u for u, y in zip(uncapped_scores, y_true) if y == 1]
    neg_capped = [s for s, y in zip(capped_scores, y_true) if y == 0]
    neg_uncapped = [u for u, y in zip(uncapped_scores, y_true) if y == 0]

    return {
        "overall": _saturation_subset(capped_scores, uncapped_scores),
        "positive_class": _saturation_subset(pos_capped, pos_uncapped),
        "negative_class": _saturation_subset(neg_capped, neg_uncapped),
    }


def per_rule_diagnostics(
    evidence_lists: Sequence[Sequence[Mapping[str, Any]]],
    pr_risk_levels: Sequence[str],
    y_true: Sequence[int],
) -> list[dict[str, Any]]:
    """Compute per-EvidenceItem.rule contribution and noise statistics.

    Tracks scoring evidence items (kind == "scoring"). For each rule, reports:
    - trigger rate overall, on positive class, and on negative class
    - lift ratio P(rule | positive) / P(rule | negative) (None when undefined)
    - mean points contributed overall and when triggered
    - count and share of false-positive HIGH predictions where the rule contributed points
    """
    n = len(evidence_lists)
    if not (n == len(pr_risk_levels) == len(y_true)):
        raise ValueError("evidence_lists, pr_risk_levels, and y_true must have equal length")

    if n == 0:
        return []

    for label in y_true:
        if label not in (0, 1):
            raise ValueError(f"Binary label must be 0 or 1, got {label!r}")

    total_pos = sum(1 for y in y_true if y == 1)
    total_neg = sum(1 for y in y_true if y == 0)
    fp_high_mask = [
        (y == 0 and level.upper() == "HIGH")
        for y, level in zip(y_true, pr_risk_levels)
    ]
    total_fp_high = sum(1 for is_fp in fp_high_mask if is_fp)

    rule_categories: dict[str, str] = {}
    rule_triggered: dict[str, int] = defaultdict(int)
    rule_pos_triggered: dict[str, int] = defaultdict(int)
    rule_neg_triggered: dict[str, int] = defaultdict(int)
    rule_total_points: dict[str, int] = defaultdict(int)
    rule_fp_high_points_count: dict[str, int] = defaultdict(int)

    for items, y, is_fp_high in zip(evidence_lists, y_true, fp_high_mask):
        # Aggregate per-PR so duplicate items for one rule on one PR count once for trigger rate.
        pr_rule_points: dict[str, int] = {}
        for item in items:
            kind = str(item.get("kind", "scoring"))
            if kind != "scoring":
                continue
            rule = str(item["rule"])
            category = str(item.get("category", "unknown"))
            points = int(item.get("points", 0))
            rule_categories.setdefault(rule, category)
            pr_rule_points[rule] = pr_rule_points.get(rule, 0) + points

        for rule, pts in pr_rule_points.items():
            rule_triggered[rule] += 1
            rule_total_points[rule] += pts
            if y == 1:
                rule_pos_triggered[rule] += 1
            else:
                rule_neg_triggered[rule] += 1
            if is_fp_high and pts > 0:
                rule_fp_high_points_count[rule] += 1

    results: list[dict[str, Any]] = []
    for rule in sorted(rule_triggered.keys()):
        trig = rule_triggered[rule]
        pos_trig = rule_pos_triggered[rule]
        neg_trig = rule_neg_triggered[rule]
        total_pts = rule_total_points[rule]
        fp_high_cnt = rule_fp_high_points_count[rule]

        rate_pos = (pos_trig / total_pos) if total_pos > 0 else None
        rate_neg = (neg_trig / total_neg) if total_neg > 0 else None

        lift_ratio: float | None
        lift_note: str | None = None
        if rate_pos is None or rate_neg is None:
            lift_ratio = None
            lift_note = "single_class"
        elif rate_neg == 0.0:
            lift_ratio = None
            lift_note = "zero_negative_triggers" if rate_pos > 0.0 else "zero_triggers"
        else:
            lift_ratio = rate_pos / rate_neg

        results.append(
            {
                "rule": rule,
                "category": rule_categories[rule],
                "triggered_count": trig,
                "trigger_rate": trig / n,
                "positive_triggered_count": pos_trig,
                "negative_triggered_count": neg_trig,
                "trigger_rate_positive": rate_pos,
                "trigger_rate_negative": rate_neg,
                "lift_ratio": lift_ratio,
                "lift_ratio_note": lift_note,
                "total_points": total_pts,
                "mean_points_overall": total_pts / n,
                "mean_points_when_triggered": total_pts / trig,
                "false_positive_high_count": fp_high_cnt,
                "total_false_positive_high": total_fp_high,
                "false_positive_high_share": (
                    (fp_high_cnt / total_fp_high) if total_fp_high > 0 else None
                ),
            }
        )

    return results


def evaluate_binary_target(
    *,
    y_true: Sequence[int],
    pr_risk_scores: Sequence[int],
    pr_risk_uncapped_scores: Sequence[int],
    pr_risk_levels: Sequence[str],
    diff_churn_values: Sequence[int],
    files_changed_values: Sequence[int],
    evidence_lists: Sequence[Sequence[Mapping[str, Any]]],
    churn_thresholds: BaselineThresholds | None,
    files_thresholds: BaselineThresholds | None,
    top_ks: Sequence[int] = DEFAULT_TOP_KS,
    top_pcts: Sequence[float] = DEFAULT_TOP_PCTS,
) -> dict[str, Any]:
    """Compute complete ranking, threshold, saturation, and rule metrics for one binary target."""
    n = len(y_true)
    positives = sum(1 for y in y_true if y == 1)
    negatives = n - positives

    pr_med_plus_pred = [1 if lvl.upper() in {"MEDIUM", "HIGH"} else 0 for lvl in pr_risk_levels]
    pr_high_pred = [1 if lvl.upper() == "HIGH" else 0 for lvl in pr_risk_levels]

    def _pr_thresholds_block() -> dict[str, Any]:
        return {
            "medium_plus": binary_classification_metrics(y_true, pr_med_plus_pred),
            "high": binary_classification_metrics(y_true, pr_high_pred),
        }

    if churn_thresholds is not None:
        churn_threshold_block: dict[str, Any] | None = {
            "medium_plus": binary_classification_metrics(
                y_true,
                apply_baseline_threshold(diff_churn_values, churn_thresholds.medium_plus_threshold),
            ),
            "high": binary_classification_metrics(
                y_true,
                apply_baseline_threshold(diff_churn_values, churn_thresholds.high_threshold),
            ),
        }
    else:
        churn_threshold_block = None

    if files_thresholds is not None:
        files_threshold_block: dict[str, Any] | None = {
            "medium_plus": binary_classification_metrics(
                y_true,
                apply_baseline_threshold(files_changed_values, files_thresholds.medium_plus_threshold),
            ),
            "high": binary_classification_metrics(
                y_true,
                apply_baseline_threshold(files_changed_values, files_thresholds.high_threshold),
            ),
        }
    else:
        files_threshold_block = None

    return {
        "support": n,
        "positives": positives,
        "negatives": negatives,
        "prevalence": (positives / n) if n > 0 else None,
        "models": {
            "pr_risk_score": {
                "ranking": ranking_metrics(
                    y_true, pr_risk_scores, top_ks=top_ks, top_pcts=top_pcts
                ),
                "thresholds": _pr_thresholds_block(),
            },
            "pr_risk_uncapped_score": {
                "ranking": ranking_metrics(
                    y_true, pr_risk_uncapped_scores, top_ks=top_ks, top_pcts=top_pcts
                ),
                "thresholds": _pr_thresholds_block(),
            },
            "diff_churn_baseline": {
                "ranking": ranking_metrics(
                    y_true, diff_churn_values, top_ks=top_ks, top_pcts=top_pcts
                ),
                "thresholds": churn_threshold_block,
            },
            "files_changed_baseline": {
                "ranking": ranking_metrics(
                    y_true, files_changed_values, top_ks=top_ks, top_pcts=top_pcts
                ),
                "thresholds": files_threshold_block,
            },
        },
        "saturation": saturation_diagnostics(pr_risk_scores, pr_risk_uncapped_scores, y_true),
        "per_rule_diagnostics": per_rule_diagnostics(evidence_lists, pr_risk_levels, y_true),
    }
