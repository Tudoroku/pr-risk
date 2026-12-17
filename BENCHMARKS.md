# `pr-risk` Real-World Benchmark Evaluation & Calibration (`v0.9.1`)

`pr-risk` computes a deterministic **risk index** (`0–100`, plus additive `uncapped_score`) for C++/CMake pull requests to help reviewers prioritize review attention. **The score is strictly a deterministic risk index—not a calibrated probability of failure and not formal proof of ABI or behavioral breakage.**

This document publishes the `v0.9.1` real-world static benchmark evaluation and calibration study conducted under the locked protocol in [`benchmarks/METHODOLOGY.md`](benchmarks/METHODOLOGY.md) using the curated dataset in [`benchmarks/dataset.json`](benchmarks/dataset.json) and the reproducible harness in [`benchmarks/evaluate.py`](benchmarks/evaluate.py).

---

## Executive Summary

1. **Strict Partition Isolation:** All error diagnosis, saturation inspection, rule-noise analysis, and default weight selection were performed **strictly on the `calibration` partition (`n = 81`)**. Candidate defaults were frozen before running a **single transparent evaluation** on the untouched `held_out` partition (`n = 55`). No weights or thresholds were tuned or iterated against `held_out`.
2. **Minimal, Interpretable Calibration Update (`src/pr_risk/risk.py`):** Only three over-weighted base/penalty defaults in `RiskWeights` were adjusted (all clean multiples of 5), keeping thresholds (`medium = 40`, `high = 70`), `source_file = 5`, `max_source_score = 25`, all patch-signal/directory/diff-size constants, and all execution weights unchanged:
   - `missing_tests`: `25` → **`10`** (`-15`)
   - `cmake`: `25` → **`15`** (`-10`)
   - `header_api`: `25` → **`20`** (`-5`)
3. **Key Empirical Findings (Before `v0.9.0` → After `v0.9.1`):**
   - **Pre-merge high review risk (`Tier 2a: reviewer_risk == "high"`):** Calibrated defaults improved capped PR-AUC on both `calibration` (`0.548` → **`0.633`**, `+0.085`) and untouched `held_out` (`0.693` → **`0.795`**, `+0.102`), lifted ROC-AUC on both (`0.867` → **`0.905`** calibration; `0.826` → **`0.885`** held-out), cut `HIGH` false-positive rates by ~3–4× (`0.174` → **`0.043`** calibration; `0.209` → **`0.070`** held-out), and reached **`1.000` Top-10% precision (`0.500` recall)** on `held_out` vs. `0.833 / 0.417` for `diff_churn_baseline`.
   - **Pre-merge elevated review risk & 3-class alignment (`Tier 2b/2c`):** On `held_out`, `pr-risk` (`v0.9.1`) outperformed both `diff_churn_baseline` and `files_changed_baseline` on Tier 2b PR-AUC (`0.833` vs. `0.778` and `0.669`; natural-prevalence `chronological_window`: `0.758` vs. `0.687` and `0.608`), achieved **`0` low-risk PRs misclassified as `HIGH`** (`0.0%` low-risk `HIGH` FPR on both partitions), and cut ordinal over-prediction sharply (`46.9%` → **`27.2%`** calibration; `41.8%` → **`29.1%`** held-out; natural-prevalence held-out exact accuracy `45.2%` → **`54.8%`**, Macro F1 `0.462` → **`0.574`**).
   - **Documented post-merge regressions (`Tier 1: documented_outcome`):** Predicting post-merge regressions from static diffs alone is genuinely hard (`0.327` PR-AUC / `0.701` ROC-AUC on `calibration`; `0.358` PR-AUC / `0.602` ROC-AUC on `held_out`). On untouched `held_out`, calibrated `pr-risk` outperformed both `diff_churn_baseline` (`0.349` PR-AUC, `0.561` ROC-AUC) and `files_changed_baseline` (`0.265` PR-AUC, `0.435` ROC-AUC) on ranking metrics and nearly doubled `HIGH` F1 at matched alert budget (`0.308` vs. `0.160` for `diff_churn_baseline`, `0.071` for `files_changed_baseline`). However, reducing `MEDIUM+` / `HIGH` alert volume traded off some Tier 1 recall (`MEDIUM+` `1.000` → `0.812` on `held_out`), missing small single-file CMake changes without recognized patch signals (see [Failure-Mode Analysis](#failure-mode-analysis)).
   - **Score saturation (`score == 100`):** Reduced on `calibration` from `9.9%` (`8/81`) to **`6.2%` (`5/81`)** (`-37.5%`), and remained **`7.3%` (`4/55`)** on `held_out`, where all `4/4` saturated PRs were genuine `reviewer_risk == "high"` changes (`0.0%` saturation on `low`/`medium` PRs).

---

## Dataset, Pinned Refs, and Partition Protocol

All 136 historical merged pull requests come from three mature open-source C++/CMake repositories sampled deterministically over `[2022-01-01T00:00:00Z, 2025-12-31T23:59:59Z]` and pinned by exact 40-character Git commit SHAs (`base_sha`, `head_sha`, `merge_base_sha`) in [`benchmarks/dataset.json`](benchmarks/dataset.json).

- **Dataset Manifest:** `benchmarks/dataset.json` (`schema_version: "1.0"`, `methodology_version: "1.0"`)
- **Manifest SHA-256:** `cc85771041eeaad1855451034e29122fb7c84c467061fd5994ba210ed9a288c2`
- **Partition Rule (chronological forward-in-time split):** Within each `(repository, sampling_stratum)` group sorted by `(merged_at ASC, pr_number ASC)`, the earliest `floor(0.60 * n)` entries are assigned to `calibration` and the remaining `40%` (most recent) to `held_out`. Verified automatically by `--verify-partition-rule` and `tests/test_benchmark_dataset.py`.

| Repository | Default Branch | Partition | Total PRs | `chronological_window` | `outcome_enriched` | Tier 1 Positives (`has_observed_regression`) | Merged Date Range (UTC) | Pinned Boundary PRs (`merge_base..head` 12-char SHAs) |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| [`catchorg/Catch2`](https://github.com/catchorg/Catch2) | `devel` | `calibration` | 24 | 21 | 3 | 3 | `2022-01-01` .. `2023-11-14` | `#2183` (`6b55f5d780c5..b5547f2ef6be`) .. `#2706` (`766541d12d64..f372cec0c5ff`) |
| [`catchorg/Catch2`](https://github.com/catchorg/Catch2) | `devel` | `held_out` | 17 | 14 | 3 | 3 | `2023-12-10` .. `2025-09-25` | `#2749` (`7b793314e557..395631286305`) .. `#3031` (`b626e4c7aedb..e880ebb8dae4`) |
| [`fmtlib/fmt`](https://github.com/fmtlib/fmt) | `master` | `calibration` | 30 | 21 | 9 | 9 | `2022-01-01` .. `2024-01-15` | `#2684` (`79c66d66bd53..e88320094075`) .. `#3810` (`f9294f0e608c..610382920297`) |
| [`fmtlib/fmt`](https://github.com/fmtlib/fmt) | `master` | `held_out` | 20 | 14 | 6 | 8 | `2023-11-25` .. `2025-10-17` | `#3727` (`dd6f657a7910..eedce0a7476f`) .. `#4581` (`656d14db8bea..1b2549ec70ca`) |
| [`gabime/spdlog`](https://github.com/gabime/spdlog) | `v1.x` | `calibration` | 27 | 21 | 6 | 6 | `2022-01-05` .. `2024-02-29` | `#2234` (`32fedcf90c65..3540ba32e956`) .. `#3023` (`134f9194bb93..da7788aaf073`) |
| [`gabime/spdlog`](https://github.com/gabime/spdlog) | `v1.x` | `held_out` | 18 | 14 | 4 | 5 | `2024-03-21` .. `2025-11-13` | `#3044` (`d03eb40c179d..341e51a169cd`) .. `#3487` (`88a0e07ad5bb..6770ddbd53a7`) |
| **Total (`calibration`)** | — | **`calibration`** | **81** | **63** | **18** | **18** (`22.2%`) | `2022-01-01` .. `2024-02-29` | Full 40-char SHAs in [`benchmarks/dataset.json`](benchmarks/dataset.json) |
| **Total (`held_out`)** | — | **`held_out`** | **55** | **42** | **13** | **16** (`29.1%`) | `2023-11-25` .. `2025-11-13` | Full 40-char SHAs in [`benchmarks/dataset.json`](benchmarks/dataset.json) |

*Note on `fmtlib/fmt` date overlap:* Because the 60/40 chronological split is applied independently within each `(repository, sampling_stratum)` group, `fmtlib/fmt`'s `outcome_enriched` held-out boundary (`#3727`, `2023-11-25`) precedes the end of its `chronological_window` calibration window (`#3810`, `2024-01-15`), while every stratum individually remains strictly forward-in-time.

### Two-Tier Ground Truth Separation

Following [`benchmarks/METHODOLOGY.md`](benchmarks/METHODOLOGY.md), objective post-merge outcomes and pre-merge reviewer risk labels are **never combined**:

- **Tier 1 (`documented_outcome.has_observed_regression`):** Verifiable post-merge regressions (`revert`, `regression_fix`, `documented_breakage`, or `build_or_test_failure` with a public GitHub reference URL). Calibration: `18/81` (`22.2%` overall; `0/63` in `chronological_window`). Held-out: `16/55` (`29.1%` overall; `3/42 = 7.1%` in `chronological_window`).
- **Tier 2 (`reviewer_risk.risk_level`):** Blind pre-merge reviewer risk judgment (`low` / `medium` / `high`) assigned without running `pr-risk` or inspecting its outputs. Calibration: `42 low / 27 medium / 12 high`. Held-out: `22 low / 21 medium / 12 high`. Evaluated separately as **Tier 2a** (`high`), **Tier 2b** (`medium` or `high`), and **Tier 2c** (3-class ordinal).

---

## Reproducible Commands

Run from the repository root after installing `pr-risk` in editable mode (`pip install -e ".[dev]"`). Bare Git clones are cached outside the workspace (default: `~/.cache/pr-risk-benchmarks/repos`), so subsequent runs work completely offline with `--offline`.

### 1. Reproduce `v0.9.1` Calibrated Defaults (`calibration` + `held_out` Reported Strictly Separately)

```bash
# Step A: Evaluate calibration partition and freeze calibration-derived baseline thresholds
python benchmarks/evaluate.py \
  --dataset benchmarks/dataset.json \
  --partition calibration \
  --verify-partition-rule \
  --format markdown \
  --json-out v091-calibration.json \
  --markdown-out v091-calibration.md \
  --save-baseline-thresholds v091-calibration-thresholds.json \
  --save-predictions v091-calibration-predictions.json

# Step B: Single transparent evaluation on held_out using frozen calibration baseline thresholds
python benchmarks/evaluate.py \
  --dataset benchmarks/dataset.json \
  --partition held_out \
  --verify-partition-rule \
  --baseline-thresholds v091-calibration-thresholds.json \
  --format markdown \
  --json-out v091-heldout.json \
  --markdown-out v091-heldout.md \
  --save-predictions v091-heldout-predictions.json
```

*(Equivalently, `python benchmarks/evaluate.py --dataset benchmarks/dataset.json --partition all --verify-partition-rule --format markdown` fits baseline thresholds strictly on `calibration` and outputs `calibration` and `held_out` in separate sections.)*

### 2. Reproduce Pre-Calibration `v0.9.0` Defaults (Before-Calibration Reference)

Save the pre-calibration `v0.9.0` policy defaults as `v090-defaults.pr-risk.toml`:

```toml
[policy.weights]
cmake = 25
header_api = 25
source_file = 5
missing_tests = 25
build_failure = 30
test_failure = 25
build_timeout = 20
test_timeout = 20

[policy.thresholds]
medium = 40
high = 70

[policy.limits]
max_source_score = 25
```

Then run the harness with `--config` (after repositories are cached, add `--offline`):

```bash
python benchmarks/evaluate.py \
  --dataset benchmarks/dataset.json \
  --partition all \
  --verify-partition-rule \
  --offline \
  --config v090-defaults.pr-risk.toml \
  --format markdown \
  --json-out v090-all.json \
  --markdown-out v090-all.md
```

### Calibration-Derived Baseline Operating Thresholds

Discrete `MEDIUM+` and `HIGH` thresholds for `diff_churn_baseline` (`total_churn`) and `files_changed_baseline` (`files_changed`) are fit **strictly on `calibration`** (label-free) to match `pr-risk`'s calibration alert rates, then applied unchanged to `held_out`:

| Policy | Baseline | Feature | `MEDIUM+` Threshold | Calibration Target / Achieved Rate | `HIGH` Threshold | Calibration Target / Achieved Rate |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `v0.9.0` (before) | `diff_churn_baseline` | `total_churn` | `>= 3` | 82.7% / 76.5% | `>= 31` | 27.2% / 27.2% |
| `v0.9.0` (before) | `files_changed_baseline` | `files_changed` | `>= 1` | 82.7% / 100.0% | `>= 3` | 27.2% / 24.7% |
| `v0.9.1` (after) | `diff_churn_baseline` | `total_churn` | `>= 5` | 67.9% / 66.7% | `>= 191` | 13.6% / 13.6% |
| `v0.9.1` (after) | `files_changed_baseline` | `files_changed` | `>= 2` | 67.9% / 45.7% | `>= 5` | 13.6% / 14.8% |

---

## Calibration Diagnosis & Weight Decisions (`calibration` Partition Only, `n = 81`)

Inspecting the pre-calibration (`v0.9.0`) outputs strictly on `calibration` revealed four concrete problems:

1. **Severe `MEDIUM+` / `HIGH` Over-Alerting:** Under `v0.9.0`, `82.7%` of calibration PRs (`77.8%` in natural-prevalence `chronological_window`) were classified as `MEDIUM+` and `27.2%` as `HIGH`, yielding `46.9%` ordinal over-prediction (`50.8%` in `chronological_window`) and flagging `28/42` (`66.7%`) of `low` reviewer-risk PRs as `MEDIUM` or `HIGH`.
2. **`missing_tests = 25` Dominated Scores With Flat/Inverted Signal:** `missing_tests` triggered on `77.8%` (`63/81`) of calibration PRs and contributed the single largest average point load (`19.44` mean points/PR), yet exhibited weak or inverted lift:
   - Tier 1 (`documented_outcome`): `P(rule|pos) = 88.9%`, `P(rule|neg) = 74.6%`, **Lift = `1.19`**, `FP-HIGH Share = 60.0%`.
   - Tier 2a (`reviewer_risk == "high"`): `P(rule|pos) = 50.0%`, `P(rule|neg) = 82.6%`, **Lift = `0.61`** (inverted — high-risk PRs included tests *more* often than trivial low-risk edits; `0.25` lift in `chronological_window`), `FP-HIGH Share = 83.3%`.
   - Tier 2b (`elevated`): `P(rule|pos) = 76.9%`, `P(rule|neg) = 78.6%`, **Lift = `0.98`**, `FP-HIGH Share = 100.0%`.
   - Because `+25` exceeded `api_patch_signals (+15)` and `large_diff (+10/+20)`, a 5-file reverted feature PR with tests (`gabime/spdlog#2883`, `high` reviewer risk, `55`) ranked *below* 1-line untested header typo/warning fixes (`60`) and a 7-line low-risk bugfix (`gabime/spdlog#2269`, `75 HIGH`).
3. **File-Presence Weights (`cmake = 25`, `header_api = 25`) Crowded Patch Signals and Compressed the `100` Cap:**
   - `cmake_files_changed` alone had weak Tier 1 lift (`1.08`) because routine CMake comment/test-list tweaks (`gabime/spdlog#2445`, `fmtlib/fmt#2991`, `fmtlib/fmt#3264`) scored `25 + 25 = 50 (MEDIUM)` with zero CMake patch signals. By contrast, `cmake_patch_signals (+15)` and `sensitive_cmake_patch_signals (+20)` had strong Tier 2a lift (`4.31` and `17.25`).
   - `header_api_files_changed` had strong recall (`88.9%` of regressions, `91.7%` of `high` reviewer risk, lift `1.51–1.78`), warranting a higher weight than `cmake`, but at `+25` on top of `public_api_directory_changed (+10)` and `missing_tests (+25)`, 24/81 PRs piled up at `score == 60` (`10` points from `HIGH`).
   - Additive base weights also caused `8/81` (`9.9%`) PRs to saturate at `100/100` (including `41.7%` of `high`-risk PRs and `60.0%` in `chronological_window`), costing **`-0.125` Tier 2a PR-AUC** (`0.548` capped vs. `0.673` uncapped; `-0.240` in `chronological_window`).

### Summary of Calibrated Default Changes (`src/pr_risk/risk.py`)

| Setting | `v0.9.0` Default | `v0.9.1` Calibrated Default | Change | Calibration Rationale |
| --- | ---: | ---: | ---: | --- |
| `RiskWeights.missing_tests` | `25` | **`10`** | `-15` | Keeps missing tests visible as an advisory penalty without dominating scores or ranking trivial untested edits above tested API/CMake changes. |
| `RiskWeights.cmake` | `25` | **`15`** | `-10` | Keeps benign CMake tweaks without patch signals `LOW` (`15+10=25`), while letting CMake patch signals (`+15`) and sensitive target/link/package changes (`+20`) elevate PRs to `MEDIUM`/`HIGH`. |
| `RiskWeights.header_api` | `25` | **`20`** | `-5` | Preserves strong header recall (`20+10+10=40 MEDIUM` for untested `include/` headers) while leaving headroom before `HIGH` (`70`) and reducing cap saturation. |
| `RiskWeights.source_file` | `5` | **`5`** | `0` | Positive lift (`1.43–2.74`); no calibration evidence warranted changing it. |
| `RiskLimits.max_source_score` | `25` | **`25`** | `0` | Lowering to `20` produced zero metric change on `calibration`. |
| `RiskThresholds.medium` / `high` | `40` / `70` | **`40` / `70`** | `0` | Weight re-balancing already aligned alert rates and ordinal boundaries without shifting the familiar `0–39 / 40–69 / 70–100` bands. |
| Execution weights (`build_failure=30`, `test_failure=25`, `build_timeout=20`, `test_timeout=20`) | Unchanged | **Unchanged** | `0` | Static-only benchmark does not run `--run-checks`; execution weights are deliberately not modified without execution benchmark evidence (see `docs/deterministic-consistency-audit.md` observation #4; teams wanting standalone check failures on docs/empty diffs to trigger `--ci --fail-on medium` can raise these in `.pr-risk.toml`). |

### Per-Repository Calibration Consistency (`calibration` Only, `n = 81`)

To guard against single-repository overfitting, the frozen candidate was verified across all three repositories individually on `calibration` before evaluating `held_out`:

| Repository (`calibration`) | Policy | Tier 1 PR-AUC / ROC-AUC | Tier 2a PR-AUC / ROC-AUC | Ordinal Exact Acc | Ordinal Macro F1 | Ordinal MAE | Saturated (`==100`) |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| `catchorg/Catch2` (`n = 24`) | `v0.9.0` | `0.175` / `0.611` | `0.593` / `0.925` | 58.3% | 0.590 | 0.417 | 5 |
| `catchorg/Catch2` (`n = 24`) | **`v0.9.1`** | `0.161` / `0.563` | **`0.688`** / **`0.931`** | **66.7%** | **0.605** | **0.333** | **4** |
| `fmtlib/fmt` (`n = 30`) | `v0.9.0` | `0.706` / `0.820` | `0.581` / `0.864` | 50.0% | 0.522 | 0.533 | 2 |
| `fmtlib/fmt` (`n = 30`) | **`v0.9.1`** | **`0.706`** / **`0.828`** | **`0.681`** / **`0.868`** | **60.0%** | **0.615** | **0.400** | **0** |
| `gabime/spdlog` (`n = 27`) | `v0.9.0` | `0.365` / `0.560` | `0.710` / `0.722` | 44.4% | 0.421 | 0.593 | 1 |
| `gabime/spdlog` (`n = 27`) | **`v0.9.1`** | **`0.394`** / **`0.647`** | **`0.778`** / **`0.917`** | **66.7%** | **0.676** | **0.333** | **1** |

---

## Side-by-Side Evaluation Results: `calibration` vs. Untouched `held_out`

All ranking metrics follow the exact tie-handling policy in `benchmarks/metrics.py`: PR-AUC and ROC-AUC aggregate tied scores as score groups (order-invariant), and Top-k / Top-% metrics compute exact tie-averaged expectations when a tie group straddles rank `k` (`*` denotes a boundary tie split).

### 1. Tier 1: Documented Post-Merge Outcome (`documented_outcome.has_observed_regression`)

*Positives: `18/81` (`22.2%`) on `calibration`; `16/55` (`29.1%`) on `held_out`.*

#### 1a. Threshold-Free Ranking Metrics (All Strata)

| Partition | Model | PR-AUC | ROC-AUC | P@10 / R@10 | P@20 / R@20 | Top-10% P / R | Top-20% P / R |
| --- | --- | ---: | ---: | --- | --- | --- | --- |
| `calibration` (`n = 81`) | `pr-risk v0.9.0` (capped) | 0.335 | 0.691 | 0.400* / 0.222* | 0.300 / 0.333 | 0.333 / 0.167 | 0.331* / 0.312* |
| `calibration` (`n = 81`) | `pr-risk v0.9.0` (uncapped) | 0.328 | 0.686 | 0.400* / 0.222* | 0.300 / 0.333 | 0.333 / 0.167 | 0.331* / 0.312* |
| `calibration` (`n = 81`) | **`pr-risk v0.9.1` (capped)** | **0.327** | **0.701** | **0.400\* / 0.222\*** | **0.300 / 0.333** | **0.333 / 0.167** | **0.328\* / 0.310\*** |
| `calibration` (`n = 81`) | **`pr-risk v0.9.1` (uncapped)** | **0.330** | **0.700** | **0.400\* / 0.222\*** | **0.300 / 0.333** | **0.333 / 0.167** | **0.328\* / 0.310\*** |
| `calibration` (`n = 81`) | `diff_churn_baseline` | 0.399 | 0.745 | 0.300 / 0.167 | 0.450* / 0.500* | 0.333 / 0.167 | 0.471 / 0.444 |
| `calibration` (`n = 81`) | `files_changed_baseline` | 0.280 | 0.643 | 0.133* / 0.074* | 0.350 / 0.389 | 0.111 / 0.056 | 0.279* / 0.264* |
| **`held_out` (`n = 55`)** | `pr-risk v0.9.0` (capped) | 0.360 | 0.599 | 0.450* / 0.281* | 0.350* / 0.438* | 0.333* / 0.125* | 0.455 / 0.312 |
| **`held_out` (`n = 55`)** | `pr-risk v0.9.0` (uncapped) | 0.360 | 0.597 | 0.450* / 0.281* | 0.350* / 0.438* | 0.333* / 0.125* | 0.455 / 0.312 |
| **`held_out` (`n = 55`)** | **`pr-risk v0.9.1` (capped)** | **0.358** | **0.602** | **0.400 / 0.250** | **0.400 / 0.500** | **0.333 / 0.125** | **0.455\* / 0.312\*** |
| **`held_out` (`n = 55`)** | **`pr-risk v0.9.1` (uncapped)** | **0.358** | **0.599** | **0.400 / 0.250** | **0.400 / 0.500** | **0.333 / 0.125** | **0.455\* / 0.312\*** |
| **`held_out` (`n = 55`)** | `diff_churn_baseline` | 0.349 | 0.561 | 0.200 / 0.125 | 0.400 / 0.500 | 0.333 / 0.125 | 0.182 / 0.125 |
| **`held_out` (`n = 55`)** | `files_changed_baseline` | 0.265 | 0.435 | 0.100 / 0.062 | 0.272* / 0.340* | 0.000 / 0.000 | 0.091* / 0.062* |

#### 1b. Operating-Point Classification Metrics (`MEDIUM+` and `HIGH`, All Strata)

| Partition | Model | Operating Point | Alert Rate | Precision | Recall | F1 | FPR | FNR | TP / FP / TN / FN |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `calibration` | `pr-risk v0.9.0` | `MEDIUM+` | 82.7% | 0.269 | 1.000 | 0.424 | 0.778 | 0.000 | 18 / 49 / 14 / 0 |
| `calibration` | **`pr-risk v0.9.1`** | **`MEDIUM+`** | **67.9%** | **0.309** | **0.944** | **0.466** | **0.603** | **0.056** | **17 / 38 / 25 / 1** |
| `calibration` | `diff_churn` (`v0.9.1` budget) | `MEDIUM+` | 66.7% | 0.315 | 0.944 | 0.472 | 0.587 | 0.056 | 17 / 37 / 26 / 1 |
| `calibration` | `files_changed` (`v0.9.1` budget) | `MEDIUM+` | 45.7% | 0.351 | 0.722 | 0.473 | 0.381 | 0.278 | 13 / 24 / 39 / 5 |
| `calibration` | `pr-risk v0.9.0` | `HIGH` | 27.2% | 0.318 | 0.389 | 0.350 | 0.238 | 0.611 | 7 / 15 / 48 / 11 |
| `calibration` | **`pr-risk v0.9.1`** | **`HIGH`** | **13.6%** | **0.455** | **0.278** | **0.345** | **0.095** | **0.722** | **5 / 6 / 57 / 13** |
| `calibration` | `diff_churn` (`v0.9.1` budget) | `HIGH` | 13.6% | 0.364 | 0.222 | 0.276 | 0.111 | 0.778 | 4 / 7 / 56 / 14 |
| `calibration` | `files_changed` (`v0.9.1` budget) | `HIGH` | 14.8% | 0.167 | 0.111 | 0.133 | 0.159 | 0.889 | 2 / 10 / 53 / 16 |
| **`held_out`** | `pr-risk v0.9.0` | `MEDIUM+` | 89.1% | 0.327 | 1.000 | 0.492 | 0.846 | 0.000 | 16 / 33 / 6 / 0 |
| **`held_out`** | **`pr-risk v0.9.1`** | **`MEDIUM+`** | **74.5%** | **0.317** | **0.812** | **0.456** | **0.718** | **0.188** | **13 / 28 / 11 / 3** |
| **`held_out`** | `diff_churn` (`v0.9.1` budget) | `MEDIUM+` | 74.5% | 0.317 | 0.812 | 0.456 | 0.718 | 0.188 | 13 / 28 / 11 / 3 |
| **`held_out`** | `files_changed` (`v0.9.1` budget) | `MEDIUM+` | 49.1% | 0.259 | 0.438 | 0.326 | 0.513 | 0.562 | 7 / 20 / 19 / 9 |
| **`held_out`** | `pr-risk v0.9.0` | `HIGH` | 34.5% | 0.368 | 0.438 | 0.400 | 0.308 | 0.562 | 7 / 12 / 27 / 9 |
| **`held_out`** | **`pr-risk v0.9.1`** | **`HIGH`** | **18.2%** | **0.400** | **0.250** | **0.308** | **0.154** | **0.750** | **4 / 6 / 33 / 12** |
| **`held_out`** | `diff_churn` (`v0.9.1` budget) | `HIGH` | 16.4% | 0.222 | 0.125 | 0.160 | 0.179 | 0.875 | 2 / 7 / 32 / 14 |
| **`held_out`** | `files_changed` (`v0.9.1` budget) | `HIGH` | 21.8% | 0.083 | 0.062 | 0.071 | 0.282 | 0.938 | 1 / 11 / 28 / 15 |

---

### 2. Tier 2: Blind Pre-Merge Reviewer Risk (`reviewer_risk`)

#### 2a. Tier 2a — Reviewer Risk High (`reviewer_risk == "high"`, All Strata)

*Positives: `12/81` (`14.8%`) on `calibration`; `12/55` (`21.8%`) on `held_out`.*

| Partition | Model | Capped PR-AUC | Uncapped PR-AUC | Capped ROC-AUC | Top-10% P / R | `HIGH` Alert Rate | `HIGH` Precision | `HIGH` Recall | `HIGH` F1 | `HIGH` FPR |
| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `calibration` | `pr-risk v0.9.0` | 0.548 | 0.673 | 0.867 | 0.667 / 0.500 | 27.2% | 0.455 | 0.833 | 0.588 | 0.174 |
| `calibration` | **`pr-risk v0.9.1`** | **0.633** | **0.700** | **0.905** | **0.667 / 0.500** | **13.6%** | **0.727** | **0.667** | **0.696** | **0.043** |
| `calibration` | `diff_churn` (`v0.9.1` budget) | 0.743 | — | 0.914 | 0.667 / 0.500 | 13.6% | 0.636 | 0.583 | 0.609 | 0.058 |
| `calibration` | `files_changed` (`v0.9.1` budget) | 0.553 | — | 0.850 | 0.556 / 0.417 | 14.8% | 0.500 | 0.500 | 0.500 | 0.087 |
| **`held_out`** | `pr-risk v0.9.0` | 0.693 | 0.693 | 0.826 | 0.750* / 0.375* | 34.5% | 0.526 | 0.833 | 0.645 | 0.209 |
| **`held_out`** | **`pr-risk v0.9.1`** | **0.795** | **0.795** | **0.885** | **1.000 / 0.500** | **18.2%** | **0.700** | **0.583** | **0.636** | **0.070** |
| **`held_out`** | `diff_churn` (`v0.9.1` budget) | 0.800 | — | 0.924 | 0.833 / 0.417 | 16.4% | 0.778 | 0.583 | 0.667 | 0.047 |
| **`held_out`** | `files_changed` (`v0.9.1` budget) | 0.591 | — | 0.783 | 0.667 / 0.333 | 21.8% | 0.417 | 0.417 | 0.417 | 0.163 |

#### 2b. Tier 2b — Reviewer Risk Elevated (`reviewer_risk in {"medium", "high"}`, All Strata)

*Positives: `39/81` (`48.1%`) on `calibration`; `33/55` (`60.0%`) on `held_out`.*

| Partition | Model | PR-AUC | ROC-AUC | Top-20% P / R | `MEDIUM+` Precision | `MEDIUM+` Recall | `MEDIUM+` F1 | `MEDIUM+` FPR | `HIGH` Precision / FPR |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- |
| `calibration` | `pr-risk v0.9.0` | 0.836 | 0.855 | 0.963* / 0.420* | 0.582 | 1.000 | 0.736 | 0.667 | 0.909 / 0.048 |
| `calibration` | **`pr-risk v0.9.1`** | **0.849** | **0.869** | **0.966\* / 0.421\*** | **0.655** | **0.923** | **0.766** | **0.452** | **1.000 / 0.000** |
| `calibration` | `diff_churn` (`v0.9.1` budget) | 0.841 | 0.836 | 0.941 / 0.410 | 0.630 | 0.872 | 0.731 | 0.476 | 0.909 / 0.024 |
| `calibration` | `files_changed` (`v0.9.1` budget) | 0.695 | 0.712 | 0.809* / 0.353* | 0.676 | 0.641 | 0.658 | 0.286 | 0.833 / 0.048 |
| **`held_out`** | `pr-risk v0.9.0` | 0.828 | 0.777 | 0.909 / 0.303 | 0.673 | 1.000 | 0.805 | 0.727 | 0.895 / 0.091 |
| **`held_out`** | **`pr-risk v0.9.1`** | **0.833** | **0.765** | **1.000\* / 0.333\*** | **0.683** | **0.848** | **0.757** | **0.591** | **1.000 / 0.000** |
| **`held_out`** | `diff_churn` (`v0.9.1` budget) | 0.778 | 0.715 | 0.727 / 0.242 | 0.683 | 0.848 | 0.757 | 0.591 | 0.778 / 0.091 |
| **`held_out`** | `files_changed` (`v0.9.1` budget) | 0.669 | 0.573 | 0.591* / 0.197* | 0.667 | 0.545 | 0.600 | 0.409 | 0.583 / 0.227 |

#### 2c. Tier 2c — Reviewer Risk Ordinal 3-Class (`low` / `medium` / `high`, All Strata)

| Partition | Model | Exact Acc | Adj/Exact Acc | MAE | Macro F1 | Weighted F1 | Over-Pred | Under-Pred |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `calibration` (`n = 81`) | `pr-risk v0.9.0` | 50.6% | 97.5% | 0.519 | 0.520 | 0.504 | 46.9% | 2.5% |
| `calibration` (`n = 81`) | **`pr-risk v0.9.1`** | **64.2%** | **100.0%** | **0.358** | **0.655** | **0.651** | **27.2%** | **8.6%** |
| `calibration` (`n = 81`) | `diff_churn` (`v0.9.1` budget) | 59.3% | 98.8% | 0.420 | 0.596 | 0.602 | 28.4% | 12.3% |
| `calibration` (`n = 81`) | `files_changed` (`v0.9.1` budget) | 56.8% | 96.3% | 0.469 | 0.527 | 0.564 | 19.8% | 23.5% |
| **`held_out` (`n = 55`)** | `pr-risk v0.9.0` | 54.5% | 96.4% | 0.491 | 0.541 | 0.522 | 41.8% | 3.6% |
| **`held_out` (`n = 55`)** | **`pr-risk v0.9.1`** | **54.5%** | **98.2%** | **0.473** | **0.558** | **0.544** | **29.1%** | **16.4%** |
| **`held_out` (`n = 55`)** | `diff_churn` (`v0.9.1` budget) | 58.2% | 96.4% | 0.455 | 0.590 | 0.576 | 23.6% | 18.2% |
| **`held_out` (`n = 55`)** | `files_changed` (`v0.9.1` budget) | 43.6% | 87.3% | 0.691 | 0.423 | 0.426 | 20.0% | 36.4% |

**`pr-risk v0.9.1` 3×3 Confusion Matrices (Rows = Reviewer Actual, Cols = Predicted):**

| Actual \ Predicted (`calibration`, `n = 81`) | `LOW` | `MEDIUM` | `HIGH` | | Actual \ Predicted (`held_out`, `n = 55`) | `LOW` | `MEDIUM` | `HIGH` |
| --- | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: |
| `low` (42) | 23 | 19 | 0 | | `low` (22) | 9 | 13 | 0 |
| `medium` (27) | 3 | 21 | 3 | | `medium` (21) | 4 | 14 | 3 |
| `high` (12) | 0 | 4 | 8 | | `high` (12) | 1 | 4 | 7 |

---

### 3. Natural-Prevalence Breakdown (`chronological_window` Stratum Only)

Because `outcome_enriched` intentionally oversamples documented regressions, natural-prevalence alert rates, precision, and false-positive rates MUST be inspected on `chronological_window` alone (`calibration`: `n = 63`, `0` documented regressions, `38 low / 20 medium / 5 high`; `held_out`: `n = 42`, `3` documented regressions [`7.1%`], `22 low / 14 medium / 6 high`):

| Partition (`chronological_window`) | Model | Alert Rate (`M+` / `H`) | Tier 1 FPR (`M+` / `H`) | Tier 2a Capped PR-AUC | Tier 2a `HIGH` F1 | Tier 2b PR-AUC | Tier 2b `HIGH` Prec / FPR | Ordinal Exact Acc | Ordinal Macro F1 | Over-Pred |
| --- | --- | --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| `calibration` (`n = 63`) | `pr-risk v0.9.0` | 77.8% / 23.8% | 0.778 / 0.238 | 0.565 | 0.500 | 0.797 | 0.867 / 0.053 | 49.2% | 0.494 | 50.8% |
| `calibration` (`n = 63`) | **`pr-risk v0.9.1`** | **60.3% / 9.5%** | **0.603 / 0.095** | **0.655** | **0.727** | **0.808** | **1.000 / 0.000** | **68.3%** | **0.691** | **27.0%** |
| `calibration` (`n = 63`) | `diff_churn` (`v0.9.1` budget) | 58.7% / 11.1% | 0.587 / 0.111 | 0.732 | 0.500 | 0.743 | 0.857 / 0.026 | 57.1% | 0.545 | 31.7% |
| `calibration` (`n = 63`) | `files_changed` (`v0.9.1` budget) | 38.1% / 15.9% | 0.381 / 0.159 | 0.742 | 0.533 | 0.614 | 0.800 / 0.053 | 55.6% | 0.490 | 23.8% |
| **`held_out` (`n = 42`)** | `pr-risk v0.9.0` | 85.7% / 31.0% | 0.846 / 0.308 | 0.675 | 0.526 | 0.767 | 0.846 / 0.091 | 45.2% | 0.462 | 52.4% |
| **`held_out` (`n = 42`)** | **`pr-risk v0.9.1`** | **71.4% / 14.3%** | **0.718 / 0.154** | **0.758** | **0.667** | **0.758** | **1.000 / 0.000** | **54.8%** | **0.574** | **35.7%** |
| **`held_out` (`n = 42`)** | `diff_churn` (`v0.9.1` budget) | 69.0% / 16.7% | 0.718 / 0.179 | 0.783 | 0.769 | 0.687 | 0.714 / 0.091 | 57.1% | 0.613 | 31.0% |
| **`held_out` (`n = 42`)** | `files_changed` (`v0.9.1` budget) | 50.0% / 26.2% | 0.513 / 0.282 | 0.694 | 0.471 | 0.608 | 0.545 / 0.227 | 52.4% | 0.497 | 26.2% |

*Note on `held_out` `chronological_window` Tier 1 (`3` observed regressions out of `42` PRs):* All three models had `0` `HIGH` true positives on those 3 small natural-window regressions (`v0.9.1` `pr-risk` caught `2/3` at `MEDIUM+` [`66.7%` recall, `0.075` PR-AUC, `0.453` ROC-AUC] vs. `1/3` for `diff_churn_baseline` [`0.069` PR-AUC, `0.299` ROC-AUC] and `1/3` for `files_changed_baseline` [`0.073` PR-AUC, `0.397` ROC-AUC]). With `n_pos = 3`, natural-prevalence Tier 1 estimates have wide sampling variance.

---

### 4. Score Saturation (`== 100`) & Per-Rule Signal Diagnostics

#### 4a. `100`-Score Saturation and `uncapped_score` Quantiles

| Partition | Policy | Overall Saturated (`== 100`) | `uncapped_score` p50 / p75 / p90 / max | Saturated on Tier 2a `high` | Saturated on Tier 2a `low`/`medium` |
| --- | --- | ---: | --- | ---: | ---: |
| `calibration` (`n = 81`) | `v0.9.0` | 8 / 81 (`9.9%`) | `60.0` / `70.0` / `95.0` / `190.0` | 5 / 12 (`41.7%`) | 3 / 69 (`4.3%`) |
| `calibration` (`n = 81`) | **`v0.9.1`** | **5 / 81 (`6.2%`)** | **`40.0` / `50.0` / `75.0` / `175.0`** | **4 / 12 (`33.3%`)** | **1 / 69 (`1.4%`)** |
| `held_out` (`n = 55`) | `v0.9.0` | 4 / 55 (`7.3%`) | `60.0` / `77.5` / `90.0` / `155.0` | 4 / 12 (`33.3%`) | 0 / 43 (`0.0%`) |
| `held_out` (`n = 55`) | **`v0.9.1`** | **4 / 55 (`7.3%`)** | **`40.0` / `55.0` / `73.0` / `140.0`** | **4 / 12 (`33.3%`)** | **0 / 43 (`0.0%`)** |

#### 4b. Per-`EvidenceItem.rule` Empirical Lift (`v0.9.1`, All Strata)

| Rule | Category | Cal Trigger Rate | Cal Mean Pts (`v0.9.0` → `v0.9.1`) | Cal Lift (T1 / T2a / T2b) | Held-Out Trigger Rate | Held-Out Lift (T1 / T2a / T2b) |
| --- | --- | ---: | --- | --- | ---: | --- |
| `api_patch_signals` | `api` | 18.5% | `2.78` → `2.78` | `2.33` / `6.57` / `15.08` | 23.6% | `2.84` / `11.94` / `∞` *(0 neg)* |
| `large_diff` | `diff` | 17.3% | `3.21` → `3.21` | `1.94` / `10.35` / `14.00` | 27.3% | `1.62` / `7.17` / `2.67` |
| `many_files_changed` | `diff` | 7.4% | `1.48` → `1.48` | `0.00` / `5.75` / `∞` *(0 neg)* | 12.7% | `0.41` / `8.96` / `1.67` |
| `sensitive_cmake_patch_signals` | `cmake` | 4.9% | `0.99` → `0.99` | `1.17` / `17.25` / `∞` *(0 neg)* | 5.5% | `0.00` / `0.00` / `1.33` |
| `cmake_patch_signals` | `cmake` | 8.6% | `1.30` → `1.30` | `1.40` / `4.31` / `6.46` | 9.1% | `0.00` / `0.00` / `1.00` |
| `source_files_changed` | `source` | 38.3% | `3.09` → `3.09` | `1.43` / `2.74` / `1.96` | 34.5% | `1.12` / `3.23` / `1.44` |
| `header_api_files_changed` | `api` | 65.4% | `16.36` → **`13.09`** | `1.51` / `1.51` / `1.78` | 65.5% | `1.38` / `1.58` / `1.52` |
| `public_api_directory_changed` | `directory` | 51.9% | `5.19` → `5.19` | `1.75` / `1.15` / `1.94` | 52.7% | `1.49` / `1.14` / `1.27` |
| `production_directory_changed` | `directory` | 18.5% | `1.85` → `1.85` | `0.25` / `2.09` / `1.62` | 23.6% | `0.44` / `3.07` / `2.22` |
| `cmake_files_changed` | `cmake` | 21.0% | `5.25` → **`3.15`** | `1.08` / `3.14` / `1.97` | 20.0% | `0.91` / `0.36` / `1.78` |
| `missing_tests` | `tests` | 77.8% | `19.44` → **`7.78`** | `1.19` / `0.61` / `0.98` | 76.4% | `1.09` / `0.60` / `1.08` |
| `build_config_directory_changed` | `directory` | 2.5% | `0.25` → `0.25` | `0.00` / `0.00` / `∞` *(0 neg)* | 1.8% | `∞` *(0 neg)* / `∞` / `∞` |

Notice how consistently `missing_tests` behaves on untouched `held_out` (`Lift = 1.09` Tier 1, `0.60` Tier 2a, `1.08` Tier 2b — nearly identical to `calibration`'s `1.19 / 0.61 / 0.98`), and how strongly `api_patch_signals` (`2.84` Tier 1, `11.94` Tier 2a, `0` negative triggers on Tier 2b) generalizes out-of-sample.

---

## Failure-Mode Analysis

Candid inspection of errors across both partitions reveals five recurring limitations of the current static heuristics:

1. **Unrecognized CMake Install/Packaging/Macro Logic (All 4 Missed Tier 1 Regressions at `MEDIUM+`):**
   - Every single Tier 1 documented regression that scored `LOW` (`25/100`) under `v0.9.1` across **both** partitions (`catchorg/Catch2#2467` on `calibration`; `catchorg/Catch2#2962`, `fmtlib/fmt#3998`, and `fmtlib/fmt#4276` on `held_out`) was a CMake-only change (`cmake_files_changed + missing_tests = 25`) modifying `install(...)`, CMake component/module options, or `catch_discover_tests(...)` `.cmake` helper logic that `cmake_analysis.py` does not currently flag as a CMake patch signal. Expanding CMake command/target analysis is tracked for `v1.1.0`.
2. **Small, Semantically Subtle Changes Invisible to Path/Size Heuristics:**
   - Static heuristics cannot detect concurrency, lifetime, ABI-attribute, or compiler-compatibility subtleties inside small diffs:
     - `catchorg/Catch2#3031` (`held_out`, `15` lines, 1 `.cpp` file, `high` reviewer risk): `"Fix ReusableStringStream to access the container under the lock"` scored `25 (LOW)` because a single-file mutex bugfix looks structurally identical to a routine `.cpp` tweak.
     - `fmtlib/fmt#3485` (`calibration`, `14` lines, 1 header, `high` reviewer risk, documented ABI breakage): adding `[[no_unique_address]]` to `basic_memory_buffer` scored `40 (MEDIUM)` with no API patch signal.
     - Small 1–18 line header fixes (`gabime/spdlog#2396`, `gabime/spdlog#3312`, `fmtlib/fmt#4258`, `fmtlib/fmt#4477`) triggered real post-merge breakages across specific compilers/standard libraries (`libc++-21`, `fmt 11.1.1`) while remaining indistinguishable from trivial header edits by static surface features alone.
3. **Header-Only Library Tie-Cluster at `score == 40`:**
   - In header-heavy C++ libraries (`fmt`, `spdlog`, and header-bearing `Catch2` code), header-only edits under `include/` or `src/` without tests and without API patch signals cluster at `score == 40` (`header_api 20 + directory 10 + missing_tests 10`). On `calibration`, that 24-PR cluster (21 under `include/`, 3 under `src/`) contained 14 `low`-risk PRs, 9 `medium`-risk PRs, 1 `high`-risk PR, and 6 documented regressions. Keeping `40` in `MEDIUM` preserves high Tier 1 recall (`94.4%` calibration, `81.2%` held-out) at the cost of `45%–59%` Tier 2b `MEDIUM+` FPR; teams wanting fewer `MEDIUM` alerts on small header edits can raise `policy.thresholds.medium` (e.g., to `45` or `50`) in `.pr-risk.toml`.
4. **Singular `test/` Directory & Hyphenated `*-test.*` Naming Conventions:**
   - As documented in [`docs/deterministic-consistency-audit.md`](docs/deterministic-consistency-audit.md), `_is_test_file` currently matches plural `tests/`, `test_*` prefixes, and `*_test.*` suffixes—not singular `test/` or hyphenated `*-test.cc` (used by `fmtlib/fmt`). Across `calibration`, `14/81` PRs (and `3/55` on `held_out`) incurred `missing_tests` despite modifying `test/*-test.cc` or `test/CMakeLists.txt` (for example, `fmtlib/fmt#3906` hit `70 HIGH` on `held_out` partly from `+10` `missing_tests` despite adding unit tests in `test/`). Lowering `missing_tests` from `25` to `10` reduced the blast radius of this convention mismatch without changing pinned rule semantics in `v0.9.1`, and extending test-path detection remains a clean future enhancement.
5. **Where Simple Diff-Size (`diff_churn_baseline`) Remains Competitive:**
   - On `calibration` Tier 1 ranking (`0.399` vs. `0.327` PR-AUC) and Tier 2a continuous ranking (`0.743` vs. `0.633` calibration; `0.800` vs. `0.795` held-out), raw line churn is a surprisingly strong continuous baseline because `pr-risk` uses coarse step buckets (`>=100 / >=300 / >=700`) and gives `0` diff-size points to changes between `1` and `99` lines (whereas calibration median churn was `6` lines for non-regressions vs. `36.5` lines for regressions). Conversely, `pr-risk` outperforms `diff_churn_baseline` on `held_out` Tier 1 ranking (`0.358` vs. `0.349` PR-AUC, `0.602` vs. `0.561` ROC-AUC), `held_out` Tier 1 `HIGH` F1 (`0.308` vs. `0.160`), and Tier 2b elevated review risk across both partitions (`0.849` vs. `0.841` calibration; `0.833` vs. `0.778` held-out), while providing structured, line-referenced, explainable evidence that raw churn lacks.

---

## Methodological Limitations and Bias Disclosures

As mandated by [`benchmarks/METHODOLOGY.md`](benchmarks/METHODOLOGY.md) Section 8, all metrics in this report MUST be interpreted within six explicit methodological boundaries:

1. **Class Imbalance and Outcome Enrichment:** Documented post-merge regressions are rare in mature open-source C++ projects. Because `outcome_enriched` intentionally oversamples verified regressions for statistical power, combined-partition positive rates (`22.2%` calibration, `29.1%` held-out) substantially exceed natural prevalence (`0.0%` calibration / `7.1%` held-out in `chronological_window`). Always inspect the [`chronological_window` breakdown](#3-natural-prevalence-breakdown-chronological_window-stratum-only) for natural-prevalence alert rates and FPR.
2. **Observability / Negative-Label Uncertainty:** `outcome_type == "none"` indicates only that no publicly documented revert, linked regression fix, or breakage issue was identified during the repository audit window—never proof that a PR was defect-free. Silent bugs, unlinked fixes, or downstream-only defects may go unrecorded.
3. **Survivorship Bias (Merged PRs Only):** Unmerged and closed PRs—including high-risk PRs caught and rejected during human review—are excluded because they have no post-merge outcome. Production usage on open PRs observes a broader risk distribution than merged-only history.
4. **Repository and Domain Selection Bias:** `fmtlib/fmt`, `catchorg/Catch2`, and `gabime/spdlog` are mature, library-centric, well-tested open-source C++/CMake projects. These results **cannot** be assumed to generalize without local re-calibration to proprietary monorepos, embedded firmware, kernel/driver code, or legacy C++ codebases.
5. **Subjectivity of Reviewer-Assigned Risk Labels:** Even with blind labeling and a written rubric, retrospective single-rater `reviewer_risk` labels are noisier than multi-reviewer pre-merge consensus. That is why Tier 2 (`reviewer_risk`) is always reported separately from Tier 1 (`documented_outcome`).
6. **Static-Only Scope and Risk-Index Semantics:** Because replaying multi-year third-party build toolchains is out of scope, this benchmark evaluates static diff/patch analysis (`--run-checks` off) only. Even after calibration, `pr-risk` outputs remain **deterministic review-prioritization risk indices**, not calibrated failure probabilities and not formal proof of ABI or behavioral breakage.
