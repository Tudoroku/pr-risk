# Benchmark Methodology and Anti-Bias Protocol (`v0.9.1`)

- **Methodology Version:** `1.0`
- **Status:** Locked prior to Phase 2 dataset curation (Issue #12)
- **Applies To:** `benchmarks/dataset.json` (Issue #12), evaluation harness (Issue #13), and calibration/reporting in `BENCHMARKS.md` (Issue #14)

## 1. Purpose and Scope

`pr-risk` computes a deterministic **risk index** (capped `0–100`, plus an `uncapped_score`) to help C++/CMake reviewers prioritize pull-request review attention. The score is **not** a calibrated failure probability and **not** formal proof of ABI or behavioral breakage.

This document locks the benchmark definitions, repository selection criteria, deterministic PR sampling frame, two-tier ground-truth schema, anti-bias controls, train/test partition rules, baseline definitions, and evaluation metrics **before** any PR curation or labeling begins. Locking the methodology up front prevents cherry-picking, outcome leakage, circular labeling, and post-hoc threshold tuning on held-out data.

### Evaluation Scope

The `v0.9.1` benchmark evaluates **static diff analysis** (`pr-risk analyze --diff-mode merge-base --format json` without `--run-checks`) across pinned historical commits from real open-source C++/CMake repositories. Replaying multi-year third-party build toolchains is outside the scope of this static benchmark. Third-party repository source trees are **never vendored** into `pr-risk`; only lightweight metadata and verified Git commit SHAs are stored in `benchmarks/dataset.json`.

---

## 2. Core Definitions: High-Review-Risk PR vs. Post-Merge Observed Regression

A frequent source of benchmark validity error is conflating *pre-merge review complexity* with *post-merge escaped defects*. This benchmark defines them as distinct concepts and records them as separate ground-truth fields.

### 2.1 High-Review-Risk PR (Pre-Merge Reviewer Perspective)

A **high-review-risk PR** is a change whose semantic complexity, blast radius, failure-mode severity, or cross-platform/downstream sensitivity warrants heightened expert human review *before* merge, regardless of whether a defect ultimately escapes to the default branch.

- A high-review-risk PR can merge cleanly with zero post-merge regressions (for example, because careful review and testing caught edge cases before merge).
- Conversely, a small or routine-looking PR can still cause a severe post-merge regression.

### 2.2 Post-Merge Observed Regression (Outcome Perspective)

A **post-merge observed regression** is a verifiable negative post-merge event attributed to a merged PR in public repository history. Every entry in `benchmarks/dataset.json` is classified into one of five mutually exclusive `outcome_type` values:

| `outcome_type` | `has_observed_regression` | Definition |
| --- | --- | --- |
| `revert` | `true` | A subsequent merged commit or PR explicitly reverts the PR (or a substantive part of it) due to a defect, build breakage, or regression. |
| `regression_fix` | `true` | A subsequent merged PR or commit explicitly fixes a bug, crash, compile/link error, ABI/API regression, or behavioral defect introduced by the PR (confirmed by explicit PR/commit citation or linked regression issue). |
| `documented_breakage` | `true` | A verifiable post-merge issue, release note, or maintainer comment documents a regression or downstream breakage caused by the PR (e.g., platform/compiler build failure, unintended API/ABI incompatibility, or packaging break). |
| `build_or_test_failure` | `true` | A verifiable post-merge default-branch CI, build, or test failure directly attributed to the merged PR. |
| `none` | `false` | No verifiable post-merge revert, linked regression-fix PR/commit, or documented breakage was identified in the repository audit window. |

**Important:** `outcome_type: "none"` means *no documented regression was observed*, not proof that the PR was defect-free (see Section 8 on observability bias).

---

## 3. Two-Tier Ground Truth Schema

Every PR entry in `benchmarks/dataset.json` MUST store **two independent ground-truth objects** so neither conflates the other during evaluation or calibration:

### 3.1 Tier 1: `documented_outcome` (Objective Post-Merge Record)

Captures only verifiable post-merge historical evidence:

- `has_observed_regression` (`boolean`): `true` if and only if `outcome_type != "none"`.
- `outcome_type` (`string`): One of `"none"`, `"revert"`, `"regression_fix"`, `"documented_breakage"`, `"build_or_test_failure"`.
- `outcome_reference_url` (`string | null`): Verifiable GitHub URL to the reverting commit/PR, follow-up regression-fix PR/commit, or regression issue. Required (valid `https://github.com/...` URL) whenever `has_observed_regression` is `true`; MUST be `null` when `outcome_type` is `"none"`.
- `outcome_justification` (`string`): Non-empty factual summary of the documented post-merge evidence (or confirmation that an audit of PR timeline, revert/fix references, and linked issues found no documented regression).

### 3.2 Tier 2: `reviewer_risk` (Blind Pre-Merge Review Risk Label)

Captures human reviewer judgment of pre-merge review risk based strictly on the PR's technical substance (title, description, pre-merge scope, semantic complexity, and blast radius), **blind to `pr-risk` outputs and independent of post-merge outcomes**:

- `risk_level` (`"low" | "medium" | "high"`): Assigned using the non-circular rubric below:
  - **`low`**: Localized, straightforward, easily verifiable change with minimal blast radius. Examples: documentation or comment updates, typo/formatting fixes, isolated unit-test additions, trivial compiler-warning suppressions, small self-contained helper adjustments, or single-line build list updates (such as adding a new test source to an existing target).
  - **`medium`**: Moderate technical complexity or blast radius requiring careful domain review. Examples: non-trivial feature additions, multi-component behavioral adjustments, parser/formatter/sink logic changes, platform- or compiler-specific compatibility workarounds, subtle bug fixes with edge-case interactions, or packaging/CMake option changes with moderate cross-platform impact.
  - **`high`**: High semantic subtlety, wide blast radius, or severe failure-mode potential requiring expert review and thorough cross-platform verification. Examples: core lifetime/memory-safety/concurrency/thread-pool changes, public contract/ABI/semantic compatibility changes affecting downstream consumers, complex template/constexpr/macro rewrites, broad cross-cutting architectural refactors, or build-system/install/export-target overhauls affecting downstream builds.
- `justification` (`string`): Non-empty, PR-specific technical rationale grounded in change semantics, concurrency/memory/API/cross-platform impact, and blast radius. MUST NOT cite `pr-risk` scores, rule IDs, or mechanical single-file-type heuristics.

---

## 4. Repository Selection and Deterministic Sampling Protocol

### 4.1 Objective Repository Inclusion Criteria

Repositories are selected prior to PR sampling using four objective criteria:

1. **Real-world C++/CMake codebase:** Public, actively maintained C++ repository using CMake as a primary build system (root `CMakeLists.txt`, install/export targets, and cross-platform CI).
2. **Rich, verifiable PR history:** High volume of merged GitHub pull requests during the sampling window with GitHub-accessible `base_sha`, `head_sha`, and `merge_base_sha`.
3. **Architectural diversity:** Distinct C++ domain and build characteristics so calibration does not overfit a single style (e.g., template/constexpr formatting library, macro/reporter testing framework, concurrent multithreaded logging library).
4. **Traceable post-merge outcomes:** Active maintainer habit of citing originating PRs/commits in reverts, follow-up bug fixes, and regression issues, enabling verifiable `documented_outcome` auditing.

### 4.2 Selected Repositories

| Repository | URL | Default Branch | Architectural Profile |
| --- | --- | --- | --- |
| `fmtlib/fmt` | `https://github.com/fmtlib/fmt` | `master` | Widely deployed C++ formatting library; heavy template/`constexpr`/UTF/locale logic, strict public API stability, CMake export/install targets. |
| `catchorg/Catch2` | `https://github.com/catchorg/Catch2` | `devel` | Widely deployed C++ testing framework; compiled static library, macros/matchers/reporters/benchmarks, rich CMake tooling (`CatchAddTests`, package config). |
| `gabime/spdlog` | `https://github.com/gabime/spdlog` | `v1.x` | Widely deployed C++ logging library; async thread pool/concurrency, sinks/formatters, header-only vs. compiled modes, bundled vs. external `fmt` CMake options. |

### 4.3 Fixed Sampling Window and Eligibility Rules

- **Sampling Window:** Merged PRs with `merged_at` in `[2022-01-01T00:00:00Z, 2025-12-31T23:59:59Z]` (4 full calendar years). Ending the window well before collection (December 2026) provides at least ~11 months of post-merge observation time so reverts and regression fixes have time to materialize, reducing right-censoring bias.
- **Uniform Eligibility Filters:**
  1. Pull request is merged (`merged_at != null`) into the repository's default branch listed in Section 4.2.
  2. Author is not an automated dependency/CI bot (exclude accounts matching `*[bot]`, e.g., `dependabot[bot]`, `renovate[bot]`, `github-actions[bot]`).
  3. GitHub API `/repos/{owner}/{repo}/compare/{base_sha}...{head_sha}` resolves a valid 40-character hexadecimal `merge_base_commit.sha`, and `head_sha != merge_base_sha` (non-empty commit diff).

### 4.4 Two-Stratum Deterministic Sampling Frame

In mature open-source C++ projects, documented post-merge regressions represent a small minority of merged PRs. Purely unstratified sampling of 100–200 PRs yields too few verified regressions to measure recall, PR-AUC, or per-rule failure modes reliably; conversely, hand-picking PRs introduces severe cherry-picking bias. To resolve both constraints transparently, the dataset uses a **locked two-stratum deterministic sampling design** targeting **120–150 total PRs** (within the required 100–200 range):

1. **Stratum A — `chronological_window` (Natural-Prevalence Systematic Sample):**
   - Query all eligible merged PRs targeting the repository's default branch within `[2022-01-01T00:00:00Z, 2025-12-31T23:59:59Z]` via GitHub Search/Pulls API.
   - Sort deterministically by `(merged_at ASC, pr_number ASC)`.
   - Let `M` be the number of eligible PRs in the sorted repository list. Select `N_base = 35` PRs per repository (`105` total across the 3 repositories) using deterministic uniform systematic sampling: pick indices `floor(i * M / 35)` for `i = 0, 1, ..., 34`. If a selected index fails GitHub compare-SHA resolution (e.g., force-pushed/unresolvable history), advance to the next unused index `idx + 1` (mod `M`) and record the adjustment in `sampling_metadata`.
   - Every selected PR is then audited for `documented_outcome` (whether any subsequent revert, regression fix, or breakage issue cites it) and blind-labeled for `reviewer_risk`.
   - This stratum preserves the natural PR mix and natural documented-regression base rate across the full 4-year timeline.

2. **Stratum B — `outcome_enriched` (Deterministic Verified-Regression Cohort):**
   - Query GitHub Search API for merged PRs (or commits/issues) in each repository after `2022-01-01` matching remediation patterns (`"Revert"`, `"regression"`, `"broke"`, `"fixes regression"`, `"revert PR"`) that explicitly reference an originating merged PR number or commit.
   - For each remediation event, trace back to the **originating merged PR** (the PR that introduced the regression, not the remediation/revert PR itself).
   - Keep candidates where: (a) the originating PR meets the Section 4.3 eligibility rules inside `[2022-01-01T00:00:00Z, 2025-12-31T23:59:59Z]`, (b) the post-merge regression link is explicit and verifiable via a public GitHub URL, and (c) the originating PR is not already included in Stratum A.
   - Sort verified candidates deterministically by `(merged_at ASC, pr_number ASC)` and include up to `15` PRs per repository (uniformly subsampled by `floor(i * K / 15)` if `K > 15`, or all `K` if `K <= 15`).
   - Because Stratum B intentionally oversamples positive documented outcomes, every entry records `sampling_stratum`, and downstream evaluation (#13/#14) MUST report both full-partition metrics and `chronological_window`-only metrics (see Section 7 and Section 8).

---

## 5. Anti-Cherry-Picking, Anti-Outcome-Leakage, and Anti-Circularity Controls

The following controls are mandatory and auditable:

1. **Strict Blind Labeling (No `pr-risk` Inspection):**
   - During Phase 2 dataset curation and labeling, `pr-risk` MUST NOT be run on any candidate or selected PR, and `pr-risk` scoring rules, weights, or signal outputs MUST NOT be consulted.
   - `benchmarks/dataset.json` includes a top-level `blind_labeling_attestation` and automated schema validation (`tests/test_benchmark_dataset.py`) rejects any `pr-risk` output or leakage fields (`score`, `uncapped_score`, `pr_risk_score`, `risk_score`, `evidence`, `signals`, `recommendation`).
2. **Anti-Circularity in `reviewer_risk`:**
   - Do **not** label a PR as `medium` or `high` merely because it touches `CMakeLists.txt`, `*.hpp`/`*.h` headers, or crosses a line-count threshold. A trivial header comment/typo fix or appending one test file to `CMakeLists.txt` is `low` risk; a small but subtle UB, lifetime, or threading change in a `.cpp` file can be `high` risk.
   - Do **not** label every bug-fix PR as inherently risky. Assess the actual technical subtlety, edge-case interaction, and blast radius of each fix.
   - `reviewer_risk.justification` MUST explain technical review risk in domain terms and MUST NOT reference `pr-risk`, risk scores, or rule prefixes (`CMAKE-`, `API-`, `SRC-`, `DIR-`, `TEST-`, `DIFF-`, `EXEC-`).
3. **Anti-Outcome-Leakage:**
   - `documented_outcome` fields (especially `outcome_reference_url` pointing to post-merge reverts/fixes) are strictly ground-truth evaluation labels and MUST NEVER be passed into `pr-risk` or used to construct diff endpoints.
   - `reviewer_risk` is assigned from pre-merge technical complexity/blast radius alone, **without** automatically forcing `reviewer_risk.risk_level = "high"` whenever `has_observed_regression == true`. Small or localized PRs that unexpectedly caused regressions remain `low` or `medium` reviewer risk when their pre-merge scope was genuinely narrow; conversely, complex architectural PRs that landed cleanly remain `high` reviewer risk.
4. **Anti-Cherry-Picking:**
   - Selection within both strata follows the deterministic rules in Section 4.4 rather than subjective picking of "interesting" PRs.
   - All commit SHAs (`base_sha`, `head_sha`, `merge_base_sha`) are verified directly against GitHub's API; no synthetic or fabricated entries are permitted.

---

## 6. Deterministic `calibration` vs. `held_out` Partition Assignment

To prevent overfitting during weight/threshold calibration (#14), every manifest entry is assigned to either `"calibration"` or `"held_out"` using a **100% deterministic chronological split stratified by `(repository, sampling_stratum)`**:

1. Group all manifest entries by `(repository, sampling_stratum)`.
2. Within each group, sort entries chronologically by `(merged_at ASC, pr_number ASC)`.
3. Let `n` be the group size and `k = floor(0.60 * n)` (rounded down, with `1 <= k < n` whenever `n >= 2`).
   - Indices `0 .. k - 1` (the **earliest 60%**) are assigned `partition = "calibration"`.
   - Indices `k .. n - 1` (the **most recent 40%**) are assigned `partition = "held_out"`.

### Rationale and Governance

- **Forward-in-time generalization:** Tuning uses earlier PRs and held-out evaluation tests later PRs, avoiding future-to-past temporal leakage.
- **Balanced coverage:** Splitting within each `(repository, sampling_stratum)` group guarantees that both `calibration` and `held_out` contain all 3 repositories and both strata (ensuring adequate positive regression counts in `held_out` for PR-AUC and recall).
- **Automated auditability:** `tests/test_benchmark_dataset.py` deterministically recomputes the partition rule from `(repository, sampling_stratum, merged_at, pr_number)` and fails if any entry deviates.
- **Strict isolation in #14:** All exploratory error analysis, rule-noise audits, and weight/threshold tuning MUST operate exclusively on `partition == "calibration"`. Candidate defaults are frozen before running a single transparent evaluation on `partition == "held_out"`, and `BENCHMARKS.md` reports both partitions side-by-side.

---

## 7. Locked Baselines and Evaluation Metrics (for #13 and #14)

### 7.1 Deterministic Baselines

Every baseline is evaluated on the exact same `merge_base_sha..head_sha` Git diff used by `pr-risk analyze --diff-mode merge-base --format json`:

1. **Diff-Size / Churn Baseline (`diff_churn_baseline`):**
   - Continuous ranking score: `total_churn = additions + deletions` across all changed files in `git diff --numstat <merge_base_sha>..<head_sha>` (binary files contribute `0` line churn).
   - Discrete operating-point comparison (`MEDIUM+` and `HIGH` equivalents): deterministic thresholds selected on the `calibration` partition to match the predicted positive rate (alert budget) of `pr-risk` at `MEDIUM+` and `HIGH`, enabling fair precision/recall comparison at equal review-alert volume.
2. **Files-Changed Baseline (`files_changed_baseline`):**
   - Continuous ranking score: `files_changed` (count of modified/added/deleted/renamed files in `git diff --numstat <merge_base_sha>..<head_sha>`).
   - Discrete operating-point comparison: deterministic calibration-derived thresholds matching `pr-risk`'s `MEDIUM+` and `HIGH` alert rates on `calibration`.

### 7.2 Evaluation Targets (Reported Separately)

Metrics MUST be computed and reported **separately** for Tier 1 (`documented_outcome`) and Tier 2 (`reviewer_risk`), and separately for `calibration` and `held_out` (plus a `chronological_window`-only breakdown):

1. **Tier 1 — Documented Outcome (`y_outcome`):** Binary target where `1` = `documented_outcome.has_observed_regression == true`, `0` = `false`.
2. **Tier 2a — Reviewer Risk High (`y_reviewer_high`):** Binary target where `1` = `reviewer_risk.risk_level == "high"`, `0` = `"low"` or `"medium"`.
3. **Tier 2b — Reviewer Risk Elevated (`y_reviewer_elevated`):** Binary target where `1` = `reviewer_risk.risk_level in {"medium", "high"}`, `0` = `"low"`.
4. **Tier 2c — Reviewer Risk Ordinal 3-Class:** `low` / `medium` / `high` compared directly against `pr-risk` levels `LOW` / `MEDIUM` / `HIGH`.

### 7.3 Locked Imbalance-Aware and Calibration Metrics

For each target and partition (and for `pr-risk` capped `score`, `pr-risk` `uncapped_score`, `diff_churn_baseline`, and `files_changed_baseline`):

- **Threshold-Free Ranking Metrics (Imbalance-Aware):**
  - **PR-AUC (Average Precision)** — primary ranking metric under class imbalance.
  - **ROC-AUC** — secondary threshold-free ranking metric.
  - **Precision@k** and **Top-k Recall** for `k ∈ {5, 10, 15, 20}` (and top-10% / top-20% alert budgets, deterministic tie-breaking disclosed).
- **Threshold Classification Metrics (at `MEDIUM+` and `HIGH` thresholds):**
  - Precision, Recall, F1 score, False Positive Rate (FPR), False Negative Rate (FNR).
  - Confusion matrices: 2x2 for binary targets (`y_outcome`, `y_reviewer_high`, `y_reviewer_elevated`) and 3x3 for ordinal `reviewer_risk`.
- **Score Saturation and Per-Rule Diagnostics (`pr-risk` only):**
  - **`100`-score saturation rate:** Fraction of evaluated PRs hitting `score == 100` (overall and broken down by positive vs. negative class), plus `uncapped_score` summary quantiles (`p50`, `p75`, `p90`, `max`).
  - **Per-`EvidenceItem.rule` contribution and noise stats:** Trigger rate overall, trigger rate on positive vs. negative examples, lift ratio (`P(rule | positive) / P(rule | negative)`), mean points contributed, and share of false-positive `HIGH` predictions where the rule contributed points.

---

## 8. Class Imbalance, Selection Bias, and Limitations Disclosure

All downstream reports (`#13` harness outputs and `#14` `BENCHMARKS.md`) MUST prominently disclose the following methodological limitations:

1. **Class Imbalance and Outcome Enrichment:** Documented post-merge regressions are rare in mature open-source C++ projects. Because `outcome_enriched` intentionally increases positive-outcome counts for statistical power, the combined dataset's positive rate exceeds the natural base rate. Natural-prevalence precision and false-positive rates MUST always be inspected on the `chronological_window` stratum alone.
2. **Observability / Negative-Label Uncertainty:** `outcome_type: "none"` indicates no publicly documented revert, linked regression fix, or breakage issue was found. Silent bugs, unlinked follow-up fixes, or downstream-only defects may exist without leaving a traceable GitHub link.
3. **Survivorship Bias (Merged PRs Only):** Unmerged and closed PRs—including risky PRs caught and rejected during human review—are excluded because they have no post-merge outcome. Static risk scoring on open PRs in production sees a broader distribution than merged-only history.
4. **Repository and Domain Selection Bias:** `fmtlib/fmt`, `catchorg/Catch2`, and `gabime/spdlog` are mature, library-centric, well-tested open-source C++/CMake projects. Metric values cannot be assumed to generalize without re-calibration to proprietary monorepos, embedded firmware, kernel/driver code, or legacy C++ projects.
5. **Subjectivity of Reviewer-Assigned Risk Labels:** Even with blind labeling and a written rubric, retrospective single-rater `reviewer_risk` labels are noisier than multi-reviewer pre-merge consensus. That is why `reviewer_risk` is never merged with `documented_outcome`.
6. **Static-Only Scope and Risk-Index Semantics:** Because execution checks (`--run-checks`) are not run across historical third-party toolchains, this benchmark measures only static diff/patch heuristics. Even after calibration, `pr-risk` outputs remain deterministic **risk indices**, not failure probabilities.

---

## 9. Manifest Schema (`benchmarks/dataset.json`)

`benchmarks/dataset.json` MUST conform to the following JSON structure (enforced by `tests/test_benchmark_dataset.py`):

```json
{
  "schema_version": "1.0",
  "methodology_version": "1.0",
  "methodology_doc": "benchmarks/METHODOLOGY.md",
  "created_at": "2026-12-15T00:00:00Z",
  "blind_labeling_attestation": "All entries were sampled and labeled without running pr-risk or consulting pr-risk scores, weights, or signal outputs.",
  "sampling_protocol": {
    "window_start": "2022-01-01T00:00:00Z",
    "window_end": "2025-12-31T23:59:59Z",
    "strata": {
      "chronological_window": "Deterministic uniform systematic sample of 35 eligible merged non-bot PRs per repository sorted by (merged_at ASC, pr_number ASC).",
      "outcome_enriched": "Deterministic cohort of up to 15 eligible originating merged PRs per repository with verifiable post-merge reverts, regression fixes, or documented breakages, excluding PRs already in chronological_window."
    },
    "partition_rule": "Within each (repository, sampling_stratum) group sorted by (merged_at ASC, pr_number ASC), indices 0..floor(0.60*n)-1 are calibration and indices floor(0.60*n)..n-1 are held_out.",
    "repositories": [
      {
        "repository": "owner/repo",
        "repo_url": "https://github.com/owner/repo",
        "default_branch": "main",
        "selection_rationale": "...",
        "query_metadata": {
          "eligible_pool_size": 0,
          "chronological_window_count": 35,
          "outcome_enriched_count": 10
        }
      }
    ]
  },
  "entries": [
    {
      "id": "owner-repo-pr-123",
      "repository": "owner/repo",
      "repo_url": "https://github.com/owner/repo",
      "pr_number": 123,
      "pr_url": "https://github.com/owner/repo/pull/123",
      "title": "PR title",
      "merged_at": "2023-05-10T12:34:56Z",
      "base_ref": "master",
      "base_sha": "<40-char lowercase hex>",
      "head_sha": "<40-char lowercase hex>",
      "merge_base_sha": "<40-char lowercase hex from GitHub compare API>",
      "sampling_stratum": "chronological_window",
      "sampling_metadata": {
        "query_source": "github_rest_pulls_or_search",
        "stratum_index": 0,
        "window_start": "2022-01-01T00:00:00Z",
        "window_end": "2025-12-31T23:59:59Z"
      },
      "partition": "calibration",
      "documented_outcome": {
        "has_observed_regression": false,
        "outcome_type": "none",
        "outcome_reference_url": null,
        "outcome_justification": "Audited PR timeline and repository revert/regression history; no documented post-merge revert, regression fix, or breakage was linked to this PR."
      },
      "reviewer_risk": {
        "risk_level": "low",
        "justification": "Self-contained change with narrow blast radius ..."
      }
    }
  ]
}
```

Forbidden leakage keys at entry or nested levels include `score`, `uncapped_score`, `pr_risk_score`, `risk_score`, `predicted_level`, `evidence`, `signals`, and `recommendation`.
