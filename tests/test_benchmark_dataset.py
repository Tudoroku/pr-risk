from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCHMARKS_DIR = REPO_ROOT / "benchmarks"
METHODOLOGY_PATH = BENCHMARKS_DIR / "METHODOLOGY.md"
DATASET_PATH = BENCHMARKS_DIR / "dataset.json"

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
VALID_OUTCOME_TYPES = {
    "none",
    "revert",
    "regression_fix",
    "documented_breakage",
    "build_or_test_failure",
}
VALID_RISK_LEVELS = {"low", "medium", "high"}
VALID_PARTITIONS = {"calibration", "held_out"}
VALID_STRATA = {"chronological_window", "outcome_enriched"}

FORBIDDEN_LEAKAGE_KEYS = {
    "score",
    "uncapped_score",
    "pr_risk_score",
    "risk_score",
    "predicted_level",
    "risk_level_predicted",
    "evidence",
    "signals",
    "recommendation",
    "rule_scores",
}

FORBIDDEN_CIRCULAR_PATTERNS = [
    re.compile(r"\bpr[-_]risk\b", re.IGNORECASE),
    re.compile(r"\buncapped_score\b", re.IGNORECASE),
    re.compile(r"\b(?:CMAKE|API|SRC|DIR|TEST|DIFF|EXEC)-\d{3}\b"),
]


@pytest.fixture(scope="module")
def dataset() -> dict[str, Any]:
    assert DATASET_PATH.is_file(), f"Missing dataset manifest: {DATASET_PATH}"
    return json.loads(DATASET_PATH.read_text(encoding="utf-8"))


def _parse_utc(ts: str) -> datetime:
    assert ISO_UTC_RE.match(ts), f"Invalid UTC ISO-8601 timestamp: {ts!r}"
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _collect_all_keys(obj: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(k)
            keys.update(_collect_all_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_all_keys(item))
    return keys


def test_methodology_and_no_vendored_repos() -> None:
    assert METHODOLOGY_PATH.is_file(), "Missing benchmarks/METHODOLOGY.md"
    content = METHODOLOGY_PATH.read_text(encoding="utf-8")
    for required_heading in [
        "High-Review-Risk PR",
        "Post-Merge Observed Regression",
        "Two-Tier Ground Truth",
        "Anti-Cherry-Picking",
        "calibration",
        "held_out",
        "diff_churn_baseline",
        "files_changed_baseline",
        "PR-AUC",
        "Class Imbalance",
    ]:
        assert required_heading in content, f"METHODOLOGY.md missing section/term: {required_heading}"

    # Ensure no third-party repositories are vendored under benchmarks/
    allowed_entries = {
        "METHODOLOGY.md",
        "README.md",
        "dataset.json",
        "__init__.py",
        "evaluate.py",
        "metrics.py",
        "__pycache__",
    }
    actual_entries = {p.name for p in BENCHMARKS_DIR.iterdir()}
    assert actual_entries <= allowed_entries, f"Unexpected files/dirs in benchmarks/: {actual_entries - allowed_entries}"
    for entry in BENCHMARKS_DIR.iterdir():
        if entry.is_dir():
            assert entry.name == "__pycache__", f"Unexpected directory in benchmarks/: {entry.name}"


def test_top_level_manifest_metadata(dataset: dict[str, Any]) -> None:
    assert dataset["schema_version"] == "1.0"
    assert dataset["methodology_version"] == "1.0"
    assert dataset["methodology_doc"] == "benchmarks/METHODOLOGY.md"
    _parse_utc(dataset["created_at"])

    attestation = dataset.get("blind_labeling_attestation", "")
    assert isinstance(attestation, str) and len(attestation.strip()) >= 30
    assert "blind" in attestation.lower()

    protocol = dataset["sampling_protocol"]
    window_start = _parse_utc(protocol["window_start"])
    window_end = _parse_utc(protocol["window_end"])
    assert window_start < window_end
    assert set(protocol["strata"].keys()) == VALID_STRATA
    assert isinstance(protocol["partition_rule"], str) and len(protocol["partition_rule"].strip()) >= 20

    repos = protocol["repositories"]
    assert isinstance(repos, list) and len(repos) >= 3
    repo_names = [r["repository"] for r in repos]
    assert len(repo_names) == len(set(repo_names)), "Duplicate repository in sampling_protocol"


def test_dataset_size_repositories_and_uniqueness(dataset: dict[str, Any]) -> None:
    entries = dataset["entries"]
    assert isinstance(entries, list)
    assert 100 <= len(entries) <= 200, f"Dataset must contain 100-200 PRs, got {len(entries)}"

    repos = {e["repository"] for e in entries}
    assert len(repos) >= 3, f"Dataset must span >= 3 repositories, got {repos}"

    protocol_repos = {r["repository"]: r for r in dataset["sampling_protocol"]["repositories"]}
    assert repos == set(protocol_repos.keys())

    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids)), "Duplicate entry IDs found"

    repo_pr_pairs = [(e["repository"], e["pr_number"]) for e in entries]
    assert len(repo_pr_pairs) == len(set(repo_pr_pairs)), "Duplicate (repository, pr_number) pairs found"

    # Verify per-repo stratum counts match sampling_protocol.repositories[*].query_metadata
    for repo_name, repo_meta in protocol_repos.items():
        qmeta = repo_meta["query_metadata"]
        repo_entries = [e for e in entries if e["repository"] == repo_name]
        cw_count = sum(1 for e in repo_entries if e["sampling_stratum"] == "chronological_window")
        oe_count = sum(1 for e in repo_entries if e["sampling_stratum"] == "outcome_enriched")
        assert cw_count == qmeta["chronological_window_count"]
        assert oe_count == qmeta["outcome_enriched_count"]
        assert qmeta["eligible_pool_size"] >= cw_count + oe_count


def test_entry_fields_urls_and_pinned_shas(dataset: dict[str, Any]) -> None:
    protocol = dataset["sampling_protocol"]
    window_start = _parse_utc(protocol["window_start"])
    window_end = _parse_utc(protocol["window_end"])

    for entry in dataset["entries"]:
        repo = entry["repository"]
        pr_number = entry["pr_number"]
        assert isinstance(pr_number, int) and pr_number > 0
        assert entry["repo_url"] == f"https://github.com/{repo}"
        assert entry["pr_url"] == f"https://github.com/{repo}/pull/{pr_number}"
        assert isinstance(entry["title"], str) and entry["title"].strip()
        assert isinstance(entry["base_ref"], str) and entry["base_ref"].strip()

        merged_dt = _parse_utc(entry["merged_at"])
        assert window_start <= merged_dt <= window_end, (
            f"{entry['id']} merged_at {entry['merged_at']} outside sampling window"
        )

        for sha_field in ("base_sha", "head_sha", "merge_base_sha"):
            sha = entry[sha_field]
            assert isinstance(sha, str) and HEX40_RE.match(sha), (
                f"{entry['id']} invalid {sha_field}: {sha!r}"
            )
        assert entry["head_sha"] != entry["merge_base_sha"], (
            f"{entry['id']} head_sha must differ from merge_base_sha"
        )

        assert entry["sampling_stratum"] in VALID_STRATA
        smeta = entry["sampling_metadata"]
        assert isinstance(smeta, dict)
        assert smeta["window_start"] == protocol["window_start"]
        assert smeta["window_end"] == protocol["window_end"]
        assert isinstance(smeta["stratum_index"], int) and smeta["stratum_index"] >= 0
        assert isinstance(smeta["query_source"], str) and smeta["query_source"].strip()


def test_deterministic_partition_assignment(dataset: dict[str, Any]) -> None:
    entries = dataset["entries"]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in entries:
        assert entry["partition"] in VALID_PARTITIONS
        key = (entry["repository"], entry["sampling_stratum"])
        groups.setdefault(key, []).append(entry)

    for key, group_entries in groups.items():
        ordered = sorted(group_entries, key=lambda e: (e["merged_at"], e["pr_number"]))
        n = len(ordered)
        cutoff = math.floor(0.60 * n)
        assert 1 <= cutoff < n, f"Group {key} too small for 60/40 split: n={n}"

        for idx, entry in enumerate(ordered):
            expected = "calibration" if idx < cutoff else "held_out"
            assert entry["partition"] == expected, (
                f"{entry['id']} partition={entry['partition']!r}, expected {expected!r} "
                f"for group {key} index {idx}/{n}"
            )

        cal_max = max(e["merged_at"] for e in ordered[:cutoff])
        ho_min = min(e["merged_at"] for e in ordered[cutoff:])
        assert cal_max <= ho_min, f"Chronological split violated in {key}: {cal_max} > {ho_min}"


def test_two_tier_ground_truth_separation_and_validity(dataset: dict[str, Any]) -> None:
    entries = dataset["entries"]
    pos_outcomes = 0
    neg_outcomes = 0
    pos_non_high_reviewer = 0
    neg_high_reviewer = 0

    for entry in entries:
        repo = entry["repository"]
        outcome = entry["documented_outcome"]
        reviewer = entry["reviewer_risk"]

        assert set(outcome.keys()) == {
            "has_observed_regression",
            "outcome_type",
            "outcome_reference_url",
            "outcome_justification",
        }
        assert type(outcome["has_observed_regression"]) is bool
        assert outcome["outcome_type"] in VALID_OUTCOME_TYPES
        assert isinstance(outcome["outcome_justification"], str)
        assert len(outcome["outcome_justification"].strip()) >= 20

        if outcome["has_observed_regression"]:
            pos_outcomes += 1
            assert outcome["outcome_type"] != "none"
            ref_url = outcome["outcome_reference_url"]
            assert isinstance(ref_url, str) and ref_url.startswith(f"https://github.com/{repo}/"), (
                f"{entry['id']} invalid outcome_reference_url: {ref_url!r}"
            )
            assert ref_url != entry["pr_url"], (
                f"{entry['id']} outcome_reference_url must reference a post-merge artifact, not the PR itself"
            )
        else:
            neg_outcomes += 1
            assert outcome["outcome_type"] == "none"
            assert outcome["outcome_reference_url"] is None

        if entry["sampling_stratum"] == "outcome_enriched":
            assert outcome["has_observed_regression"] is True, (
                f"{entry['id']} in outcome_enriched must have has_observed_regression=True"
            )

        assert set(reviewer.keys()) == {"risk_level", "justification"}
        assert reviewer["risk_level"] in VALID_RISK_LEVELS
        assert isinstance(reviewer["justification"], str)
        assert len(reviewer["justification"].strip()) >= 20

        if outcome["has_observed_regression"] and reviewer["risk_level"] in {"low", "medium"}:
            pos_non_high_reviewer += 1
        if not outcome["has_observed_regression"] and reviewer["risk_level"] == "high":
            neg_high_reviewer += 1

    # Both outcome classes and non-conflated combinations must be present
    assert pos_outcomes >= 20
    assert neg_outcomes >= 80
    assert pos_non_high_reviewer >= 1, "Observed regressions should not be circularly forced to high reviewer risk"
    assert neg_high_reviewer >= 1, "High reviewer risk should not be conflated with observed regressions"

    # Both partitions must contain verified regressions for calibration and held-out evaluation
    for partition in VALID_PARTITIONS:
        part_pos = sum(
            1
            for e in entries
            if e["partition"] == partition and e["documented_outcome"]["has_observed_regression"]
        )
        assert part_pos >= 5, f"Partition {partition} has too few observed regressions: {part_pos}"


def test_no_pr_risk_score_leakage_or_circular_justifications(dataset: dict[str, Any]) -> None:
    entry_keys = _collect_all_keys(dataset["entries"])
    leaked = entry_keys & FORBIDDEN_LEAKAGE_KEYS
    assert not leaked, f"Forbidden pr-risk leakage fields found in dataset entries: {leaked}"

    for entry in dataset["entries"]:
        just = entry["reviewer_risk"]["justification"]
        for pattern in FORBIDDEN_CIRCULAR_PATTERNS:
            assert not pattern.search(just), (
                f"{entry['id']} reviewer_risk.justification contains forbidden circular reference "
                f"matching {pattern.pattern!r}: {just!r}"
            )
