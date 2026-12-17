# GitLab CI

`pr-risk` produces deterministic reports in GitLab merge request pipelines.
It is a CLI tool, not a GitLab App. It does not post MR comments automatically.

> **Verification status:** All YAML snippets, CLI invocations, and JSON report
> contracts in this guide are syntax- and behavior-verified in automated tests
> and CI. Direct end-to-end execution on GitLab.com hosted runners has not yet
> been performed; test in a non-blocking MR job before enforcing `--ci --fail-on`.
>
> **Security:** Before enabling `--run-checks`, `--explain`, or fork MR
> pipelines, review the [Security & Threat Model](security.md) for fork
> isolation, trusted `--config-ref` enforcement, Docker runner exposure, and
> untrusted content rendering defenses.

## Basic merge request job

Add this job to `.gitlab-ci.yml` in the C++/CMake repository being analyzed:

```yaml
pr-risk:
  image: python:3.13
  variables:
    GIT_DEPTH: "0"
  before_script:
    - git --version
    - >-
      git fetch origin
      "+refs/heads/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME:refs/remotes/origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    - >-
      python -m pip install
      "git+https://github.com/Tudoroku/pr-risk.git@v0.9.0"
  script:
    - >-
      pr-risk analyze --repo .
      --base "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
      --diff-mode merge-base
      --config-ref "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
      --format markdown > pr-risk.md
  artifacts:
    when: always
    paths:
      - pr-risk.md
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
```

Python 3.13 satisfies the package's Python requirement of 3.11 or newer.
Use a Linux runner that supports job images, such as a Docker executor runner.
Git must be installed in the job image for both analysis and the Git-based
package installation. The full `python:3.13` image is used here; do not assume
a slim or custom image has Git. The first command checks that prerequisite.
For a custom image, install Git and CA certificates when preparing the image.

The package is not published on PyPI yet. Install from the pinned `v0.9.0` Git
tag above for `pr-risk analyze` in C++/CMake repositories. Features added ahead
of `v1.0.0` (`pr-risk doctor`, `pr-risk init`, `pr-risk config validate`,
`schema_version: "1.0"`, and report-rendering hardening) live on `main` (pin to
a `main` commit SHA or `v1.0.0` once tagged). `python -m pip install -e .`
applies only when the checked-out repository is `pr-risk` itself, not when
analyzing another repository.

`rules` selects merge request pipelines. `GIT_DEPTH: "0"` requests full Git
history. The explicit fetch refspec creates or updates the remote-tracking
target branch even if the runner originally fetched only the MR ref.

`--base origin/main` means compare the checkout against the locally available
remote-tracking `main` branch; it does not fetch that branch. It is appropriate
only when `main` is the actual target. The job instead uses
`origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME`, so MRs targeting `develop` or a
release branch compare against that branch automatically.

These examples assume `origin` points to the MR's target project, as in a
same-project MR. In a fork pipeline, `origin` may point to the fork. Fetch
from the actual target project's Git URL instead of `origin`, keeping the
same explicit destination refspec. Private target projects also require
authorized read access; do not expose parent-project credentials to
untrusted forks.

Ordinary MR pipelines check out the source branch, rather than a merged
result. Passing `--diff-mode merge-base` isolates strictly changes introduced
since the branch diverged from the target branch, and `--config-ref` loads
`.pr-risk.toml` from the trusted target branch so the MR cannot weaken its own
risk gate. Local analysis continues to default to `--diff-mode working-tree`
(`git diff BASE`).

To diagnose runner prerequisites or validate a committed `.pr-risk.toml` from
the target branch, you can also run `pr-risk doctor --repo .` and
`pr-risk config validate --repo . --config-ref "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"`.
To generate a starter `.pr-risk.toml` locally without executing commands, run
`pr-risk init --repo .`.

The Markdown report is saved as `pr-risk.md` for download and includes the
deterministic risk score (and `uncapped_score` when capped), recommendation,
reasons, structured `Evidence` table, changed files, diff stats, and patch
signals. GitLab has no
equivalent of GitHub's `GITHUB_STEP_SUMMARY` for these reports: use artifacts
or job logs. To print Markdown directly in the log, remove `> pr-risk.md`; that
does not create the file for the artifact. Direct redirection preserves the CLI
exit status without a pipeline through `tee`.

## JSON artifacts and CI thresholds

Use this complete alternative job to keep JSON evidence when HIGH risk fails
the job. Use one of these jobs, rather than defining `pr-risk` twice:

```yaml
pr-risk:
  image: python:3.13
  variables:
    GIT_DEPTH: "0"
  before_script:
    - git --version
    - >-
      git fetch origin
      "+refs/heads/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME:refs/remotes/origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    - >-
      python -m pip install
      "git+https://github.com/Tudoroku/pr-risk.git@v0.9.0"
  script:
    - >-
      pr-risk analyze --repo .
      --base "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
      --diff-mode merge-base
      --config-ref "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
      --format json > pr-risk.json
    - >-
      pr-risk analyze --repo .
      --base "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
      --diff-mode merge-base
      --config-ref "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
      --ci --fail-on high
  artifacts:
    when: always
    paths:
      - pr-risk.json
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
```

JSON generation happens before threshold enforcement. The final command's
nonzero exit status fails the job; do not add `|| true` or `allow_failure: true`
if this job should gate CI. `artifacts: when: always` uploads an existing
report after a threshold failure, although GitLab excludes jobs that time out
from this guarantee. An artifact cannot contain a valid report if analysis
failed before producing one; redirection alone can leave an empty file.

The emitted JSON on `main` / upcoming `v1.0.0` conforms to the versioned v1.0
contract (`schema_version: "1.0"`) defined in
[`docs/schemas/report-v1.schema.json`](schemas/report-v1.schema.json).

`--ci` applies a failure threshold to the final risk level. It keeps the
selected output format (text by default) and does not run build/test commands.
Those require `--run-checks`. Threshold priority is:

1. Explicit CLI `--fail-on`.
2. `[ci].fail_on` in `.pr-risk.toml` when no CLI threshold is supplied.
3. `never` when neither is specified.

Set the threshold explicitly in CI so MR-controlled config cannot choose it.
`--fail-on` requires `--ci`; using it alone is an argument validation error.

| Threshold | Risk levels that fail CI |
| --- | --- |
| `never` | None; analysis/configuration errors can still fail |
| `medium` | MEDIUM and HIGH |
| `high` | HIGH |

| Exit code | Meaning |
| --- | --- |
| `0` | Completed analysis without a threshold failure |
| `1` | Risk reached the threshold, or a handled Git, configuration, or runner validation error occurred |
| `2` | Argument parsing/validation failed (e.g., `--fail-on` without `--ci`, `--head` without `--diff-mode merge-base`, or `--config` with `--config-ref`) |

Handled Git errors, configuration errors (invalid TOML, invalid policy/execution
settings, missing explicit `--config` files, or invalid `--config-ref` refs),
and runner validation errors exit with code `1` and print a structured
`error: ...` message to stderr without a Python traceback. Inspect the report
and stderr to distinguish analysis or configuration errors from a risk threshold
failure.

Failed or timed-out configured build/test commands are execution evidence
used in scoring, not necessarily fatal CLI errors. For example, a missing
Docker executable is recorded as a failed command. A failed check does not
automatically return `1` with `--ci --fail-on high`: the final score must reach
HIGH. Without `--ci`, completed analysis returns `0` even if checks failed.

## Docker execution: advanced runner setup

`--run-checks --executor docker` runs configured commands through Docker.
Using `image: python:3.13` does not by itself provide the Docker CLI or access
to a Docker daemon. Before enabling this mode, arrange all of the following:

- A job environment with Python, Git, and the Docker CLI.
- Access to a working Docker daemon, for example Docker-in-Docker on an
  appropriately configured privileged runner, or a runner with the Docker
  socket mounted. Follow GitLab's runner, connection, and TLS setup guidance.
- A checkout path available to the daemon at the same absolute path used by
  the job. `pr-risk` bind-mounts the repository; socket binding and a separate
  Docker-in-Docker service need compatible workspace mounts. A successful
  `docker info` alone does not prove the checkout is accessible.
- `docker.image` configured in `.pr-risk.toml`. That image must contain `sh`,
  CMake, the compiler, and every tool the build/test commands require.

Once this environment is configured and the MR is trusted, the following
`script` can replace the basic job's `script`. It retains the existing
Markdown artifact and makes the analysis command's status the job status:

```yaml
script:
  - >-
    pr-risk analyze --repo .
    --base "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    --diff-mode merge-base
    --config-ref "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    --run-checks --executor docker --format markdown
    --ci --fail-on high > pr-risk.md
```

This is a job fragment, not a complete Docker runner configuration or a trust
filter. For `--executor local`, commands run in the job environment itself,
which must contain CMake and the other build/test tools.

## Optional advisory AI evidence summaries (`--explain`)

To append an optional, non-authoritative `AI Evidence Summary (Advisory)`
section grounded in deterministic `evidence` items, install the `[llm]` extra
(`httpx`) and provide `PR_RISK_LLM_API_KEY` as a masked CI/CD variable:

```yaml
before_script:
  - git --version
  - >-
    git fetch origin
    "+refs/heads/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME:refs/remotes/origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
  - >-
    python -m pip install
    "pr-risk[llm] @ git+https://github.com/Tudoroku/pr-risk.git@v0.9.0"
script:
  - >-
    pr-risk analyze --repo .
    --base "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    --diff-mode merge-base
    --config-ref "origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    --format markdown --explain > pr-risk.md
```

Privacy, security, and CI guarantees for `--explain`:

- **Minimized payload only:** `pr-risk` sends only minimized structured evidence
  metadata (`score`, `uncapped_score`, `level`, `recommendation`, diff stats,
  sanitized changed file paths, prioritized `evidence` items, and high-level
  execution status). It never sends raw source files, raw unified diffs, shell
  command strings, or captured build/test stdout/stderr.
- **Advisory and CI-invariant:** AI output never alters `score`,
  `uncapped_score`, `level`, `recommendation`, `evidence`, or `--ci --fail-on`
  exit codes. Requests pass zero tools and strictly validate cited evidence IDs.
- **Graceful degradation:** If `httpx` is absent, credentials are missing or
  unavailable (for example in restricted fork pipelines), or the provider fails
  or times out, `pr-risk` still writes the full deterministic report with an
  `unavailable` advisory notice and keeps the deterministic exit status.
- **Secret hygiene:** Store `PR_RISK_LLM_API_KEY` as a masked CI/CD variable and
  do not expose it to untrusted fork MRs. `OPENAI_API_KEY` is only used as a
  fallback for the default `https://api.openai.com/v1` endpoint; custom
  endpoints require `PR_RISK_LLM_API_KEY` and `https://` (or loopback
  `http://`).

## Security and limitations

Security warning: without `--config` or `--config-ref`, `.pr-risk.toml` comes
from the MR's own checkout, so the MR can define arbitrary build/test commands.
Even with `--config-ref`, build/test execution runs code from the MR checkout
(such as `CMakeLists.txt` and C++ tests). Strongly avoid `--run-checks` on
untrusted MRs, including forks; use it only for trusted branches or internal
MRs whose authors and configuration you trust. Internal origin alone is not
a trust guarantee.

Docker does not make untrusted code safe. The repository mount is writable;
privileged runners and Docker socket access can expose the runner host.
Review MR-controlled CI configuration before running a fork pipeline in the
parent project, where it can use parent-project resources. Restrict runner
and secret access according to your project's trust policy. See the full
[Security & Threat Model](security.md) for detailed threat boundaries and
report-rendering defenses.

Current limitations:

- No GitLab App or automatic MR comments.
- No OAuth, webhooks, or hosted service.
- No automatic Docker image building.
- No serialization of captured build/test stdout or stderr in reports.
- Optional `--explain` LLM summaries are strictly advisory and never determine risk scores, recommendations, or CI gate results.

## Official references

- [pr-risk Security & Threat Model](security.md)
- [pr-risk v1.0 JSON Report Schema](schemas/report-v1.schema.json)
- [Merge request pipelines and fork security](https://docs.gitlab.com/ci/pipelines/merge_request_pipelines/)
- [MR target branch variables](https://docs.gitlab.com/ci/variables/predefined_variables/)
- [Runner Git history configuration](https://docs.gitlab.com/ci/runners/configure_runners/#shallow-cloning)
- [CI YAML and artifact failure handling](https://docs.gitlab.com/ci/yaml/#artifactswhen)
- [Docker runner setup and bind-mount caveats](https://docs.gitlab.com/ci/docker/using_docker_build/)
- [GitLab CI Lint](https://docs.gitlab.com/ci/yaml/lint/)
