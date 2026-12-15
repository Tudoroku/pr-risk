import copy
import json
import re
import subprocess
from pathlib import Path

import jsonschema
from jsonschema import Draft202012Validator
import pytest

from pr_risk import cli, config, diff_stats, git_diff, llm_provider, llm_summary, risk, runner


SCHEMA_PATH = Path(__file__).resolve().parents[1] / "docs" / "schemas" / "report-v1.schema.json"


@pytest.fixture(scope="module")
def report_schema() -> dict[str, object]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def validator(report_schema: dict[str, object]) -> Draft202012Validator:
    Draft202012Validator.check_schema(report_schema)
    return Draft202012Validator(report_schema)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_git_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    return repo


def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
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


def _run_json(capsys: pytest.CaptureFixture[str], args: list[str], expected_exit: int = 0) -> dict[str, object]:
    exit_code = cli.app(["analyze", *args, "--format", "json"])
    captured = capsys.readouterr()
    assert exit_code == expected_exit
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["schema_version"] == cli.JSON_SCHEMA_VERSION == "1.0"
    return payload


def test_schema_document_is_valid_draft_2020_12(report_schema):
    Draft202012Validator.check_schema(report_schema)
    assert report_schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert report_schema["properties"]["schema_version"]["const"] == cli.JSON_SCHEMA_VERSION


def test_readme_json_examples_validate_against_schema(report_schema, validator):
    readme_text = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    section_start = readme_text.index("## JSON Output\n")
    section_end = readme_text.index("\n### Schema & Compatibility Guarantees", section_start)
    json_section = readme_text[section_start:section_end]
    blocks = re.findall(r"```json\r?\n(.*?)\r?\n```", json_section, flags=re.DOTALL)
    assert len(blocks) >= 7

    full_examples = 0
    for block in blocks:
        doc = json.loads(block)
        if "schema_version" in doc:
            validator.validate(doc)
            full_examples += 1
        elif {"id", "kind", "rule", "category"} <= doc.keys():
            sub_schema = {"$defs": report_schema["$defs"], "$ref": "#/$defs/evidenceItem"}
            Draft202012Validator(sub_schema).validate(doc)
        else:
            for key, value in doc.items():
                assert key in report_schema["properties"], f"Unexpected README snippet key: {key}"
                sub_schema = {"$defs": report_schema["$defs"], **report_schema["properties"][key]}
                Draft202012Validator(sub_schema).validate(value)
    assert full_examples == 1


def test_schema_validates_empty_diff_and_docs_only(tmp_path, capsys, validator):
    repo = _init_git_repo(tmp_path)
    (repo / "README.md").write_text("# Hello\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    # 1. Empty diff (working-tree mode)
    empty_payload = _run_json(capsys, ["--repo", str(repo), "--base", "main"])
    validator.validate(empty_payload)
    assert empty_payload["changed_files"] == []
    assert empty_payload["score"] == 0
    assert empty_payload["level"] == "LOW"
    assert empty_payload["recommendation"] == "normal_review"

    # 2. Docs-only diff (working-tree mode)
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("Guide\n", encoding="utf-8")
    (repo / "README.md").write_text("# Updated\n", encoding="utf-8")
    _git(repo, "add", "docs/guide.md")

    docs_payload = _run_json(capsys, ["--repo", str(repo), "--base", "main"])
    validator.validate(docs_payload)
    assert docs_payload["evidence"] == []
    assert docs_payload["score"] == 0
    assert docs_payload["level"] == "LOW"


def test_schema_validates_high_risk_cmake_api_source_rename_and_merge_base(tmp_path, capsys, validator):
    repo = _init_git_repo(tmp_path)
    (repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n", encoding="utf-8")
    (repo / "include").mkdir()
    (repo / "include" / "old_widget.hpp").write_text(
        "#pragma once\n"
        "// Core widget public API declarations\n"
        "class Widget;\n"
        "struct WidgetOptions { int width; int height; };\n"
        "int widget_width(const Widget& w);\n"
        "int widget_height(const Widget& w);\n"
        "void reset_widget(Widget& w);\n"
        "void draw(int x);\n",
        encoding="utf-8",
    )
    (repo / "src").mkdir()
    (repo / "src" / "widget.cpp").write_text("int f() { return 1; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    _git(repo, "checkout", "-b", "feature")
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.20)\ntarget_link_libraries(app PRIVATE core)\n",
        encoding="utf-8",
    )
    # Rename header with an API signature change so old_file is populated on observation evidence.
    _git(repo, "mv", "include/old_widget.hpp", "include/widget.hpp")
    (repo / "include" / "widget.hpp").write_text(
        "#pragma once\n"
        "// Core widget public API declarations\n"
        "class Widget;\n"
        "struct WidgetOptions { int width; int height; };\n"
        "int widget_width(const Widget& w);\n"
        "int widget_height(const Widget& w);\n"
        "void reset_widget(Widget& w);\n"
        "bool draw(int x, bool strict);\n",
        encoding="utf-8",
    )
    (repo / "src" / "widget.cpp").write_text(
        "int f() {\n" + "".join(f"  int v{i} = {i};\n" for i in range(110)) + "  return v0;\n}\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "high risk change")

    # Merge-base mode with explicit --head
    _git(repo, "checkout", "main")
    payload = _run_json(
        capsys,
        ["--repo", str(repo), "--base", "main", "--head", "feature", "--diff-mode", "merge-base"],
    )
    validator.validate(payload)
    assert payload["score"] == 100
    assert payload["uncapped_score"] > 100
    assert payload["level"] == "HIGH"
    assert payload["recommendation"] == "require_senior_review"
    assert payload["metadata"]["diff_mode"] == "merge-base"
    assert payload["metadata"]["head_ref"] == "feature"
    assert any(item["old_file"] == "include/old_widget.hpp" for item in payload["evidence"])
    assert any(item["old_lines"] and item["new_lines"] for item in payload["evidence"])
    assert any(item["kind"] == "scoring" and item["related_ids"] for item in payload["evidence"])


def test_schema_validates_config_sources_and_zero_weight_policy(tmp_path, capsys, validator):
    repo = _init_git_repo(tmp_path)
    (repo / "src").mkdir()
    (repo / "src" / "app.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base without config")

    _git(repo, "checkout", "-b", "with-config")
    (repo / ".pr-risk.toml").write_text(
        "[policy.weights]\nmissing_tests = 0\n",
        encoding="utf-8",
    )
    (repo / "src" / "app.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add checkout config")

    # 1. Checkout config with zero-weight scoring item
    checkout_payload = _run_json(capsys, ["--repo", str(repo), "--base", "main"])
    validator.validate(checkout_payload)
    assert checkout_payload["metadata"]["config_source"]["kind"] == "checkout"
    assert any(
        item["rule"] == "missing_tests" and item["kind"] == "scoring" and item["points"] == 0
        for item in checkout_payload["evidence"]
    )

    # 2. --config-ref pointing to commit without .pr-risk.toml (kind="default" with location & commit_sha)
    ref_default_payload = _run_json(
        capsys,
        ["--repo", str(repo), "--base", "main", "--diff-mode", "merge-base", "--config-ref", "main"],
    )
    validator.validate(ref_default_payload)
    assert ref_default_payload["metadata"]["config_source"]["kind"] == "default"
    assert ref_default_payload["metadata"]["config_source"]["location"] == "main:.pr-risk.toml"
    assert ref_default_payload["metadata"]["config_source"]["commit_sha"] is not None

    # 3. --config-ref pointing to commit WITH .pr-risk.toml (kind="git-ref")
    ref_present_payload = _run_json(
        capsys,
        [
            "--repo",
            str(repo),
            "--base",
            "main",
            "--diff-mode",
            "merge-base",
            "--config-ref",
            "with-config",
        ],
    )
    validator.validate(ref_present_payload)
    assert ref_present_payload["metadata"]["config_source"]["kind"] == "git-ref"

    # 4. External --config file (kind="file", commit_sha=None)
    external_cfg = tmp_path / "external.toml"
    external_cfg.write_text("[policy.thresholds]\nmedium = 30\nhigh = 60\n", encoding="utf-8")
    file_payload = _run_json(
        capsys,
        ["--repo", str(repo), "--base", "main", "--config", str(external_cfg)],
    )
    validator.validate(file_payload)
    assert file_payload["metadata"]["config_source"] == {
        "kind": "file",
        "location": str(external_cfg),
        "commit_sha": None,
    }


@pytest.mark.parametrize(
    ("scenario", "build_cmd", "test_cmd", "exec_result", "expected_rec"),
    [
        (
            "no_commands",
            None,
            None,
            runner.ExecutionResult(build=None, test=None, executor="local"),
            "careful_review",
        ),
        (
            "passing_local",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", 0, "out", "", False, 1.25),
                test=runner.CommandResult("test", "ctest --test-dir build", 0, "ok", "", False, 0.5),
                executor="local",
            ),
            "careful_review",
        ),
        (
            "passing_docker",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", 0, "", "", False, 2.0),
                test=runner.CommandResult("test", "ctest --test-dir build", 0, "", "", False, 1.0),
                executor="docker",
            ),
            "careful_review",
        ),
        (
            "build_failed_test_skipped",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", 2, "", "err", False, 0.3),
                test=None,
                executor="local",
                test_skipped=True,
                test_skip_reason="Build failed",
            ),
            "do_not_merge_until_build_passes",
        ),
        (
            "build_timed_out_test_skipped",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", None, "", "", True, 10.0),
                test=None,
                executor="local",
                test_skipped=True,
                test_skip_reason="Build timed out",
            ),
            "investigate_execution_timeout",
        ),
        (
            "test_failed",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", 0, "", "", False, 1.0),
                test=runner.CommandResult("test", "ctest --test-dir build", 8, "", "fail", False, 3.2),
                executor="local",
            ),
            "do_not_merge_until_tests_pass",
        ),
        (
            "test_timed_out",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", 0, "", "", False, 1.0),
                test=runner.CommandResult("test", "ctest --test-dir build", None, "", "", True, 30.0),
                executor="local",
            ),
            "investigate_execution_timeout",
        ),
        (
            "test_only_configured",
            None,
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=None,
                test=runner.CommandResult("test", "ctest --test-dir build", 0, "", "", False, 0.4),
                executor="local",
            ),
            "careful_review",
        ),
        (
            "build_failed_no_test_command",
            "cmake --build build",
            None,
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", 2, "", "err", False, 0.3),
                test=None,
                executor="local",
                test_skipped=True,
                test_skip_reason="Build failed",
            ),
            "do_not_merge_until_build_passes",
        ),
        (
            "build_killed_by_signal_negative_exit_code_skip_reason_none",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", -9, "", "killed", False, 0.2),
                test=None,
                executor="local",
                test_skipped=True,
                test_skip_reason=None,
            ),
            "do_not_merge_until_build_passes",
        ),
        (
            "test_killed_by_signal_negative_exit_code",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(
                build=runner.CommandResult("build", "cmake --build build", 0, "", "", False, 0.5),
                test=runner.CommandResult("test", "ctest --test-dir build", -11, "", "segfault", False, 0.8),
                executor="local",
            ),
            "do_not_merge_until_tests_pass",
        ),
        (
            "build_configured_but_not_run_command_result_none",
            "cmake --build build",
            "ctest --test-dir build",
            runner.ExecutionResult(build=None, test=None, executor="local"),
            "careful_review",
        ),
    ],
)
def test_schema_validates_all_execution_variants(
    monkeypatch,
    tmp_path,
    capsys,
    validator,
    scenario,
    build_cmd,
    test_cmd,
    exec_result,
    expected_rec,
):
    repo = _init_git_repo(tmp_path)
    (repo / "src").mkdir()
    (repo / "src" / "a.cpp").write_text("int a() { return 1; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    (repo / "src" / "a.cpp").write_text("int a() { return 2; }\n", encoding="utf-8")

    docker_cfg = config.DockerConfig(image="cpp:latest") if exec_result.executor == "docker" else None
    exec_cfg = config.ExecutionConfig(
        build_command=build_cmd,
        test_command=test_cmd,
        timeout_seconds=30,
        executor=exec_result.executor,
        docker=docker_cfg,
    )
    monkeypatch.setattr(cli.config, "_parse_execution_config", lambda _data: exec_cfg)
    monkeypatch.setattr(cli.runner, "run_execution_checks", lambda _repo, _cfg: exec_result)

    payload = _run_json(capsys, ["--repo", str(repo), "--base", "main", "--run-checks"])
    validator.validate(payload)
    assert payload["recommendation"] == expected_rec, scenario


def test_schema_validates_explain_ok_and_unavailable_variants(monkeypatch, tmp_path, capsys, validator):
    repo = _init_git_repo(tmp_path)
    (repo / "include").mkdir()
    (repo / "include" / "api.hpp").write_text("void run();\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    (repo / "include" / "api.hpp").write_text("int run(int mode);\n", encoding="utf-8")

    _clear_llm_env(monkeypatch)

    # 1. Unavailable without provider/model resolved (invalid timeout env var fails inside from_env)
    monkeypatch.setenv("PR_RISK_LLM_TIMEOUT", "not-a-number")
    bad_env_payload = _run_json(capsys, ["--repo", str(repo), "--base", "main", "--explain"])
    validator.validate(bad_env_payload)
    assert bad_env_payload["explanation"]["status"] == "unavailable"
    assert bad_env_payload["explanation"]["error_type"] == "configuration"
    assert "provider" not in bad_env_payload["explanation"]
    assert "model" not in bad_env_payload["explanation"]

    # 2. Unavailable with provider/model resolved (missing API key)
    _clear_llm_env(monkeypatch)
    missing_key_payload = _run_json(capsys, ["--repo", str(repo), "--base", "main", "--explain"])
    validator.validate(missing_key_payload)
    assert missing_key_payload["explanation"]["status"] == "unavailable"
    assert missing_key_payload["explanation"]["error_type"] == "configuration"
    assert missing_key_payload["explanation"]["provider"] == "openai"
    assert missing_key_payload["explanation"]["model"] == "gpt-4o-mini"

    # 3. OK with cited claims
    evidence_id = missing_key_payload["evidence"][0]["id"]

    class StubOkProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            return llm_provider.ProviderResponse(
                content=json.dumps(
                    {
                        "executive_summary": "Public header signature changed without tests.",
                        "reviewer_focus_areas": [
                            {"text": "Inspect include/api.hpp signature.", "evidence_ids": [evidence_id]}
                        ],
                        "potential_regression_hypotheses": [
                            {"text": "Hypothesis: callers may need updates.", "evidence_ids": [evidence_id]}
                        ],
                        "suggested_tests": [
                            {"text": "Add unit test for run().", "evidence_ids": [evidence_id]}
                        ],
                        "referenced_evidence_ids": [evidence_id],
                    }
                ),
                provider="openai",
                model="gpt-4o-mini",
            )

    monkeypatch.setenv("PR_RISK_LLM_API_KEY", "sk-test-key-000000000000")
    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: StubOkProvider())
    ok_payload = _run_json(capsys, ["--repo", str(repo), "--base", "main", "--explain"])
    validator.validate(ok_payload)
    assert ok_payload["explanation"]["status"] == "ok"

    # 4. Unavailable with provider & model set (timeout / provider / response / unexpected)
    for exc, expected_type in (
        (llm_provider.LLMTimeoutError("timed out"), "timeout"),
        (llm_provider.LLMProviderError("http 503"), "provider"),
        (llm_provider.LLMResponseError("bad json"), "response"),
        (RuntimeError("boom"), "unexpected"),
    ):
        class FailingProvider:
            name = "openai"
            model = "gpt-4o-mini"

            def complete(self, request, _exc=exc):
                raise _exc

        monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg, _cls=FailingProvider: _cls())
        err_payload = _run_json(capsys, ["--repo", str(repo), "--base", "main", "--explain"])
        validator.validate(err_payload)
        assert err_payload["explanation"]["status"] == "unavailable"
        assert err_payload["explanation"]["error_type"] == expected_type
        assert err_payload["explanation"]["provider"] == "openai"
        assert err_payload["explanation"]["model"] == "gpt-4o-mini"

    # 5. OK with empty evidence_ids on docs-only PR
    docs_repo = _init_git_repo(tmp_path, name="docs-repo")
    (docs_repo / "README.md").write_text("# Docs\n", encoding="utf-8")
    _git(docs_repo, "add", ".")
    _git(docs_repo, "commit", "-m", "init")
    (docs_repo / "README.md").write_text("# Updated Docs\n", encoding="utf-8")

    class DocsOkProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            return llm_provider.ProviderResponse(
                content=json.dumps(
                    {
                        "executive_summary": "Docs-only change with zero risk points.",
                        "reviewer_focus_areas": [{"text": "Skim README wording.", "evidence_ids": []}],
                        "potential_regression_hypotheses": [],
                        "suggested_tests": [],
                        "referenced_evidence_ids": [],
                    }
                ),
                provider="openai",
                model="gpt-4o-mini",
            )

    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: DocsOkProvider())
    docs_explain_payload = _run_json(capsys, ["--repo", str(docs_repo), "--base", "main", "--explain"])
    validator.validate(docs_explain_payload)
    assert docs_explain_payload["explanation"]["status"] == "ok"


def test_schema_validates_direct_json_report_edge_cases(validator):
    base_result = risk.RiskResult(score=0, level="LOW", reasons=["No changed files"], evidence=[], uncapped_score=0)
    base_stats = diff_stats.DiffStats(0, 0, 0, 0, 0)

    # 1. No metadata, run_checks=True with execution_config=None or execution_result=None -> {"run": True}
    payload_minimal_run = cli._json_report(
        [],
        base_result,
        base_stats,
        [],
        [],
        True,
        None,
        None,
    )
    validator.validate(payload_minimal_run)
    assert "metadata" not in payload_minimal_run
    assert payload_minimal_run["execution"] == {"run": True}

    payload_result_none = cli._json_report(
        [],
        base_result,
        base_stats,
        [],
        [],
        True,
        config.ExecutionConfig(build_command="cmake --build build", test_command=None, timeout_seconds=30),
        None,
    )
    validator.validate(payload_result_none)
    assert payload_result_none["execution"] == {"run": True}

    # 2. Metadata with only config_source (diff_metadata=None)
    payload_config_only_meta = cli._json_report(
        [],
        base_result,
        base_stats,
        [],
        [],
        False,
        None,
        None,
        config_source=config.ConfigSource(kind="file", location="policy.toml", commit_sha=None),
    )
    validator.validate(payload_config_only_meta)
    assert list(payload_config_only_meta["metadata"].keys()) == ["config_source"]

    # 3. Working-tree metadata with head_sha=None and no config_source
    payload_unborn_head = cli._json_report(
        [],
        base_result,
        base_stats,
        [],
        [],
        False,
        None,
        None,
        diff_metadata=git_diff.DiffMetadata(
            diff_mode="working-tree",
            base_ref="main",
            base_sha="a" * 40,
            head_ref=None,
            head_sha=None,
            merge_base_sha=None,
        ),
    )
    validator.validate(payload_unborn_head)
    assert payload_unborn_head["metadata"]["head_sha"] is None
    assert "config_source" not in payload_unborn_head["metadata"]

    # 4. SHA-256 Git repo commit hashes (64 hex chars)
    payload_sha256 = cli._json_report(
        [],
        base_result,
        base_stats,
        [],
        [],
        False,
        None,
        None,
        diff_metadata=git_diff.DiffMetadata(
            diff_mode="merge-base",
            base_ref="main",
            base_sha="a" * 64,
            head_ref="HEAD",
            head_sha="b" * 64,
            merge_base_sha="c" * 64,
        ),
    )
    validator.validate(payload_sha256)

    # 5. Bare ExplanationResult(status="unavailable") -> error_type defaults to "error"
    payload_bare_unavail = cli._json_report(
        [],
        base_result,
        base_stats,
        [],
        [],
        False,
        None,
        None,
        explanation=llm_summary.ExplanationResult(status="unavailable"),
    )
    validator.validate(payload_bare_unavail)
    assert payload_bare_unavail["explanation"]["error_type"] == "error"


def _valid_base_payload() -> dict[str, object]:
    return cli._json_report(
        ["src/widget.cpp"],
        risk.calculate_risk(
            ["src/widget.cpp"],
            diff_stats.DiffStats(1, 10, 2, 12, 0),
        ),
        diff_stats.DiffStats(1, 10, 2, 12, 0),
        [],
        [],
        False,
        None,
        None,
        diff_metadata=git_diff.DiffMetadata(
            diff_mode="working-tree",
            base_ref="main",
            base_sha="1" * 40,
            head_ref=None,
            head_sha="2" * 40,
            merge_base_sha=None,
        ),
        config_source=config.ConfigSource(kind="default"),
    )


def _mutate_invalid_cases() -> list[tuple[str, object]]:
    base = _valid_base_payload()

    def with_edit(fn):
        doc = copy.deepcopy(base)
        fn(doc)
        return doc

    return [
        ("missing_schema_version", with_edit(lambda d: d.pop("schema_version"))),
        ("wrong_schema_version", with_edit(lambda d: d.__setitem__("schema_version", "2.0"))),
        ("numeric_schema_version", with_edit(lambda d: d.__setitem__("schema_version", 1.0))),
        ("unknown_top_level_key", with_edit(lambda d: d.__setitem__("unexpected", True))),
        ("score_above_100", with_edit(lambda d: d.__setitem__("score", 101))),
        ("score_negative", with_edit(lambda d: d.__setitem__("score", -1))),
        ("uncapped_score_negative", with_edit(lambda d: d.__setitem__("uncapped_score", -5))),
        ("invalid_level", with_edit(lambda d: d.__setitem__("level", "NONE"))),
        ("invalid_recommendation", with_edit(lambda d: d.__setitem__("recommendation", "ship_it"))),
        ("unknown_diff_stats_key", with_edit(lambda d: d["diff_stats"].__setitem__("extra", 1))),
        ("negative_diff_stats", with_edit(lambda d: d["diff_stats"].__setitem__("lines_added", -1))),
        ("invalid_evidence_id", with_edit(lambda d: d["evidence"][0].__setitem__("id", "BOGUS-001"))),
        ("invalid_evidence_category", with_edit(lambda d: d["evidence"][0].__setitem__("category", "other"))),
        ("invalid_evidence_confidence", with_edit(lambda d: d["evidence"][0].__setitem__("confidence", "guess"))),
        (
            "observation_with_nonzero_points",
            with_edit(
                lambda d: (
                    d["evidence"][0].__setitem__("kind", "observation"),
                    d["evidence"][0].__setitem__("points", 5),
                )
            ),
        ),
        ("evidence_line_zero", with_edit(lambda d: d["evidence"][0].__setitem__("new_lines", [0]))),
        ("unknown_evidence_key", with_edit(lambda d: d["evidence"][0].__setitem__("extra", "nope"))),
        ("unknown_patch_signals_key", with_edit(lambda d: d["patch_signals"].__setitem__("python", []))),
        (
            "execution_not_run_with_executor",
            with_edit(lambda d: d.__setitem__("execution", {"run": False, "executor": "local"})),
        ),
        (
            "execution_build_with_stdout_leaked",
            with_edit(
                lambda d: d.__setitem__(
                    "execution",
                    {
                        "run": True,
                        "executor": "local",
                        "build": {
                            "configured": True,
                            "command": "cmake --build build",
                            "exit_code": 0,
                            "timed_out": False,
                            "duration_seconds": 1.0,
                            "stdout": "leaked",
                        },
                        "test": {"configured": False, "skipped": False, "skip_reason": None},
                    },
                )
            ),
        ),
        (
            "execution_test_with_stderr_leaked",
            with_edit(
                lambda d: d.__setitem__(
                    "execution",
                    {
                        "run": True,
                        "executor": "local",
                        "build": {"configured": False},
                        "test": {
                            "configured": True,
                            "command": "ctest",
                            "exit_code": 1,
                            "timed_out": False,
                            "duration_seconds": 0.5,
                            "skipped": False,
                            "skip_reason": None,
                            "stderr": "leaked",
                        },
                    },
                )
            ),
        ),
        (
            "execution_skipped_test_with_exit_code",
            with_edit(
                lambda d: d.__setitem__(
                    "execution",
                    {
                        "run": True,
                        "executor": "local",
                        "build": {"configured": False},
                        "test": {
                            "configured": True,
                            "command": "ctest",
                            "exit_code": 1,
                            "timed_out": False,
                            "duration_seconds": None,
                            "skipped": True,
                            "skip_reason": "Build failed",
                        },
                    },
                )
            ),
        ),
        ("metadata_empty_object", with_edit(lambda d: d.__setitem__("metadata", {}))),
        (
            "metadata_partial_diff_fields",
            with_edit(lambda d: d.__setitem__("metadata", {"diff_mode": "working-tree"})),
        ),
        (
            "metadata_working_tree_with_head_ref",
            with_edit(lambda d: d["metadata"].__setitem__("head_ref", "HEAD")),
        ),
        (
            "metadata_working_tree_with_merge_base_sha",
            with_edit(lambda d: d["metadata"].__setitem__("merge_base_sha", "3" * 40)),
        ),
        (
            "metadata_merge_base_with_null_merge_base_sha",
            with_edit(
                lambda d: d["metadata"].update(
                    {"diff_mode": "merge-base", "head_ref": "HEAD", "merge_base_sha": None}
                )
            ),
        ),
        (
            "metadata_merge_base_with_null_head_sha",
            with_edit(
                lambda d: d["metadata"].update(
                    {
                        "diff_mode": "merge-base",
                        "head_ref": "HEAD",
                        "head_sha": None,
                        "merge_base_sha": "3" * 40,
                    }
                )
            ),
        ),
        (
            "config_source_git_ref_with_null_commit_sha",
            with_edit(
                lambda d: d["metadata"].__setitem__(
                    "config_source",
                    {"kind": "git-ref", "location": "main:.pr-risk.toml", "commit_sha": None},
                )
            ),
        ),
        (
            "config_source_file_with_null_location",
            with_edit(
                lambda d: d["metadata"].__setitem__(
                    "config_source",
                    {"kind": "file", "location": None, "commit_sha": None},
                )
            ),
        ),
        (
            "config_source_checkout_with_commit_sha",
            with_edit(
                lambda d: d["metadata"].__setitem__(
                    "config_source",
                    {"kind": "checkout", "location": ".pr-risk.toml", "commit_sha": "a" * 40},
                )
            ),
        ),
        (
            "config_source_default_with_location_but_null_commit_sha",
            with_edit(
                lambda d: d["metadata"].__setitem__(
                    "config_source",
                    {"kind": "default", "location": "main:.pr-risk.toml", "commit_sha": None},
                )
            ),
        ),
        (
            "metadata_invalid_base_sha",
            with_edit(lambda d: d["metadata"].__setitem__("base_sha", "not-a-sha")),
        ),
        (
            "explanation_ok_with_advisory_false",
            with_edit(
                lambda d: d.__setitem__(
                    "explanation",
                    {
                        "status": "ok",
                        "advisory": False,
                        "provider": "openai",
                        "model": "gpt-4o-mini",
                        "executive_summary": "Summary.",
                        "reviewer_focus_areas": [],
                        "potential_regression_hypotheses": [],
                        "suggested_tests": [],
                        "referenced_evidence_ids": [],
                    },
                )
            ),
        ),
        (
            "explanation_unavailable_with_advisory_false",
            with_edit(
                lambda d: d.__setitem__(
                    "explanation",
                    {
                        "status": "unavailable",
                        "advisory": False,
                        "error_type": "configuration",
                        "error": "Missing API key",
                    },
                )
            ),
        ),
        (
            "explanation_unavailable_with_unknown_error_type",
            with_edit(
                lambda d: d.__setitem__(
                    "explanation",
                    {
                        "status": "unavailable",
                        "advisory": True,
                        "error_type": "mystery",
                        "error": "Failed",
                    },
                )
            ),
        ),
        (
            "explanation_unavailable_with_extra_summary_field",
            with_edit(
                lambda d: d.__setitem__(
                    "explanation",
                    {
                        "status": "unavailable",
                        "advisory": True,
                        "error_type": "timeout",
                        "error": "Timed out",
                        "executive_summary": "Should not be here",
                    },
                )
            ),
        ),
    ]


@pytest.mark.parametrize(("case_name", "invalid_payload"), _mutate_invalid_cases())
def test_schema_rejects_invalid_payloads(validator, case_name, invalid_payload):
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(invalid_payload)
