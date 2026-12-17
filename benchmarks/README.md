# `pr-risk` Benchmark Evaluation Harness (`v0.9.1`)

This directory contains the locked benchmark methodology ([`METHODOLOGY.md`](METHODOLOGY.md)), the curated historical PR manifest ([`dataset.json`](dataset.json)), and the reproducible static evaluation harness ([`evaluate.py`](evaluate.py), [`metrics.py`](metrics.py)). Published calibration and held-out benchmark results are in [`../BENCHMARKS.md`](../BENCHMARKS.md).

## Reproducible Evaluation Commands

### 1. Full Reproducible Evaluation (`calibration` and `held_out` Reported Separately)

Run this single command from the repository root to clone/fetch the pinned SHAs from `benchmarks/dataset.json` into a local bare-repo cache (outside the `pr-risk` working tree), execute `pr-risk analyze --diff-mode merge-base --format json` on each PR's `merge_base_sha..head_sha` diff, and generate both Markdown and JSON evaluation reports with `calibration` and `held_out` reported strictly separately:

```bash
python benchmarks/evaluate.py --dataset benchmarks/dataset.json --partition all --verify-partition-rule --format markdown --json-out benchmark-report.json --markdown-out benchmark-report.md
```

### 2. Calibration-Only Evaluation (Strict `held_out` Isolation for Tuning)

`--partition` defaults to `calibration` so exploratory error analysis and policy tuning never touch or leak `held_out` PRs:

```bash
python benchmarks/evaluate.py --dataset benchmarks/dataset.json --partition calibration --verify-partition-rule --save-baseline-thresholds calibration-thresholds.json --save-predictions calibration-predictions.json
```

To test a candidate `.pr-risk.toml` policy strictly on `calibration` and freeze matching baseline alert-budget thresholds for that candidate policy:

```bash
python benchmarks/evaluate.py --dataset benchmarks/dataset.json --partition calibration --verify-partition-rule --config frozen-candidate.pr-risk.toml --save-baseline-thresholds frozen-calibration-thresholds.json
```

### 3. Held-Out Evaluation Using Frozen Calibration Baseline Thresholds

After freezing candidate defaults on `calibration`, evaluate `held_out` once using the **same** policy config and the matching calibration-derived baseline thresholds saved in Step 2:

```bash
python benchmarks/evaluate.py --dataset benchmarks/dataset.json --partition held_out --verify-partition-rule --config frozen-candidate.pr-risk.toml --baseline-thresholds frozen-calibration-thresholds.json
```

### 4. Offline & Local-Repository Execution

Once repositories are cached (default: `~/.cache/pr-risk-benchmarks/repos`), re-run completely offline:

```bash
python benchmarks/evaluate.py --dataset benchmarks/dataset.json --partition calibration --offline
```

Or point directly at pre-existing local Git clones / synthetic test repositories with repeatable `--repo-map OWNER/REPO=PATH` flags, or re-render reports instantly from saved predictions via `--predictions-input`:

```bash
python benchmarks/evaluate.py --dataset my-manifest.json --partition all --repo-map acme/demo=/path/to/demo --offline --format json
python benchmarks/evaluate.py --dataset benchmarks/dataset.json --partition calibration --predictions-input calibration-predictions.json --format text
```

## Methodology Controls Enforced by the Harness

1. **Partition Isolation:** `--partition calibration` never clones, fetches, analyzes, or saves `held_out` PRs. `--partition all` always reports `calibration` and `held_out` in separate sections and never pools them into an undisclosed aggregate.
2. **Calibration-Only Baseline Thresholds:** Discrete `MEDIUM+` and `HIGH` equivalents for `diff_churn_baseline` (`total_churn`) and `files_changed_baseline` (`files_changed`) are fit strictly on `calibration` to match `pr-risk`'s calibration alert rates (label-free) and are never fit on `held_out`.
3. **Two-Tier Ground-Truth Separation:** Tier 1 (`documented_outcome`) and Tier 2 (`reviewer_risk`: `high`, `elevated`, and 3-class `ordinal`) are always computed and reported separately.
4. **Natural-Prevalence Stratum Breakdown:** Every partition reports both `all_strata` and `chronological_window`-only metrics so natural-prevalence precision and false-positive rates remain visible alongside outcome-enriched statistical power.
5. **Exact Tie-Aware Metrics:**
   - **PR-AUC (Average Precision)** and **ROC-AUC** group identical scores exactly (order-invariant, matching scikit-learn).
   - **Precision@k** (`k ∈ {5, 10, 15, 20}`) and **Top-10% / Top-20%** alert budgets (`k = max(1, ceil(pct * n))`) compute exact tie-averaged expectations whenever a tied score group straddles the cutoff rank `k` (preventing arbitrary ID-order bias under `100`-score saturation) and explicitly flag boundary tie splits.
   - Single-class or empty slices return `null` (`N/A` in Markdown/text) for undefined metrics rather than raising division-by-zero errors or emitting `NaN`/`Infinity`.
6. **Methodological Limitations Disclosure:** Every JSON, Markdown, and text report embeds the six limitations locked in [`METHODOLOGY.md`](METHODOLOGY.md) Section 8 (class imbalance/enrichment, observability uncertainty, survivorship bias, repository selection bias, reviewer-label subjectivity, and static-only risk-index semantics).
