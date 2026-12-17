from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
from typing import Any

import pytest

from benchmarks import evaluate as ev
from benchmarks import metrics as bm


# ---------------------------------------------------------------------------
# Helpers for synthetic manifests, predictions, and Git repositories
# ---------------------------------------------------------------------------


def _make_sha(seed: int) -> str:
    return f"{seed:040x}"


def _make_entry(
    *,
    entry_id: str,
    repo: str = "acme/cpp-lib",
    pr_number: int = 1,
    merged_at: str = "2023-01-01T00:00:00Z",
    partition: str = "calibration",
    stratum: str = "chronological_window",
    has_regression: bool = False,
    outcome_type: str | None = None,
    reviewer_level: str = "low",
    base_sha: str | None = None,
    merge_base_sha: str | None = None,
    head_sha: str | None = None,
) -> dict[str, Any]:
    mb = merge_base_sha or _make_sha(pr_number * 10 + 1)
    bs = base_sha or mb
    hd = head_sha or _make_sha(pr_number * 10 + 2)
    resolved_outcome_type = outcome_type or ("regression_fix" if has_regression else "none")
    return {
        "id": entry_id,
        "repository": repo,
        "repo_url": f"https://github.com/{repo}",
        "pr_number": pr_number,
        "pr_url": f"https://github.com/{repo}/pull/{pr_number}",
        "title": f"Synthetic PR #{pr_number}",
        "merged_at": merged_at,
        "base_ref": "main",
        "base_sha": bs,
        "head_sha": hd,
        "merge_base_sha": mb,
        "sampling_stratum": stratum,
        "sampling_metadata": {
            "query_source": "synthetic",
            "stratum_index": pr_number - 1,
            "window_start": "2022-01-01T00:00:00Z",
            "window_end": "2025-12-31T23:59:59Z",
        },
        "partition": partition,
        "documented_outcome": {
            "has_observed_regression": has_regression,
            "outcome_type": resolved_outcome_type,
            "outcome_reference_url": (
                f"https://github.com/{repo}/pull/{pr_number + 1000}" if has_regression else None
            ),
            "outcome_justification": "Synthetic ground-truth outcome justification for unit tests.",
        },
        "reviewer_risk": {
            "risk_level": reviewer_level,
            "justification": "Synthetic technical review risk rationale without circular references.",
        },
    }


def _make_manifest(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "methodology_version": "1.0",
        "methodology_doc": "benchmarks/METHODOLOGY.md",
        "created_at": "2026-12-15T00:00:00Z",
        "blind_labeling_attestation": "Synthetic fixture created without consulting risk scores.",
        "sampling_protocol": {
            "window_start": "2022-01-01T00:00:00Z",
            "window_end": "2025-12-31T23:59:59Z",
            "strata": {
                "chronological_window": "Synthetic natural-prevalence stratum.",
                "outcome_enriched": "Synthetic outcome-enriched stratum.",
            },
            "partition_rule": "Earliest 60% calibration, latest 40% held_out per (repo, stratum).",
            "repositories": [],
        },
        "entries": entries,
    }


def _make_prediction(
    entry: dict[str, Any],
    *,
    score: int,
    uncapped_score: int | None = None,
    level: str | None = None,
    total_churn: int = 10,
    files_changed: int = 1,
    evidence: list[dict[str, Any]] | None = None,
) -> ev.EntryPrediction:
    uncapped = score if uncapped_score is None else uncapped_score
    resolved_level = level or ("HIGH" if score >= 70 else ("MEDIUM" if score >= 40 else "LOW"))
    return ev.EntryPrediction(
        entry_id=entry["id"],
        repository=entry["repository"],
        pr_number=entry["pr_number"],
        partition=entry["partition"],
        sampling_stratum=entry["sampling_stratum"],
        merge_base_sha=entry["merge_base_sha"],
        head_sha=entry["head_sha"],
        score=score,
        uncapped_score=uncapped,
        level=resolved_level,
        total_churn=total_churn,
        files_changed=files_changed,
        lines_added=total_churn,
        lines_deleted=0,
        binary_files_changed=0,
        evidence=tuple(evidence or ()),
    )


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout.strip()


def _commit_files(repo: Path, files: dict[str, str], message: str) -> str:
    for rel_path, content in files.items():
        target = repo / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Benchmark Tester")
    _git(repo, "config", "user.email", "bench@example.com")
    return _commit_files(
        repo,
        {
            "README.md": "# Demo C++ Library\n",
            "CMakeLists.txt": "cmake_minimum_required(VERSION 3.16)\nproject(demo)\nadd_library(demo src/core.cpp)\n",
            "include/demo/api.hpp": "#pragma once\nnamespace demo { int compute(int x); }\n",
            "src/core.cpp": "#include \"demo/api.hpp\"\nnamespace demo { int compute(int x) { return x + 1; } }\n",
            "tests/core_test.cpp": "#include \"demo/api.hpp\"\nint main() { return demo::compute(1) == 2 ? 0 : 1; }\n",
        },
        "Initial commit",
    )


# ---------------------------------------------------------------------------
# 1. Metric calculation unit tests (including edge cases and ties)
# ---------------------------------------------------------------------------


def test_average_precision_and_roc_auc_exact_and_tie_invariant() -> None:
    # Perfect ranking
    assert bm.average_precision([1, 1, 0, 0], [90, 80, 20, 10]) == pytest.approx(1.0)
    assert bm.roc_auc([1, 1, 0, 0], [90, 80, 20, 10]) == pytest.approx(1.0)

    # Inverted ranking
    assert bm.roc_auc([1, 1, 0, 0], [10, 20, 80, 90]) == pytest.approx(0.0)

    # Constant scores -> PR-AUC equals prevalence, ROC-AUC equals 0.5
    y_const = [1, 0, 0, 0, 1]
    assert bm.average_precision(y_const, [100, 100, 100, 100, 100]) == pytest.approx(0.4)
    assert bm.roc_auc(y_const, [100, 100, 100, 100, 100]) == pytest.approx(0.5)

    # Tied score groups: exact order invariance across permutations
    # Group 1 (score 100): 1 pos, 1 neg -> cum_tp=1, cum_fp=1, R=0.5, P=0.5 -> +0.25
    # Group 2 (score 50):  1 pos, 1 neg -> cum_tp=2, cum_fp=2, R=1.0, P=0.5 -> +0.25 => AP=0.5
    # ROC-AUC: group1 neg ties 1 pos (0.5), group2 neg loses to 1 pos & ties 1 pos (1.5) => 2.0 / 4 = 0.5
    y_a = [1, 0, 1, 0]
    s_a = [100, 100, 50, 50]
    y_b = [0, 1, 0, 1]
    s_b = [100, 100, 50, 50]
    assert bm.average_precision(y_a, s_a) == pytest.approx(0.5)
    assert bm.average_precision(y_b, s_b) == pytest.approx(0.5)
    assert bm.roc_auc(y_a, s_a) == pytest.approx(0.5)
    assert bm.roc_auc(y_b, s_b) == pytest.approx(0.5)

    # Non-trivial tied example:
    # Score 90: (1 pos, 0 neg) -> R=0.5, P=1.0 -> +0.5
    # Score 70: (1 pos, 2 neg) -> R=1.0, P=2/4=0.5 -> +0.25 => AP=0.75
    # ROC-AUC: 2 negs at 70 each lose to 1 pos at 90 and tie 1 pos at 70 => 2 * 1.5 / (2*2) = 0.75
    assert bm.average_precision([1, 0, 1, 0], [90, 70, 70, 70]) == pytest.approx(0.75)
    assert bm.roc_auc([1, 0, 1, 0], [90, 70, 70, 70]) == pytest.approx(0.75)


def test_ranking_metrics_single_class_and_empty_edge_cases() -> None:
    # Empty
    assert bm.average_precision([], []) is None
    assert bm.roc_auc([], []) is None
    empty_rank = bm.ranking_metrics([], [])
    assert empty_rank["pr_auc"] is None
    assert empty_rank["roc_auc"] is None
    assert empty_rank["at_k"]["5"]["precision"] is None
    assert empty_rank["at_k"]["5"]["effective_k"] == 0
    assert empty_rank["at_budget_pct"]["10%"]["effective_k"] == 0

    # All negative (0 positives) — occurs in real dataset calibration chronological_window!
    assert bm.average_precision([0, 0, 0], [80, 40, 10]) is None
    assert bm.roc_auc([0, 0, 0], [80, 40, 10]) is None
    zero_pos_k = bm.precision_recall_at_k([0, 0, 0], [80, 40, 10], k=2)
    assert zero_pos_k["precision"] == pytest.approx(0.0)
    assert zero_pos_k["recall"] is None

    # All positive (0 negatives)
    assert bm.average_precision([1, 1, 1], [80, 40, 10]) == pytest.approx(1.0)
    assert bm.roc_auc([1, 1, 1], [80, 40, 10]) is None

    # Invalid inputs raise ValueError
    with pytest.raises(ValueError):
        bm.average_precision([1, 0], [10])
    with pytest.raises(ValueError):
        bm.average_precision([2], [10])
    with pytest.raises(ValueError):
        bm.average_precision([1], [math.nan])
    with pytest.raises(ValueError):
        bm.precision_recall_at_k([1, 0], [10, 5], k=0)


def test_precision_recall_at_k_tie_averaging_and_budget_pct() -> None:
    # 4 items saturated at score 100 (2 pos, 2 neg), 2 items at score 20 (0 pos, 2 neg)
    # Asking for k=2 splits the score-100 group -> expected_tp = 2 * (2/4) = 1.0
    # Order of tied items must not matter!
    y1 = [1, 1, 0, 0, 0, 0]
    y2 = [0, 0, 1, 1, 0, 0]
    scores = [100, 100, 100, 100, 20, 20]

    r1 = bm.precision_recall_at_k(y1, scores, k=2)
    r2 = bm.precision_recall_at_k(y2, scores, k=2)
    assert r1 == r2
    assert r1["effective_k"] == 2
    assert r1["expected_tp"] == pytest.approx(1.0)
    assert r1["precision"] == pytest.approx(0.5)
    assert r1["recall"] == pytest.approx(0.5)
    assert r1["boundary_tie_split"] is True
    assert r1["boundary_tie_group_size"] == 4

    # k > n clamps to effective_k = n
    r_large = bm.precision_recall_at_k(y1, scores, k=20)
    assert r_large["requested_k"] == 20
    assert r_large["effective_k"] == 6
    assert r_large["precision"] == pytest.approx(2 / 6)
    assert r_large["recall"] == pytest.approx(1.0)
    assert r_large["boundary_tie_split"] is False

    # Budget percentages use ceil(pct * n)
    rm = bm.ranking_metrics(y1, scores, top_ks=(2,), top_pcts=(0.10, 0.20))
    assert rm["at_budget_pct"]["10%"]["effective_k"] == 1  # ceil(0.6) = 1
    assert rm["at_budget_pct"]["20%"]["effective_k"] == 2  # ceil(1.2) = 2


def test_binary_and_ordinal_classification_metrics_and_edge_cases() -> None:
    # Standard binary case: tp=2, fp=1, tn=3, fn=1
    m = bm.binary_classification_metrics([1, 1, 1, 0, 0, 0, 0], [1, 1, 0, 1, 0, 0, 0])
    assert m["confusion_matrix"] == {"tp": 2, "fp": 1, "tn": 3, "fn": 1}
    assert m["precision"] == pytest.approx(2 / 3)
    assert m["recall"] == pytest.approx(2 / 3)
    assert m["f1"] == pytest.approx(2 / 3)
    assert m["fpr"] == pytest.approx(1 / 4)
    assert m["fnr"] == pytest.approx(1 / 3)
    assert m["predicted_positive_rate"] == pytest.approx(3 / 7)

    # Zero predicted positives with positive truth
    m_zero_pred = bm.binary_classification_metrics([1, 0, 0], [0, 0, 0])
    assert m_zero_pred["precision"] is None
    assert m_zero_pred["recall"] == pytest.approx(0.0)
    assert m_zero_pred["f1"] == pytest.approx(0.0)
    assert m_zero_pred["fnr"] == pytest.approx(1.0)
    assert m_zero_pred["fpr"] == pytest.approx(0.0)

    # Zero positive truth
    m_zero_pos = bm.binary_classification_metrics([0, 0, 0], [1, 0, 0])
    assert m_zero_pos["precision"] == pytest.approx(0.0)
    assert m_zero_pos["recall"] is None
    assert m_zero_pos["f1"] is None
    assert m_zero_pos["fnr"] is None
    assert m_zero_pos["fpr"] == pytest.approx(1 / 3)

    # Ordinal 3-class confusion matrix
    ord_m = bm.ordinal_confusion_metrics(
        ["low", "low", "medium", "high"],
        ["low", "high", "medium", "medium"],
    )
    assert ord_m["confusion_matrix"] == {
        "low": {"low": 1, "medium": 0, "high": 1},
        "medium": {"low": 0, "medium": 1, "high": 0},
        "high": {"low": 0, "medium": 1, "high": 0},
    }
    assert ord_m["exact_accuracy"] == pytest.approx(0.5)
    assert ord_m["adjacent_or_exact_accuracy"] == pytest.approx(0.75)
    assert ord_m["mean_absolute_ordinal_error"] == pytest.approx((0 + 2 + 0 + 1) / 4)
    assert ord_m["over_prediction_rate"] == pytest.approx(0.25)
    assert ord_m["under_prediction_rate"] == pytest.approx(0.25)

    # Empty ordinal
    ord_empty = bm.ordinal_confusion_metrics([], [])
    assert ord_empty["exact_accuracy"] is None
    assert ord_empty["macro_f1"] is None


def test_baseline_threshold_fitting_and_monotonicity() -> None:
    # Calibration: 5 items; pr-risk predicts 3 MEDIUM+ (60%) and 1 HIGH (20%)
    churn = [5, 20, 50, 120, 500]
    pr_levels = ["LOW", "LOW", "MEDIUM", "MEDIUM", "HIGH"]
    t = bm.fit_baseline_thresholds("total_churn", churn, pr_levels)
    assert t.source_partition == "calibration"
    assert t.medium_plus_threshold == 50
    assert t.high_threshold == 500
    assert t.target_medium_plus_rate == pytest.approx(0.6)
    assert t.achieved_medium_plus_rate == pytest.approx(0.6)
    assert t.target_high_rate == pytest.approx(0.2)
    assert t.achieved_high_rate == pytest.approx(0.2)

    assert bm.apply_baseline_threshold([10, 50, 499, 500], t.medium_plus_threshold) == [0, 1, 1, 1]
    assert bm.apply_baseline_threshold([10, 50, 499, 500], t.high_threshold) == [0, 0, 0, 1]
    assert bm.apply_baseline_ordinal_levels([10, 50, 499, 500], t) == [
        "low",
        "medium",
        "medium",
        "high",
    ]

    # Zero alerts -> None thresholds (never trigger)
    t_zero = bm.fit_baseline_thresholds("files_changed", [1, 2, 3], ["LOW", "LOW", "LOW"])
    assert t_zero.medium_plus_threshold is None
    assert t_zero.high_threshold is None
    assert bm.apply_baseline_threshold([1, 100], t_zero.medium_plus_threshold) == [0, 0]

    # Serialization round-trip
    assert bm.BaselineThresholds.from_dict(t.to_dict()) == t


def test_saturation_and_per_rule_diagnostics() -> None:
    capped = [100, 100, 75, 20]
    uncapped = [140, 110, 75, 20]
    y = [1, 0, 0, 0]

    sat = bm.saturation_diagnostics(capped, uncapped, y)
    assert sat["overall"]["saturation_rate"] == pytest.approx(0.5)
    assert sat["positive_class"]["saturation_rate"] == pytest.approx(1.0)
    assert sat["negative_class"]["saturation_rate"] == pytest.approx(1 / 3)
    assert sat["overall"]["uncapped_score_quantiles"]["max"] == pytest.approx(140.0)
    assert sat["overall"]["uncapped_score_quantiles"]["p50"] == pytest.approx((75 + 110) / 2)

    # Per-rule diagnostics: observation items must be excluded; FP-HIGH share computed accurately
    ev_lists = [
        [
            {"kind": "scoring", "rule": "header_api_files_changed", "category": "api", "points": 25},
            {"kind": "observation", "rule": "api_patch_signal", "category": "api", "points": 0},
            {"kind": "scoring", "rule": "cmake_files_changed", "category": "cmake", "points": 25},
        ],
        [
            {"kind": "scoring", "rule": "header_api_files_changed", "category": "api", "points": 25},
            {"kind": "scoring", "rule": "missing_tests", "category": "tests", "points": 25},
        ],
        [
            {"kind": "scoring", "rule": "missing_tests", "category": "tests", "points": 25},
        ],
        [
            {"kind": "scoring", "rule": "source_files_changed", "category": "source", "points": 5},
        ],
    ]
    levels = ["HIGH", "HIGH", "HIGH", "LOW"]  # FP-HIGH entries are indices 1 and 2 (total=2)

    rules = {r["rule"]: r for r in bm.per_rule_diagnostics(ev_lists, levels, y)}
    assert "api_patch_signal" not in rules  # observation excluded

    # header_api_files_changed: triggered on idx 0 (pos) and idx 1 (neg, FP-HIGH)
    hdr = rules["header_api_files_changed"]
    assert hdr["triggered_count"] == 2
    assert hdr["trigger_rate"] == pytest.approx(0.5)
    assert hdr["trigger_rate_positive"] == pytest.approx(1.0)
    assert hdr["trigger_rate_negative"] == pytest.approx(1 / 3)
    assert hdr["lift_ratio"] == pytest.approx(3.0)
    assert hdr["mean_points_overall"] == pytest.approx(12.5)
    assert hdr["false_positive_high_count"] == 1
    assert hdr["total_false_positive_high"] == 2
    assert hdr["false_positive_high_share"] == pytest.approx(0.5)

    # cmake_files_changed: only on positive -> zero_negative_triggers (no Inf!)
    cmake = rules["cmake_files_changed"]
    assert cmake["lift_ratio"] is None
    assert cmake["lift_ratio_note"] == "zero_negative_triggers"
    assert cmake["false_positive_high_share"] == pytest.approx(0.0)

    # missing_tests: on both FP-HIGH items -> share 1.0
    mt = rules["missing_tests"]
    assert mt["false_positive_high_share"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 2. Manifest validation tests
# ---------------------------------------------------------------------------


def test_real_dataset_manifest_passes_strict_validation() -> None:
    manifest = ev.load_and_validate_manifest(
        ev.DEFAULT_DATASET_PATH, verify_partition_rule=True
    )
    assert len(manifest["entries"]) >= 100


def test_manifest_validation_rejects_leakage_and_invalid_entries() -> None:
    valid_entry = _make_entry(entry_id="acme-1", pr_number=1)

    # Forbidden leakage key inside entry
    leaked = dict(valid_entry)
    leaked["score"] = 55
    with pytest.raises(ev.BenchmarkError, match="forbidden pr-risk leakage keys"):
        ev.validate_manifest(_make_manifest([leaked]))

    # head_sha == merge_base_sha
    same_sha = _make_entry(
        entry_id="acme-2", pr_number=2, merge_base_sha=_make_sha(9), head_sha=_make_sha(9)
    )
    with pytest.raises(ev.BenchmarkError, match="head_sha must differ"):
        ev.validate_manifest(_make_manifest([same_sha]))

    # Inconsistent documented_outcome
    bad_outcome = _make_entry(entry_id="acme-3", pr_number=3, has_regression=True, outcome_type="none")
    with pytest.raises(ev.BenchmarkError, match="inconsistent has_observed_regression"):
        ev.validate_manifest(_make_manifest([bad_outcome]))

    # outcome_enriched with has_observed_regression=False
    bad_stratum = _make_entry(
        entry_id="acme-4",
        pr_number=4,
        stratum="outcome_enriched",
        has_regression=False,
        outcome_type="none",
    )
    with pytest.raises(ev.BenchmarkError, match="outcome_enriched entry must have"):
        ev.validate_manifest(_make_manifest([bad_stratum]))

    # Partition rule violation detected when verify_partition_rule=True
    e1 = _make_entry(
        entry_id="acme-10", pr_number=10, merged_at="2023-01-01T00:00:00Z", partition="held_out"
    )
    e2 = _make_entry(
        entry_id="acme-11", pr_number=11, merged_at="2023-06-01T00:00:00Z", partition="calibration"
    )
    with pytest.raises(ev.BenchmarkError, match="violates 60/40 chronological rule"):
        ev.validate_manifest(_make_manifest([e1, e2]), verify_partition_rule=True)


# ---------------------------------------------------------------------------
# 3. Partition isolation, Tier 1 vs Tier 2 separation, and baseline leakage guards
# ---------------------------------------------------------------------------


def test_partition_isolation_calibration_never_touches_held_out(tmp_path: Path) -> None:
    cal_entries = [
        _make_entry(
            entry_id="cal-1",
            pr_number=1,
            merged_at="2022-01-01T00:00:00Z",
            partition="calibration",
            stratum="chronological_window",
            has_regression=False,
            reviewer_level="low",
        ),
        _make_entry(
            entry_id="cal-2",
            pr_number=2,
            merged_at="2022-06-01T00:00:00Z",
            partition="calibration",
            stratum="chronological_window",
            has_regression=False,
            reviewer_level="high",  # High reviewer risk WITHOUT regression!
        ),
        _make_entry(
            entry_id="cal-3",
            pr_number=3,
            merged_at="2023-01-01T00:00:00Z",
            partition="calibration",
            stratum="outcome_enriched",
            has_regression=True,
            reviewer_level="medium",  # Observed regression WITHOUT high reviewer risk!
        ),
    ]
    ho_entries = [
        _make_entry(
            entry_id="ho-1",
            pr_number=4,
            merged_at="2024-01-01T00:00:00Z",
            partition="held_out",
            stratum="chronological_window",
            has_regression=False,
            reviewer_level="low",
        ),
        _make_entry(
            entry_id="ho-2",
            pr_number=5,
            merged_at="2024-06-01T00:00:00Z",
            partition="held_out",
            stratum="outcome_enriched",
            has_regression=True,
            reviewer_level="high",
        ),
    ]
    manifest = _make_manifest(cal_entries + ho_entries)

    analyzed_ids: list[str] = []

    def fake_analyzer(entry: dict[str, Any], _repo_path: Path) -> ev.EntryPrediction:
        assert entry["partition"] == "calibration", "held_out entry leaked into calibration run!"
        analyzed_ids.append(entry["id"])
        score_map = {"cal-1": 15, "cal-2": 85, "cal-3": 55}
        churn_map = {"cal-1": 5, "cal-2": 200, "cal-3": 80}
        return _make_prediction(
            entry,
            score=score_map[entry["id"]],
            total_churn=churn_map[entry["id"]],
            files_changed=2 if entry["id"] != "cal-1" else 1,
        )

    fake_repo = tmp_path / "dummy_repo"
    fake_repo.mkdir()

    class NoGitRepoCache(ev.RepoCache):
        def ensure_repository(self, repository, repo_url, entries):
            assert all(e["partition"] == "calibration" for e in entries)
            return fake_repo

    report, scoped_preds, thresholds = ev.run_evaluation(
        manifest,
        partition="calibration",
        repo_cache=NoGitRepoCache(),
        analyzer=fake_analyzer,
    )

    assert sorted(analyzed_ids) == ["cal-1", "cal-2", "cal-3"]
    assert set(scoped_preds.keys()) == {"cal-1", "cal-2", "cal-3"}
    assert report["evaluated_partitions"] == ["calibration"]
    assert list(report["partitions"].keys()) == ["calibration"]
    assert thresholds is not None

    # Verify Tier 1 (documented_outcome) and Tier 2 (reviewer_risk) are strictly separate
    cal_all = report["partitions"]["calibration"]["all_strata"]
    assert cal_all["documented_outcome"]["positives"] == 1
    assert cal_all["reviewer_risk"]["high"]["positives"] == 1
    assert cal_all["reviewer_risk"]["elevated"]["positives"] == 2
    # In this fixture, cal-2 (score 85) is reviewer_risk=high (y_rev_high=1) but y_outcome=0,
    # whereas cal-3 (score 55) is y_outcome=1 but y_rev_high=0 -> PR-AUCs MUST differ!
    assert cal_all["reviewer_risk"]["high"]["models"]["pr_risk_score"]["ranking"]["pr_auc"] == pytest.approx(1.0)
    assert cal_all["documented_outcome"]["models"]["pr_risk_score"]["ranking"]["pr_auc"] == pytest.approx(0.5)

    # Natural-prevalence chronological_window has 0 regressions -> PR-AUC is None (no crash!)
    cal_cw = report["partitions"]["calibration"]["chronological_window"]
    assert cal_cw["sample_size"] == 2
    assert cal_cw["documented_outcome"]["positives"] == 0
    assert cal_cw["documented_outcome"]["models"]["pr_risk_score"]["ranking"]["pr_auc"] is None
    assert cal_cw["reviewer_risk"]["high"]["positives"] == 1
    assert cal_cw["reviewer_risk"]["high"]["models"]["pr_risk_score"]["ranking"]["pr_auc"] == pytest.approx(1.0)


def test_partition_all_uses_calibration_only_thresholds_and_never_pools() -> None:
    entries = [
        _make_entry(
            entry_id="c1", pr_number=1, partition="calibration", stratum="chronological_window",
            has_regression=False, reviewer_level="low",
        ),
        _make_entry(
            entry_id="c2", pr_number=2, partition="calibration", stratum="outcome_enriched",
            has_regression=True, reviewer_level="high",
        ),
        _make_entry(
            entry_id="h1", pr_number=3, partition="held_out", stratum="chronological_window",
            has_regression=False, reviewer_level="low",
        ),
        _make_entry(
            entry_id="h2", pr_number=4, partition="held_out", stratum="outcome_enriched",
            has_regression=True, reviewer_level="high",
        ),
    ]
    manifest = _make_manifest(entries)
    preds = {
        "c1": _make_prediction(entries[0], score=10, total_churn=10, files_changed=1),
        "c2": _make_prediction(entries[1], score=80, total_churn=100, files_changed=5),
        # Held-out has wildly different churn scale; thresholds MUST still come only from calibration!
        "h1": _make_prediction(entries[2], score=20, total_churn=5000, files_changed=50),
        "h2": _make_prediction(entries[3], score=90, total_churn=9000, files_changed=90),
    }

    report, _scoped, thresholds = ev.run_evaluation(
        manifest, partition="all", predictions=preds
    )
    assert report["evaluated_partitions"] == ["calibration", "held_out"]
    assert set(report["partitions"].keys()) == {"calibration", "held_out"}
    assert "combined" not in report["partitions"]
    assert thresholds is not None
    # Calibration churn values are [10, 100], pr-risk has 1 HIGH and 1 MEDIUM+ -> threshold MUST be 100
    assert thresholds["diff_churn_baseline"].medium_plus_threshold == 100
    assert thresholds["diff_churn_baseline"].high_threshold == 100
    assert thresholds["diff_churn_baseline"].source_partition == "calibration"
    # On held_out, both h1 (5000) and h2 (9000) exceed calibration threshold 100 -> 2 predicted positives
    ho_churn_high = report["partitions"]["held_out"]["all_strata"]["documented_outcome"]["models"][
        "diff_churn_baseline"
    ]["thresholds"]["high"]
    assert ho_churn_high["predicted_positives"] == 2


def test_held_out_only_manifest_never_fits_baseline_thresholds_on_held_out(tmp_path: Path) -> None:
    entries = [
        _make_entry(
            entry_id="h1", pr_number=1, partition="held_out", stratum="chronological_window",
            has_regression=False, reviewer_level="low",
        ),
        _make_entry(
            entry_id="h2", pr_number=2, partition="held_out", stratum="outcome_enriched",
            has_regression=True, reviewer_level="high",
        ),
    ]
    manifest = _make_manifest(entries)
    preds = {
        "h1": _make_prediction(entries[0], score=10, total_churn=10, files_changed=1),
        "h2": _make_prediction(entries[1], score=80, total_churn=200, files_changed=6),
    }

    report, _scoped, thresholds = ev.run_evaluation(
        manifest, partition="held_out", predictions=preds
    )
    assert thresholds is None
    assert report["baseline_thresholds"] is None
    assert report["baseline_thresholds_source"] == "unavailable_no_calibration_partition"
    ho_models = report["partitions"]["held_out"]["all_strata"]["documented_outcome"]["models"]
    assert ho_models["diff_churn_baseline"]["thresholds"] is None
    assert ho_models["files_changed_baseline"]["thresholds"] is None
    # Ranking metrics (threshold-free) are still computed cleanly!
    assert ho_models["diff_churn_baseline"]["ranking"]["pr_auc"] == pytest.approx(1.0)

    # Also verify external baseline thresholds reject non-calibration source_partition
    bad_thresh_path = tmp_path / "bad-thresholds.json"
    bad_thresh_path.write_text(
        json.dumps(
            {
                "baseline_thresholds": {
                    "diff_churn_baseline": bm.fit_baseline_thresholds(
                        "total_churn", [10, 200], ["LOW", "HIGH"], source_partition="held_out"
                    ).to_dict(),
                    "files_changed_baseline": bm.fit_baseline_thresholds(
                        "files_changed", [1, 6], ["LOW", "HIGH"], source_partition="held_out"
                    ).to_dict(),
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ev.BenchmarkError, match="must originate from 'calibration'"):
        ev.load_baseline_thresholds_file(bad_thresh_path)


# ---------------------------------------------------------------------------
# 4. End-to-end synthetic Git repository + CLI + report formatting tests
# ---------------------------------------------------------------------------


def test_end_to_end_cli_on_synthetic_git_repo_and_offline_replay(tmp_path: Path) -> None:
    repo = tmp_path / "demo-cpp"
    base_initial = _init_git_repo(repo)

    # PR 1 (calibration, chronological_window): Docs-only change (low risk, no regression)
    _git(repo, "checkout", "-b", "pr-1", base_initial)
    pr1_head = _commit_files(repo, {"README.md": "# Demo C++ Library\nUpdated docs.\n"}, "Docs update")

    # Advance main so base_sha != merge_base_sha for PR 2 (tests merge-base accuracy!)
    _git(repo, "checkout", "main")
    main_advanced = _commit_files(repo, {"CHANGELOG.md": "## Unreleased\n"}, "Advance main")

    # PR 2 (calibration, outcome_enriched): Branched from base_initial (so merge_base != main_advanced!)
    # Modifies CMakeLists.txt + public header without tests -> HIGH pr-risk score
    _git(repo, "checkout", "-b", "pr-2", base_initial)
    pr2_head = _commit_files(
        repo,
        {
            "CMakeLists.txt": (
                "cmake_minimum_required(VERSION 3.16)\n"
                "project(demo)\n"
                "find_package(Threads REQUIRED)\n"
                "add_library(demo SHARED src/core.cpp)\n"
                "target_link_libraries(demo PUBLIC Threads::Threads)\n"
            ),
            "include/demo/api.hpp": (
                "#pragma once\n"
                "namespace demo {\n"
                "int compute(int x, int scale);\n"
                "}\n"
            ),
        },
        "Break API and link deps without tests",
    )

    # PR 3 (held_out, chronological_window): Source + matching test update
    _git(repo, "checkout", "-b", "pr-3", main_advanced)
    pr3_head = _commit_files(
        repo,
        {
            "src/core.cpp": "#include \"demo/api.hpp\"\nnamespace demo { int compute(int x) { return x + 2; } }\n",
            "tests/core_test.cpp": "#include \"demo/api.hpp\"\nint main() { return demo::compute(1) == 3 ? 0 : 1; }\n",
        },
        "Update compute with unit test",
    )

    # PR 4 (held_out, outcome_enriched): Large header + source change without tests
    _git(repo, "checkout", "-b", "pr-4", main_advanced)
    large_body = "\n".join(f"int helper_{i}(int v) {{ return v + {i}; }}" for i in range(120))
    pr4_head = _commit_files(
        repo,
        {
            "include/demo/api.hpp": f"#pragma once\nnamespace demo {{\nint compute(int x);\n{large_body}\n}}\n",
            "src/core.cpp": f"#include \"demo/api.hpp\"\nnamespace demo {{\n{large_body}\n}}\n",
        },
        "Large untested API expansion",
    )

    manifest = _make_manifest(
        [
            _make_entry(
                entry_id="acme-demo-pr-1",
                repo="acme/demo",
                pr_number=1,
                merged_at="2022-03-01T00:00:00Z",
                partition="calibration",
                stratum="chronological_window",
                has_regression=False,
                reviewer_level="low",
                base_sha=base_initial,
                merge_base_sha=base_initial,
                head_sha=pr1_head,
            ),
            _make_entry(
                entry_id="acme-demo-pr-2",
                repo="acme/demo",
                pr_number=2,
                merged_at="2022-09-01T00:00:00Z",
                partition="calibration",
                stratum="outcome_enriched",
                has_regression=True,
                outcome_type="revert",
                reviewer_level="high",
                base_sha=main_advanced,  # intentionally differs from merge_base_sha!
                merge_base_sha=base_initial,
                head_sha=pr2_head,
            ),
            _make_entry(
                entry_id="acme-demo-pr-3",
                repo="acme/demo",
                pr_number=3,
                merged_at="2024-03-01T00:00:00Z",
                partition="held_out",
                stratum="chronological_window",
                has_regression=False,
                reviewer_level="medium",
                base_sha=main_advanced,
                merge_base_sha=main_advanced,
                head_sha=pr3_head,
            ),
            _make_entry(
                entry_id="acme-demo-pr-4",
                repo="acme/demo",
                pr_number=4,
                merged_at="2024-09-01T00:00:00Z",
                partition="held_out",
                stratum="outcome_enriched",
                has_regression=True,
                outcome_type="regression_fix",
                reviewer_level="high",
                base_sha=main_advanced,
                merge_base_sha=main_advanced,
                head_sha=pr4_head,
            ),
        ]
    )

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    json_out = tmp_path / "report.json"
    md_out = tmp_path / "report.md"
    preds_out = tmp_path / "preds.json"
    thresh_out = tmp_path / "thresholds.json"
    text_out = tmp_path / "report.txt"

    rc = ev.main(
        [
            "--dataset",
            str(manifest_path),
            "--partition",
            "all",
            "--verify-partition-rule",
            "--repo-map",
            f"acme/demo={repo}",
            "--offline",
            "--format",
            "text",
            "--output",
            str(text_out),
            "--json-out",
            str(json_out),
            "--markdown-out",
            str(md_out),
            "--save-predictions",
            str(preds_out),
            "--save-baseline-thresholds",
            str(thresh_out),
        ]
    )
    assert rc == 0

    # Strict JSON (no NaN/Infinity)
    report_data = json.loads(json_out.read_text(encoding="utf-8"))
    assert report_data["evaluated_partitions"] == ["calibration", "held_out"]
    assert len(report_data["limitations"]) == 6

    # Check real pr-risk scores reflect actual diffs accurately
    saved_preds = {p["entry_id"]: p for p in json.loads(preds_out.read_text(encoding="utf-8"))["predictions"]}
    assert saved_preds["acme-demo-pr-1"]["score"] == 0
    assert saved_preds["acme-demo-pr-1"]["level"] == "LOW"
    assert saved_preds["acme-demo-pr-2"]["level"] == "HIGH"
    assert saved_preds["acme-demo-pr-2"]["uncapped_score"] >= 100
    assert saved_preds["acme-demo-pr-2"]["score"] == 100
    # Verify PR 2 diff excluded CHANGELOG.md from main_advanced (merge_base_sha..head_sha only!)
    assert saved_preds["acme-demo-pr-2"]["files_changed"] == 2
    assert saved_preds["acme-demo-pr-4"]["level"] == "HIGH"

    # Markdown and text reports contain all required sections and disclosures
    md_text = md_out.read_text(encoding="utf-8")
    for required in (
        "Partition: `calibration`",
        "Partition: `held_out`",
        "Tier 1: Documented Post-Merge Outcome",
        "Tier 2a: Blind Reviewer Risk",
        "Tier 2b: Blind Reviewer Risk",
        "Tier 2c: Reviewer Risk Ordinal 3-Class",
        "Natural-Prevalence Stratum Only",
        "`diff_churn_baseline`",
        "`files_changed_baseline`",
        "`100`-Score Saturation",
        "Per-`EvidenceItem.rule` Contribution and Noise Diagnostics",
        "Methodological Limitations and Bias Disclosures",
        "Class Imbalance and Outcome Enrichment",
        "Survivorship Bias",
    ):
        assert required in md_text, f"Markdown report missing expected section: {required}"

    txt = text_out.read_text(encoding="utf-8")
    assert "Partition: calibration" in txt
    assert "Partition: held_out" in txt
    assert "Tier 1 documented_outcome" in txt
    assert "Tier 2a reviewer_risk=high" in txt

    # Replay completely offline from saved predictions + frozen thresholds reproduces identical JSON
    replay_json = tmp_path / "replay-ho.json"
    rc_replay = ev.main(
        [
            "--dataset",
            str(manifest_path),
            "--partition",
            "held_out",
            "--predictions-input",
            str(preds_out),
            "--baseline-thresholds",
            str(thresh_out),
            "--format",
            "json",
            "--output",
            str(replay_json),
        ]
    )
    assert rc_replay == 0
    replay_data = json.loads(replay_json.read_text(encoding="utf-8"))
    assert replay_data["evaluated_partitions"] == ["held_out"]
    assert replay_data["baseline_thresholds_source"] == "external_calibration_file"
    assert replay_data["partitions"]["held_out"] == report_data["partitions"]["held_out"]

    # Custom --config policy file is forwarded to pr-risk analyze cleanly
    custom_cfg = tmp_path / "candidate.pr-risk.toml"
    custom_cfg.write_text("[policy.thresholds]\nmedium = 10\nhigh = 20\n", encoding="utf-8")
    cfg_preds = tmp_path / "cfg-preds.json"
    rc_cfg = ev.main(
        [
            "--dataset",
            str(manifest_path),
            "--partition",
            "calibration",
            "--repo-map",
            f"acme/demo={repo}",
            "--offline",
            "--config",
            str(custom_cfg),
            "--format",
            "json",
            "--output",
            str(tmp_path / "cfg-report.json"),
            "--save-predictions",
            str(cfg_preds),
        ]
    )
    assert rc_cfg == 0
    cfg_saved = json.loads(cfg_preds.read_text(encoding="utf-8"))
    # Strict partition isolation: only calibration entries saved!
    assert {p["entry_id"] for p in cfg_saved["predictions"]} == {"acme-demo-pr-1", "acme-demo-pr-2"}
    assert cfg_saved["predictions"][0]["config_source"]["kind"] == "file"
    assert cfg_saved["config_path"] == str(custom_cfg)

    # Replaying predictions saved with --config preserves config_path metadata!
    replayed_cfg_json = tmp_path / "replayed-cfg-report.json"
    replayed_cfg_thresh = tmp_path / "replayed-cfg-thresh.json"
    rc_replay_cfg = ev.main(
        [
            "--dataset",
            str(manifest_path),
            "--partition",
            "calibration",
            "--predictions-input",
            str(cfg_preds),
            "--format",
            "json",
            "--output",
            str(replayed_cfg_json),
            "--save-baseline-thresholds",
            str(replayed_cfg_thresh),
        ]
    )
    assert rc_replay_cfg == 0
    replayed_cfg_report = json.loads(replayed_cfg_json.read_text(encoding="utf-8"))
    assert replayed_cfg_report["config_path"] == str(custom_cfg)
    saved_thresh_payload = json.loads(replayed_cfg_thresh.read_text(encoding="utf-8"))
    assert saved_thresh_payload["config_path"] == str(custom_cfg)
    assert saved_thresh_payload["dataset_path"] == str(manifest_path)
    assert "pr_risk_version" in saved_thresh_payload


# ---------------------------------------------------------------------------
# 5. Additional edge-case, bare-clone/PR-ref, and error-path tests
# ---------------------------------------------------------------------------


def test_metric_additional_edge_cases() -> None:
    # Tie group ending EXACTLY at rank k -> boundary_tie_split=False
    exact_tie = bm.precision_recall_at_k([1, 0, 1, 0], [100, 100, 50, 10], k=2)
    assert exact_tie["boundary_tie_split"] is False
    assert exact_tie["boundary_tie_group_size"] == 2
    assert exact_tie["precision"] == pytest.approx(0.5)
    assert exact_tie["recall"] == pytest.approx(0.5)

    # Exact decimal budget fraction: 0.14 * 100 = 14 (no float overshoot to 15!)
    y100 = [1] * 10 + [0] * 90
    s100 = list(range(100, 0, -1))
    rm100 = bm.ranking_metrics(y100, s100, top_ks=(5,), top_pcts=(0.14,))
    assert rm100["at_budget_pct"]["14%"]["effective_k"] == 14

    # Baseline threshold fitting with tied values and 100% alert budget
    t_tied = bm.fit_baseline_thresholds(
        "files_changed", [1, 2, 2, 2, 5], ["LOW", "LOW", "MEDIUM", "MEDIUM", "HIGH"]
    )
    assert t_tied.medium_plus_threshold is not None
    assert t_tied.high_threshold == 5
    assert t_tied.high_threshold >= t_tied.medium_plus_threshold

    t_all = bm.fit_baseline_thresholds("total_churn", [5, 10, 20], ["HIGH", "HIGH", "HIGH"])
    assert t_all.medium_plus_threshold == 0
    assert t_all.high_threshold == 0
    assert t_all.achieved_high_rate == pytest.approx(1.0)

    # Per-rule diagnostics: zero-point scoring items & duplicate rule items per PR
    ev_lists = [
        [
            {"kind": "scoring", "rule": "zero_weight_rule", "category": "cmake", "points": 0},
            {"kind": "scoring", "rule": "dup_rule", "category": "api", "points": 10},
            {"kind": "scoring", "rule": "dup_rule", "category": "api", "points": 15},
        ],
        [
            {"kind": "scoring", "rule": "dup_rule", "category": "api", "points": 20},
        ],
    ]
    rule_map = {
        r["rule"]: r for r in bm.per_rule_diagnostics(ev_lists, ["HIGH", "LOW"], [0, 1])
    }
    # zero_weight_rule triggered on FP-HIGH PR but contributed 0 points -> fp_high_count=0
    assert rule_map["zero_weight_rule"]["triggered_count"] == 1
    assert rule_map["zero_weight_rule"]["false_positive_high_count"] == 0
    # dup_rule appeared twice on PR 0, once on PR 1 -> triggered_count=2, total_points=45
    assert rule_map["dup_rule"]["triggered_count"] == 2
    assert rule_map["dup_rule"]["total_points"] == 45
    assert rule_map["dup_rule"]["false_positive_high_count"] == 1

    # Invalid binary labels rejected in saturation and per-rule diagnostics
    with pytest.raises(ValueError):
        bm.saturation_diagnostics([50], [50], [2])
    with pytest.raises(ValueError):
        bm.per_rule_diagnostics([[]], ["LOW"], [-1])

    # Ordinal confusion matrix with absent true class receiving false-positive predictions
    ord_absent = bm.ordinal_confusion_metrics(["low", "medium"], ["high", "medium"])
    assert ord_absent["per_class"]["high"]["support"] == 0
    assert ord_absent["per_class"]["high"]["predicted"] == 1
    assert ord_absent["per_class"]["high"]["precision"] == pytest.approx(0.0)
    assert ord_absent["per_class"]["high"]["recall"] is None
    assert ord_absent["per_class"]["high"]["f1"] is None

    # Mutable dict isolation between pr_risk_score and pr_risk_uncapped_score thresholds
    bt = bm.evaluate_binary_target(
        y_true=[1, 0],
        pr_risk_scores=[80, 10],
        pr_risk_uncapped_scores=[80, 10],
        pr_risk_levels=["HIGH", "LOW"],
        diff_churn_values=[100, 5],
        files_changed_values=[3, 1],
        evidence_lists=[[], []],
        churn_thresholds=None,
        files_thresholds=None,
    )
    assert bt["models"]["pr_risk_score"]["thresholds"] is not bt["models"]["pr_risk_uncapped_score"]["thresholds"]


def test_bare_clone_and_pr_ref_fetch_in_repo_cache(tmp_path: Path) -> None:
    origin = tmp_path / "origin-repo"
    base_sha = _init_git_repo(origin)

    # Create a detached PR commit reachable ONLY through refs/pull/42/head (simulating squash-merged PR)
    _git(origin, "checkout", "-b", "temp-pr", base_sha)
    pr_head = _commit_files(
        origin,
        {
            "include/demo/api.hpp": "#pragma once\nnamespace demo { int compute(int x, int y); }\n",
        },
        "Detached PR head commit",
    )
    _git(origin, "update-ref", "refs/pull/42/head", pr_head)
    _git(origin, "checkout", "main")
    _git(origin, "branch", "-D", "temp-pr")

    entry = _make_entry(
        entry_id="acme-origin-pr-42",
        repo="acme/origin",
        pr_number=42,
        partition="calibration",
        stratum="chronological_window",
        has_regression=False,
        reviewer_level="medium",
        base_sha=base_sha,
        merge_base_sha=base_sha,
        head_sha=pr_head,
    )
    entry["repo_url"] = str(origin)

    cache_dir = tmp_path / "cache"
    cache = ev.RepoCache(cache_dir, offline=False)
    bare_path = cache.ensure_repository("acme/origin", str(origin), [entry])
    assert bare_path.is_dir()
    assert bare_path.name == "acme__origin.git"

    pred = ev.analyze_entry_with_pr_risk(entry, bare_path)
    assert pred.entry_id == "acme-origin-pr-42"
    assert pred.merge_base_sha == base_sha
    assert pred.head_sha == pr_head
    assert pred.files_changed == 1
    assert pred.score > 0
    assert pred.config_source is not None
    assert pred.config_source["kind"] == "default"


def test_held_out_without_external_thresholds_validates_cal_shas_and_hides_cal() -> None:
    entries = [
        _make_entry(
            entry_id="c1", pr_number=1, partition="calibration", stratum="chronological_window",
            has_regression=False, reviewer_level="low",
        ),
        _make_entry(
            entry_id="c2", pr_number=2, partition="calibration", stratum="outcome_enriched",
            has_regression=True, reviewer_level="high",
        ),
        _make_entry(
            entry_id="h1", pr_number=3, partition="held_out", stratum="chronological_window",
            has_regression=False, reviewer_level="low",
        ),
        _make_entry(
            entry_id="h2", pr_number=4, partition="held_out", stratum="outcome_enriched",
            has_regression=True, reviewer_level="high",
        ),
    ]
    manifest = _make_manifest(entries)
    preds = {
        "c1": _make_prediction(entries[0], score=10, total_churn=10, files_changed=1),
        "c2": _make_prediction(entries[1], score=80, total_churn=100, files_changed=4),
        "h1": _make_prediction(entries[2], score=20, total_churn=20, files_changed=1),
        "h2": _make_prediction(entries[3], score=90, total_churn=250, files_changed=6),
    }

    report, scoped_preds, thresholds = ev.run_evaluation(
        manifest, partition="held_out", predictions=preds
    )
    assert report["evaluated_partitions"] == ["held_out"]
    assert list(report["partitions"].keys()) == ["held_out"]
    assert set(scoped_preds.keys()) == {"h1", "h2"}
    assert thresholds is not None
    assert thresholds["diff_churn_baseline"].high_threshold == 100

    # Stale SHA in calibration prediction MUST fail validation before threshold fitting!
    bad_cal = dict(preds)
    bad_cal["c1"] = ev.EntryPrediction.from_dict({**preds["c1"].to_dict(), "head_sha": _make_sha(9999)})
    with pytest.raises(ev.BenchmarkError, match="Prediction SHA mismatch for c1"):
        ev.run_evaluation(manifest, partition="held_out", predictions=bad_cal)

    # Missing calibration predictions gives helpful --baseline-thresholds hint
    ho_only_preds = {"h1": preds["h1"], "h2": preds["h2"]}
    with pytest.raises(ev.BenchmarkError, match="--baseline-thresholds"):
        ev.run_evaluation(manifest, partition="held_out", predictions=ho_only_preds)


def test_mapped_repo_rejects_unexpected_checkout_config_under_default_policy(tmp_path: Path) -> None:
    repo = tmp_path / "dirty-policy-repo"
    base_sha = _init_git_repo(repo)
    _git(repo, "checkout", "-b", "pr-1", base_sha)
    head_sha = _commit_files(
        repo,
        {"src/core.cpp": "#include \"demo/api.hpp\"\nnamespace demo { int compute(int x) { return x + 9; } }\n"},
        "Modify core.cpp",
    )
    # Place an untracked .pr-risk.toml in the checkout working tree
    (repo / ".pr-risk.toml").write_text("[policy.thresholds]\nmedium = 10\nhigh = 20\n", encoding="utf-8")

    entry = _make_entry(
        entry_id="acme-dirty-pr-1",
        repo="acme/dirty",
        pr_number=1,
        base_sha=base_sha,
        merge_base_sha=base_sha,
        head_sha=head_sha,
    )

    with pytest.raises(ev.BenchmarkError, match="expected default pr-risk policy"):
        ev.analyze_entry_with_pr_risk(entry, repo, config_path=None)

    # Explicit --config succeeds cleanly
    explicit_cfg = tmp_path / "explicit.pr-risk.toml"
    explicit_cfg.write_text("[policy.thresholds]\nmedium = 40\nhigh = 70\n", encoding="utf-8")
    pred = ev.analyze_entry_with_pr_risk(entry, repo, config_path=explicit_cfg)
    assert pred.config_source is not None
    assert pred.config_source["kind"] == "file"


def test_cli_error_paths_and_markdown_tie_split_disclosure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. Missing dataset returns exit code 1 cleanly
    assert ev.main(["--dataset", str(tmp_path / "nonexistent.json")]) == 1
    assert "Dataset manifest not found" in capsys.readouterr().err

    # Prepare minimal valid manifest with 6 saturated entries to trigger tie split in Markdown
    entries = [
        _make_entry(
            entry_id=f"c-{i}",
            pr_number=i,
            merged_at=f"2022-0{i}-01T00:00:00Z",
            partition="calibration",
            stratum="chronological_window" if i <= 4 else "outcome_enriched",
            has_regression=(i >= 4),
            reviewer_level="high" if i >= 4 else "low",
        )
        for i in range(1, 7)
    ]
    manifest = _make_manifest(entries)
    manifest_path = tmp_path / "m.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    # 2. --offline with missing cached clone returns 1
    assert (
        ev.main(
            [
                "--dataset",
                str(manifest_path),
                "--repo-cache",
                str(tmp_path / "empty-cache"),
                "--offline",
            ]
        )
        == 1
    )
    assert "Offline mode enabled" in capsys.readouterr().err

    # 3. Invalid --repo-map returns 1
    assert ev.main(["--dataset", str(manifest_path), "--repo-map", "not-a-valid-map"]) == 1
    assert "Invalid --repo-map" in capsys.readouterr().err

    # 4. Missing --config fails fast before repo prep
    assert (
        ev.main(
            [
                "--dataset",
                str(manifest_path),
                "--config",
                str(tmp_path / "missing.toml"),
                "--offline",
            ]
        )
        == 1
    )
    assert "Policy config file not found" in capsys.readouterr().err

    # 5. Combining --predictions-input and --config returns 1
    preds_path = tmp_path / "preds.json"
    preds = {
        e["id"]: _make_prediction(e, score=100, uncapped_score=120, total_churn=50, files_changed=2)
        for e in entries
    }
    ev.save_predictions_file(preds_path, preds, partition_scope="calibration", dataset_path=str(manifest_path))
    real_cfg = tmp_path / "real.toml"
    real_cfg.write_text("[policy.thresholds]\nmedium = 40\nhigh = 70\n", encoding="utf-8")
    assert (
        ev.main(
            [
                "--dataset",
                str(manifest_path),
                "--predictions-input",
                str(preds_path),
                "--config",
                str(real_cfg),
            ]
        )
        == 1
    )
    assert "Cannot combine --config with pre-computed predictions" in capsys.readouterr().err

    # 6. Malformed / duplicate / invalid-level predictions files return 1 cleanly
    dup_preds = tmp_path / "dup-preds.json"
    first = preds["c-1"].to_dict()
    dup_preds.write_text(json.dumps({"predictions": [first, first]}), encoding="utf-8")
    assert ev.main(["--dataset", str(manifest_path), "--predictions-input", str(dup_preds)]) == 1
    assert "Duplicate entry_id" in capsys.readouterr().err

    bad_level_preds = tmp_path / "bad-level.json"
    bad_item = {**first, "level": "CRITICAL"}
    bad_level_preds.write_text(json.dumps({"predictions": [bad_item]}), encoding="utf-8")
    assert ev.main(["--dataset", str(manifest_path), "--predictions-input", str(bad_level_preds)]) == 1
    assert "Invalid pr-risk level" in capsys.readouterr().err

    # 7. Non-monotonic and wrong-feature baseline thresholds rejected cleanly
    bad_mono_thresh = tmp_path / "bad-mono.json"
    bad_mono_thresh.write_text(
        json.dumps(
            {
                "baseline_thresholds": {
                    "diff_churn_baseline": {
                        "feature": "total_churn",
                        "source_partition": "calibration",
                        "medium_plus_threshold": 100,
                        "high_threshold": 50,
                        "calibration_size": 6,
                    },
                    "files_changed_baseline": {
                        "feature": "files_changed",
                        "source_partition": "calibration",
                        "medium_plus_threshold": 2,
                        "high_threshold": 5,
                        "calibration_size": 6,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ev.BenchmarkError, match="violates monotonicity"):
        ev.load_baseline_thresholds_file(bad_mono_thresh)

    bad_feat_thresh = tmp_path / "bad-feat.json"
    bad_feat_thresh.write_text(
        json.dumps(
            {
                "baseline_thresholds": {
                    "diff_churn_baseline": {
                        "feature": "wrong_feature",
                        "source_partition": "calibration",
                        "medium_plus_threshold": 10,
                        "high_threshold": 20,
                        "calibration_size": 6,
                    },
                    "files_changed_baseline": {
                        "feature": "files_changed",
                        "source_partition": "calibration",
                        "medium_plus_threshold": 2,
                        "high_threshold": 5,
                        "calibration_size": 6,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ev.BenchmarkError, match="must use feature 'total_churn'"):
        ev.load_baseline_thresholds_file(bad_feat_thresh)

    # 8. Manifest rejects repo_url starting with '-' and conflicting repo_urls, and bad merged_at
    dash_url = _make_entry(entry_id="d1", pr_number=1)
    dash_url["repo_url"] = "--upload-pack=evil"
    with pytest.raises(ev.BenchmarkError, match="must not start with '-'"):
        ev.validate_manifest(_make_manifest([dash_url]))

    u1 = _make_entry(entry_id="u1", pr_number=1, repo="acme/same")
    u2 = _make_entry(entry_id="u2", pr_number=2, repo="acme/same")
    u2["repo_url"] = "https://github.com/acme/other"
    with pytest.raises(ev.BenchmarkError, match="conflicting repo_url"):
        ev.validate_manifest(_make_manifest([u1, u2]))

    bad_ts = _make_entry(entry_id="t1", pr_number=1, merged_at="2023-01-01T00:00:00+02:00")
    bad_ts2 = _make_entry(entry_id="t2", pr_number=2, merged_at="2023-02-01T00:00:00Z", partition="held_out")
    with pytest.raises(ev.BenchmarkError, match="invalid UTC ISO-8601"):
        ev.validate_manifest(_make_manifest([bad_ts, bad_ts2]), verify_partition_rule=True)

    # 9. Markdown report flags boundary tie splits with '*' and footnote (and clamped-k note)
    md_out = tmp_path / "tied.md"
    rc = ev.main(
        [
            "--dataset",
            str(manifest_path),
            "--partition",
            "calibration",
            "--predictions-input",
            str(preds_path),
            "--format",
            "markdown",
            "--output",
            str(md_out),
        ]
    )
    assert rc == 0
    md_text = md_out.read_text(encoding="utf-8")
    assert "*" in md_text
    assert "Boundary tie split:" in md_text
    assert "effective_k = n" in md_text

