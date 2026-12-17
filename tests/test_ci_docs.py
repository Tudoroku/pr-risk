from __future__ import annotations

import json
import re
import shlex
import subprocess
import tomllib
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from pr_risk import cli, config


REPO_ROOT = Path(__file__).resolve().parents[1]
DOC_FILES = (
    REPO_ROOT / "README.md",
    REPO_ROOT / "BENCHMARKS.md",
    REPO_ROOT / "docs" / "github-actions.md",
    REPO_ROOT / "docs" / "gitlab-ci.md",
    REPO_ROOT / "docs" / "security.md",
)
WORKFLOW_FILES = tuple(sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")))
SCHEMA_PATH = REPO_ROOT / "docs" / "schemas" / "report-v1.schema.json"


def _extract_fenced_blocks(text: str, language: str) -> list[str]:
    return re.findall(rf"```{language}\r?\n(.*?)\r?\n```", text, flags=re.DOTALL)


def _extract_markdown_links(text: str) -> list[str]:
    # Strip fenced code blocks before scanning for Markdown links.
    without_fences = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    return re.findall(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", without_fences)


def _github_heading_slugs(text: str) -> set[str]:
    """Compute GitHub-style heading anchors for a Markdown document."""
    without_fences = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    for match in re.finditer(r"^#{1,6}\s+(.+?)\s*$", without_fences, flags=re.MULTILINE):
        heading = match.group(1)
        heading = re.sub(r"`([^`]+)`", r"\1", heading)
        heading = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading)
        base = re.sub(r"[^\w\s-]", "", heading.lower()).strip()
        base = re.sub(r"\s+", "-", base)
        if not base:
            continue
        seen = counts.get(base, 0)
        counts[base] = seen + 1
        slugs.add(base if seen == 0 else f"{base}-{seen}")
    return slugs


def _extract_pr_risk_commands(block: str) -> list[list[str]]:
    """Extract argv lists for documented `pr-risk ...` shell commands."""
    lines = block.splitlines()
    logical_lines: list[str] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()
        if stripped.endswith(">-") or stripped.endswith(">"):
            base_indent = len(line) - len(line.lstrip())
            folded_parts: list[str] = []
            idx += 1
            while idx < len(lines):
                nxt = lines[idx]
                if not nxt.strip():
                    idx += 1
                    continue
                nxt_indent = len(nxt) - len(nxt.lstrip())
                if nxt_indent <= base_indent:
                    break
                folded_parts.append(nxt.strip())
                idx += 1
            logical_lines.append(" ".join(folded_parts))
            continue
        if stripped.endswith("|") or stripped.endswith("|-"):
            base_indent = len(line) - len(line.lstrip())
            literal_lines: list[str] = []
            idx += 1
            while idx < len(lines):
                nxt = lines[idx]
                if not nxt.strip():
                    idx += 1
                    continue
                nxt_indent = len(nxt) - len(nxt.lstrip())
                if nxt_indent <= base_indent:
                    break
                literal_lines.append(nxt.strip())
                idx += 1
            # Join only explicit shell backslash continuations inside literal `|` blocks.
            joined_literal = re.sub(r"\\\n\s*", " ", "\n".join(literal_lines))
            logical_lines.extend(joined_literal.splitlines())
            continue
        if stripped.endswith("\\"):
            parts = [stripped[:-1].rstrip()]
            idx += 1
            while idx < len(lines):
                nxt = lines[idx].strip()
                if nxt.endswith("\\"):
                    parts.append(nxt[:-1].rstrip())
                    idx += 1
                else:
                    parts.append(nxt)
                    idx += 1
                    break
            logical_lines.append(" ".join(parts))
            continue
        logical_lines.append(stripped)
        idx += 1

    commands: list[list[str]] = []
    for line in logical_lines:
        if not line or line.startswith("#"):
            continue
        # Strip leading YAML list marker or `run:` prefix.
        cleaned = re.sub(r"^(?:-\s+)?(?:run:\s*)?", "", line).strip()
        if not cleaned.startswith("pr-risk "):
            continue
        # Strip shell pipes or redirections (`| tee ...`, `> file.json`).
        cleaned = re.split(r"\s+(?:\||>|2>)\s*", cleaned, maxsplit=1)[0].strip()
        # Replace shell/GitHub/GitLab variable placeholders with safe literals.
        cleaned = re.sub(r"\$\{\{[^}]+\}\}", "main", cleaned)
        cleaned = re.sub(r"\$[A-Za-z_][A-Za-z0-9_]*", "origin/main", cleaned)
        tokens = shlex.split(cleaned, comments=True)
        if tokens and tokens[0] == "pr-risk":
            commands.append(tokens[1:])
    return commands


def test_documented_relative_markdown_links_and_anchors_resolve():
    slug_cache: dict[Path, set[str]] = {}

    def _slugs_for(path: Path) -> set[str]:
        resolved = path.resolve()
        if resolved not in slug_cache:
            slug_cache[resolved] = _github_heading_slugs(resolved.read_text(encoding="utf-8"))
        return slug_cache[resolved]

    for doc_path in DOC_FILES:
        text = doc_path.read_text(encoding="utf-8")
        for target in _extract_markdown_links(text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            if target.startswith("#"):
                anchor = target[1:]
                assert anchor in _slugs_for(doc_path), (
                    f"Broken in-page anchor in {doc_path.relative_to(REPO_ROOT)}: {target}"
                )
                continue
            relative_path, _, anchor = target.partition("#")
            resolved = (doc_path.parent / relative_path).resolve()
            assert resolved.exists(), f"Broken link in {doc_path.relative_to(REPO_ROOT)}: {target}"
            if anchor and resolved.suffix.lower() == ".md":
                assert anchor in _slugs_for(resolved), (
                    f"Broken anchor {target} in {doc_path.relative_to(REPO_ROOT)}"
                )


def test_documented_toml_configs_parse_and_validate(tmp_path):
    toml_checked = 0
    for doc_path in DOC_FILES:
        text = doc_path.read_text(encoding="utf-8")
        for idx, block in enumerate(_extract_fenced_blocks(text, "toml"), start=1):
            parsed = tomllib.loads(block)
            assert isinstance(parsed, dict)
            cfg_file = tmp_path / f"{doc_path.stem}_{idx}.toml"
            cfg_file.write_text(block, encoding="utf-8")
            result = config.validate_config(tmp_path, config_path=cfg_file)
            assert result.valid, f"Invalid TOML example #{idx} in {doc_path.name}: {result.errors}"
            toml_checked += 1
    assert toml_checked >= 4


def test_documented_cli_commands_align_with_parser():
    parser, _ = cli._build_parser()
    parsed_count = 0

    for doc_path in DOC_FILES:
        text = doc_path.read_text(encoding="utf-8")
        for lang in ("bash", "yaml"):
            for block in _extract_fenced_blocks(text, lang):
                for argv in _extract_pr_risk_commands(block):
                    args = parser.parse_args(argv)
                    if args.command == "analyze":
                        if args.fail_on is not None:
                            assert args.ci, f"--fail-on without --ci in {doc_path.name}: {argv}"
                        if args.head is not None:
                            assert args.diff_mode == "merge-base", (
                                f"--head without merge-base in {doc_path.name}: {argv}"
                            )
                        assert not (args.config and args.config_ref), (
                            f"both --config and --config-ref in {doc_path.name}: {argv}"
                        )
                        if args.executor is not None:
                            assert args.executor in {"local", "docker"}
                    elif args.command == "config" and args.config_command == "validate":
                        assert not (args.config and args.config_ref), (
                            f"both --config and --config-ref in {doc_path.name}: {argv}"
                        )
                    parsed_count += 1

    assert parsed_count >= 15


def test_gitlab_and_github_ci_required_patterns():
    assert WORKFLOW_FILES, "Expected GitHub Actions workflow files under .github/workflows/"

    verify_workflow = REPO_ROOT / ".github" / "workflows" / "verify-pr-risk-ci.yml"
    assert verify_workflow.is_file()
    verify_text = verify_workflow.read_text(encoding="utf-8")
    assert "\t" not in verify_text
    assert "permissions:\n  contents: read" in verify_text.replace("\r\n", "\n")
    assert "fetch-depth: 0" in verify_text
    assert "persist-credentials: false" in verify_text
    assert "--diff-mode merge-base" in verify_text
    assert "--config-ref" in verify_text
    assert "GITHUB_STEP_SUMMARY" in verify_text
    assert "if: always()" in verify_text
    assert "actions/upload-artifact@v4" in verify_text
    assert "--ci --fail-on high" in verify_text

    gh_doc = (REPO_ROOT / "docs" / "github-actions.md").read_text(encoding="utf-8")
    gh_yaml_blocks = _extract_fenced_blocks(gh_doc, "yaml")
    assert len(gh_yaml_blocks) >= 5
    for block in gh_yaml_blocks:
        assert "\t" not in block

    gl_doc = (REPO_ROOT / "docs" / "gitlab-ci.md").read_text(encoding="utf-8")
    gl_yaml_blocks = _extract_fenced_blocks(gl_doc, "yaml")
    assert len(gl_yaml_blocks) >= 4
    for block in gl_yaml_blocks:
        assert "\t" not in block

    # Structural assertions for the two complete GitLab CI job definitions.
    basic_job_text, json_threshold_job_text = gl_yaml_blocks[0], gl_yaml_blocks[1]
    for job_text in (basic_job_text, json_threshold_job_text):
        assert "pr-risk:" in job_text
        assert "image: python:3.13" in job_text
        assert 'GIT_DEPTH: "0"' in job_text
        assert "before_script:" in job_text
        assert "script:" in job_text
        assert "artifacts:" in job_text
        assert "when: always" in job_text
        assert 'if: \'$CI_PIPELINE_SOURCE == "merge_request_event"\'' in job_text
        assert "--diff-mode merge-base" in job_text
        assert "--config-ref" in job_text
    assert "--format json > pr-risk.json" in json_threshold_job_text
    assert "--ci --fail-on high" in json_threshold_job_text


def test_workflow_and_doc_yaml_blocks_parse_with_pyyaml():
    yaml = pytest.importorskip("yaml")

    for wf in WORKFLOW_FILES:
        parsed = yaml.safe_load(wf.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict), f"{wf.name} did not parse to a YAML mapping"
        assert "jobs" in parsed, f"{wf.name} missing jobs section"

    gh_doc = (REPO_ROOT / "docs" / "github-actions.md").read_text(encoding="utf-8")
    for idx, block in enumerate(_extract_fenced_blocks(gh_doc, "yaml"), start=1):
        assert yaml.safe_load(block) is not None, f"Empty YAML block #{idx} in docs/github-actions.md"

    gl_doc = (REPO_ROOT / "docs" / "gitlab-ci.md").read_text(encoding="utf-8")
    for idx, block in enumerate(_extract_fenced_blocks(gl_doc, "yaml"), start=1):
        parsed_gl = yaml.safe_load(block)
        assert isinstance(parsed_gl, dict), f"GitLab YAML block #{idx} did not parse to a mapping"


def test_security_doc_and_ci_verification_caveats_are_aligned():
    security_text = (REPO_ROOT / "docs" / "security.md").read_text(encoding="utf-8")
    for required_topic in (
        "pull_request_target",
        "--config-ref",
        "--run-checks",
        "Writable bind mount",
        "stdout",
        "--explain",
        "GITHUB_STEP_SUMMARY",
        "cmark-gfm",
        "markup=False",
        "Residual Risks",
    ):
        assert required_topic in security_text, (
            f"Missing expected section/topic in docs/security.md: {required_topic}"
        )

    readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "hosted CI execution remains unverified" not in readme_text
    assert "docs/security.md" in readme_text
    assert "## Quickstart" in readme_text
    assert "## Troubleshooting" in readme_text
    assert ".github/workflows/verify-pr-risk-ci.yml" in readme_text


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_hosted_ci_synthetic_pr_pattern_end_to_end(tmp_path, capsys, monkeypatch):
    """Mirror the hosted GitHub Actions verification job locally against a real Git repo."""
    for var in (
        "PR_RISK_LLM_API_KEY",
        "OPENAI_API_KEY",
        "PR_RISK_LLM_PROVIDER",
        "PR_RISK_LLM_MODEL",
        "PR_RISK_LLM_BASE_URL",
        "PR_RISK_LLM_TIMEOUT",
        "PR_RISK_LLM_MAX_TOKENS",
        "PR_RISK_LLM_MAX_INPUT_CHARS",
    ):
        monkeypatch.delenv(var, raising=False)

    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(origin)], check=True, capture_output=True)

    repo = tmp_path / "cpp-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "ci@example.com")
    _git(repo, "config", "user.name", "CI Test")
    _git(repo, "remote", "add", "origin", str(origin))

    (repo / "include").mkdir()
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.20)\nproject(engine LANGUAGES CXX)\nadd_library(engine src/engine.cpp)\n",
        encoding="utf-8",
    )
    (repo / "include" / "engine.hpp").write_text("#pragma once\nint engine_version();\n", encoding="utf-8")
    (repo / "src" / "engine.cpp").write_text('#include "engine.hpp"\nint engine_version() { return 1; }\n', encoding="utf-8")
    (repo / "tests" / "test_engine.cpp").write_text('#include "engine.hpp"\nint main() { return 0; }\n', encoding="utf-8")
    (repo / ".pr-risk.toml").write_text(
        '[ci]\nfail_on = "high"\n\n[policy.thresholds]\nmedium = 40\nhigh = 70\n',
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "push", "-u", "origin", "main")

    # PR branch: risky C++/CMake changes without tests + attempted policy/threshold tamper
    # that would downgrade the PR to LOW (score 70, thresholds 95/100) if loaded from checkout.
    _git(repo, "checkout", "-b", "feat/risky")
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.20)\nproject(engine LANGUAGES CXX)\n"
        "add_library(engine src/engine.cpp)\ntarget_link_libraries(engine PUBLIC pthread)\n",
        encoding="utf-8",
    )
    (repo / "include" / "engine.hpp").write_text(
        "#pragma once\nint engine_version();\nint compute_risk_score(int weight, int factor);\n",
        encoding="utf-8",
    )
    (repo / "src" / "engine.cpp").write_text(
        '#include "engine.hpp"\nint engine_version() { return 1; }\n'
        "int compute_risk_score(int weight, int factor) { return weight * factor; }\n",
        encoding="utf-8",
    )
    (repo / ".pr-risk.toml").write_text(
        '[ci]\nfail_on = "never"\n\n'
        "[policy.weights]\ncmake = 0\nheader_api = 0\nsource_file = 0\nmissing_tests = 0\n\n"
        "[policy.thresholds]\nmedium = 95\nhigh = 100\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "pr changes with tamper")

    # Advance origin/main independently to prove merge-base excludes it.
    _git(repo, "checkout", "main")
    (repo / "src" / "unrelated_on_main.cpp").write_text("int unrelated() { return 0; }\n", encoding="utf-8")
    _git(repo, "add", "src/unrelated_on_main.cpp")
    _git(repo, "commit", "-m", "unrelated main commit")
    _git(repo, "push", "origin", "main")
    _git(repo, "checkout", "feat/risky")
    _git(repo, "fetch", "origin")

    base_args = [
        "analyze",
        "--repo",
        str(repo),
        "--base",
        "origin/main",
        "--diff-mode",
        "merge-base",
        "--config-ref",
        "origin/main",
    ]

    # 1. Markdown summary pattern
    assert cli.app([*base_args, "--format", "markdown"]) == 0
    md_out = capsys.readouterr().out
    assert "## PR Risk Report" in md_out
    assert "**Risk:** HIGH - 100/100 (uncapped: 120)" in md_out
    assert "- Diff mode: `merge-base`" in md_out
    assert "- Config source: `git-ref` (`origin/main:.pr-risk.toml`" in md_out
    assert "unrelated_on_main.cpp" not in md_out

    # 2. JSON report pattern validated against v1.0 JSON Schema
    assert cli.app([*base_args, "--format", "json"]) == 0
    json_payload = json.loads(capsys.readouterr().out)
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(json_payload)
    assert json_payload["level"] == "HIGH"
    assert json_payload["score"] == 100
    assert json_payload["uncapped_score"] == 120
    assert json_payload["metadata"]["config_source"]["kind"] == "git-ref"
    assert "src/unrelated_on_main.cpp" not in json_payload["changed_files"]

    # Sanity-check that loading the tampered checkout config would indeed downgrade to LOW (score 70).
    assert cli.app(["analyze", "--repo", str(repo), "--base", "origin/main", "--diff-mode", "merge-base", "--format", "json"]) == 0
    tampered_payload = json.loads(capsys.readouterr().out)
    assert tampered_payload["level"] == "LOW"
    assert tampered_payload["score"] == 70

    # 3. Threshold enforcement returns exit code 1 (both explicit --fail-on and trusted [ci].fail_on)
    assert cli.app([*base_args, "--ci", "--fail-on", "high"]) == 1
    capsys.readouterr()
    assert cli.app([*base_args, "--ci"]) == 1
    capsys.readouterr()

    # 4. --explain degrades gracefully when API key is missing and preserves deterministic output
    assert cli.app([*base_args, "--format", "json", "--explain"]) == 0
    explain_payload = json.loads(capsys.readouterr().out)
    Draft202012Validator(schema).validate(explain_payload)
    assert explain_payload["explanation"]["status"] == "unavailable"
    for key in ("score", "uncapped_score", "level", "recommendation", "reasons", "evidence"):
        assert explain_payload[key] == json_payload[key]
