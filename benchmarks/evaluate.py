"""Reproducible evaluation harness for pr-risk (v0.9.1, Issue #13).

Evaluates `pr-risk analyze --diff-mode merge-base --format json` against pinned
historical PR SHAs from `benchmarks/dataset.json` (or local/synthetic fixtures),
comparing against the deterministic diff-size/churn and files-changed baselines
defined in `benchmarks/METHODOLOGY.md`.

Key methodology guardrails enforced by this harness:
- Explicit partition selection (`calibration`, `held_out`, or `all` with strictly
  separate per-partition reporting; defaults to `calibration` to prevent held-out leakage).
- Strict separation of Tier 1 (`documented_outcome`) and Tier 2 (`reviewer_risk`) metrics.
- Natural-prevalence (`chronological_window`) reporting alongside full-partition metrics.
- Calibration-only fitting of baseline alert-budget thresholds (never fit on `held_out`).
- Prominent methodological limitations disclosure in every output format.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if __package__ in (None, ""):
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

from benchmarks import metrics as bm  # noqa: E402

HARNESS_VERSION = "1.0"
DEFAULT_DATASET_PATH = REPO_ROOT / "benchmarks" / "dataset.json"
DEFAULT_REPO_CACHE_DIR = Path.home() / ".cache" / "pr-risk-benchmarks" / "repos"

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
VALID_PR_RISK_LEVELS = frozenset({"LOW", "MEDIUM", "HIGH"})
EXPECTED_BASELINE_FEATURES = {
    "diff_churn_baseline": "total_churn",
    "files_changed_baseline": "files_changed",
}

VALID_PARTITIONS = frozenset({"calibration", "held_out"})
VALID_PARTITION_CHOICES = ("calibration", "held_out", "all")
VALID_STRATA = frozenset({"chronological_window", "outcome_enriched"})
VALID_OUTCOME_TYPES = frozenset(
    {
        "none",
        "revert",
        "regression_fix",
        "documented_breakage",
        "build_or_test_failure",
    }
)
VALID_RISK_LEVELS = frozenset({"low", "medium", "high"})

FORBIDDEN_LEAKAGE_KEYS = frozenset(
    {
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
)

METHODOLOGICAL_LIMITATIONS: tuple[dict[str, str], ...] = (
    {
        "id": "class_imbalance_and_enrichment",
        "title": "Class Imbalance and Outcome Enrichment",
        "description": (
            "Documented post-merge regressions are rare in mature open-source C++ projects. "
            "Because outcome_enriched intentionally oversamples verified regressions for statistical "
            "power, combined-partition positive rates exceed natural prevalence. Inspect the "
            "chronological_window-only breakdown for natural-prevalence precision and FPR."
        ),
    },
    {
        "id": "observability_and_negative_label_uncertainty",
        "title": "Observability / Negative-Label Uncertainty",
        "description": (
            "outcome_type='none' indicates no publicly documented revert, linked regression fix, "
            "or breakage issue was identified—not proof that a PR was defect-free."
        ),
    },
    {
        "id": "survivorship_bias",
        "title": "Survivorship Bias (Merged PRs Only)",
        "description": (
            "Unmerged and closed PRs—including risky changes caught and rejected during human "
            "review—are excluded because they lack post-merge outcomes."
        ),
    },
    {
        "id": "repository_and_domain_selection_bias",
        "title": "Repository and Domain Selection Bias",
        "description": (
            "Metrics reflect mature open-source library-centric C++/CMake projects and cannot be "
            "assumed to generalize without re-calibration to proprietary monorepos, embedded "
            "firmware, kernel/driver code, or legacy C++ codebases."
        ),
    },
    {
        "id": "reviewer_label_subjectivity",
        "title": "Subjectivity of Reviewer-Assigned Risk Labels",
        "description": (
            "Retrospective single-rater reviewer_risk labels are inherently noisier than "
            "multi-reviewer pre-merge consensus and are strictly separated from documented_outcome."
        ),
    },
    {
        "id": "static_only_risk_index_semantics",
        "title": "Static-Only Scope and Risk-Index Semantics",
        "description": (
            "This harness evaluates static diff/patch analysis without --run-checks. pr-risk "
            "outputs remain deterministic review-prioritization risk indices, not calibrated "
            "failure probabilities or proof of ABI/behavioral breakage."
        ),
    },
)


class BenchmarkError(Exception):
    """Raised when manifest validation, repository preparation, or analysis fails."""


@dataclass(frozen=True)
class EntryPrediction:
    """Deterministic static analysis output and baseline features for one manifest entry."""

    entry_id: str
    repository: str
    pr_number: int
    partition: str
    sampling_stratum: str
    merge_base_sha: str
    head_sha: str
    score: int
    uncapped_score: int
    level: str
    total_churn: int
    files_changed: int
    lines_added: int
    lines_deleted: int
    binary_files_changed: int
    evidence: tuple[dict[str, Any], ...]
    config_source: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "repository": self.repository,
            "pr_number": self.pr_number,
            "partition": self.partition,
            "sampling_stratum": self.sampling_stratum,
            "merge_base_sha": self.merge_base_sha,
            "head_sha": self.head_sha,
            "score": self.score,
            "uncapped_score": self.uncapped_score,
            "level": self.level,
            "total_churn": self.total_churn,
            "files_changed": self.files_changed,
            "lines_added": self.lines_added,
            "lines_deleted": self.lines_deleted,
            "binary_files_changed": self.binary_files_changed,
            "evidence": list(self.evidence),
            "config_source": self.config_source,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EntryPrediction:
        return cls(
            entry_id=str(data["entry_id"]),
            repository=str(data["repository"]),
            pr_number=int(data["pr_number"]),
            partition=str(data["partition"]),
            sampling_stratum=str(data["sampling_stratum"]),
            merge_base_sha=str(data["merge_base_sha"]),
            head_sha=str(data["head_sha"]),
            score=int(data["score"]),
            uncapped_score=int(data["uncapped_score"]),
            level=str(data["level"]).upper(),
            total_churn=int(data["total_churn"]),
            files_changed=int(data["files_changed"]),
            lines_added=int(data.get("lines_added", 0)),
            lines_deleted=int(data.get("lines_deleted", 0)),
            binary_files_changed=int(data.get("binary_files_changed", 0)),
            evidence=tuple(dict(item) for item in data.get("evidence", ())),
            config_source=(
                dict(data["config_source"]) if data.get("config_source") is not None else None
            ),
        )


def _collect_keys(obj: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            keys.add(str(key))
            keys.update(_collect_keys(value))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_keys(item))
    return keys


def load_and_validate_manifest(
    dataset_path: Path,
    *,
    verify_partition_rule: bool = False,
) -> dict[str, Any]:
    """Load and validate a benchmark dataset manifest JSON file."""
    if not dataset_path.is_file():
        raise BenchmarkError(f"Dataset manifest not found: {dataset_path}")

    try:
        manifest = json.loads(dataset_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkError(f"Failed to read manifest {dataset_path}: {exc}") from exc

    if not isinstance(manifest, dict):
        raise BenchmarkError("Dataset manifest root must be a JSON object")

    validate_manifest(manifest, verify_partition_rule=verify_partition_rule)
    return manifest


def validate_manifest(
    manifest: Mapping[str, Any],
    *,
    verify_partition_rule: bool = False,
) -> None:
    """Validate manifest schema, pinned SHAs, two-tier labels, and anti-leakage controls."""
    if manifest.get("schema_version") != "1.0":
        raise BenchmarkError(
            f"Unsupported manifest schema_version: {manifest.get('schema_version')!r}"
        )
    if manifest.get("methodology_version") != "1.0":
        raise BenchmarkError(
            f"Unsupported manifest methodology_version: {manifest.get('methodology_version')!r}"
        )

    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise BenchmarkError("Manifest 'entries' must be a non-empty list")

    leaked = _collect_keys(entries) & FORBIDDEN_LEAKAGE_KEYS
    if leaked:
        raise BenchmarkError(
            f"Manifest entries contain forbidden pr-risk leakage keys: {sorted(leaked)}"
        )

    seen_ids: set[str] = set()
    seen_repo_prs: set[tuple[str, int]] = set()
    seen_repo_urls: dict[str, str] = {}

    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise BenchmarkError(f"Entry at index {index} must be a JSON object")

        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise BenchmarkError(f"Entry at index {index} missing non-empty string 'id'")
        if entry_id in seen_ids:
            raise BenchmarkError(f"Duplicate entry id in manifest: {entry_id!r}")
        seen_ids.add(entry_id)

        repo = entry.get("repository")
        if not isinstance(repo, str) or not REPO_NAME_RE.match(repo):
            raise BenchmarkError(f"{entry_id}: invalid repository name {repo!r}")

        pr_number = entry.get("pr_number")
        if type(pr_number) is not int or pr_number <= 0:
            raise BenchmarkError(f"{entry_id}: pr_number must be a positive integer")
        repo_pr = (repo, pr_number)
        if repo_pr in seen_repo_prs:
            raise BenchmarkError(f"Duplicate (repository, pr_number) in manifest: {repo_pr}")
        seen_repo_prs.add(repo_pr)

        repo_url = entry.get("repo_url")
        if not isinstance(repo_url, str) or not repo_url.strip():
            raise BenchmarkError(f"{entry_id}: missing non-empty 'repo_url'")
        if repo_url.lstrip().startswith("-"):
            raise BenchmarkError(f"{entry_id}: repo_url must not start with '-': {repo_url!r}")
        previous_url = seen_repo_urls.get(repo)
        if previous_url is None:
            seen_repo_urls[repo] = repo_url
        elif previous_url != repo_url:
            raise BenchmarkError(
                f"{entry_id}: conflicting repo_url for {repo!r}: "
                f"{repo_url!r} != {previous_url!r}"
            )

        for sha_field in ("base_sha", "head_sha", "merge_base_sha"):
            sha = entry.get(sha_field)
            if not isinstance(sha, str) or not HEX40_RE.match(sha):
                raise BenchmarkError(
                    f"{entry_id}: {sha_field} must be a 40-char lowercase hex SHA, got {sha!r}"
                )
        if entry["head_sha"] == entry["merge_base_sha"]:
            raise BenchmarkError(f"{entry_id}: head_sha must differ from merge_base_sha")

        partition = entry.get("partition")
        if partition not in VALID_PARTITIONS:
            raise BenchmarkError(f"{entry_id}: invalid partition {partition!r}")

        stratum = entry.get("sampling_stratum")
        if stratum not in VALID_STRATA:
            raise BenchmarkError(f"{entry_id}: invalid sampling_stratum {stratum!r}")

        outcome = entry.get("documented_outcome")
        if not isinstance(outcome, Mapping):
            raise BenchmarkError(f"{entry_id}: missing 'documented_outcome' object")
        has_reg = outcome.get("has_observed_regression")
        outcome_type = outcome.get("outcome_type")
        if type(has_reg) is not bool:
            raise BenchmarkError(f"{entry_id}: has_observed_regression must be a boolean")
        if outcome_type not in VALID_OUTCOME_TYPES:
            raise BenchmarkError(f"{entry_id}: invalid outcome_type {outcome_type!r}")
        if has_reg != (outcome_type != "none"):
            raise BenchmarkError(
                f"{entry_id}: inconsistent has_observed_regression={has_reg} and "
                f"outcome_type={outcome_type!r}"
            )
        if stratum == "outcome_enriched" and not has_reg:
            raise BenchmarkError(
                f"{entry_id}: outcome_enriched entry must have has_observed_regression=True"
            )

        reviewer = entry.get("reviewer_risk")
        if not isinstance(reviewer, Mapping):
            raise BenchmarkError(f"{entry_id}: missing 'reviewer_risk' object")
        risk_level = reviewer.get("risk_level")
        if risk_level not in VALID_RISK_LEVELS:
            raise BenchmarkError(f"{entry_id}: invalid reviewer_risk.risk_level {risk_level!r}")

    if verify_partition_rule:
        validate_partition_rule(entries)


def _parse_utc_timestamp(value: Any, *, entry_id: str) -> datetime:
    if not isinstance(value, str) or not ISO_UTC_RE.match(value):
        raise BenchmarkError(
            f"{entry_id}: invalid UTC ISO-8601 'merged_at' timestamp: {value!r}"
        )
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BenchmarkError(
            f"{entry_id}: invalid UTC ISO-8601 'merged_at' timestamp: {value!r}"
        ) from exc


def validate_partition_rule(entries: Sequence[Mapping[str, Any]]) -> None:
    """Verify the deterministic 60/40 chronological partition rule per (repo, stratum)."""
    groups: dict[tuple[str, str], list[tuple[datetime, int, Mapping[str, Any]]]] = {}
    for entry in entries:
        entry_id = str(entry["id"])
        merged_dt = _parse_utc_timestamp(entry.get("merged_at"), entry_id=entry_id)
        key = (str(entry["repository"]), str(entry["sampling_stratum"]))
        groups.setdefault(key, []).append((merged_dt, int(entry["pr_number"]), entry))

    for key, group_entries in groups.items():
        ordered = sorted(group_entries, key=lambda item: (item[0], item[1]))
        n = len(ordered)
        cutoff = math.floor(0.60 * n)
        if n < 2 or not (1 <= cutoff < n):
            raise BenchmarkError(f"Group {key} too small for deterministic 60/40 split (n={n})")
        for idx, (_merged_dt, _pr_num, entry) in enumerate(ordered):
            expected = "calibration" if idx < cutoff else "held_out"
            actual = entry["partition"]
            if actual != expected:
                raise BenchmarkError(
                    f"{entry['id']}: partition={actual!r} violates 60/40 chronological rule "
                    f"(expected {expected!r} at index {idx}/{n} in group {key})"
                )


def _run_git(args: Sequence[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    cmd = ["git"]
    if cwd is not None:
        cmd.extend(["-C", str(cwd)])
    cmd.extend(args)
    try:
        return subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise BenchmarkError("git executable was not found on PATH") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip() or (exc.stdout or "").strip() or "git command failed"
        raise BenchmarkError(f"Git command failed ({' '.join(cmd)}): {detail}") from exc


def _has_commit(repo_path: Path, sha: str) -> bool:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_path), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise BenchmarkError("git executable was not found on PATH") from exc
    return result.returncode == 0


def _safe_repo_dir_name(repository: str) -> str:
    if not REPO_NAME_RE.match(repository) or ".." in repository:
        raise BenchmarkError(f"Unsafe repository identifier: {repository!r}")
    return f"{repository.replace('/', '__')}.git"


class RepoCache:
    """Manages local bare clones or mapped local repositories for pinned-SHA diffs."""

    def __init__(
        self,
        cache_dir: Path = DEFAULT_REPO_CACHE_DIR,
        *,
        repo_map: Mapping[str, Path] | None = None,
        offline: bool = False,
    ) -> None:
        self.cache_dir = cache_dir
        self.repo_map = {k: Path(v) for k, v in (repo_map or {}).items()}
        self.offline = offline

    def ensure_repository(
        self,
        repository: str,
        repo_url: str,
        entries: Sequence[Mapping[str, Any]],
    ) -> Path:
        """Ensure a local Git repo contains all required merge_base_sha and head_sha commits."""
        mapped_path = self.repo_map.get(repository)
        is_mapped = mapped_path is not None

        if is_mapped:
            repo_path = mapped_path
            if not repo_path.exists():
                raise BenchmarkError(f"Mapped local repository does not exist: {repo_path}")
        else:
            repo_path = self.cache_dir / _safe_repo_dir_name(repository)
            if not repo_path.exists():
                if self.offline:
                    raise BenchmarkError(
                        f"Offline mode enabled and cached clone missing for {repository}: {repo_path}"
                    )
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                _run_git(["clone", "--bare", "--no-tags", "--", repo_url, str(repo_path)])

        missing_shas: set[str] = set()
        missing_pr_numbers: list[int] = []
        for entry in entries:
            mb = str(entry["merge_base_sha"])
            hd = str(entry["head_sha"])
            if not _has_commit(repo_path, mb):
                missing_shas.add(mb)
            if not _has_commit(repo_path, hd):
                missing_shas.add(hd)
                missing_pr_numbers.append(int(entry["pr_number"]))

        if missing_shas:
            if self.offline or is_mapped:
                sample = ", ".join(sorted(missing_shas)[:5])
                raise BenchmarkError(
                    f"Missing {len(missing_shas)} required commit(s) in {repo_path} "
                    f"(offline/mapped mode): {sample}"
                )
            self._fetch_missing_commits(repo_path, missing_shas, sorted(set(missing_pr_numbers)))

        still_missing = [sha for sha in sorted(missing_shas) if not _has_commit(repo_path, sha)]
        if still_missing:
            sample = ", ".join(still_missing[:5])
            raise BenchmarkError(
                f"Failed to resolve {len(still_missing)} pinned commit(s) for {repository}: {sample}"
            )

        return repo_path

    def _fetch_missing_commits(
        self,
        repo_path: Path,
        missing_shas: set[str],
        pr_numbers: Sequence[int],
    ) -> None:
        # 1. Fetch GitHub PR head refs in chunks (handles squash/rebase-merged PR heads).
        chunk_size = 20
        for start in range(0, len(pr_numbers), chunk_size):
            chunk = pr_numbers[start : start + chunk_size]
            refspecs = [f"+refs/pull/{num}/head:refs/pr-risk-bench/pr-{num}" for num in chunk]
            try:
                _run_git(["fetch", "--no-tags", "origin", *refspecs], cwd=repo_path)
            except BenchmarkError:
                for refspec in refspecs:
                    try:
                        _run_git(["fetch", "--no-tags", "origin", refspec], cwd=repo_path)
                    except BenchmarkError:
                        continue

        # 2. Fetch any remaining commits directly by SHA (if supported by remote).
        remaining = [sha for sha in sorted(missing_shas) if not _has_commit(repo_path, sha)]
        for start in range(0, len(remaining), chunk_size):
            chunk = remaining[start : start + chunk_size]
            try:
                _run_git(["fetch", "--no-tags", "origin", *chunk], cwd=repo_path)
            except BenchmarkError:
                for sha in chunk:
                    if not _has_commit(repo_path, sha):
                        try:
                            _run_git(["fetch", "--no-tags", "origin", sha], cwd=repo_path)
                        except BenchmarkError:
                            continue


def analyze_entry_with_pr_risk(
    entry: Mapping[str, Any],
    repo_path: Path,
    *,
    config_path: Path | None = None,
) -> EntryPrediction:
    """Execute `pr-risk analyze --diff-mode merge-base --format json` on pinned SHAs."""
    cmd = [
        sys.executable,
        "-m",
        "pr_risk.cli",
        "analyze",
        "--repo",
        str(repo_path),
        "--base",
        str(entry["merge_base_sha"]),
        "--head",
        str(entry["head_sha"]),
        "--diff-mode",
        "merge-base",
        "--format",
        "json",
    ]
    if config_path is not None:
        cmd.extend(["--config", str(config_path)])

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    src_path = str(REPO_ROOT / "src")
    existing_pythonpath = env.get("PYTHONPATH", "")
    if existing_pythonpath:
        paths = existing_pythonpath.split(os.pathsep)
        if src_path not in paths:
            env["PYTHONPATH"] = os.pathsep.join([src_path, existing_pythonpath])
    else:
        env["PYTHONPATH"] = src_path

    try:
        proc = subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip() or (exc.stdout or "").strip() or "unknown error"
        raise BenchmarkError(
            f"pr-risk analyze failed for {entry['id']} ({entry['repository']}#{entry['pr_number']}): {detail}"
        ) from exc

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise BenchmarkError(
            f"Invalid JSON from pr-risk analyze for {entry['id']}: {exc}"
        ) from exc

    metadata = payload.get("metadata") or {}
    resolved_mb = metadata.get("merge_base_sha")
    resolved_head = metadata.get("head_sha")
    if resolved_mb != entry["merge_base_sha"] or resolved_head != entry["head_sha"]:
        raise BenchmarkError(
            f"{entry['id']}: analyzed diff endpoints mismatch manifest "
            f"(got {resolved_mb}..{resolved_head}, expected "
            f"{entry['merge_base_sha']}..{entry['head_sha']})"
        )

    diff_stats = payload.get("diff_stats") or {}
    evidence = tuple(dict(item) for item in payload.get("evidence", ()))
    config_source = metadata.get("config_source")
    if config_path is None and isinstance(config_source, Mapping):
        if config_source.get("kind") != "default":
            raise BenchmarkError(
                f"{entry['id']}: expected default pr-risk policy when --config is omitted, "
                f"but repository {repo_path} loaded config_source={dict(config_source)!r}. "
                f"Use a bare clone or pass an explicit --config file."
            )

    return EntryPrediction(
        entry_id=str(entry["id"]),
        repository=str(entry["repository"]),
        pr_number=int(entry["pr_number"]),
        partition=str(entry["partition"]),
        sampling_stratum=str(entry["sampling_stratum"]),
        merge_base_sha=str(entry["merge_base_sha"]),
        head_sha=str(entry["head_sha"]),
        score=int(payload["score"]),
        uncapped_score=int(payload["uncapped_score"]),
        level=str(payload["level"]).upper(),
        total_churn=int(diff_stats["total_churn"]),
        files_changed=int(diff_stats["files_changed"]),
        lines_added=int(diff_stats.get("lines_added", 0)),
        lines_deleted=int(diff_stats.get("lines_deleted", 0)),
        binary_files_changed=int(diff_stats.get("binary_files_changed", 0)),
        evidence=evidence,
        config_source=dict(config_source) if isinstance(config_source, Mapping) else None,
    )


def collect_predictions_for_entries(
    entries: Sequence[Mapping[str, Any]],
    repo_cache: RepoCache,
    *,
    config_path: Path | None = None,
    analyzer: Callable[[Mapping[str, Any], Path], EntryPrediction] | None = None,
) -> dict[str, EntryPrediction]:
    """Prepare required repos and analyze each entry deterministically."""
    by_repo: dict[str, list[Mapping[str, Any]]] = {}
    repo_urls: dict[str, str] = {}
    for entry in entries:
        repo = str(entry["repository"])
        by_repo.setdefault(repo, []).append(entry)
        repo_urls[repo] = str(entry["repo_url"])

    repo_paths: dict[str, Path] = {}
    for repo in sorted(by_repo.keys()):
        repo_paths[repo] = repo_cache.ensure_repository(repo, repo_urls[repo], by_repo[repo])

    predictions: dict[str, EntryPrediction] = {}
    for entry in entries:
        repo_path = repo_paths[str(entry["repository"])]
        if analyzer is not None:
            pred = analyzer(entry, repo_path)
        else:
            pred = analyze_entry_with_pr_risk(entry, repo_path, config_path=config_path)
        predictions[pred.entry_id] = pred
    return predictions


def load_predictions_with_metadata(
    path: Path,
) -> tuple[dict[str, EntryPrediction], dict[str, Any]]:
    """Load pre-computed per-PR predictions and top-level metadata from JSON."""
    if not path.is_file():
        raise BenchmarkError(f"Predictions file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkError(f"Failed to read predictions file {path}: {exc}") from exc

    records = raw.get("predictions") if isinstance(raw, Mapping) else None
    if not isinstance(records, list):
        raise BenchmarkError("Predictions file must be a JSON object with a 'predictions' list")

    loaded: dict[str, EntryPrediction] = {}
    for index, item in enumerate(records):
        if not isinstance(item, Mapping):
            raise BenchmarkError(
                f"Predictions entry at index {index} in {path} must be a JSON object"
            )
        try:
            pred = EntryPrediction.from_dict(item)
        except (KeyError, TypeError, ValueError) as exc:
            raise BenchmarkError(
                f"Malformed prediction entry at index {index} in {path}: {exc}"
            ) from exc
        if pred.level not in VALID_PR_RISK_LEVELS:
            raise BenchmarkError(
                f"Invalid pr-risk level {pred.level!r} for {pred.entry_id!r} in {path}"
            )
        if pred.entry_id in loaded:
            raise BenchmarkError(
                f"Duplicate entry_id {pred.entry_id!r} in predictions file {path}"
            )
        loaded[pred.entry_id] = pred

    metadata = {
        "config_path": raw.get("config_path"),
        "partition_scope": raw.get("partition_scope"),
        "dataset_path": raw.get("dataset_path"),
    }
    return loaded, metadata


def load_predictions_file(path: Path) -> dict[str, EntryPrediction]:
    """Load pre-computed per-PR predictions from JSON."""
    loaded, _metadata = load_predictions_with_metadata(path)
    return loaded


def save_predictions_file(
    path: Path,
    predictions: Mapping[str, EntryPrediction],
    *,
    partition_scope: str,
    dataset_path: str,
    config_path: str | None = None,
) -> None:
    """Persist per-PR predictions for reproducible offline re-aggregation."""
    payload = {
        "harness_version": HARNESS_VERSION,
        "partition_scope": partition_scope,
        "dataset_path": dataset_path,
        "config_path": config_path,
        "count": len(predictions),
        "predictions": [predictions[key].to_dict() for key in sorted(predictions.keys())],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except OSError as exc:
        raise BenchmarkError(f"Failed to write predictions file {path}: {exc}") from exc


def load_baseline_thresholds_file(path: Path) -> dict[str, bm.BaselineThresholds]:
    """Load frozen calibration-derived baseline thresholds from JSON."""
    if not path.is_file():
        raise BenchmarkError(f"Baseline thresholds file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkError(f"Failed to read baseline thresholds file {path}: {exc}") from exc

    thresholds_map = raw.get("baseline_thresholds", raw) if isinstance(raw, Mapping) else None
    if not isinstance(thresholds_map, Mapping):
        raise BenchmarkError("Baseline thresholds file must contain a JSON object")

    result: dict[str, bm.BaselineThresholds] = {}
    for key, expected_feature in EXPECTED_BASELINE_FEATURES.items():
        if key not in thresholds_map or not isinstance(thresholds_map[key], Mapping):
            raise BenchmarkError(f"Baseline thresholds file missing {key!r}")
        try:
            parsed = bm.BaselineThresholds.from_dict(thresholds_map[key])
        except (KeyError, TypeError, ValueError) as exc:
            raise BenchmarkError(
                f"Malformed baseline threshold entry {key!r} in {path}: {exc}"
            ) from exc
        if parsed.source_partition != "calibration":
            raise BenchmarkError(
                f"Baseline threshold for {key} must originate from 'calibration' partition, "
                f"got {parsed.source_partition!r}"
            )
        if parsed.feature != expected_feature:
            raise BenchmarkError(
                f"Baseline threshold for {key} must use feature {expected_feature!r}, "
                f"got {parsed.feature!r}"
            )
        if parsed.medium_plus_threshold is None and parsed.high_threshold is not None:
            raise BenchmarkError(
                f"Baseline threshold for {key} has high_threshold={parsed.high_threshold} "
                f"while medium_plus_threshold is null"
            )
        if (
            parsed.medium_plus_threshold is not None
            and parsed.high_threshold is not None
            and parsed.high_threshold < parsed.medium_plus_threshold
        ):
            raise BenchmarkError(
                f"Baseline threshold for {key} violates monotonicity: "
                f"high_threshold ({parsed.high_threshold}) < "
                f"medium_plus_threshold ({parsed.medium_plus_threshold})"
            )
        result[key] = parsed
    return result


def save_baseline_thresholds_file(
    path: Path,
    thresholds: Mapping[str, bm.BaselineThresholds],
    *,
    dataset_path: str | None = None,
    config_path: str | None = None,
) -> None:
    """Save frozen calibration-derived baseline thresholds to JSON."""
    payload = {
        "harness_version": HARNESS_VERSION,
        "pr_risk_version": _get_pr_risk_version(),
        "dataset_path": dataset_path,
        "config_path": config_path,
        "baseline_thresholds": {
            key: value.to_dict() for key, value in thresholds.items()
        },
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except OSError as exc:
        raise BenchmarkError(f"Failed to write baseline thresholds file {path}: {exc}") from exc


def evaluate_slice(
    entries: Sequence[Mapping[str, Any]],
    predictions: Mapping[str, EntryPrediction],
    *,
    churn_thresholds: bm.BaselineThresholds | None,
    files_thresholds: bm.BaselineThresholds | None,
) -> dict[str, Any]:
    """Evaluate all locked Tier 1 and Tier 2 metrics on a single partition/stratum slice."""
    ordered_entries = sorted(entries, key=lambda e: str(e["id"]))

    y_outcome: list[int] = []
    y_reviewer_high: list[int] = []
    y_reviewer_elevated: list[int] = []
    y_reviewer_ordinal: list[str] = []

    pr_scores: list[int] = []
    pr_uncapped: list[int] = []
    pr_levels: list[str] = []
    churn_vals: list[int] = []
    files_vals: list[int] = []
    evidence_lists: list[tuple[dict[str, Any], ...]] = []

    repo_counts: Counter[str] = Counter()
    stratum_counts: Counter[str] = Counter()
    outcome_type_counts: Counter[str] = Counter()
    reviewer_class_counts: Counter[str] = Counter()

    for entry in ordered_entries:
        entry_id = str(entry["id"])
        if entry_id not in predictions:
            raise BenchmarkError(f"Missing prediction for manifest entry {entry_id!r}")
        pred = predictions[entry_id]
        if pred.merge_base_sha != entry["merge_base_sha"] or pred.head_sha != entry["head_sha"]:
            raise BenchmarkError(
                f"Prediction SHA mismatch for {entry_id}: "
                f"prediction has {pred.merge_base_sha}..{pred.head_sha}, "
                f"manifest has {entry['merge_base_sha']}..{entry['head_sha']}"
            )

        outcome = entry["documented_outcome"]
        reviewer = entry["reviewer_risk"]

        has_reg = bool(outcome["has_observed_regression"])
        rev_level = str(reviewer["risk_level"]).lower()

        y_outcome.append(1 if has_reg else 0)
        y_reviewer_high.append(1 if rev_level == "high" else 0)
        y_reviewer_elevated.append(1 if rev_level in {"medium", "high"} else 0)
        y_reviewer_ordinal.append(rev_level)

        pr_scores.append(pred.score)
        pr_uncapped.append(pred.uncapped_score)
        pr_levels.append(pred.level)
        churn_vals.append(pred.total_churn)
        files_vals.append(pred.files_changed)
        evidence_lists.append(pred.evidence)

        repo_counts[str(entry["repository"])] += 1
        stratum_counts[str(entry["sampling_stratum"])] += 1
        outcome_type_counts[str(outcome["outcome_type"])] += 1
        reviewer_class_counts[rev_level] += 1

    documented_outcome_block = bm.evaluate_binary_target(
        y_true=y_outcome,
        pr_risk_scores=pr_scores,
        pr_risk_uncapped_scores=pr_uncapped,
        pr_risk_levels=pr_levels,
        diff_churn_values=churn_vals,
        files_changed_values=files_vals,
        evidence_lists=evidence_lists,
        churn_thresholds=churn_thresholds,
        files_thresholds=files_thresholds,
    )
    documented_outcome_block["outcome_type_counts"] = dict(sorted(outcome_type_counts.items()))

    reviewer_high_block = bm.evaluate_binary_target(
        y_true=y_reviewer_high,
        pr_risk_scores=pr_scores,
        pr_risk_uncapped_scores=pr_uncapped,
        pr_risk_levels=pr_levels,
        diff_churn_values=churn_vals,
        files_changed_values=files_vals,
        evidence_lists=evidence_lists,
        churn_thresholds=churn_thresholds,
        files_thresholds=files_thresholds,
    )

    reviewer_elevated_block = bm.evaluate_binary_target(
        y_true=y_reviewer_elevated,
        pr_risk_scores=pr_scores,
        pr_risk_uncapped_scores=pr_uncapped,
        pr_risk_levels=pr_levels,
        diff_churn_values=churn_vals,
        files_changed_values=files_vals,
        evidence_lists=evidence_lists,
        churn_thresholds=churn_thresholds,
        files_thresholds=files_thresholds,
    )

    ordinal_models: dict[str, Any] = {
        "pr_risk": bm.ordinal_confusion_metrics(
            y_reviewer_ordinal, [lvl.lower() for lvl in pr_levels]
        ),
        "diff_churn_baseline": (
            bm.ordinal_confusion_metrics(
                y_reviewer_ordinal,
                bm.apply_baseline_ordinal_levels(churn_vals, churn_thresholds),
            )
            if churn_thresholds is not None
            else None
        ),
        "files_changed_baseline": (
            bm.ordinal_confusion_metrics(
                y_reviewer_ordinal,
                bm.apply_baseline_ordinal_levels(files_vals, files_thresholds),
            )
            if files_thresholds is not None
            else None
        ),
    }

    return {
        "sample_size": len(ordered_entries),
        "repository_counts": dict(sorted(repo_counts.items())),
        "stratum_counts": dict(sorted(stratum_counts.items())),
        "documented_outcome": documented_outcome_block,
        "reviewer_risk": {
            "class_counts": {
                level: reviewer_class_counts.get(level, 0) for level in bm.ORDINAL_LEVELS
            },
            "high": reviewer_high_block,
            "elevated": reviewer_elevated_block,
            "ordinal": ordinal_models,
        },
    }


def evaluate_partition(
    partition_name: str,
    entries: Sequence[Mapping[str, Any]],
    predictions: Mapping[str, EntryPrediction],
    *,
    churn_thresholds: bm.BaselineThresholds | None,
    files_thresholds: bm.BaselineThresholds | None,
) -> dict[str, Any]:
    """Evaluate a single partition (`calibration` or `held_out`) with stratum breakdown."""
    partition_entries = [e for e in entries if e["partition"] == partition_name]
    cw_entries = [e for e in partition_entries if e["sampling_stratum"] == "chronological_window"]

    return {
        "partition": partition_name,
        "sample_size": len(partition_entries),
        "all_strata": evaluate_slice(
            partition_entries,
            predictions,
            churn_thresholds=churn_thresholds,
            files_thresholds=files_thresholds,
        ),
        "chronological_window": evaluate_slice(
            cw_entries,
            predictions,
            churn_thresholds=churn_thresholds,
            files_thresholds=files_thresholds,
        ),
    }


def _fit_thresholds_from_calibration(
    calibration_entries: Sequence[Mapping[str, Any]],
    predictions: Mapping[str, EntryPrediction],
) -> tuple[bm.BaselineThresholds, bm.BaselineThresholds]:
    ordered = sorted(calibration_entries, key=lambda e: str(e["id"]))
    churn_vals = [predictions[str(e["id"])].total_churn for e in ordered]
    files_vals = [predictions[str(e["id"])].files_changed for e in ordered]
    pr_levels = [predictions[str(e["id"])].level for e in ordered]
    return (
        bm.fit_baseline_thresholds(
            "total_churn", churn_vals, pr_levels, source_partition="calibration"
        ),
        bm.fit_baseline_thresholds(
            "files_changed", files_vals, pr_levels, source_partition="calibration"
        ),
    )


def _get_pr_risk_version() -> str:
    try:
        return importlib.metadata.version("pr-risk")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _validate_prediction_matches_entry(
    entry: Mapping[str, Any],
    pred: EntryPrediction,
) -> None:
    entry_id = str(entry["id"])
    if pred.level not in VALID_PR_RISK_LEVELS:
        raise BenchmarkError(f"Invalid pr-risk level {pred.level!r} for {entry_id!r}")
    if (
        pred.repository != entry["repository"]
        or pred.pr_number != entry["pr_number"]
        or pred.partition != entry["partition"]
    ):
        raise BenchmarkError(
            f"Prediction metadata mismatch for {entry_id}: "
            f"prediction has ({pred.repository}#{pred.pr_number}, partition={pred.partition}), "
            f"manifest has ({entry['repository']}#{entry['pr_number']}, partition={entry['partition']})"
        )
    if pred.merge_base_sha != entry["merge_base_sha"] or pred.head_sha != entry["head_sha"]:
        raise BenchmarkError(
            f"Prediction SHA mismatch for {entry_id}: "
            f"prediction has {pred.merge_base_sha}..{pred.head_sha}, "
            f"manifest has {entry['merge_base_sha']}..{entry['head_sha']}"
        )


def run_evaluation(
    manifest: Mapping[str, Any],
    *,
    partition: str = "calibration",
    dataset_path: str = str(DEFAULT_DATASET_PATH),
    repo_cache: RepoCache | None = None,
    predictions: Mapping[str, EntryPrediction] | None = None,
    baseline_thresholds: Mapping[str, bm.BaselineThresholds] | None = None,
    config_path: Path | None = None,
    reported_config_path: str | None = None,
    analyzer: Callable[[Mapping[str, Any], Path], EntryPrediction] | None = None,
    verify_partition_rule: bool = False,
) -> tuple[dict[str, Any], dict[str, EntryPrediction], dict[str, bm.BaselineThresholds] | None]:
    """Run partition-isolated evaluation and return (report_dict, used_predictions, thresholds)."""
    if partition not in VALID_PARTITION_CHOICES:
        raise BenchmarkError(
            f"Invalid partition {partition!r}; must be one of {VALID_PARTITION_CHOICES}"
        )
    if predictions is not None and config_path is not None:
        raise BenchmarkError(
            "Cannot combine --config with pre-computed predictions (--predictions-input); "
            "re-run without --predictions-input to evaluate a different policy config."
        )
    if config_path is not None and not config_path.is_file():
        raise BenchmarkError(f"Policy config file not found: {config_path}")

    validate_manifest(manifest, verify_partition_rule=verify_partition_rule)
    all_entries: list[Mapping[str, Any]] = list(manifest["entries"])
    cal_entries = [e for e in all_entries if e["partition"] == "calibration"]
    ho_entries = [e for e in all_entries if e["partition"] == "held_out"]

    if partition == "calibration":
        target_partitions = ["calibration"]
        entries_to_evaluate = cal_entries
        entries_needed_for_prediction = list(cal_entries)
    elif partition == "held_out":
        target_partitions = ["held_out"]
        entries_to_evaluate = ho_entries
        if baseline_thresholds is not None or not cal_entries:
            entries_needed_for_prediction = list(ho_entries)
        else:
            # Calibration entries are analyzed ONLY for label-free baseline alert-budget
            # thresholds per METHODOLOGY.md Section 7.1; calibration metrics are NOT reported.
            entries_needed_for_prediction = list(cal_entries) + list(ho_entries)
    else:
        target_partitions = ["calibration", "held_out"]
        entries_to_evaluate = list(cal_entries) + list(ho_entries)
        entries_needed_for_prediction = list(cal_entries) + list(ho_entries)

    if predictions is not None:
        all_predictions = dict(predictions)
        missing_ids = [
            str(e["id"]) for e in entries_needed_for_prediction if str(e["id"]) not in all_predictions
        ]
        if missing_ids:
            hint = ""
            if partition == "held_out" and baseline_thresholds is None:
                hint = (
                    " (Calibration predictions are needed to derive baseline thresholds; "
                    "pass --baseline-thresholds <file> to evaluate held_out without calibration predictions.)"
                )
            raise BenchmarkError(
                f"Predictions input missing {len(missing_ids)} required entry(ies): "
                f"{', '.join(missing_ids[:5])}{hint}"
            )
        for entry in entries_needed_for_prediction:
            _validate_prediction_matches_entry(entry, all_predictions[str(entry["id"])])
    else:
        cache = repo_cache if repo_cache is not None else RepoCache()
        all_predictions = collect_predictions_for_entries(
            entries_needed_for_prediction,
            cache,
            config_path=config_path,
            analyzer=analyzer,
        )
        for entry in entries_needed_for_prediction:
            _validate_prediction_matches_entry(entry, all_predictions[str(entry["id"])])

    # Strictly enforce calibration-only baseline threshold fitting (never fit on held_out).
    resolved_thresholds: dict[str, bm.BaselineThresholds] | None
    threshold_source: str
    if baseline_thresholds is not None:
        churn_t = baseline_thresholds["diff_churn_baseline"]
        files_t = baseline_thresholds["files_changed_baseline"]
        if churn_t.source_partition != "calibration" or files_t.source_partition != "calibration":
            raise BenchmarkError("Baseline thresholds must be derived from 'calibration' partition")
        resolved_thresholds = {
            "diff_churn_baseline": churn_t,
            "files_changed_baseline": files_t,
        }
        threshold_source = "external_calibration_file"
    elif cal_entries:
        churn_t, files_t = _fit_thresholds_from_calibration(cal_entries, all_predictions)
        resolved_thresholds = {
            "diff_churn_baseline": churn_t,
            "files_changed_baseline": files_t,
        }
        threshold_source = "calibration"
    else:
        resolved_thresholds = None
        threshold_source = "unavailable_no_calibration_partition"

    churn_thresholds = (
        resolved_thresholds["diff_churn_baseline"] if resolved_thresholds is not None else None
    )
    files_thresholds = (
        resolved_thresholds["files_changed_baseline"] if resolved_thresholds is not None else None
    )

    partitions_report: dict[str, Any] = {}
    for part_name in target_partitions:
        part_entries = cal_entries if part_name == "calibration" else ho_entries
        partitions_report[part_name] = evaluate_partition(
            part_name,
            part_entries,
            all_predictions,
            churn_thresholds=churn_thresholds,
            files_thresholds=files_thresholds,
        )

    # Return only predictions belonging to the requested evaluation partition(s) so
    # --save-predictions never leaks out-of-scope partitions.
    scoped_predictions = {
        str(e["id"]): all_predictions[str(e["id"])] for e in entries_to_evaluate
    }

    effective_config_label = (
        str(config_path) if config_path is not None else reported_config_path
    )

    report: dict[str, Any] = {
        "harness_version": HARNESS_VERSION,
        "dataset_path": dataset_path,
        "dataset_schema_version": manifest["schema_version"],
        "methodology_version": manifest["methodology_version"],
        "pr_risk_version": _get_pr_risk_version(),
        "config_path": effective_config_label,
        "requested_partition": partition,
        "evaluated_partitions": target_partitions,
        "tie_breaking_policy": bm.TIE_BREAKING_POLICY,
        "baseline_thresholds_source": threshold_source,
        "baseline_thresholds": (
            {k: v.to_dict() for k, v in resolved_thresholds.items()}
            if resolved_thresholds is not None
            else None
        ),
        "partitions": partitions_report,
        "limitations": [dict(item) for item in METHODOLOGICAL_LIMITATIONS],
    }

    return report, scoped_predictions, resolved_thresholds


def _fmt_float(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "N/A"
    return f"{value:.{digits}f}"


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value * 100.0:.1f}%"


def _render_binary_target_markdown(
    title: str,
    target_block: Mapping[str, Any],
) -> list[str]:
    lines: list[str] = []
    lines.append(f"#### {title}")
    lines.append("")
    lines.append(
        f"- Sample size: **{target_block['support']}** | "
        f"Positives: **{target_block['positives']}** | "
        f"Negatives: **{target_block['negatives']}** | "
        f"Prevalence: **{_fmt_pct(target_block['prevalence'])}**"
    )
    if "outcome_type_counts" in target_block:
        counts_str = ", ".join(
            f"`{k}`={v}" for k, v in target_block["outcome_type_counts"].items()
        )
        lines.append(f"- Outcome types: {counts_str}")
    lines.append("")

    # Ranking comparison table
    lines.append("**Threshold-Free Ranking Metrics (Imbalance-Aware)**")
    lines.append("")
    lines.append(
        "| Model | PR-AUC | ROC-AUC | P@5 | R@5 | P@10 | R@10 | P@15 | R@15 | P@20 | R@20 | Top-10% P / R | Top-20% P / R |"
    )
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")

    model_labels = (
        ("pr_risk_score", "`pr-risk` (capped)"),
        ("pr_risk_uncapped_score", "`pr-risk` (uncapped)"),
        ("diff_churn_baseline", "`diff_churn_baseline`"),
        ("files_changed_baseline", "`files_changed_baseline`"),
    )
    models = target_block["models"]
    any_tie_split = False
    any_clamped_k = False

    def _fmt_at_k(entry: Mapping[str, Any], field: str) -> str:
        nonlocal any_tie_split, any_clamped_k
        val = _fmt_float(entry[field])
        if entry.get("boundary_tie_split"):
            any_tie_split = True
            return f"{val}*"
        if entry.get("effective_k", 0) < entry.get("requested_k", 0):
            any_clamped_k = True
        return val

    def _fmt_budget_pair(entry: Mapping[str, Any]) -> str:
        nonlocal any_tie_split
        p_str = _fmt_float(entry["precision"])
        r_str = _fmt_float(entry["recall"])
        if entry.get("boundary_tie_split"):
            any_tie_split = True
            return f"{p_str}* / {r_str}*"
        return f"{p_str} / {r_str}"

    for key, label in model_labels:
        rank = models[key]["ranking"]
        at_k = rank["at_k"]
        at_pct = rank["at_budget_pct"]
        p10 = at_pct["10%"]
        p20 = at_pct["20%"]
        lines.append(
            "| "
            + " | ".join(
                [
                    label,
                    _fmt_float(rank["pr_auc"]),
                    _fmt_float(rank["roc_auc"]),
                    _fmt_at_k(at_k["5"], "precision"),
                    _fmt_at_k(at_k["5"], "recall"),
                    _fmt_at_k(at_k["10"], "precision"),
                    _fmt_at_k(at_k["10"], "recall"),
                    _fmt_at_k(at_k["15"], "precision"),
                    _fmt_at_k(at_k["15"], "recall"),
                    _fmt_at_k(at_k["20"], "precision"),
                    _fmt_at_k(at_k["20"], "recall"),
                    _fmt_budget_pair(p10),
                    _fmt_budget_pair(p20),
                ]
            )
            + " |"
        )
    if any_tie_split:
        lines.append("")
        lines.append(
            "_`*` Boundary tie split: a tied score group straddled rank `k`; value is the exact "
            "order-invariant tie-averaged expectation (see JSON `boundary_tie_group_size`)._"
        )
    if any_clamped_k:
        lines.append("")
        lines.append(
            f"_Note: Slice size (`n={target_block['support']}`) is smaller than one or more "
            "requested `k` values; those entries are evaluated at `effective_k = n`._"
        )
    lines.append("")

    # Threshold classification comparison table
    lines.append("**Threshold Classification Metrics (`MEDIUM+` and `HIGH` Operating Points)**")
    lines.append("")
    lines.append(
        "| Model | Operating Point | Alert Rate | Precision | Recall | F1 | FPR | FNR | TP / FP / TN / FN |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    threshold_models = (
        ("pr_risk_score", "`pr-risk`"),
        ("diff_churn_baseline", "`diff_churn_baseline`"),
        ("files_changed_baseline", "`files_changed_baseline`"),
    )
    for key, label in threshold_models:
        thresh_block = models[key]["thresholds"]
        if thresh_block is None:
            lines.append(
                f"| {label} | `MEDIUM+` / `HIGH` | N/A | N/A | N/A | N/A | N/A | N/A | N/A (no calibration thresholds) |"
            )
            continue
        for op_key, op_label in (("medium_plus", "`MEDIUM+`"), ("high", "`HIGH`")):
            m = thresh_block[op_key]
            cm = m["confusion_matrix"]
            lines.append(
                "| "
                + " | ".join(
                    [
                        label,
                        op_label,
                        _fmt_pct(m["predicted_positive_rate"]),
                        _fmt_float(m["precision"]),
                        _fmt_float(m["recall"]),
                        _fmt_float(m["f1"]),
                        _fmt_float(m["fpr"]),
                        _fmt_float(m["fnr"]),
                        f"{cm['tp']} / {cm['fp']} / {cm['tn']} / {cm['fn']}",
                    ]
                )
                + " |"
            )
    lines.append("")

    # Saturation diagnostics
    sat = target_block["saturation"]
    lines.append("**`100`-Score Saturation and `uncapped_score` Quantiles (`pr-risk`)**")
    lines.append("")
    lines.append("| Subset | Count | Saturated (`==100`) | Saturation Rate | p50 | p75 | p90 | max |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for subset_key, subset_label in (
        ("overall", "Overall"),
        ("positive_class", "Positive (`y=1`)"),
        ("negative_class", "Negative (`y=0`)"),
    ):
        sub = sat[subset_key]
        q = sub["uncapped_score_quantiles"]
        lines.append(
            "| "
            + " | ".join(
                [
                    subset_label,
                    str(sub["count"]),
                    str(sub["saturated_count"]),
                    _fmt_pct(sub["saturation_rate"]),
                    _fmt_float(q["p50"], 1),
                    _fmt_float(q["p75"], 1),
                    _fmt_float(q["p90"], 1),
                    _fmt_float(q["max"], 1),
                ]
            )
            + " |"
        )
    lines.append("")

    # Per-rule diagnostics
    rules = target_block["per_rule_diagnostics"]
    if rules:
        lines.append("**Per-`EvidenceItem.rule` Contribution and Noise Diagnostics**")
        lines.append("")
        lines.append(
            "| Rule | Category | Trigger Rate | P(rule\\|pos) | P(rule\\|neg) | Lift | Mean Pts | FP-HIGH Share |"
        )
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
        sorted_rules = sorted(
            rules,
            key=lambda r: (
                -(r["false_positive_high_share"] or 0.0),
                -r["mean_points_overall"],
                r["rule"],
            ),
        )
        for rule_row in sorted_rules:
            lift_str = _fmt_float(rule_row["lift_ratio"], 2)
            if rule_row["lift_ratio"] is None and rule_row.get("lift_ratio_note"):
                lift_str = f"N/A ({rule_row['lift_ratio_note']})"
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{rule_row['rule']}`",
                        f"`{rule_row['category']}`",
                        _fmt_pct(rule_row["trigger_rate"]),
                        _fmt_pct(rule_row["trigger_rate_positive"]),
                        _fmt_pct(rule_row["trigger_rate_negative"]),
                        lift_str,
                        _fmt_float(rule_row["mean_points_overall"], 2),
                        _fmt_pct(rule_row["false_positive_high_share"]),
                    ]
                )
                + " |"
            )
        lines.append("")

    return lines


def _render_ordinal_markdown(ordinal_models: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    lines.append("#### Tier 2c: Reviewer Risk Ordinal 3-Class (`low` / `medium` / `high`)")
    lines.append("")
    lines.append(
        "| Model | Exact Acc | Adj/Exact Acc | MAE | Macro F1 | Weighted F1 | Over-Pred | Under-Pred |"
    )
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for key, label in (
        ("pr_risk", "`pr-risk`"),
        ("diff_churn_baseline", "`diff_churn_baseline`"),
        ("files_changed_baseline", "`files_changed_baseline`"),
    ):
        ord_m = ordinal_models.get(key)
        if ord_m is None:
            lines.append(f"| {label} | N/A | N/A | N/A | N/A | N/A | N/A | N/A |")
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    label,
                    _fmt_pct(ord_m["exact_accuracy"]),
                    _fmt_pct(ord_m["adjacent_or_exact_accuracy"]),
                    _fmt_float(ord_m["mean_absolute_ordinal_error"]),
                    _fmt_float(ord_m["macro_f1"]),
                    _fmt_float(ord_m["weighted_f1"]),
                    _fmt_pct(ord_m["over_prediction_rate"]),
                    _fmt_pct(ord_m["under_prediction_rate"]),
                ]
            )
            + " |"
        )
    lines.append("")

    pr_ord = ordinal_models.get("pr_risk")
    if pr_ord is not None:
        cm = pr_ord["confusion_matrix"]
        lines.append("**`pr-risk` 3x3 Confusion Matrix (Rows = Reviewer Actual, Cols = `pr-risk` Predicted)**")
        lines.append("")
        lines.append("| Actual \\\\ Predicted | `LOW` | `MEDIUM` | `HIGH` |")
        lines.append("| --- | ---: | ---: | ---: |")
        for actual in bm.ORDINAL_LEVELS:
            lines.append(
                f"| `{actual}` | {cm[actual]['low']} | {cm[actual]['medium']} | {cm[actual]['high']} |"
            )
        lines.append("")

    return lines


def _render_slice_markdown(slice_title: str, slice_block: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    lines.append(f"### {slice_title}")
    lines.append("")
    repos_str = ", ".join(f"`{k}`={v}" for k, v in slice_block["repository_counts"].items())
    strata_str = ", ".join(f"`{k}`={v}" for k, v in slice_block["stratum_counts"].items())
    rev_counts = slice_block["reviewer_risk"]["class_counts"]
    lines.append(f"- Total PRs: **{slice_block['sample_size']}**")
    lines.append(f"- Repositories: {repos_str or 'none'}")
    lines.append(f"- Strata: {strata_str or 'none'}")
    lines.append(
        f"- Reviewer risk distribution (Tier 2): "
        f"`low`={rev_counts['low']}, `medium`={rev_counts['medium']}, `high`={rev_counts['high']}"
    )
    lines.append("")

    lines.extend(
        _render_binary_target_markdown(
            "Tier 1: Documented Post-Merge Outcome (`documented_outcome.has_observed_regression`)",
            slice_block["documented_outcome"],
        )
    )
    lines.extend(
        _render_binary_target_markdown(
            "Tier 2a: Blind Reviewer Risk — High (`reviewer_risk == 'high'`)",
            slice_block["reviewer_risk"]["high"],
        )
    )
    lines.extend(
        _render_binary_target_markdown(
            "Tier 2b: Blind Reviewer Risk — Elevated (`reviewer_risk in {'medium', 'high'}`)",
            slice_block["reviewer_risk"]["elevated"],
        )
    )
    lines.extend(_render_ordinal_markdown(slice_block["reviewer_risk"]["ordinal"]))
    return lines


def render_markdown_report(report: Mapping[str, Any]) -> str:
    """Render a complete, methodology-compliant Markdown evaluation report."""
    lines: list[str] = []
    lines.append("# `pr-risk` Benchmark Evaluation Report")
    lines.append("")
    lines.append(f"- **Harness Version:** `{report['harness_version']}`")
    lines.append(f"- **pr-risk Version:** `{report['pr_risk_version']}`")
    lines.append(f"- **Dataset:** `{report['dataset_path']}` (schema `{report['dataset_schema_version']}`, methodology `{report['methodology_version']}`)")
    lines.append(f"- **Policy Config:** `{report['config_path'] or 'default'}`")
    lines.append(f"- **Requested Partition:** `{report['requested_partition']}`")
    lines.append(f"- **Evaluated Partitions (strictly separate):** {', '.join(f'`{p}`' for p in report['evaluated_partitions'])}")
    lines.append(f"- **Tie-Breaking Policy:** {report['tie_breaking_policy']}")
    lines.append("")

    # Baseline calibration thresholds disclosure
    lines.append("## Calibration-Derived Baseline Operating Thresholds")
    lines.append("")
    lines.append(f"- **Threshold Source:** `{report['baseline_thresholds_source']}`")
    b_thresh = report.get("baseline_thresholds")
    if b_thresh:
        lines.append("")
        lines.append(
            "| Baseline | Feature | `MEDIUM+` Threshold | Target / Achieved Rate | `HIGH` Threshold | Target / Achieved Rate |"
        )
        lines.append("| --- | --- | ---: | ---: | ---: | ---: |")
        for key in ("diff_churn_baseline", "files_changed_baseline"):
            t = b_thresh[key]
            med_t = str(t["medium_plus_threshold"]) if t["medium_plus_threshold"] is not None else "never"
            high_t = str(t["high_threshold"]) if t["high_threshold"] is not None else "never"
            lines.append(
                f"| `{key}` | `{t['feature']}` | `{med_t}` | "
                f"{_fmt_pct(t['target_medium_plus_rate'])} / {_fmt_pct(t['achieved_medium_plus_rate'])} | "
                f"`{high_t}` | "
                f"{_fmt_pct(t['target_high_rate'])} / {_fmt_pct(t['achieved_high_rate'])} |"
            )
    lines.append("")

    for part_name in report["evaluated_partitions"]:
        part_block = report["partitions"][part_name]
        lines.append(f"## Partition: `{part_name}` (n={part_block['sample_size']})")
        lines.append("")
        lines.extend(
            _render_slice_markdown(
                f"Full `{part_name}` Partition (All Strata)",
                part_block["all_strata"],
            )
        )
        lines.extend(
            _render_slice_markdown(
                f"Natural-Prevalence Stratum Only (`{part_name}` / `chronological_window`)",
                part_block["chronological_window"],
            )
        )

    lines.append("## Methodological Limitations and Bias Disclosures")
    lines.append("")
    for item in report["limitations"]:
        lines.append(f"- **{item['title']}:** {item['description']}")
    lines.append("")
    return "\n".join(lines)


def render_text_report(report: Mapping[str, Any]) -> str:
    """Render a compact plain-text summary suitable for terminal output."""
    lines: list[str] = []
    lines.append("pr-risk Benchmark Evaluation Summary")
    lines.append("=" * 36)
    lines.append(
        f"Dataset: {report['dataset_path']} | Partition: {report['requested_partition']} | "
        f"Config: {report['config_path'] or 'default'}"
    )
    lines.append(f"Baseline thresholds source: {report['baseline_thresholds_source']}")
    lines.append("")

    for part_name in report["evaluated_partitions"]:
        part = report["partitions"][part_name]
        lines.append(f"Partition: {part_name} (n={part['sample_size']})")
        lines.append("-" * 36)
        for slice_key, slice_label in (
            ("all_strata", "All strata"),
            ("chronological_window", "chronological_window only"),
        ):
            sl = part[slice_key]
            doc = sl["documented_outcome"]
            rev_h = sl["reviewer_risk"]["high"]
            rev_e = sl["reviewer_risk"]["elevated"]
            lines.append(f"  [{slice_label}] n={sl['sample_size']}")
            for t_label, blk in (
                ("Tier 1 documented_outcome", doc),
                ("Tier 2a reviewer_risk=high", rev_h),
                ("Tier 2b reviewer_risk=elevated", rev_e),
            ):
                pr_s = blk["models"]["pr_risk_score"]["ranking"]
                pr_u = blk["models"]["pr_risk_uncapped_score"]["ranking"]
                ch = blk["models"]["diff_churn_baseline"]["ranking"]
                fc = blk["models"]["files_changed_baseline"]["ranking"]
                sat = blk["saturation"]["overall"]
                lines.append(
                    f"    {t_label} (pos={blk['positives']}/{blk['support']}): "
                    f"PR-AUC capped={_fmt_float(pr_s['pr_auc'])}, "
                    f"uncapped={_fmt_float(pr_u['pr_auc'])}, "
                    f"churn={_fmt_float(ch['pr_auc'])}, "
                    f"files={_fmt_float(fc['pr_auc'])} | "
                    f"100-sat={_fmt_pct(sat['saturation_rate'])}"
                )
        lines.append("")

    lines.append("Methodological Limitations (see benchmarks/METHODOLOGY.md Section 8):")
    for item in report["limitations"]:
        lines.append(f"  - {item['title']}: {item['description']}")
    lines.append("")
    return "\n".join(lines)


def _parse_repo_map(items: Sequence[str] | None) -> dict[str, Path]:
    mapping: dict[str, Path] = {}
    for raw in items or ():
        if "=" not in raw:
            raise BenchmarkError(f"Invalid --repo-map value {raw!r}; expected 'owner/repo=/path'")
        repo_name, path_str = raw.split("=", maxsplit=1)
        repo_name = repo_name.strip()
        path_str = path_str.strip()
        if not REPO_NAME_RE.match(repo_name) or not path_str:
            raise BenchmarkError(f"Invalid --repo-map entry {raw!r}")
        mapping[repo_name] = Path(path_str)
    return mapping


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python benchmarks/evaluate.py",
        description=(
            "Reproducible evaluation harness comparing pr-risk against diff-size/churn "
            "and files-changed baselines on benchmarks/dataset.json."
        ),
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help=f"Path to benchmark manifest JSON (default: {DEFAULT_DATASET_PATH})",
    )
    parser.add_argument(
        "--partition",
        choices=VALID_PARTITION_CHOICES,
        default="calibration",
        help=(
            "Partition to evaluate: 'calibration' (default, isolates held_out), "
            "'held_out', or 'all' (reports calibration and held_out strictly separately)."
        ),
    )
    parser.add_argument(
        "--repo-cache",
        type=Path,
        default=DEFAULT_REPO_CACHE_DIR,
        help=f"Directory for cached bare Git clones (default: {DEFAULT_REPO_CACHE_DIR})",
    )
    parser.add_argument(
        "--repo-map",
        action="append",
        default=[],
        metavar="OWNER/REPO=PATH",
        help="Map a manifest repository to an existing local Git repository (repeatable).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        default=False,
        help="Disable all Git network clone/fetch calls and require commits to exist locally.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional explicit .pr-risk.toml policy file forwarded to pr-risk analyze.",
    )
    parser.add_argument(
        "--predictions-input",
        type=Path,
        default=None,
        help="Load pre-computed per-PR predictions JSON instead of running Git/pr-risk.",
    )
    parser.add_argument(
        "--save-predictions",
        type=Path,
        default=None,
        help="Save evaluated per-PR predictions JSON (strictly scoped to evaluated partition).",
    )
    parser.add_argument(
        "--baseline-thresholds",
        type=Path,
        default=None,
        help="Load frozen calibration-derived baseline thresholds JSON.",
    )
    parser.add_argument(
        "--save-baseline-thresholds",
        type=Path,
        default=None,
        help="Save calibration-derived baseline thresholds JSON for held-out evaluation.",
    )
    parser.add_argument(
        "--verify-partition-rule",
        action="store_true",
        default=False,
        help="Enforce the deterministic 60/40 chronological partition rule on the manifest.",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json", "text"),
        default="markdown",
        help="Primary stdout/output report format (default: markdown).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write the primary formatted report to this file instead of stdout.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Additionally write the complete JSON report to this file.",
    )
    parser.add_argument(
        "--markdown-out",
        type=Path,
        default=None,
        help="Additionally write the Markdown report to this file.",
    )
    return parser


def _write_stdout_text(text: str) -> None:
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding:
        try:
            text.encode(encoding)
        except UnicodeEncodeError:
            text = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        except LookupError:
            pass
    sys.stdout.write(text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        manifest = load_and_validate_manifest(
            args.dataset, verify_partition_rule=args.verify_partition_rule
        )
        repo_map = _parse_repo_map(args.repo_map)
        loaded_predictions = None
        predictions_config_path: str | None = None
        if args.predictions_input is not None:
            loaded_predictions, pred_meta = load_predictions_with_metadata(args.predictions_input)
            raw_cfg = pred_meta.get("config_path")
            predictions_config_path = str(raw_cfg) if raw_cfg is not None else None
        loaded_thresholds = (
            load_baseline_thresholds_file(args.baseline_thresholds)
            if args.baseline_thresholds is not None
            else None
        )
        cache = RepoCache(args.repo_cache, repo_map=repo_map, offline=args.offline)

        report, scoped_predictions, resolved_thresholds = run_evaluation(
            manifest,
            partition=args.partition,
            dataset_path=str(args.dataset),
            repo_cache=cache,
            predictions=loaded_predictions,
            baseline_thresholds=loaded_thresholds,
            config_path=args.config,
            reported_config_path=predictions_config_path,
            verify_partition_rule=args.verify_partition_rule,
        )

        effective_config_path = report["config_path"]

        if args.save_predictions is not None:
            save_predictions_file(
                args.save_predictions,
                scoped_predictions,
                partition_scope=args.partition,
                dataset_path=str(args.dataset),
                config_path=effective_config_path,
            )

        if args.save_baseline_thresholds is not None:
            if resolved_thresholds is None:
                raise BenchmarkError(
                    "Cannot save baseline thresholds because no calibration thresholds were computed"
                )
            save_baseline_thresholds_file(
                args.save_baseline_thresholds,
                resolved_thresholds,
                dataset_path=str(args.dataset),
                config_path=effective_config_path,
            )

        json_text = json.dumps(report, indent=2, allow_nan=False) + "\n"
        md_text = render_markdown_report(report)
        text_out = render_text_report(report)

        try:
            if args.json_out is not None:
                args.json_out.parent.mkdir(parents=True, exist_ok=True)
                args.json_out.write_text(json_text, encoding="utf-8")

            if args.markdown_out is not None:
                args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
                args.markdown_out.write_text(md_text, encoding="utf-8")

            primary_text = {
                "json": json_text,
                "markdown": md_text,
                "text": text_out,
            }[args.format]

            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(primary_text, encoding="utf-8")
            else:
                _write_stdout_text(primary_text)
        except OSError as exc:
            raise BenchmarkError(f"Failed to write report output: {exc}") from exc
    except BenchmarkError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
