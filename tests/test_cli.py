import json
import tomllib
from io import BytesIO
from pathlib import Path

import pytest

from pr_risk.diff_stats import DiffStats
from pr_risk import cli, git_diff
from pr_risk.risk import RiskPolicy, RiskResult


def test_version_prints_package_version(capsys):
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected_version = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))["project"]["version"]

    exit_code = cli.app(["--version"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == f"{expected_version}\n"
    assert captured.err == ""


def test_analyze_calls_diff_risk_and_report(monkeypatch):
    calls = []
    risk_result = RiskResult(score=30, level="LOW", reasons=["reason"])
    stats = DiffStats(
        files_changed=1,
        lines_added=10,
        lines_deleted=2,
        total_churn=12,
    )

    def fake_get_file_changes(repo, base):
        calls.append(("changed_files", repo, base))
        return [git_diff.FileChange("M", "src/widget.cpp")]

    def fake_get_diff_numstat(repo, base):
        calls.append(("numstat", repo, base))
        return "10\t2\tsrc/widget.cpp\n"

    def fake_get_diff_patch(repo, base):
        calls.append(("patch", repo, base))
        return "patch text"

    def fake_parse_numstat(numstat_text):
        calls.append(("parse_numstat", numstat_text))
        return stats

    def fake_analyze_cmake_change_details(patch_text):
        calls.append(("cmake", patch_text))
        return [
            cli.cmake_analysis.CMakeSignalDetail(
                signal="Link dependencies changed",
                command="target_link_libraries",
                file_path="CMakeLists.txt",
                new_lines=(2,),
            )
        ]

    def fake_analyze_api_change_details(patch_text):
        calls.append(("api", patch_text))
        return [
            cli.api_change.ApiSignalDetail(
                signal="API-like header change detected in include/widget.hpp",
                file_path="include/widget.hpp",
                new_lines=(5,),
            )
        ]

    def fake_calculate_risk(
        changed_files,
        diff_stats,
        cmake_signals,
        api_signals,
        *,
        execution_result,
        policy,
        cmake_signal_details=None,
        api_signal_details=None,
        file_changes=None,
    ):
        calls.append(("risk", changed_files, diff_stats, cmake_signals, api_signals, execution_result, policy))
        return risk_result

    def fake_print_report(changed_files, risk, diff_stats, cmake_signals, api_signals):
        calls.append(("report", changed_files, risk, diff_stats, cmake_signals, api_signals))

    monkeypatch.setattr(cli.git_diff, "get_file_changes", fake_get_file_changes)
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", fake_get_diff_numstat)
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", fake_get_diff_patch)
    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: None)
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", fake_parse_numstat)
    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", fake_analyze_cmake_change_details)
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", fake_analyze_api_change_details)
    monkeypatch.setattr(cli.risk, "calculate_risk", fake_calculate_risk)
    monkeypatch.setattr(cli.report, "print_report", fake_print_report)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main"])

    assert exit_code == 0
    assert calls == [
        ("changed_files", ".", "main"),
        ("numstat", ".", "main"),
        ("patch", ".", "main"),
        ("parse_numstat", "10\t2\tsrc/widget.cpp\n"),
        ("cmake", "patch text"),
        ("api", "patch text"),
        (
            "risk",
            ["src/widget.cpp"],
            stats,
            ["Link dependencies changed"],
            ["API-like header change detected in include/widget.hpp"],
            None,
            RiskPolicy(),
        ),
        (
            "report",
            ["src/widget.cpp"],
            risk_result,
            stats,
            ["Link dependencies changed"],
            ["API-like header change detected in include/widget.hpp"],
        ),
    ]


def test_analyze_format_text_calls_report(monkeypatch):
    calls = []
    risk_result = RiskResult(score=30, level="LOW", reasons=["reason"])
    stats = DiffStats(
        files_changed=1,
        lines_added=10,
        lines_deleted=2,
        total_churn=12,
    )

    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base: [git_diff.FileChange("M", "src/widget.cpp")],
    )
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base: "10\t2\tsrc/widget.cpp\n")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base: "")
    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: None)
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda numstat_text: stats)
    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", lambda patch_text: [])
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda patch_text: [])
    monkeypatch.setattr(
        cli.risk,
        "calculate_risk",
        lambda changed_files, diff_stats, cmake_signals, api_signals, *, execution_result, policy, **kwargs: risk_result,
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda changed_files, risk, diff_stats, cmake_signals, api_signals: calls.append(
            ("report", changed_files, risk, diff_stats, cmake_signals, api_signals)
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "text"])

    assert exit_code == 0
    assert calls == [("report", ["src/widget.cpp"], risk_result, stats, [], [])]


def test_analyze_format_json_prints_valid_json(monkeypatch, capsys):
    risk_result = RiskResult(
        score=65,
        level="MEDIUM",
        reasons=["Source implementation files changed"],
    )
    stats = DiffStats(
        files_changed=1,
        lines_added=120,
        lines_deleted=30,
        total_churn=150,
        binary_files_changed=0,
    )

    expected_metadata = git_diff.DiffMetadata(
        diff_mode="working-tree",
        base_ref="main",
        base_sha="1" * 40,
        head_ref=None,
        head_sha="2" * 40,
        merge_base_sha=None,
    )
    seen_metadata = []

    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base, *, metadata=None: (
            seen_metadata.append(metadata),
            [git_diff.FileChange("M", "src/foo.cpp")],
        )[1],
    )
    monkeypatch.setattr(
        cli.git_diff,
        "get_diff_numstat",
        lambda repo, base, *, metadata=None: (seen_metadata.append(metadata), "120\t30\tsrc/foo.cpp\n")[1],
    )
    monkeypatch.setattr(
        cli.git_diff,
        "get_diff_patch",
        lambda repo, base, *, metadata=None: (seen_metadata.append(metadata), "patch text")[1],
    )
    monkeypatch.setattr(
        cli.git_diff,
        "resolve_diff_metadata",
        lambda **kwargs: expected_metadata,
    )
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda numstat_text: stats)
    monkeypatch.setattr(
        cli.cmake_analysis,
        "analyze_cmake_change_details",
        lambda patch_text: [
            cli.cmake_analysis.CMakeSignalDetail(
                signal="Link dependencies changed",
                command="target_link_libraries",
                file_path="CMakeLists.txt",
            )
        ],
    )
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda patch_text: [])
    monkeypatch.setattr(
        cli.risk,
        "calculate_risk",
        lambda changed_files, diff_stats, cmake_signals, api_signals, *, execution_result, policy, **kwargs: risk_result,
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda changed_files, risk, diff_stats, cmake_signals, api_signals: pytest.fail(
            "text report should not be printed"
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "schema_version": "1.0",
        "score": 65,
        "uncapped_score": 65,
        "level": "MEDIUM",
        "recommendation": "careful_review",
        "changed_files": ["src/foo.cpp"],
        "diff_stats": {
            "files_changed": 1,
            "lines_added": 120,
            "lines_deleted": 30,
            "total_churn": 150,
            "binary_files_changed": 0,
        },
        "reasons": ["Source implementation files changed"],
        "evidence": [],
        "patch_signals": {
            "cmake": ["Link dependencies changed"],
            "api": [],
        },
        "execution": {
            "run": False,
        },
        "metadata": {
            "diff_mode": "working-tree",
            "base_ref": "main",
            "base_sha": "1" * 40,
            "head_ref": None,
            "head_sha": "2" * 40,
            "merge_base_sha": None,
            "config_source": {
                "kind": "default",
                "location": None,
                "commit_sha": None,
            },
        },
    }


def test_analyze_format_markdown_prints_markdown_report(monkeypatch, capsys):
    risk_result = RiskResult(
        score=65,
        level="MEDIUM",
        reasons=["Source implementation files changed"],
    )
    stats = DiffStats(
        files_changed=1,
        lines_added=120,
        lines_deleted=30,
        total_churn=150,
        binary_files_changed=0,
    )
    calls = []

    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base: [git_diff.FileChange("M", "src/foo.cpp")],
    )
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base: "120\t30\tsrc/foo.cpp\n")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base: "patch text")
    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: None)
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda numstat_text: stats)
    monkeypatch.setattr(
        cli.cmake_analysis,
        "analyze_cmake_change_details",
        lambda patch_text: [
            cli.cmake_analysis.CMakeSignalDetail(
                signal="Link dependencies changed",
                command="target_link_libraries",
                file_path="CMakeLists.txt",
            )
        ],
    )
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda patch_text: [])
    monkeypatch.setattr(
        cli.risk,
        "calculate_risk",
        lambda changed_files, diff_stats, cmake_signals, api_signals, *, execution_result, policy, **kwargs: risk_result,
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda changed_files, risk, diff_stats, cmake_signals, api_signals: pytest.fail(
            "text report should not be printed"
        ),
    )

    def fake_render_markdown_report(
        received_risk,
        changed_files,
        diff_stats,
        cmake_signals,
        api_signals,
        execution_result,
        received_recommendation,
    ):
        calls.append(
            (
                received_risk,
                changed_files,
                diff_stats,
                cmake_signals,
                api_signals,
                execution_result,
                received_recommendation,
            )
        )
        return "## PR Risk Report\n"

    monkeypatch.setattr(cli.markdown_report, "render_markdown_report", fake_render_markdown_report)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "markdown"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == "## PR Risk Report\n"
    assert captured.err == ""
    assert calls == [
        (
            risk_result,
            ["src/foo.cpp"],
            stats,
            ["Link dependencies changed"],
            [],
            None,
            "careful_review",
        )
    ]


def test_analyze_run_checks_format_markdown_uses_execution_result(monkeypatch, capsys):
    risk_result = RiskResult(65, "MEDIUM", ["Execution-aware reason"])
    stats = DiffStats(
        files_changed=1,
        lines_added=120,
        lines_deleted=30,
        total_churn=150,
        binary_files_changed=0,
    )
    execution_config = cli.config.ExecutionConfig(
        build_command="cmake --build build",
        test_command="ctest --test-dir build",
        timeout_seconds=10,
    )
    execution_result = cli.runner.ExecutionResult(
        build=_command_result("build", "cmake --build build", 0, False, 1.2),
        test=_command_result("test", "ctest --test-dir build", 0, False, 2.4),
    )
    calls = []

    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base: [git_diff.FileChange("M", "src/foo.cpp")],
    )
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base: "120\t30\tsrc/foo.cpp\n")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base: "patch text")
    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: None)
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda numstat_text: stats)
    monkeypatch.setattr(
        cli.cmake_analysis,
        "analyze_cmake_change_details",
        lambda patch_text: [
            cli.cmake_analysis.CMakeSignalDetail(
                signal="Link dependencies changed",
                command="target_link_libraries",
                file_path="CMakeLists.txt",
            )
        ],
    )
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda patch_text: [])

    def fake_parse_execution_config(config_data):
        calls.append(("_parse_execution_config", config_data))
        return execution_config

    def fake_run_execution_checks(repo_path, loaded_config):
        calls.append(("run_execution_checks", repo_path, loaded_config))
        return execution_result

    def fake_calculate_risk(
        changed_files,
        diff_stats,
        cmake_signals,
        api_signals,
        *,
        execution_result,
        policy,
        **kwargs,
    ):
        calls.append(("calculate_risk", changed_files, diff_stats, cmake_signals, api_signals, execution_result, policy))
        return risk_result

    def fake_render_markdown_report(
        received_risk,
        changed_files,
        diff_stats,
        cmake_signals,
        api_signals,
        received_execution_result,
        received_recommendation,
    ):
        calls.append(
            (
                "render_markdown_report",
                received_risk,
                changed_files,
                diff_stats,
                cmake_signals,
                api_signals,
                received_execution_result,
                received_recommendation,
            )
        )
        return "## PR Risk Report\n\nExecution-aware markdown\n"

    monkeypatch.setattr(cli.config, "_parse_execution_config", fake_parse_execution_config)
    monkeypatch.setattr(cli.runner, "run_execution_checks", fake_run_execution_checks)
    monkeypatch.setattr(cli.risk, "calculate_risk", fake_calculate_risk)
    monkeypatch.setattr(
        cli.markdown_report,
        "render_markdown_report",
        fake_render_markdown_report,
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda *args, **kwargs: pytest.fail("text report should not be printed"),
    )
    monkeypatch.setattr(cli.json, "dumps", lambda *args, **kwargs: pytest.fail("json output should not be used"))

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks", "--format", "markdown"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == "## PR Risk Report\n\nExecution-aware markdown\n"
    assert captured.err == ""
    assert calls == [
        ("_parse_execution_config", {}),
        ("run_execution_checks", Path("."), execution_config),
        (
            "calculate_risk",
            ["src/foo.cpp"],
            stats,
            ["Link dependencies changed"],
            [],
            execution_result,
            RiskPolicy(),
        ),
        (
            "render_markdown_report",
            risk_result,
            ["src/foo.cpp"],
            stats,
            ["Link dependencies changed"],
            [],
            execution_result,
            "careful_review",
        ),
    ]


def test_analyze_rejects_invalid_format(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(["analyze", "--format", "yaml"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "invalid choice: 'yaml'" in captured.err


def test_analyze_uses_default_repo_and_base(monkeypatch):
    seen = {}

    def fake_get_file_changes(repo, base):
        seen["repo"] = repo
        seen["base"] = base
        return []

    monkeypatch.setattr(cli.git_diff, "get_file_changes", fake_get_file_changes)
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base: "")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base: "")
    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: None)
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda numstat_text: DiffStats(0, 0, 0, 0))
    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", lambda patch_text: [])
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda patch_text: [])
    monkeypatch.setattr(
        cli.risk,
        "calculate_risk",
        lambda changed_files, diff_stats, cmake_signals, api_signals, *, execution_result, policy: RiskResult(0, "NONE", []),
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda changed_files, risk, diff_stats, cmake_signals, api_signals: None,
    )

    exit_code = cli.app(["analyze"])

    assert exit_code == 0
    assert seen == {"repo": ".", "base": "main"}


def test_analyze_returns_non_zero_for_expected_git_error(monkeypatch, capsys):
    def fake_resolve_diff_metadata(**kwargs):
        raise git_diff.GitDiffError("not a git repository")

    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", fake_resolve_diff_metadata)

    exit_code = cli.app(["analyze", "--repo", "missing", "--base", "main"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert captured.err == "error: not a git repository\n"


def test_analyze_without_run_checks_does_not_load_execution_config_or_run_commands(monkeypatch):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("config should not be loaded without --run-checks"),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: pytest.fail("checks should not run without --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main"])

    assert exit_code == 0


def test_analyze_run_checks_loads_config_and_runs_execution_checks(monkeypatch):
    calls = []
    risk_result = RiskResult(25, "LOW", ["reason"])
    execution_result = cli.runner.ExecutionResult(build=None, test=None)
    execution_config = cli.config.ExecutionConfig(
        build_command="cmake --build build",
        test_command="ctest --test-dir build",
        timeout_seconds=10,
    )
    _stub_analyze_pipeline(monkeypatch, risk_result)

    def fake_parse_execution_config(config_data):
        calls.append(("_parse_execution_config", config_data))
        return execution_config

    def fake_run_execution_checks(repo_path, loaded_config):
        calls.append(("run_execution_checks", repo_path, loaded_config))
        return execution_result

    def fake_print_report(changed_files, risk, diff_stats, cmake_signals, api_signals, received_execution_result):
        calls.append(("report", received_execution_result))

    monkeypatch.setattr(cli.config, "_parse_execution_config", fake_parse_execution_config)
    monkeypatch.setattr(cli.runner, "run_execution_checks", fake_run_execution_checks)
    monkeypatch.setattr(cli.report, "print_report", fake_print_report)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks"])

    assert exit_code == 0
    assert calls == [
        ("_parse_execution_config", {}),
        ("run_execution_checks", Path("."), execution_config),
        ("report", execution_result),
    ]


def test_analyze_run_checks_executor_local_override(monkeypatch):
    received = {}
    execution_config = cli.config.ExecutionConfig(
        build_command="build command",
        test_command=None,
        timeout_seconds=10,
        executor="docker",
        docker=cli.config.DockerConfig(image="example/image:latest", workdir="/repo"),
    )
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(cli.config, "_parse_execution_config", lambda config_data: execution_config)

    def fake_run_execution_checks(repo_path, loaded_config):
        received["config"] = loaded_config
        return cli.runner.ExecutionResult(build=None, test=None, executor=loaded_config.executor)

    monkeypatch.setattr(cli.runner, "run_execution_checks", fake_run_execution_checks)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks", "--executor", "local"])

    assert exit_code == 0
    assert execution_config.executor == "docker"
    assert received["config"] is not execution_config
    assert received["config"].executor == "local"
    assert received["config"].docker == execution_config.docker


def test_analyze_run_checks_executor_docker_override_preserves_docker_config(monkeypatch):
    received = {}
    docker_config = cli.config.DockerConfig(image="example/image:latest", workdir="/repo")
    execution_config = cli.config.ExecutionConfig(
        build_command="build command",
        test_command=None,
        timeout_seconds=10,
        executor="local",
        docker=docker_config,
    )
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(cli.config, "_parse_execution_config", lambda config_data: execution_config)

    def fake_run_execution_checks(repo_path, loaded_config):
        received["config"] = loaded_config
        return cli.runner.ExecutionResult(build=None, test=None, executor=loaded_config.executor)

    monkeypatch.setattr(cli.runner, "run_execution_checks", fake_run_execution_checks)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks", "--executor", "docker"])

    assert exit_code == 0
    assert received["config"].executor == "docker"
    assert received["config"].docker == docker_config


def test_analyze_run_checks_cli_override_beats_config_executor(monkeypatch):
    received = {}
    execution_config = cli.config.ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=10,
        executor="docker",
        docker=cli.config.DockerConfig(image="example/image:latest", workdir="/repo"),
    )
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(cli.config, "_parse_execution_config", lambda config_data: execution_config)

    def fake_run_execution_checks(repo_path, loaded_config):
        received["executor"] = loaded_config.executor
        return cli.runner.ExecutionResult(build=None, test=None, executor=loaded_config.executor)

    monkeypatch.setattr(cli.runner, "run_execution_checks", fake_run_execution_checks)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks", "--executor", "local"])

    assert exit_code == 0
    assert received["executor"] == "local"


def test_analyze_run_checks_executor_docker_without_config_errors_cleanly(monkeypatch, capsys):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command="build command",
            test_command=None,
            timeout_seconds=10,
            executor="local",
            docker=None,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: (_ for _ in ()).throw(
            ValueError("docker config is required when execution.executor is docker")
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks", "--executor", "docker"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert captured.err == "error: docker config is required when execution.executor is docker\n"


def test_analyze_rejects_invalid_executor(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(["analyze", "--executor", "podman"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "argument --executor: must be one of: local, docker" in captured.err


def test_analyze_run_checks_executor_local_with_no_config(monkeypatch, tmp_path):
    received = {}
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))

    def fake_run_execution_checks(repo_path, execution_config):
        received["config"] = execution_config
        return cli.runner.ExecutionResult(build=None, test=None, executor=execution_config.executor)

    monkeypatch.setattr(cli.runner, "run_execution_checks", fake_run_execution_checks)

    exit_code = cli.app(
        ["analyze", "--repo", str(tmp_path), "--base", "main", "--run-checks", "--executor", "local"]
    )

    assert exit_code == 0
    assert received["config"].executor == "local"
    assert received["config"].docker is None


def test_analyze_executor_without_run_checks_does_not_load_execution_config_or_run_commands(monkeypatch):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("config should not be loaded without --run-checks"),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: pytest.fail("checks should not run without --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--executor", "docker"])

    assert exit_code == 0


def test_analyze_run_checks_uses_config_executor_when_override_omitted(monkeypatch):
    received = {}
    execution_config = cli.config.ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=10,
        executor="docker",
        docker=cli.config.DockerConfig(image="example/image:latest", workdir="/repo"),
    )
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(cli.config, "_parse_execution_config", lambda config_data: execution_config)

    def fake_run_execution_checks(repo_path, loaded_config):
        received["config"] = loaded_config
        return cli.runner.ExecutionResult(build=None, test=None, executor=loaded_config.executor)

    monkeypatch.setattr(cli.runner, "run_execution_checks", fake_run_execution_checks)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks"])

    assert exit_code == 0
    assert received["config"] is execution_config
    assert received["config"].executor == "docker"


def test_analyze_run_checks_with_no_config_or_commands_does_not_crash(monkeypatch, tmp_path):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))

    exit_code = cli.app(["analyze", "--repo", str(tmp_path), "--base", "main", "--run-checks"])

    assert exit_code == 0


def test_analyze_format_json_without_run_checks_includes_execution_not_run(monkeypatch, capsys):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert captured.err == ""
    assert output["execution"] == {"run": False}
    assert "executor" not in output["execution"]


def test_analyze_format_json_without_run_checks_omits_executor_override(monkeypatch, capsys):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--executor", "docker"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert captured.err == ""
    assert output["execution"] == {"run": False}


def test_analyze_run_checks_json_no_commands_configured(monkeypatch, capsys):
    _stub_analyze_pipeline_inputs(monkeypatch)
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command=None,
            test_command=None,
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: cli.runner.ExecutionResult(build=None, test=None),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert output["score"] == 25
    assert output["level"] == "LOW"
    assert output["recommendation"] == "normal_review"
    assert output["reasons"] == [
        "Source implementation files changed",
        "Production code changed",
        "No test files changed",
    ]
    assert output["execution"] == {
        "run": True,
        "executor": "local",
        "build": {
            "configured": False,
        },
        "test": {
            "configured": False,
            "skipped": False,
            "skip_reason": None,
        },
    }


def test_analyze_run_checks_json_build_passes(monkeypatch, capsys):
    _stub_json_execution(
        monkeypatch,
        build_command="cmake --build build",
        test_command=None,
        execution_result=cli.runner.ExecutionResult(
            build=_command_result("build", "cmake --build build", 0, False, 12.4),
            test=None,
            executor="docker",
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert output["execution"]["executor"] == "docker"
    assert output["execution"]["build"] == {
        "configured": True,
        "command": "cmake --build build",
        "exit_code": 0,
        "timed_out": False,
        "duration_seconds": 12.4,
    }


def test_analyze_run_checks_failed_build_changes_json_risk(monkeypatch, capsys):
    _stub_analyze_pipeline_inputs(monkeypatch)
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command="build command",
            test_command="test command",
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: cli.runner.ExecutionResult(
            build=cli.runner.CommandResult(
                name="build",
                command="build command",
                exit_code=1,
                stdout="build stdout",
                stderr="build stderr",
                timed_out=False,
                duration_seconds=0.1,
            ),
            test=None,
            test_skipped=True,
            test_skip_reason="Build failed",
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert captured.err == ""
    assert output["score"] == 55
    assert output["level"] == "MEDIUM"
    assert output["recommendation"] == "do_not_merge_until_build_passes"
    assert "Build failed" in output["reasons"]
    assert output["execution"]["build"]["exit_code"] == 1
    assert output["execution"]["test"] == {
        "configured": True,
        "command": "test command",
        "exit_code": None,
        "timed_out": False,
        "duration_seconds": None,
        "skipped": True,
        "skip_reason": "Build failed",
    }


def test_analyze_run_checks_json_build_timeout_skips_test(monkeypatch, capsys):
    _stub_analyze_pipeline_inputs(monkeypatch)
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command="build command",
            test_command="test command",
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: cli.runner.ExecutionResult(
            build=_command_result("build", "build command", None, True, 10.0),
            test=None,
            test_skipped=True,
            test_skip_reason="Build timed out",
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert output["score"] == 45
    assert output["level"] == "MEDIUM"
    assert output["recommendation"] == "investigate_execution_timeout"
    assert "Build command timed out" in output["reasons"]
    assert output["execution"]["build"] == {
        "configured": True,
        "command": "build command",
        "exit_code": None,
        "timed_out": True,
        "duration_seconds": 10.0,
    }
    assert output["execution"]["test"] == {
        "configured": True,
        "command": "test command",
        "exit_code": None,
        "timed_out": False,
        "duration_seconds": None,
        "skipped": True,
        "skip_reason": "Build timed out",
    }


def test_analyze_run_checks_json_test_fails(monkeypatch, capsys):
    _stub_analyze_pipeline_inputs(monkeypatch)
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command="build command",
            test_command="test command",
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: cli.runner.ExecutionResult(
            build=_command_result("build", "build command", 0, False, 1.2),
            test=_command_result("test", "test command", 8, False, 5.1),
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert output["score"] == 50
    assert output["level"] == "MEDIUM"
    assert output["recommendation"] == "do_not_merge_until_tests_pass"
    assert "Tests failed" in output["reasons"]
    assert output["execution"]["test"] == {
        "configured": True,
        "command": "test command",
        "exit_code": 8,
        "timed_out": False,
        "duration_seconds": 5.1,
        "skipped": False,
        "skip_reason": None,
    }


def test_analyze_run_checks_json_test_times_out(monkeypatch, capsys):
    _stub_analyze_pipeline_inputs(monkeypatch)
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command="build command",
            test_command="test command",
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: cli.runner.ExecutionResult(
            build=_command_result("build", "build command", 0, False, 1.2),
            test=_command_result("test", "test command", None, True, 10.0),
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert output["score"] == 45
    assert output["level"] == "MEDIUM"
    assert "Test command timed out" in output["reasons"]
    assert output["execution"]["test"] == {
        "configured": True,
        "command": "test command",
        "exit_code": None,
        "timed_out": True,
        "duration_seconds": 10.0,
        "skipped": False,
        "skip_reason": None,
    }


def test_analyze_run_checks_json_omits_stdout_and_stderr(monkeypatch, capsys):
    _stub_json_execution(
        monkeypatch,
        build_command="build command",
        test_command="test command",
        execution_result=cli.runner.ExecutionResult(
            build=cli.runner.CommandResult(
                name="build",
                command="build command",
                exit_code=0,
                stdout="build stdout",
                stderr="build stderr",
                timed_out=False,
                duration_seconds=1.2,
            ),
            test=cli.runner.CommandResult(
                name="test",
                command="test command",
                exit_code=0,
                stdout="test stdout",
                stderr="test stderr",
                timed_out=False,
                duration_seconds=5.1,
            ),
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    serialized = json.dumps(output)
    assert "stdout" not in serialized
    assert "stderr" not in serialized
    assert "stdout_preview" not in serialized
    assert "stderr_preview" not in serialized


def test_analyze_run_checks_json_does_not_pass_execution_to_text_report(monkeypatch, capsys):
    risk_result = RiskResult(42, "MEDIUM", ["Source implementation files changed"])
    _stub_analyze_pipeline(monkeypatch, risk_result)
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command="build command",
            test_command=None,
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: cli.runner.ExecutionResult(
            build=cli.runner.CommandResult(
                name="build",
                command="build command",
                exit_code=0,
                stdout="build stdout",
                stderr="build stderr",
                timed_out=False,
                duration_seconds=0.1,
            ),
            test=None,
        ),
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda *args, **kwargs: pytest.fail("text report should not be printed for json output"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json", "--run-checks"])

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert exit_code == 0
    assert captured.err == ""
    assert output["execution"]["build"]["exit_code"] == 0


def test_analyze_run_checks_failed_build_text_report_uses_execution_aware_risk(monkeypatch):
    calls = []
    _stub_analyze_pipeline_inputs(monkeypatch)
    execution_result = cli.runner.ExecutionResult(
        build=_command_result("build", "build command", 1, False, 0.1),
        test=None,
        test_skipped=True,
        test_skip_reason="Build failed",
    )
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command="build command",
            test_command="test command",
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: execution_result,
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda changed_files, risk, diff_stats, cmake_signals, api_signals, received_execution_result: calls.append(
            (risk, received_execution_result)
        ),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--run-checks"])

    assert exit_code == 0
    assert len(calls) == 1
    received_risk, received_execution_result = calls[0]
    assert received_risk.score == 55
    assert received_risk.level == "MEDIUM"
    assert "Build failed" in received_risk.reasons
    assert received_execution_result == execution_result


def test_analyze_rejects_invalid_fail_on(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(["analyze", "--ci", "--fail-on", "low"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "invalid choice: 'low'" in captured.err


def test_analyze_fail_on_without_ci_is_rejected_cleanly(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(["analyze", "--fail-on", "high"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "argument --fail-on: requires --ci" in captured.err


def test_analyze_ci_without_fail_on_or_config_defaults_to_never(monkeypatch, tmp_path):
    _stub_analyze_pipeline(monkeypatch, RiskResult(90, "HIGH", ["reason"]))

    exit_code = cli.app(["analyze", "--repo", str(tmp_path), "--base", "main", "--ci"])

    assert exit_code == 0


def test_analyze_ci_fail_on_never_does_not_load_execution_config_without_run_checks(monkeypatch):
    _stub_analyze_pipeline(monkeypatch, RiskResult(90, "HIGH", ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("config should not be loaded when --fail-on is provided without --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--ci", "--fail-on", "never"])

    assert exit_code == 0


def test_analyze_ci_uses_config_fail_on(monkeypatch):
    _stub_analyze_pipeline(monkeypatch, RiskResult(90, "HIGH", ["reason"]))
    calls = []

    def fake_parse_ci_fail_on(config_data):
        calls.append(("_parse_ci_fail_on", config_data))
        return "high"

    monkeypatch.setattr(cli.config, "_parse_ci_fail_on", fake_parse_ci_fail_on)
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("execution config should not be parsed without --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--ci"])

    assert exit_code == 1
    assert calls == [("_parse_ci_fail_on", {})]


def test_analyze_ci_fail_on_overrides_config_without_loading_execution_settings(monkeypatch):
    _stub_analyze_pipeline(monkeypatch, RiskResult(60, "MEDIUM", ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("config should not be loaded when --fail-on is provided without --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--ci", "--fail-on", "high"])

    assert exit_code == 0


@pytest.mark.parametrize(
    ("risk_level", "expected_exit_code"),
    [
        ("HIGH", 1),
        ("MEDIUM", 0),
        ("LOW", 0),
    ],
)
def test_analyze_ci_fail_on_high(monkeypatch, risk_level, expected_exit_code):
    _stub_analyze_pipeline(monkeypatch, RiskResult(80, risk_level, ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("config should not be loaded when --fail-on is provided without --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--ci", "--fail-on", "high"])

    assert exit_code == expected_exit_code


@pytest.mark.parametrize(
    ("risk_level", "expected_exit_code"),
    [
        ("HIGH", 1),
        ("MEDIUM", 1),
        ("LOW", 0),
    ],
)
def test_analyze_ci_fail_on_medium(monkeypatch, risk_level, expected_exit_code):
    _stub_analyze_pipeline(monkeypatch, RiskResult(65, risk_level, ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("config should not be loaded when --fail-on is provided without --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--ci", "--fail-on", "medium"])

    assert exit_code == expected_exit_code


def test_analyze_without_ci_ignores_configured_fail_on(monkeypatch):
    _stub_analyze_pipeline(monkeypatch, RiskResult(90, "HIGH", ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: pytest.fail("config should not be loaded without --ci or --run-checks"),
    )

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main"])

    assert exit_code == 0


@pytest.mark.parametrize("output_format", ["text", "json", "markdown"])
def test_analyze_ci_preserves_output_formats(monkeypatch, capsys, output_format):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(cli.config, "_parse_ci_fail_on", lambda config_data: "never")

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--ci", "--format", output_format])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    if output_format == "json":
        assert json.loads(captured.out)["level"] == "LOW"
    elif output_format == "markdown":
        assert "**Risk:** LOW" in captured.out


@pytest.mark.parametrize("output_format", ["text", "json", "markdown"])
def test_analyze_applies_policy_in_all_formats_without_running_checks(
    monkeypatch, tmp_path, capsys, output_format,
):
    _stub_analyze_pipeline_inputs(monkeypatch)
    (tmp_path / ".pr-risk.toml").write_text(
        '[commands]\nbuild = "unused"\n[execution]\ntimeout_seconds = "unused"\n'
        "[policy.weights]\nmissing_tests = 0\nsource_file = 20\n"
        "[policy.thresholds]\nmedium = 20\nhigh = 30\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli.runner, "run_execution_checks",
        lambda *args: pytest.fail("execution requires --run-checks"),
    )

    assert cli.app(["analyze", "--repo", str(tmp_path), "--format", output_format]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    if output_format == "json":
        payload = json.loads(captured.out)
        assert (payload["score"], payload["level"]) == (30, "HIGH")
        assert payload["execution"] == {"run": False}
    elif output_format == "markdown":
        assert "**Risk:** HIGH - 30/100" in captured.out
    else:
        assert "Risk score: 30/100\nRisk level: HIGH" in captured.out
    assert "No test files changed" in captured.out


@pytest.mark.parametrize("configured_gate, override, high, status, level", [
    ("high", None, 25, 1, "HIGH"),
    ("high", None, 35, 0, "MEDIUM"),
    ("high", "medium", 35, 1, "MEDIUM"),
    ("high", "never", 25, 0, "HIGH"),
    (None, None, 25, 0, "HIGH"),
])
def test_analyze_ci_gate_uses_policy_level_and_existing_precedence(
    monkeypatch, tmp_path, capsys, configured_gate, override, high, status, level,
):
    _stub_analyze_pipeline_inputs(monkeypatch)
    settings = f"[policy.thresholds]\nmedium = 20\nhigh = {high}\n"
    if configured_gate:
        settings += f'[ci]\nfail_on = "{configured_gate}"\n'
    (tmp_path / ".pr-risk.toml").write_text(settings, encoding="utf-8")
    monkeypatch.setattr(
        cli.runner, "run_execution_checks",
        lambda *args: pytest.fail("CI alone must not run checks"),
    )
    args = ["analyze", "--repo", str(tmp_path), "--format", "json", "--ci"]
    if override:
        args.extend(["--fail-on", override])

    assert cli.app(args) == status

    captured = capsys.readouterr()
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert (payload["score"], payload["level"]) == (25, level)
    assert payload["execution"] == {"run": False}


@pytest.mark.parametrize("flags", [[], ["--ci"], ["--ci", "--fail-on", "high"], ["--executor", "docker"]])
def test_analyze_ignores_inactive_docker_configuration(monkeypatch, tmp_path, capsys, flags):
    _stub_analyze_pipeline_inputs(monkeypatch)
    (tmp_path / ".pr-risk.toml").write_text(
        '[execution]\nexecutor = "docker"\n[policy.weights]\nmissing_tests = 0\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cli.runner, "run_execution_checks",
        lambda *args: pytest.fail("execution requires --run-checks"),
    )

    assert cli.app(["analyze", "--repo", str(tmp_path), "--format", "json", *flags]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert (payload["score"], payload["level"]) == (15, "LOW")
    assert payload["execution"] == {"run": False}


def test_analyze_uses_one_config_snapshot_for_policy_and_ci(monkeypatch, tmp_path, capsys):
    _stub_analyze_pipeline_inputs(monkeypatch)
    config_path = tmp_path / ".pr-risk.toml"
    versions = iter([
        b'[policy.thresholds]\nmedium = 10\nhigh = 20\n[ci]\nfail_on = "never"\n',
        b'[policy.thresholds]\nmedium = 50\nhigh = 70\n[ci]\nfail_on = "high"\n',
    ])
    original_open = Path.open
    config_reads = []

    def open_path(path, mode="r", *args, **kwargs):
        if path == config_path and mode == "rb":
            config_reads.append(path)
            return BytesIO(next(versions))
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_path)

    assert cli.app(["analyze", "--repo", str(tmp_path), "--format", "json", "--ci"]) == 0

    captured = capsys.readouterr()
    assert config_reads == [config_path]
    assert captured.err == ""
    assert json.loads(captured.out)["level"] == "HIGH"


@pytest.mark.parametrize("flags, contents, error", [
    ([], b"[policy.weights]\nmissing_tests = false", "policy.weights.missing_tests"),
    (["--ci", "--fail-on", "never"], b"[policy.thresholds]\nhigh = 40", "medium < high"),
    (["--run-checks"], b"[policy.limits]\nunknown = 20", "policy.limits.unknown"),
    ([], b"[policy.weights", "Invalid TOML"),
    ([], b"\xff", "Invalid TOML"),
    ([], b"[policy.weights]\ncmake = " + b"9" * 5000, "Invalid TOML"),
    ([], b"[policy.weights]\ncmake = " + b"[" * 750 + b"1" + b"]" * 750, "Invalid TOML"),
    (["--run-checks"], b"[commands]\nbuild = 5", "Command build must be a string"),
])
def test_analyze_reports_invalid_configuration_before_running_checks(
    monkeypatch, tmp_path, capsys, flags, contents, error,
):
    _stub_analyze_pipeline_inputs(monkeypatch)
    (tmp_path / ".pr-risk.toml").write_bytes(contents)
    monkeypatch.setattr(
        cli.runner, "run_execution_checks",
        lambda *args: pytest.fail("invalid configuration must not run checks"),
    )

    assert cli.app(["analyze", "--repo", str(tmp_path), *flags]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert error in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("failed, timed_out, penalty, reason, recommendation", [
    ("build", False, 7, "Build failed", "do_not_merge_until_build_passes"),
    ("test", False, 13, "Tests failed", "do_not_merge_until_tests_pass"),
    ("build", True, 17, "Build command timed out", "investigate_execution_timeout"),
    ("test", True, 21, "Test command timed out", "investigate_execution_timeout"),
])
def test_analyze_execution_penalties_use_policy(
    monkeypatch, tmp_path, capsys, failed, timed_out, penalty, reason, recommendation,
):
    _stub_analyze_pipeline_inputs(monkeypatch)
    (tmp_path / ".pr-risk.toml").write_text(
        '[commands]\nbuild = "fake build"\ntest = "fake test"\n'
        "[policy.weights]\nbuild_failure = 7\ntest_failure = 13\n"
        "build_timeout = 17\ntest_timeout = 21\n",
        encoding="utf-8",
    )
    commands_run = []

    def fake_run_command(name, command, cwd, timeout_seconds):
        commands_run.append(name)
        return cli.runner.CommandResult(
            name, command, int(name == failed), "private stdout", "private stderr",
            name == failed and timed_out, 0.1,
        )

    monkeypatch.setattr(cli.runner, "run_command", fake_run_command)

    assert cli.app(["analyze", "--repo", str(tmp_path), "--run-checks", "--format", "json"]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "private stdout" not in captured.out
    assert "private stderr" not in captured.out
    payload = json.loads(captured.out)
    assert payload["score"] == 25 + penalty
    assert payload["reasons"] == [
        "Source implementation files changed", "Production code changed", "No test files changed", reason,
    ]
    assert payload["recommendation"] == recommendation
    assert payload["execution"]["test"]["skipped"] == (failed == "build")
    assert commands_run == (["build"] if failed == "build" else ["build", "test"])


def _stub_json_execution(monkeypatch, build_command, test_command, execution_result):
    _stub_analyze_pipeline(monkeypatch, RiskResult(25, "LOW", ["reason"]))
    monkeypatch.setattr(
        cli.config,
        "_parse_execution_config",
        lambda config_data: cli.config.ExecutionConfig(
            build_command=build_command,
            test_command=test_command,
            timeout_seconds=10,
        ),
    )
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda repo_path, execution_config: execution_result,
    )


def _command_result(name, command, exit_code, timed_out, duration_seconds):
    return cli.runner.CommandResult(
        name=name,
        command=command,
        exit_code=exit_code,
        stdout=f"{name} stdout",
        stderr=f"{name} stderr",
        timed_out=timed_out,
        duration_seconds=duration_seconds,
    )


def _stub_analyze_pipeline(monkeypatch, risk_result):
    _stub_analyze_pipeline_inputs(monkeypatch)
    monkeypatch.setattr(
        cli.risk,
        "calculate_risk",
        lambda changed_files, diff_stats, cmake_signals, api_signals, *, execution_result, policy, **kwargs: risk_result,
    )
    monkeypatch.setattr(
        cli.report,
        "print_report",
        lambda changed_files, risk, diff_stats, cmake_signals, api_signals, execution_result=None: None,
    )


def _stub_analyze_pipeline_inputs(monkeypatch):
    stats = DiffStats(
        files_changed=1,
        lines_added=10,
        lines_deleted=2,
        total_churn=12,
    )
    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base: [git_diff.FileChange("M", "src/widget.cpp")],
    )
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base: "10\t2\tsrc/widget.cpp\n")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base: "patch text")
    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: None)
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda numstat_text: stats)
    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", lambda patch_text: [])
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda patch_text: [])


def test_analyze_rejects_head_without_merge_base_diff_mode(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(["analyze", "--head", "HEAD"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "argument --head: requires --diff-mode merge-base" in captured.err


def test_analyze_rejects_invalid_diff_mode(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(["analyze", "--diff-mode", "three-dot"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "invalid choice: 'three-dot'" in captured.err


@pytest.mark.parametrize("output_format", ["text", "json", "markdown"])
def test_analyze_merge_base_mode_end_to_end_records_commit_metadata(tmp_path, capsys, output_format):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "README.md").write_text("# base\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feature"], check=True, capture_output=True)
    (repo / "src").mkdir()
    (repo / "src" / "feature.cpp").write_text("int f() { return 1; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "feature"], check=True, capture_output=True)

    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    (repo / "CMakeLists.txt").write_text("add_library(core src/a.cpp)\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "main moves ahead"], check=True, capture_output=True)

    exit_code = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--head",
            "feature",
            "--diff-mode",
            "merge-base",
            "--format",
            output_format,
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    assert "CMakeLists.txt" not in captured.out
    assert "src/feature.cpp" in captured.out
    if output_format == "json":
        payload = json.loads(captured.out)
        assert payload["changed_files"] == ["src/feature.cpp"]
        assert payload["metadata"]["diff_mode"] == "merge-base"
        assert payload["metadata"]["base_ref"] == "main"
        assert payload["metadata"]["head_ref"] == "feature"
        assert len(payload["metadata"]["base_sha"]) == 40
        assert len(payload["metadata"]["head_sha"]) == 40
        assert len(payload["metadata"]["merge_base_sha"]) == 40
    elif output_format == "markdown":
        assert "### Analysis Metadata" in captured.out
        assert "- Diff mode: `merge-base`" in captured.out
        assert "- Merge base:" in captured.out
    else:
        assert "Analysis Metadata:" in captured.out
        assert "- Diff mode: merge-base" in captured.out
        assert "- Merge base:" in captured.out


def test_analyze_rejects_mutually_exclusive_config_and_config_ref(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(["analyze", "--config", "trusted.toml", "--config-ref", "main"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "argument --config-ref: not allowed with argument --config" in captured.err


def test_analyze_missing_explicit_config_fails_cleanly(monkeypatch, tmp_path, capsys):
    _stub_analyze_pipeline_inputs(monkeypatch)
    missing = tmp_path / "does-not-exist.toml"

    exit_code = cli.app(["analyze", "--repo", str(tmp_path), "--config", str(missing)])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert captured.err.startswith("error: Config file not found:")


def test_analyze_trusted_config_blocks_pr_policy_and_command_tampering(monkeypatch, tmp_path, capsys):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    trusted_toml = (
        '[commands]\nbuild = "trusted-build"\n'
        '[ci]\nfail_on = "high"\n'
        "[policy.weights]\nmissing_tests = 25\n"
        "[policy.thresholds]\nmedium = 20\nhigh = 35\n"
    )
    (repo / ".pr-risk.toml").write_text(trusted_toml, encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "trusted main"], check=True, capture_output=True)

    # PR branch tries to neutralize weights, raise thresholds, disable CI gate, and inject a command
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "pr-tamper"], check=True, capture_output=True)
    (repo / ".pr-risk.toml").write_text(
        '[commands]\nbuild = "malicious-cmd"\n'
        '[ci]\nfail_on = "never"\n'
        "[policy.weights]\nmissing_tests = 0\nsource_file = 0\n"
        "[policy.thresholds]\nmedium = 99\nhigh = 100\n",
        encoding="utf-8",
    )
    (repo / "src" / "app.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "pr weakens gate"], check=True, capture_output=True)

    executed_commands = []

    def fake_run_command(name, command, cwd, timeout_seconds):
        executed_commands.append((name, command))
        return cli.runner.CommandResult(name, command, 0, "", "", False, 0.1)

    monkeypatch.setattr(cli.runner, "run_command", fake_run_command)

    # 1. --config-ref main enforces trusted main policy & command
    exit_code = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--diff-mode",
            "merge-base",
            "--config-ref",
            "main",
            "--run-checks",
            "--ci",
            "--format",
            "json",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["level"] == "HIGH"
    assert payload["score"] >= 35
    assert executed_commands == [("build", "trusted-build")]
    assert payload["metadata"]["config_source"]["kind"] == "git-ref"
    assert payload["metadata"]["config_source"]["location"] == "main:.pr-risk.toml"
    assert len(payload["metadata"]["config_source"]["commit_sha"]) == 40

    # 2. External --config file outside checkout also blocks tampering
    external_cfg = tmp_path / "external-policy.toml"
    external_cfg.write_text(trusted_toml, encoding="utf-8")
    executed_commands.clear()

    exit_code2 = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--diff-mode",
            "merge-base",
            "--config",
            str(external_cfg),
            "--run-checks",
            "--ci",
            "--format",
            "json",
        ]
    )
    captured2 = capsys.readouterr()
    assert exit_code2 == 1
    assert captured2.err == ""
    payload2 = json.loads(captured2.out)
    assert payload2["level"] == "HIGH"
    assert executed_commands == [("build", "trusted-build")]
    assert payload2["metadata"]["config_source"] == {
        "kind": "file",
        "location": str(external_cfg),
        "commit_sha": None,
    }


def test_analyze_merge_base_run_checks_rejects_mismatched_head_and_dirty_checkout(
    monkeypatch, tmp_path, capsys
):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / ".pr-risk.toml").write_text('[commands]\nbuild = "echo build"\n', encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feature"], check=True, capture_output=True)
    (repo / "src" / "app.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "feature commit"], check=True, capture_output=True)

    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda *args, **kwargs: pytest.fail("checks must not run on mismatched or dirty checkout"),
    )

    # 1. Checked out on main while analyzing --head feature must be rejected
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    exit_code = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--head",
            "feature",
            "--diff-mode",
            "merge-base",
            "--run-checks",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "does not match analyzed head" in captured.err

    # 2. Checked out on feature with uncommitted tracked modifications must be rejected
    subprocess.run(["git", "-C", str(repo), "checkout", "feature"], check=True, capture_output=True)
    (repo / "src" / "app.cpp").write_text("int main() { return 999; }\n", encoding="utf-8")
    exit_code2 = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--diff-mode",
            "merge-base",
            "--run-checks",
        ]
    )
    captured2 = capsys.readouterr()
    assert exit_code2 == 1
    assert captured2.out == ""
    assert "uncommitted tracked changes" in captured2.err


def test_analyze_rename_public_header_to_docs_does_not_conceal_risk(tmp_path, capsys):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "include").mkdir()
    (repo / "include" / "api.hpp").write_text("class PublicApi;\nvoid run();\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add header"], check=True, capture_output=True)

    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "rename-hide"], check=True, capture_output=True)
    (repo / "docs").mkdir()
    subprocess.run(["git", "-C", str(repo), "mv", "include/api.hpp", "docs/api.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "rename header to docs"], check=True, capture_output=True)

    exit_code = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--diff-mode",
            "merge-base",
            "--format",
            "json",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["changed_files"] == ["include/api.hpp", "docs/api.md"]
    assert "Only documentation files changed" not in payload["reasons"]
    assert "Header/API files changed" in payload["reasons"]
    assert "Public API directory changed" in payload["reasons"]
    assert payload["score"] >= 40
    assert payload["level"] in {"MEDIUM", "HIGH"}


def test_analyze_resolves_commit_metadata_once_and_reuses_immutable_shas(monkeypatch, tmp_path, capsys):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / ".pr-risk.toml").write_text("[policy.weights]\ncmake = 25\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "a.cpp").write_text("int a() { return 1; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "base"], check=True, capture_output=True)

    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "topic"], check=True, capture_output=True)
    (repo / "src" / "a.cpp").write_text("int a() { return 2; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "topic"], check=True, capture_output=True)

    real_run = git_diff.subprocess.run
    recorded_cmds = []

    def spy_run(cmd, *args, **kwargs):
        recorded_cmds.append(cmd)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(git_diff.subprocess, "run", spy_run)

    exit_code = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--head",
            "topic",
            "--diff-mode",
            "merge-base",
            "--config-ref",
            "main",
            "--format",
            "json",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    payload = json.loads(captured.out)
    base_sha = payload["metadata"]["base_sha"]
    head_sha = payload["metadata"]["head_sha"]
    merge_base_sha = payload["metadata"]["merge_base_sha"]

    merge_base_calls = [cmd for cmd in recorded_cmds if "merge-base" in cmd]
    diff_calls = [cmd for cmd in recorded_cmds if "diff" in cmd]
    assert len(merge_base_calls) == 1
    assert len(diff_calls) == 3
    for diff_cmd in diff_calls:
        assert diff_cmd[-3:] == [merge_base_sha, head_sha, "--"]
    assert payload["metadata"]["config_source"]["commit_sha"] == base_sha


@pytest.mark.parametrize("output_format", ["json", "text", "markdown"])
def test_analyze_emits_structured_evidence_with_files_lines_and_points(tmp_path, capsys, output_format):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n", encoding="utf-8")
    (repo / "include").mkdir()
    (repo / "include" / "widget.hpp").write_text(
        "#pragma once\nvoid connect(int port);\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "api-change"], check=True, capture_output=True)
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.20)\ntarget_link_libraries(app PRIVATE core)\n",
        encoding="utf-8",
    )
    (repo / "include" / "widget.hpp").write_text(
        "#pragma once\nclass Widget;\nbool connect(int port);\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "update cmake and header"], check=True, capture_output=True)

    exit_code = cli.app(
        [
            "analyze",
            "--repo",
            str(repo),
            "--base",
            "main",
            "--diff-mode",
            "merge-base",
            "--format",
            output_format,
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""

    if output_format == "json":
        payload = json.loads(captured.out)
        evidence = payload["evidence"]
        assert payload["score"] == 100
        assert payload["uncapped_score"] == sum(item["points"] for item in evidence)
        assert payload["uncapped_score"] > 100
        assert all(item["points"] == 0 for item in evidence if item["kind"] == "observation")

        cmake_obs = [item for item in evidence if item["rule"] == "cmake_patch_signal"]
        assert len(cmake_obs) == 1
        assert cmake_obs[0]["file"] == "CMakeLists.txt"
        assert cmake_obs[0]["old_lines"] == []
        assert cmake_obs[0]["new_lines"] == [2]

        api_obs = [item for item in evidence if item["rule"] == "api_patch_signal"]
        assert len(api_obs) == 1
        assert api_obs[0]["file"] == "include/widget.hpp"
        assert api_obs[0]["old_lines"] == [2]
        assert api_obs[0]["new_lines"] == [2, 3]

        by_rule = {item["rule"]: item for item in evidence if item["kind"] == "scoring"}
        assert by_rule["cmake_patch_signals"]["points"] == 15
        assert by_rule["cmake_patch_signals"]["related_ids"] == [cmake_obs[0]["id"]]
        assert by_rule["sensitive_cmake_patch_signals"]["points"] == 20
        assert by_rule["sensitive_cmake_patch_signals"]["related_ids"] == [cmake_obs[0]["id"]]
        assert by_rule["api_patch_signals"]["points"] == 15
        assert by_rule["api_patch_signals"]["related_ids"] == [api_obs[0]["id"]]
    elif output_format == "markdown":
        assert "(uncapped:" in captured.out
        assert "### Evidence" in captured.out
        assert "`CMakeLists.txt (new:2)`" in captured.out
        assert "`include/widget.hpp (old:2, new:2,3)`" in captured.out
    else:
        assert "(uncapped:" in captured.out
        assert "Evidence:" in captured.out
        assert "[CMakeLists.txt (new:2)]" in captured.out
        assert "[include/widget.hpp (old:2, new:2,3)]" in captured.out


def test_analyze_parses_patch_once_per_analyzer(monkeypatch, tmp_path, capsys):
    real_cmake_details = cli.cmake_analysis.analyze_cmake_change_details
    real_api_details = cli.api_change.analyze_api_change_details
    real_cmake_iter = cli.cmake_analysis.iter_changed_lines
    real_api_iter = cli.api_change.iter_changed_lines
    _stub_analyze_pipeline_inputs(monkeypatch)
    cmake_patch_calls = 0
    api_patch_calls = 0

    def spy_cmake_iter(patch_text):
        nonlocal cmake_patch_calls
        cmake_patch_calls += 1
        return real_cmake_iter(patch_text)

    def spy_api_iter(patch_text):
        nonlocal api_patch_calls
        api_patch_calls += 1
        return real_api_iter(patch_text)

    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", real_cmake_details)
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", real_api_details)
    monkeypatch.setattr(cli.cmake_analysis, "iter_changed_lines", spy_cmake_iter)
    monkeypatch.setattr(cli.api_change, "iter_changed_lines", spy_api_iter)

    exit_code = cli.app(["analyze", "--repo", str(tmp_path), "--format", "json"])
    assert exit_code == 0
    assert cmake_patch_calls == 1
    assert api_patch_calls == 1


def _init_sample_cpp_pr_repo(tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "include").mkdir()
    (repo / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n", encoding="utf-8")
    (repo / "include" / "widget.hpp").write_text("void draw(int x);\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "base"], check=True, capture_output=True)

    # Introduce a high-risk CMake + public API header change on working tree.
    (repo / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.20)\nfind_package(OpenSSL REQUIRED)\n",
        encoding="utf-8",
    )
    (repo / "include" / "widget.hpp").write_text(
        "bool draw(int x, bool strict);\n",
        encoding="utf-8",
    )
    return repo


def _clear_llm_env(monkeypatch):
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


@pytest.mark.parametrize("fail_on", ["never", "medium", "high"])
def test_analyze_explain_never_changes_deterministic_result_or_ci_exit_code(
    monkeypatch, tmp_path, capsys, fail_on
):
    from pr_risk import llm_provider

    repo = _init_sample_cpp_pr_repo(tmp_path)
    _clear_llm_env(monkeypatch)
    base_args = [
        "analyze",
        "--repo",
        str(repo),
        "--base",
        "main",
        "--format",
        "json",
        "--ci",
        "--fail-on",
        fail_on,
    ]
    expected_exit = 0 if fail_on == "never" else 1

    # 1. Baseline: --explain OFF
    baseline_exit = cli.app(base_args)
    baseline_payload = json.loads(capsys.readouterr().out)
    assert baseline_exit == expected_exit
    assert baseline_payload["level"] == "HIGH"
    assert "explanation" not in baseline_payload
    evidence_id = baseline_payload["evidence"][0]["id"]

    # 2. --explain ON with missing credentials (graceful fallback)
    missing_key_exit = cli.app([*base_args, "--explain"])
    missing_key_payload = json.loads(capsys.readouterr().out)
    assert missing_key_exit == baseline_exit
    assert missing_key_payload["explanation"]["status"] == "unavailable"
    assert missing_key_payload["explanation"]["advisory"] is True
    assert missing_key_payload["explanation"]["error_type"] == "configuration"
    missing_key_deterministic = {k: v for k, v in missing_key_payload.items() if k != "explanation"}
    assert missing_key_deterministic == baseline_payload

    # 3. --explain ON with successful stubbed provider
    class StubProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            return llm_provider.ProviderResponse(
                content=json.dumps(
                    {
                        "executive_summary": "High risk due to CMake dependency and header changes.",
                        "reviewer_focus_areas": [
                            {"text": "Review CMake OpenSSL dependency.", "evidence_ids": [evidence_id]}
                        ],
                        "potential_regression_hypotheses": [
                            {"text": "Callers of draw() may need updates.", "evidence_ids": [evidence_id]}
                        ],
                        "suggested_tests": [
                            {"text": "Verify clean build with OpenSSL.", "evidence_ids": [evidence_id]}
                        ],
                        "referenced_evidence_ids": [evidence_id],
                    }
                ),
                provider="openai",
                model="gpt-4o-mini",
            )

    monkeypatch.setenv("PR_RISK_LLM_API_KEY", "sk-test-key-000000000000")
    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: StubProvider())

    ok_exit = cli.app([*base_args, "--explain"])
    ok_payload = json.loads(capsys.readouterr().out)
    assert ok_exit == baseline_exit
    assert ok_payload["explanation"]["status"] == "ok"
    assert ok_payload["explanation"]["advisory"] is True
    assert ok_payload["explanation"]["referenced_evidence_ids"] == [evidence_id]
    ok_deterministic = {k: v for k, v in ok_payload.items() if k != "explanation"}
    assert ok_deterministic == baseline_payload

    # 4. --explain ON with timeout failure
    class TimeoutProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            raise llm_provider.LLMTimeoutError("LLM provider request exceeded total deadline of 5s")

    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: TimeoutProvider())
    timeout_exit = cli.app([*base_args, "--explain"])
    timeout_payload = json.loads(capsys.readouterr().out)
    assert timeout_exit == baseline_exit
    assert timeout_payload["explanation"]["status"] == "unavailable"
    assert timeout_payload["explanation"]["error_type"] == "timeout"
    timeout_deterministic = {k: v for k, v in timeout_payload.items() if k != "explanation"}
    assert timeout_deterministic == baseline_payload

    # 5. --explain ON with invalid/ungrounded LLM output under the SAME CI policy
    class FabricatingProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            return llm_provider.ProviderResponse(
                content=json.dumps(
                    {
                        "executive_summary": "Fabricated.",
                        "reviewer_focus_areas": [
                            {"text": "Check phantom ID.", "evidence_ids": ["FAKE-999"]}
                        ],
                        "potential_regression_hypotheses": [],
                        "suggested_tests": [],
                        "referenced_evidence_ids": ["FAKE-999"],
                    }
                ),
                provider="openai",
                model="gpt-4o-mini",
            )

    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: FabricatingProvider())
    bad_resp_exit = cli.app([*base_args, "--explain"])
    bad_resp_payload = json.loads(capsys.readouterr().out)
    assert bad_resp_exit == baseline_exit
    assert bad_resp_payload["explanation"]["status"] == "unavailable"
    assert bad_resp_payload["explanation"]["error_type"] == "response"
    bad_resp_deterministic = {k: v for k, v in bad_resp_payload.items() if k != "explanation"}
    assert bad_resp_deterministic == baseline_payload

    # 6. --explain ON with unpaired Unicode surrogate in provider JSON
    class SurrogateProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            return llm_provider.ProviderResponse(
                content=(
                    '{"executive_summary":"Bad \\ud800 surrogate",'
                    '"reviewer_focus_areas":[],'
                    '"potential_regression_hypotheses":[],'
                    '"suggested_tests":[],'
                    '"referenced_evidence_ids":[]}'
                ),
                provider="openai",
                model="gpt-4o-mini",
            )

    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: SurrogateProvider())
    surrogate_exit = cli.app([*base_args, "--explain"])
    surrogate_out = capsys.readouterr().out
    surrogate_out.encode("utf-8")
    surrogate_payload = json.loads(surrogate_out)
    assert surrogate_exit == baseline_exit
    assert surrogate_payload["explanation"]["status"] == "unavailable"
    assert surrogate_payload["explanation"]["error_type"] == "response"
    surrogate_deterministic = {k: v for k, v in surrogate_payload.items() if k != "explanation"}
    assert surrogate_deterministic == baseline_payload


@pytest.mark.parametrize("output_format", ["text", "markdown"])
def test_analyze_explain_renders_success_and_fallback_in_text_and_markdown(
    monkeypatch, tmp_path, capsys, output_format
):
    from pr_risk import llm_provider

    repo = _init_sample_cpp_pr_repo(tmp_path)
    _clear_llm_env(monkeypatch)

    # Off by default -> no advisory section
    assert cli.app(["analyze", "--repo", str(repo), "--base", "main", "--format", output_format]) == 0
    off_out = capsys.readouterr().out
    assert "AI Evidence Summary (Advisory)" not in off_out

    # Graceful fallback on missing key -> exit 0, advisory unavailable notice printed
    assert (
        cli.app(["analyze", "--repo", str(repo), "--base", "main", "--format", output_format, "--explain"])
        == 0
    )
    fallback_out = capsys.readouterr().out
    assert "AI Evidence Summary (Advisory)" in fallback_out
    assert "unavailable" in fallback_out
    assert "Missing LLM API key" in fallback_out

    # Successful provider -> advisory summary rendered with hypothesis framing
    # Grab a valid evidence ID from deterministic JSON first
    assert cli.app(["analyze", "--repo", str(repo), "--base", "main", "--format", "json"]) == 0
    evidence_id = json.loads(capsys.readouterr().out)["evidence"][0]["id"]

    class StubProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            return llm_provider.ProviderResponse(
                content=json.dumps(
                    {
                        "executive_summary": "Advisory overview grounded in deterministic evidence.",
                        "reviewer_focus_areas": [
                            {"text": "Check public header signature.", "evidence_ids": [evidence_id]}
                        ],
                        "potential_regression_hypotheses": [
                            {"text": "Existing callers might break on extra parameter.", "evidence_ids": [evidence_id]}
                        ],
                        "suggested_tests": [
                            {"text": "Run downstream consumer build.", "evidence_ids": [evidence_id]}
                        ],
                        "referenced_evidence_ids": [evidence_id],
                    }
                ),
                provider="openai",
                model="gpt-4o-mini",
            )

    monkeypatch.setenv("PR_RISK_LLM_API_KEY", "sk-test-key-000000000000")
    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: StubProvider())

    assert (
        cli.app(["analyze", "--repo", str(repo), "--base", "main", "--format", output_format, "--explain"])
        == 0
    )
    ok_out = capsys.readouterr().out
    assert "AI Evidence Summary (Advisory)" in ok_out
    assert "Advisory overview grounded in deterministic evidence." in ok_out
    assert "Hypothesis" in ok_out
    assert evidence_id in ok_out

    # Malformed provider string with unpaired Unicode surrogate degrades cleanly without UnicodeEncodeError
    class SurrogateProvider:
        name = "openai"
        model = "gpt-4o-mini"

        def complete(self, request):
            return llm_provider.ProviderResponse(
                content=(
                    '{"executive_summary":"Bad \\ud800 surrogate",'
                    '"reviewer_focus_areas":[],'
                    '"potential_regression_hypotheses":[],'
                    '"suggested_tests":[],'
                    '"referenced_evidence_ids":[]}'
                ),
                provider="openai",
                model="gpt-4o-mini",
            )

    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: SurrogateProvider())
    assert (
        cli.app(["analyze", "--repo", str(repo), "--base", "main", "--format", output_format, "--explain"])
        == 0
    )
    surrogate_out = capsys.readouterr().out
    surrogate_out.encode("utf-8")
    assert "AI Evidence Summary (Advisory)" in surrogate_out
    assert "unavailable" in surrogate_out
    assert "invalid Unicode" in surrogate_out


def test_analyze_json_guarantees_rfc8259_utf8_and_preserves_legitimate_unusual_paths(
    monkeypatch, capsys
):
    legitimate_unusual = [
        'src/my "quoted" \'file\' (copy).cpp',
        "src/pipe|backtick`bracket[1]<tag>.cpp",
        "src/über_résumé_日本語.cpp",
    ]
    surrogate_file = "src/bad_\ud800_surrogate_\udfff.cpp"
    all_files = [*legitimate_unusual, surrogate_file]
    risk_result = RiskResult(
        score=45,
        uncapped_score=45,
        level="MEDIUM",
        reasons=["Source implementation files changed"],
        evidence=[
            cli.risk.EvidenceItem(
                id="SRC-001",
                rule="source_files_changed",
                category="source",
                file=surrogate_file,
                old_file=None,
                old_lines=(),
                new_lines=(),
                observation=f"Source files changed ({surrogate_file})",
                points=20,
                confidence="deterministic",
            )
        ],
    )
    stats = DiffStats(files_changed=len(all_files), lines_added=20, lines_deleted=5, total_churn=25)
    metadata = git_diff.DiffMetadata(
        diff_mode="working-tree",
        base_ref="origin/main_\ud800",
        base_sha="a" * 40,
        head_ref=None,
        head_sha="b" * 40,
        merge_base_sha=None,
    )

    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: metadata)
    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base, *, metadata=None: [git_diff.FileChange("M", path) for path in all_files],
    )
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base, *, metadata=None: "")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base, *, metadata=None: "")
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda _text: stats)
    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", lambda _text: [])
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda _text: [])
    monkeypatch.setattr(cli.risk, "calculate_risk", lambda *args, **kwargs: risk_result)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "json"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    captured.out.encode("utf-8")
    # Strict RFC 8259: no unpaired UTF-16 surrogate escapes in raw JSON output
    assert "\\ud800" not in captured.out.lower()
    assert "\\udfff" not in captured.out.lower()

    payload = json.loads(captured.out)
    # Legitimate ASCII & UTF-8 paths remain unmangled in machine-readable JSON
    assert payload["changed_files"][:3] == legitimate_unusual
    # Unpaired surrogates are safely replaced without leaking UTF-16 surrogates
    assert payload["changed_files"][3] == "src/bad_?_surrogate_?.cpp"
    assert payload["evidence"][0]["file"] == "src/bad_?_surrogate_?.cpp"
    assert payload["metadata"]["base_ref"] == "origin/main_?"


@pytest.mark.parametrize("output_format", ["text", "markdown", "json"])
def test_analyze_hostile_files_and_malformed_provider_metadata_preserve_determinism_and_ci_exit(
    monkeypatch, tmp_path, capsys, output_format
):
    from markdown_it import MarkdownIt
    from pr_risk import llm_provider

    hostile_files = [
        "include/[evil](https://evil.com)<script>alert(1)</script>\x1b[31m\u202e.hpp",
        "src/a`b`|c\n## Fake [bold red]PWN[/bold red]\ud800.cpp",
        "src/über_日本語.cpp",
    ]
    stats = DiffStats(files_changed=3, lines_added=40, lines_deleted=5, total_churn=45)
    metadata = git_diff.DiffMetadata(
        diff_mode="merge-base",
        base_ref="origin/main`[evil](https://evil.com)`\x1b[31m",
        base_sha="a" * 40,
        head_ref="feat/[red]bad[/red]\u202e\ud800",
        head_sha="b" * 40,
        merge_base_sha="c" * 40,
    )
    real_risk = cli.risk.calculate_risk(hostile_files, stats, [], [])

    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: metadata)
    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base, *, metadata=None: [git_diff.FileChange("M", path) for path in hostile_files],
    )
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base, *, metadata=None: "")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base, *, metadata=None: "")
    monkeypatch.setattr(cli.diff_stats, "parse_numstat", lambda _text: stats)
    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", lambda _text: [])
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda _text: [])
    monkeypatch.setattr(cli.risk, "calculate_risk", lambda *args, **kwargs: real_risk)
    _clear_llm_env(monkeypatch)

    class HostileUnavailableProvider:
        name = "openai`[evil](https://evil.com)`\x1b[31m\ud800"
        model = "gpt-4o[bold red]M[/bold red]\u202e\udfff"

        def complete(self, request):
            raise llm_provider.LLMProviderError(
                "Upstream failed [click](https://evil.com) <script>1</script>\x9b31m\u202e\ud800"
            )

    monkeypatch.setenv("PR_RISK_LLM_API_KEY", "sk-test-key-000000000000")
    monkeypatch.setattr("pr_risk.llm_summary.create_provider", lambda _cfg: HostileUnavailableProvider())

    base_args = [
        "analyze",
        "--repo",
        str(tmp_path),
        "--base",
        "main",
        "--diff-mode",
        "merge-base",
        "--format",
        output_format,
        "--ci",
        "--fail-on",
        "medium",
    ]
    baseline_exit = cli.app(base_args)
    baseline_out = capsys.readouterr().out
    explain_exit = cli.app([*base_args, "--explain"])
    explain_out = capsys.readouterr().out

    assert explain_exit == baseline_exit == 1
    baseline_out.encode("utf-8")
    explain_out.encode("utf-8")

    if output_format == "json":
        base_payload = json.loads(baseline_out)
        exp_payload = json.loads(explain_out)
        assert "\\ud800" not in explain_out.lower()
        assert "\\udfff" not in explain_out.lower()
        assert exp_payload["explanation"]["status"] == "unavailable"
        assert {k: v for k, v in exp_payload.items() if k != "explanation"} == base_payload
    elif output_format == "markdown":
        md = MarkdownIt("gfm-like", {"html": True, "linkify": True})
        rendered = md.render(explain_out)
        assert "<a " not in rendered
        assert "<script" not in rendered
        assert "\x1b" not in explain_out
        assert "\x9b" not in explain_out
        assert "\u202e" not in explain_out
    else:
        assert "\x1b" not in explain_out
        assert "\x9b" not in explain_out
        assert "\u202e" not in explain_out
        assert "[bold red]PWN[/bold red]" in explain_out
        assert "[bold red]M[/bold red]" in explain_out


def test_analyze_markdown_handles_narrow_non_utf8_stdout_without_crashing(monkeypatch):
    import io

    raw_buffer = io.BytesIO()
    cp1252_stream = io.TextIOWrapper(raw_buffer, encoding="cp1252", errors="strict")

    monkeypatch.setattr(cli.git_diff, "resolve_diff_metadata", lambda **kwargs: None)
    monkeypatch.setattr(
        cli.git_diff,
        "get_file_changes",
        lambda repo, base, *, metadata=None: [git_diff.FileChange("M", "src/über_日本語.cpp")],
    )
    monkeypatch.setattr(cli.git_diff, "get_diff_numstat", lambda repo, base, *, metadata=None: "")
    monkeypatch.setattr(cli.git_diff, "get_diff_patch", lambda repo, base, *, metadata=None: "")
    monkeypatch.setattr(
        cli.diff_stats,
        "parse_numstat",
        lambda _text: DiffStats(files_changed=1, lines_added=2, lines_deleted=0, total_churn=2),
    )
    monkeypatch.setattr(cli.cmake_analysis, "analyze_cmake_change_details", lambda _text: [])
    monkeypatch.setattr(cli.api_change, "analyze_api_change_details", lambda _text: [])
    monkeypatch.setattr(cli.sys, "stdout", cp1252_stream)

    exit_code = cli.app(["analyze", "--repo", ".", "--base", "main", "--format", "markdown"])
    cp1252_stream.flush()

    assert exit_code == 0
    decoded = raw_buffer.getvalue().decode("cp1252")
    assert "## PR Risk Report" in decoded
    assert r"- src/über\_???.cpp" in decoded


def test_analyze_end_to_end_rename_cpp_and_delete_test_and_deleted_cmake_header(tmp_path, capsys):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "include").mkdir()
    (repo / "src" / "old.cpp").write_text("int a() { return 1; }\nint b() { return 2; }\n", encoding="utf-8")
    (repo / "tests" / "test_old.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    (repo / "CMakeLists.txt").write_text("add_library(core src/old.cpp)\n", encoding="utf-8")
    (repo / "include" / "api.hpp").write_text("class Api;\nvoid run();\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    # Branch 1: pure .cpp rename should count 1 source file (+5), not 2 (+10)
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "rename-only"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "mv", "src/old.cpp", "src/new.cpp"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "rename cpp"], check=True, capture_output=True)

    assert cli.app(["analyze", "--repo", str(repo), "--base", "main", "--diff-mode", "merge-base", "--format", "json"]) == 0
    rename_payload = json.loads(capsys.readouterr().out)
    assert rename_payload["diff_stats"]["files_changed"] == 1
    assert rename_payload["changed_files"] == ["src/old.cpp", "src/new.cpp"]
    src_items = [e for e in rename_payload["evidence"] if e["rule"] == "source_files_changed"]
    assert len(src_items) == 1
    assert src_items[0]["points"] == 5
    assert src_items[0]["file"] == "src/new.cpp"
    assert src_items[0]["old_file"] == "src/old.cpp"
    assert rename_payload["uncapped_score"] == sum(e["points"] for e in rename_payload["evidence"])

    # Branch 2: edit src/old.cpp + delete tests/test_old.cpp must NOT waive missing_tests
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "delete-test"], check=True, capture_output=True)
    (repo / "src" / "old.cpp").write_text("int a() { return 9; }\nint b() { return 2; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "rm", "tests/test_old.cpp"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "delete test"], check=True, capture_output=True)

    assert cli.app(["analyze", "--repo", str(repo), "--base", "main", "--diff-mode", "merge-base", "--format", "json"]) == 0
    del_test_payload = json.loads(capsys.readouterr().out)
    assert "No test files changed" in del_test_payload["reasons"]
    assert any(e["rule"] == "missing_tests" and e["points"] == 10 for e in del_test_payload["evidence"])
    assert del_test_payload["uncapped_score"] == sum(e["points"] for e in del_test_payload["evidence"])

    # Branch 3: deleted CMakeLists.txt and include/api.hpp emit removed-line patch signals
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "delete-cmake-header"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "rm", "CMakeLists.txt", "include/api.hpp"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "delete cmake and header"], check=True, capture_output=True)

    assert cli.app(["analyze", "--repo", str(repo), "--base", "main", "--diff-mode", "merge-base", "--format", "json"]) == 0
    del_ch_payload = json.loads(capsys.readouterr().out)
    assert del_ch_payload["patch_signals"]["cmake"] == ["Library target changed"]
    assert del_ch_payload["patch_signals"]["api"] == ["API-like header change detected in include/api.hpp"]
    assert del_ch_payload["uncapped_score"] == sum(e["points"] for e in del_ch_payload["evidence"])


def test_analyze_end_to_end_docs_cmake_and_docs_execution_failure_and_copy_record(
    monkeypatch, tmp_path, capsys
):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
        ["config", "diff.renames", "copies"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "docs").mkdir()
    (repo / "include").mkdir()
    (repo / "README.md").write_text("# base\n", encoding="utf-8")
    (repo / ".pr-risk.toml").write_text('[commands]\nbuild = "fake-build"\n', encoding="utf-8")
    lines = "\n".join(f"int fn_{i}(int x);" for i in range(20)) + "\n"
    (repo / "include" / "api.hpp").write_text(lines, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    # 1. Docs-only + failed build applies execution penalty & emits EXEC-001
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "docs-fail"], check=True, capture_output=True)
    (repo / "README.md").write_text("# updated\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "docs update"], check=True, capture_output=True)

    monkeypatch.setattr(
        cli.runner,
        "run_command",
        lambda name, command, cwd, timeout_seconds: cli.runner.CommandResult(
            name, command, 1, "secret", "secret", False, 0.1
        ),
    )
    assert (
        cli.app(
            [
                "analyze",
                "--repo",
                str(repo),
                "--base",
                "main",
                "--diff-mode",
                "merge-base",
                "--run-checks",
                "--format",
                "json",
            ]
        )
        == 0
    )
    docs_fail_payload = json.loads(capsys.readouterr().out)
    assert docs_fail_payload["score"] == 30
    assert docs_fail_payload["uncapped_score"] == 30
    assert docs_fail_payload["level"] == "LOW"
    assert docs_fail_payload["recommendation"] == "do_not_merge_until_build_passes"
    assert docs_fail_payload["reasons"] == ["Only documentation files changed", "Build failed"]
    assert len(docs_fail_payload["evidence"]) == 1
    assert docs_fail_payload["evidence"][0]["id"] == "EXEC-001"

    # 2. docs/CMakeLists.txt is NOT suppressed as docs-only
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "docs-cmake"], check=True, capture_output=True)
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "CMakeLists.txt").write_text("add_executable(doc_demo main.cpp)\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add docs cmake"], check=True, capture_output=True)

    assert cli.app(["analyze", "--repo", str(repo), "--base", "main", "--diff-mode", "merge-base", "--format", "json"]) == 0
    docs_cmake_payload = json.loads(capsys.readouterr().out)
    assert "Only documentation files changed" not in docs_cmake_payload["reasons"]
    assert "Build system files changed" in docs_cmake_payload["reasons"]
    assert docs_cmake_payload["patch_signals"]["cmake"] == ["Executable target changed"]
    assert docs_cmake_payload["uncapped_score"] == sum(e["points"] for e in docs_cmake_payload["evidence"])

    # 3. Copy record C* from header to docs/snippet.txt does not emit spurious API signal
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "copy-header"], check=True, capture_output=True)
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "include" / "api.hpp").write_text(lines + "// comment\n", encoding="utf-8")
    (repo / "docs" / "snippet.txt").write_text(lines + "int extra_fn(int y);\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "copy header to docs"], check=True, capture_output=True)

    assert cli.app(["analyze", "--repo", str(repo), "--base", "main", "--diff-mode", "merge-base", "--format", "json"]) == 0
    copy_payload = json.loads(capsys.readouterr().out)
    assert copy_payload["patch_signals"]["api"] == []
    assert copy_payload["uncapped_score"] == sum(e["points"] for e in copy_payload["evidence"])


def test_analyze_ci_without_run_checks_validates_ci_section_and_supports_config_sources(
    monkeypatch, tmp_path, capsys
):
    _stub_analyze_pipeline(monkeypatch, RiskResult(55, "MEDIUM", ["reason"]))

    # Invalid [ci].fail_on still fails cleanly under --ci without --fail-on
    (tmp_path / ".pr-risk.toml").write_text(
        '[execution]\nexecutor = "docker"\n[ci]\nfail_on = "invalid"\n',
        encoding="utf-8",
    )
    exit_code = cli.app(["analyze", "--repo", str(tmp_path), "--base", "main", "--ci"])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "ci.fail_on must be one of: never, medium, high" in captured.err

    # --config with valid [ci].fail_on and inactive broken execution config applies CI threshold
    trusted_cfg = tmp_path / "trusted.toml"
    trusted_cfg.write_text(
        '[execution]\nexecutor = "docker"\ntimeout_seconds = "bad"\n[ci]\nfail_on = "medium"\n',
        encoding="utf-8",
    )
    exit_code2 = cli.app(
        [
            "analyze",
            "--repo",
            str(tmp_path),
            "--base",
            "main",
            "--config",
            str(trusted_cfg),
            "--ci",
            "--format",
            "json",
        ]
    )
    captured2 = capsys.readouterr()
    assert exit_code2 == 1
    assert captured2.err == ""
    payload = json.loads(captured2.out)
    assert payload["level"] == "MEDIUM"
    assert payload["execution"] == {"run": False}


@pytest.mark.parametrize(
    "argv",
    [
        ["init", "--help"],
        ["config", "--help"],
        ["config", "validate", "--help"],
        ["doctor", "--help"],
    ],
)
def test_ergonomics_subcommands_provide_help(argv, capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(argv)

    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "usage:" in captured.out


def test_config_without_subcommand_prints_help_and_exits_1(capsys):
    exit_code = cli.app(["config"])

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "validate" in captured.out


def test_cli_init_and_config_validate_round_trip(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda *args, **kwargs: pytest.fail("init/config validate must never execute checks"),
    )
    (tmp_path / "CMakePresets.json").write_text(
        json.dumps(
            {
                "version": 6,
                "buildPresets": [{"name": "ci-build"}],
                "testPresets": [{"name": "ci-test"}],
            }
        ),
        encoding="utf-8",
    )

    exit_code = cli.app(["init", "--repo", str(tmp_path)])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Created" in captured.out
    assert "ci-build" in captured.out
    assert captured.err == ""

    # Second init without --force fails with exit 1
    refused = cli.app(["init", "--repo", str(tmp_path)])
    assert refused == 1
    refused_captured = capsys.readouterr()
    assert "already exists" in refused_captured.err

    # --force overwrites cleanly
    forced = cli.app(["init", "--repo", str(tmp_path), "--force"])
    assert forced == 0
    assert "Overwrote" in capsys.readouterr().out

    # Generated file validates cleanly
    validated = cli.app(["config", "validate", "--repo", str(tmp_path)])
    assert validated == 0
    val_out = capsys.readouterr().out
    assert "Config OK" in val_out
    assert "Executor: local" in val_out
    assert "CI fail_on: never" in val_out


def test_cli_init_warns_on_malformed_presets_and_still_succeeds(tmp_path, capsys):
    (tmp_path / "CMakePresets.json").write_text("{broken json", encoding="utf-8")

    exit_code = cli.app(["init", "--repo", str(tmp_path)])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Created" in captured.out
    assert "warning:" in captured.err
    assert "CMakePresets.json" in captured.err


def test_cli_config_validate_errors_and_mutually_exclusive_flags(tmp_path, capsys):
    # Missing .pr-risk.toml -> exit 1
    missing_exit = cli.app(["config", "validate", "--repo", str(tmp_path)])
    assert missing_exit == 1
    assert "Config INVALID" in capsys.readouterr().err

    # Both --config and --config-ref -> exit 2
    with pytest.raises(SystemExit) as exc_info:
        cli.app(
            [
                "config",
                "validate",
                "--repo",
                str(tmp_path),
                "--config",
                str(tmp_path / "a.toml"),
                "--config-ref",
                "main",
            ]
        )
    assert exc_info.value.code == 2
    assert "argument --config-ref: not allowed with argument --config" in capsys.readouterr().err

    # Explicit invalid file -> exit 1 with actionable errors
    bad_file = tmp_path / "bad.toml"
    bad_file.write_text(
        '[execution]\nexecutor = "docker"\n[ci]\nfail_on = "invalid"\n',
        encoding="utf-8",
    )
    bad_exit = cli.app(["config", "validate", "--config", str(bad_file)])
    assert bad_exit == 1
    bad_err = capsys.readouterr().err
    assert "Config INVALID" in bad_err
    assert "docker.image" in bad_err
    assert "ci.fail_on" in bad_err

    # Explicit valid file -> exit 0
    good_file = tmp_path / "good.toml"
    good_file.write_text(
        '[execution]\nexecutor = "docker"\n[docker]\nimage = "cpp:latest"\n',
        encoding="utf-8",
    )
    good_exit = cli.app(["config", "validate", "--config", str(good_file)])
    assert good_exit == 0
    good_out = capsys.readouterr().out
    assert "Config OK" in good_out
    assert "Docker: configured (image=cpp:latest, workdir=/workspace)" in good_out


def test_cli_config_validate_from_git_ref(tmp_path, capsys):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / ".pr-risk.toml").write_text('[ci]\nfail_on = "high"\n', encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add config"], check=True, capture_output=True)

    # Break working tree copy to prove --config-ref reads from Git ref
    (repo / ".pr-risk.toml").write_text("[broken toml", encoding="utf-8")

    exit_code = cli.app(["config", "validate", "--repo", str(repo), "--config-ref", "main"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Config OK" in out
    assert "main:.pr-risk.toml" in out
    assert "CI fail_on: high" in out


def test_cli_doctor_healthy_unhealthy_and_secret_non_leakage(tmp_path, capsys, monkeypatch):
    import importlib.util
    import subprocess

    monkeypatch.setattr(
        cli.runner,
        "run_execution_checks",
        lambda *args, **kwargs: pytest.fail("doctor must never execute configured checks"),
    )

    # Non-git directory -> exit 1
    non_git = tmp_path / "plain"
    non_git.mkdir()
    monkeypatch.setattr(
        cli.doctor,
        "check_docker",
        lambda: cli.doctor.DoctorCheck("docker", "warn", False, "Optional: docker not found"),
    )
    bad_exit = cli.app(["doctor", "--repo", str(non_git)])
    assert bad_exit == 1
    bad_out = capsys.readouterr().out
    assert "[ERROR]" in bad_out
    assert "Not a Git working tree" in bad_out

    # Valid git repo with configured build/test commands + secret LLM keys + missing Docker/httpx -> exit 0
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)
    (repo / ".pr-risk.toml").write_text(
        '[commands]\nbuild = "exit 99"\ntest = "exit 99"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    secret_val = "sk-cli-doctor-super-secret-token-xyz987654"
    monkeypatch.setenv("PR_RISK_LLM_API_KEY", secret_val)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secondary-secret-abc123456")
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)

    ok_exit = cli.app(["doctor", "--repo", str(repo)])
    assert ok_exit == 0
    captured = capsys.readouterr()
    assert "[OK]" in captured.out
    assert "[WARN]" in captured.out
    assert "core environment healthy" in captured.out
    assert secret_val not in captured.out
    assert secret_val not in captured.err
    assert "xyz987654" not in captured.out
    assert "abc123456" not in captured.out
    assert captured.out.isascii()


@pytest.mark.parametrize(
    "argv",
    [
        ["init", "--unknown-flag"],
        ["config", "unknown-subcommand"],
        ["config", "validate", "--unknown-flag"],
        ["doctor", "--unknown-flag"],
    ],
)
def test_ergonomics_subcommands_reject_invalid_args_with_exit_2(argv):
    with pytest.raises(SystemExit) as exc_info:
        cli.app(argv)

    assert exc_info.value.code == 2


def test_cli_config_validate_prints_warnings_for_valid_and_invalid_configs(tmp_path, capsys):
    warn_only = tmp_path / "warn_only.toml"
    warn_only.write_text(
        '[commands]\nbuild = "   "\n[execution]\nexecutor = "local"\n[docker]\nworkdir = "/work"\n',
        encoding="utf-8",
    )
    ok_exit = cli.app(["config", "validate", "--config", str(warn_only)])
    assert ok_exit == 0
    ok_captured = capsys.readouterr()
    assert "Config OK" in ok_captured.out
    assert "Docker: not configured" in ok_captured.out
    assert "warning:" in ok_captured.out
    assert ok_captured.err == ""

    invalid_with_warn = tmp_path / "invalid_with_warn.toml"
    invalid_with_warn.write_text(
        '[commands]\nbuild = "  "\n[ci]\nfail_on = "invalid"\n',
        encoding="utf-8",
    )
    bad_exit = cli.app(["config", "validate", "--config", str(invalid_with_warn)])
    assert bad_exit == 1
    bad_captured = capsys.readouterr()
    assert "Config INVALID" in bad_captured.err
    assert "ci.fail_on" in bad_captured.err
    assert "warning:" in bad_captured.err
