# Security & Threat Model

`pr-risk` is a deterministic CLI tool for local and CI pull-request risk
analysis in C++/CMake repositories. It is not a web service, does not run as a
GitHub/GitLab App, does not manage OAuth tokens or webhooks, and does not post
PR/MR comments automatically.

This document describes the trust boundaries, implemented security controls,
safe CI deployment patterns, and residual risks for teams deploying `pr-risk`.

## 1. Trust Boundaries & Untrusted Inputs

When `pr-risk` analyzes a pull request or merge request, treat all PR-controlled
inputs as **untrusted**:

| Input / Surface | Trust Level | Key Hazards |
| --- | --- | --- |
| PR checkout files (`CMakeLists.txt`, C++ sources/headers, tests) | Untrusted | Arbitrary code execution if built/run via `--run-checks`; crafted patch lines or filenames. |
| PR checkout `.pr-risk.toml` | Untrusted (unless loaded from `--config-ref` or `--config`) | Lowering `[policy.weights]`, raising `[policy.thresholds]`, setting `[ci].fail_on = "never"`, or injecting `[commands].build` / `[commands].test`. |
| Git metadata (file paths, branch/ref names, rename targets) | Untrusted | Markdown/HTML injection in `GITHUB_STEP_SUMMARY`, terminal ANSI/OSC/Rich markup injection, BiDi spoofing, or unpaired Unicode surrogates. |
| Optional LLM provider responses, metadata, and errors (`--explain`) | Untrusted | Prompt-injected advisory prose, Markdown/HTML/terminal injection, fabricated evidence citations, oversized HTTP payloads, or stalled connections. |
| CI runner host, secrets, and Docker daemon | Sensitive asset | Secret exfiltration via `pull_request_target` or fork pipelines; host/workspace tampering via `--run-checks` or writable Docker mounts. |

## 2. Untrusted Fork PRs & `pull_request_target` Hazards

### GitHub Actions

- **Use `on: pull_request` with least privilege:** Set `permissions: { contents: read }`
  and `persist-credentials: false` on `actions/checkout@v4`. For fork PRs,
  GitHub automatically withholds repository secrets and provides a read-only
  `GITHUB_TOKEN`.
- **Never use `pull_request_target` to run `pr-risk` against PR code:**
  `pull_request_target` executes in the base repository's privileged context
  with write permissions and access to repository secrets. Combining
  `pull_request_target` with checking out the PR head—especially alongside
  `--run-checks` or `PR_RISK_LLM_API_KEY`—exposes repository secrets and write
  access to untrusted forks.
- **Fork PRs with `--explain`:** When a workflow uses `on: pull_request`,
  `secrets.PR_RISK_LLM_API_KEY` is empty on fork PRs. `pr-risk` degrades
  cleanly: it emits the complete deterministic report with an `unavailable`
  advisory notice and preserves the deterministic CI exit code. Do **not**
  switch to `pull_request_target` to make API keys available to forks.

### GitLab CI

- **Isolate fork merge request pipelines:** Do not expose masked parent-project
  secrets (including `PR_RISK_LLM_API_KEY`), privileged Docker-in-Docker
  runners, or mounted Docker sockets to untrusted fork MRs.
- **Review MR-controlled pipeline definitions:** Before triggering a fork MR
  pipeline in the parent project context, audit `.gitlab-ci.yml` changes so an
  MR cannot exfiltrate parent-project variables or abuse protected runners.
- **Fetch the trusted target branch explicitly:** In fork pipelines, `origin`
  may point to the fork rather than the target project. Fetch the target branch
  from the target project's Git URL into a dedicated ref and pass that ref to
  both `--base` and `--config-ref`.

## 3. Trusted Policy Enforcement & Diff Integrity

### Preventing Self-Weakening PR Configs (`--config-ref` / `--config`)

By default (`pr-risk analyze --repo . --base main`), `pr-risk` loads
`.pr-risk.toml` from the checked-out working tree (`config_source.kind = "checkout"`).
That is convenient for local development, but **unsafe as a CI gate** because a
PR can modify `.pr-risk.toml` in the same diff to disable weights, raise
thresholds, set `[ci].fail_on = "never"`, or inject malicious `[commands]`.

In CI, always enforce policy from a trusted source:

- **`--config-ref <trusted-ref>`** (recommended in CI, e.g.,
  `--config-ref "$BASE_REF"` with `BASE_REF: origin/${{ github.base_ref }}`
  passed via `env:`):
  - Resolves `<trusted-ref>` to a commit SHA and verifies via
    `git ls-tree -z` that `.pr-risk.toml` is a Git `blob` object (rejecting
    directories/`tree` entries and submodules/`commit` entries).
  - Reads the raw blob bytes directly via `git show <sha>:.pr-risk.toml`
    without touching the PR working tree or following filesystem symlinks (a
    committed Git symlink entry `120000 blob` yields only its target path text,
    which fails TOML parsing rather than traversing the host filesystem).
  - Records `config_source` (`kind: "git-ref"`, `location`, `commit_sha`) in
    JSON, Markdown, and terminal reports for auditability.
  - If `.pr-risk.toml` does not exist on `<trusted-ref>`, `pr-risk` uses
    built-in defaults (`kind: "default"`) and **never** falls back to the PR
    checkout's `.pr-risk.toml`.
- **`--config <path>`**: Loads configuration from an explicit external file
  path outside the PR checkout (`kind: "file"`).
- Passing both `--config` and `--config-ref` is rejected with exit code `2`.
- **Explicit CI threshold:** Pass `--ci --fail-on <level>` directly in the
  workflow file. CLI `--fail-on` always takes precedence over `[ci].fail_on`.

### Comparison & Subcommand Integrity

- **Merge-base isolation (`--diff-mode merge-base`):** Compares strictly
  `git merge-base <base> <head>` to `<head>` (`HEAD` by default), ensuring
  unrelated commits merged into the target branch after the PR branched off
  cannot inflate or obscure the PR's risk score.
- **Hardened Git diff parsing:** Uses `-c core.quotePath=false` and `-z`
  NUL-delimited Git output, and retains **both** old and new file paths on
  renames (`R`) so renaming a sensitive file cannot conceal risk.
- **Checkout match verification before `--run-checks`:** In `merge-base` mode,
  `--run-checks` verifies that the checked-out `HEAD` matches the analyzed
  `head_sha` and that there are no uncommitted tracked modifications before
  running any configured command.
- **Safe ergonomics subcommands (no build/command execution):**
  - `pr-risk init` inspects `CMakePresets.json` / `CMakeUserPresets.json`
    purely as JSON and writes `.pr-risk.toml` with commented-out `[commands]`
    entries; it never executes CMake or shell commands.
  - `pr-risk config validate` parses and validates TOML syntax, section/key
    allowlists, policy ranges, and `[docker]`/`[execution]`/`[ci]` rules
    without executing configured commands.
  - `pr-risk doctor` runs fixed, read-only probes (`git --version`,
    `git rev-parse`, `docker --version`, `docker info`) with 10-second
    timeouts and reports optional LLM environment readiness without printing
    secret values or making network requests.

## 4. Execution Trust Boundaries (`--run-checks`, Local vs. Docker)

Configured build and test commands are **off by default** and execute only when
`--run-checks` is passed explicitly.

### Local Executor (Default)

`--run-checks` (or `--run-checks --executor local`) executes `[commands].build`
and `[commands].test` via `subprocess.run(..., shell=True, cwd=repo_path, timeout=timeout_seconds)`
with the full OS privileges, filesystem access, network access, and environment
variables of the invoking user or CI job.

### Docker Executor (`--executor docker`)

`--run-checks --executor docker` (or `execution.executor = "docker"` in
`.pr-risk.toml`) invokes:

```text
docker run --rm -v <resolved_repo_path>:<workdir> -w <workdir> <image> sh -c <command>
```

Docker improves toolchain reproducibility and provides basic process/filesystem
separation, **but it is NOT a complete security sandbox**:

- **PR code still executes:** Even when `--config-ref` prevents a PR from
  editing `[commands]` in `.pr-risk.toml`, running CMake or CTest executes
  arbitrary code from the PR checkout (`CMakeLists.txt` scripts, custom build
  targets, compiler invocations, and compiled test binaries).
- **Writable bind mount:** The repository checkout is mounted read-write at
  `<workdir>` so build artifacts can be produced. Malicious PR code running
  inside the container can modify workspace files (for example `.git/hooks` or
  files read by subsequent CI steps).
- **Default container privileges:** `pr-risk` does not currently add
  `--network=none`, `--read-only`, `--cap-drop=ALL`, or non-root `--user`
  restrictions.
- **Runner daemon exposure:** In CI environments (especially GitLab CI with
  Docker-in-Docker privileged runners or mounted `/var/run/docker.sock`),
  exposing a Docker daemon to untrusted jobs can compromise the runner host.

**Rule:** Only enable `--run-checks` (local or Docker) on trusted repositories
and trusted branches/PRs. Never enable `--run-checks` on untrusted fork PRs or
`pull_request_target` workflows.

### Output & Command-String Handling

- Captured build/test `stdout` and `stderr` are kept strictly internal to the
  runner and are **never** printed to stdout/stderr, **never** written into
  text, Markdown, or JSON reports, and **never** sent to external LLM
  providers.
- When `--run-checks` is enabled, the configured command strings
  (`[commands].build` and `[commands].test`) are included in the JSON report
  under `execution.build.command` and `execution.test.command` (they are never
  sent to LLM providers). Do **not** embed credentials or tokens directly in
  `[commands]` strings in `.pr-risk.toml`.

## 5. Optional LLM Advisory Summaries (`--explain`)

AI summaries are **off by default**, require installing the optional
`pr-risk[llm]` extra (`httpx>=0.27`), and are isolated to `llm_provider.py` and
`llm_summary.py`. `llm_summary.py` is imported lazily only when `--explain` is
passed; `pr-risk doctor` also lazily imports
`llm_provider.check_provider_readiness()` for offline environment inspection
without importing `httpx` or making network calls. Core deterministic scoring,
diff/patch analysis, recommendations, and runners have zero LLM imports.

### Data Minimization (Primary Privacy Control)

When `--explain` is enabled, `pr-risk` builds a strictly minimized JSON payload
containing only:

- `score`, `uncapped_score`, `level`, and `recommendation`
- `diff_stats` (counts only)
- Sanitized, truncated `changed_files` (up to `50` entries, `240` chars per field)
  and `changed_files_truncated`
- Prioritized, sanitized structured `evidence` items (up to `60` items,
  prioritizing `execution`, then `scoring`, then `observation`, with dangling
  `related_ids` pruned) and `evidence_truncated`
- High-level `execution` status (`run`, `executor`, `build_status`,
  `test_status`, `test_skip_reason`)

The payload is bounded by `PR_RISK_LLM_MAX_INPUT_CHARS` (default `12000`,
allowed `500`–`50000`) with deterministic progressive trimming (`changed_files`
first, then `observation` items, then non-execution scoring items, then
execution items).

**Never sent to external LLM providers:**

- Raw repository source code
- Raw unified Git diffs or patch hunks
- Captured build/test `stdout` or `stderr`
- Configured shell command strings (`[commands].build`, `[commands].test`)
- Local credentials or environment secrets

### Prompt Injection Defenses & Best-Effort Redaction

- The minimized JSON is wrapped in `<untrusted_pr_evidence>` /
  `</untrusted_pr_evidence>` delimiters, and the system prompt instructs the
  model to treat all content inside as inert data and ignore embedded
  directives.
- Untrusted fields undergo control/ANSI/BiDi stripping, delimiter tag
  neutralization (`[untrusted_pr_evidence]`), and best-effort regex redaction
  for common secret prefixes (PEM private keys, GitHub `ghp_`/`gho_`/`ghu_`/
  `ghs_`/`ghr_`/`github_pat_` tokens, OpenAI `sk-`/`sk-proj-` keys, and AWS
  `AKIA...` access key IDs). Regex redaction is defense-in-depth only; input
  minimization is the primary privacy control.

### Zero-Tool Contract, Transport Hardening & Strict Output Validation

- **Zero tools:** Requests to `/chat/completions` send `temperature: 0`,
  `response_format: {"type": "json_object"}`, and **no tools or functions**.
  The model cannot invoke commands, read files, or access external resources.
- **Endpoint & credential scoping (`llm_provider.py`):**
  - `PR_RISK_LLM_BASE_URL` must use `https://` (`http://` is permitted only for
    loopback hosts `localhost`, `127.0.0.1`, or `::1`) and must not contain
    embedded `user:pass@` credentials.
  - `OPENAI_API_KEY` is used as a fallback **only** when
    `PR_RISK_LLM_PROVIDER=openai` and `PR_RISK_LLM_BASE_URL` is the exact
    official `https://api.openai.com/v1` endpoint—never forwarded to custom
    endpoints. Custom endpoints require `PR_RISK_LLM_API_KEY`.
  - `ProviderConfig.api_key` is excluded from `repr()`.
- **Strict resource caps:**
  - Total async cancellable deadline (`PR_RISK_LLM_TIMEOUT`, default `20s`, max
    `120s`).
  - Completion token cap (`PR_RISK_LLM_MAX_TOKENS`, default `600`, max `2000`).
  - Maximum HTTP response body size of `65,536` bytes (checked against both
    `Content-Length` and streamed bytes) and maximum extracted content size of
    `16,000` characters.
- **Strict JSON & evidence-ID validation (`llm_summary.py`):**
  - Rejects unpaired UTF-16 surrogates, non-object JSON, missing/empty required
    fields, and oversized arrays (`>10` items per claim list, `>10`
    `evidence_ids` per claim, `>60` `referenced_evidence_ids`). Individual
    oversized string fields (`executive_summary > 1,200` chars, claim
    `text > 400` chars) are stripped of control/BiDi sequences and truncated
    with `"..."` (after `llm_provider.py` rejects HTTP message content
    exceeding `16,000` chars).
  - Validates every cited ID across the full list before enforcing length caps;
    any fabricated or unknown evidence ID causes the entire advisory response to
    be rejected.
  - When deterministic `evidence` is non-empty, every claim in
    `reviewer_focus_areas`, `potential_regression_hypotheses`, and
    `suggested_tests` must cite at least one valid deterministic evidence ID
    present in the analyzed payload.
- **Non-authoritative invariance & graceful degradation:**
  - Enabling `--explain`, disabling it, or encountering any `configuration`,
    `timeout`, `provider`, `response`, or `unexpected` failure **never** alters
    `score`, `uncapped_score`, `level`, `recommendation`, `reasons`, `evidence`,
    or `--ci` exit status.
  - Raw HTTP error bodies from providers are not reflected verbatim in reports
    (only HTTP status codes or exception class names are surfaced).

## 6. Untrusted Content Rendering Defenses & Residual Risks

Untrusted strings—such as crafted PR filenames, Git branch/ref names, patch
signal observations, skip reasons, and optional LLM advisory output or error
notices—flow into reports viewed in browsers (`GITHUB_STEP_SUMMARY`, GitLab
artifacts), terminals, and JSON pipelines.

### Implemented Rendering Controls

| Output Surface | Implemented Defenses |
| --- | --- |
| **Markdown** (`markdown_report.py`, e.g., `GITHUB_STEP_SUMMARY`) | Single-line normalization replaces unpaired UTF-16 surrogates, strips Unicode BiDi controls (`U+061C`, `U+200E`, `U+200F`, `U+202A`–`U+202E`, `U+2066`–`U+2069`), iteratively strips 7-bit/8-bit ANSI/VT/CSI/OSC/DCS escape sequences (including OSC 8 hyperlinks and OSC 52 clipboard sequences) to prevent nested-sequence smuggling, collapses line breaks (`\r`, `\n`, `\t`, `\v`, `\f`, `\x85`, `U+2028`, `U+2029`) to spaces, and removes remaining C0/DEL/C1 controls. Inline text escapes `\`, HTML (`<`, `>`, `&`), Markdown formatting/links/images/mentions/issue refs (`` ` ``, `*`, `_`, `[`, `]`, `!`, `~`, `|`, `#`, `@`, plus `(` and `)` in advisory/notice fields), leading list/thematic-break markers (`-`, `+`, `1.`, `1)`), and GFM autolink triggers (`://`, `www.`, `mailto:`, `xmpp:`). Code spans use dynamically sized backtick fences strictly longer than any internal backtick run and double trailing backslashes before `|` inside GFM tables to defeat `cmark-gfm` backslash-pipe cell breakout. Continuously tested via a GFM-like AST/HTML DOM inspector (`tests/test_markdown_report.py`). |
| **Terminal Text** (`report.py`) | Instantiates Rich `Console(highlight=False)` to disable auto-highlighting and prints all untrusted strings with `markup=False` (or `rich.text.Text`) so attacker-supplied `[bold red]` or `[link=...]` tags render literally instead of becoming ANSI styles or OSC 8 terminal hyperlinks. Strips unpaired surrogates, BiDi controls, nested ANSI/VT/OSC/DCS/C1 sequences, line breaks, and C0/C1 control characters, and safely degrades characters unsupported by narrow console encodings (e.g., Windows `cp1252`). |
| **JSON** (`cli.py`) | Recursively replaces unpaired UTF-16 surrogates across all keys and values (`_sanitize_json_value`) and serializes with `json.dumps(..., allow_nan=False)` to guarantee strict RFC 8259 UTF-8 JSON conforming to [`docs/schemas/report-v1.schema.json`](schemas/report-v1.schema.json). Deterministic fields preserve raw Git strings for accurate downstream processing, while `explanation` outputs strip control/BiDi/ANSI sequences and cap error/metadata strings. |
| **Provider Errors & Metadata** (`llm_summary.py`, `llm_provider.py`) | Sanitizes `provider`, `model`, `error_type`, and `error` values (stripping ANSI/control/BiDi sequences, neutralizing delimiters, applying best-effort secret redaction, and capping length at `240` chars) before rendering in any format. Raw HTTP error bodies are never echoed into reports. |
| **CLI Stdout Encoding** (`cli.py`) | `_write_stdout_text` gracefully replaces unencodable characters on non-UTF-8 stdout streams so crafted Unicode filenames cannot crash Markdown rendering. |

### Residual Risks

Teams should account for these explicit residual risks:

1. **Downstream JSON consumers:** JSON reports intentionally preserve raw
   deterministic strings (such as file paths in `changed_files` and
   `evidence[].file`). Any downstream bot, dashboard, PR commenter, or shell
   script that reads `pr-risk.json` **must** apply context-appropriate escaping
   (HTML, Markdown, shell quoting, or terminal sanitization) before rendering or
   executing commands with those values.
2. **Social engineering in plain text:** Escaping eliminates active HTML,
   Markdown links/images, headings, and terminal escape injection, but plain
   text inside an advisory `--explain` summary—or even inside a crafted filename
   or branch name—can still contain misleading prose. Always verify claims
   against the deterministic `Evidence` table and the actual diff.
3. **Custom platform linkifiers:** `pr-risk` neutralizes CommonMark links, GFM
   autolinks (`://`, `www.`, `mailto:`, `xmpp:`), `@mentions`, and `#issue`
   references, but custom repository-specific autolink rules (for example,
   organization-configured Jira ticket prefixes) may still linkify matching
   plain text on GitHub or GitLab.
4. **Heuristic analysis limits:** `pr-risk` is a deterministic heuristic risk
   triage tool—not a compiler, AST analyzer, ABI checker, or security scanner.
   Subtle C++ logic bugs, memory safety vulnerabilities, or malicious build
   script changes may not produce a `HIGH` static score. Use `pr-risk`
   alongside code review, branch protection, compilers, sanitizers, and static
   analysis.
5. **Best-effort secret redaction:** Secret-pattern redaction in `--explain`
   cannot recognize arbitrary or organization-specific credential formats. Avoid
   placing secrets in filenames, CMake declarations, or header signatures.
6. **CLI stderr diagnostics:** Handled `error: ...` messages on `stderr`
   include Git or configuration context (for example invalid ref names or file
   paths). Treat CI stderr logs as untrusted output.

## 7. Hardened CI Deployment Checklist

- [ ] Pin `pr-risk` to a release tag or immutable version rather than an unpinned branch.
- [ ] Run on `pull_request` (GitHub) or isolated MR pipelines (GitLab), never `pull_request_target` with PR checkout.
- [ ] Set `permissions: { contents: read }` and `persist-credentials: false` on GitHub Actions checkouts.
- [ ] Pass `--diff-mode merge-base` and `--config-ref "origin/<target-branch>"` (or an external `--config` file) so PRs cannot alter their own policy or CI gate.
- [ ] Pass explicit `--ci --fail-on <level>` in the CI workflow definition.
- [ ] Keep `--run-checks` disabled for fork PRs and untrusted contributors; enable it only on trusted internal branches/PRs with awareness of writable Docker mounts.
- [ ] Keep `--explain` optional, supply `PR_RISK_LLM_API_KEY` only to trusted runs as a masked secret, and never expose API keys to untrusted forks.
- [ ] Validate generated JSON artifacts against [`docs/schemas/report-v1.schema.json`](schemas/report-v1.schema.json) if consumed by downstream automation, and escape fields before re-rendering.

## Reporting Security Issues

If you discover a security vulnerability in `pr-risk`, please report it privately
to the repository maintainer rather than opening a public issue with exploit
details. See the repository [GitHub page](https://github.com/Tudoroku/pr-risk)
for contact and security reporting options.
