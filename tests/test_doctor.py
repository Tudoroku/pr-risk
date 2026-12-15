import ast
import importlib.util
from pathlib import Path
import subprocess

import pytest

from pr_risk import doctor, llm_provider


def _completed(returncode: int = 0, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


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


def test_check_python_accepts_311_and_rejects_older():
    ok_check = doctor.check_python((3, 11, 0))
    assert ok_check.status == "ok"
    assert ok_check.required is True

    bad_check = doctor.check_python((3, 10, 14))
    assert bad_check.status == "error"
    assert bad_check.required is True
    assert ">=3.11" in bad_check.detail


def test_check_git_success_missing_and_timeout(monkeypatch):
    monkeypatch.setattr(
        doctor.subprocess,
        "run",
        lambda *args, **kwargs: _completed(0, stdout="git version 2.45.0\n"),
    )
    ok_check = doctor.check_git()
    assert ok_check.status == "ok"
    assert "git version 2.45.0" in ok_check.detail

    def raise_missing(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(doctor.subprocess, "run", raise_missing)
    missing_check = doctor.check_git()
    assert missing_check.status == "error"
    assert "not found" in missing_check.detail

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=["git", "--version"], timeout=10)

    monkeypatch.setattr(doctor.subprocess, "run", raise_timeout)
    timeout_check = doctor.check_git()
    assert timeout_check.status == "error"
    assert "timed out" in timeout_check.detail


def test_check_repository_real_git_repo_unborn_and_non_repo(tmp_path):
    missing = doctor.check_repository(tmp_path / "does-not-exist")
    assert missing.status == "error"
    assert "does not exist" in missing.detail

    non_git = tmp_path / "plain"
    non_git.mkdir()
    not_repo = doctor.check_repository(non_git)
    assert not_repo.status == "error"
    assert "Not a Git working tree" in not_repo.detail

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    unborn = doctor.check_repository(repo)
    assert unborn.status == "warn"
    assert unborn.required is True
    assert "no commits yet" in unborn.detail

    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    healthy = doctor.check_repository(repo)
    assert healthy.status == "ok"
    assert healthy.required is True
    assert "HEAD" in healthy.detail


def test_check_docker_handles_missing_daemon_down_and_ready(monkeypatch):
    def raise_missing(*args, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(doctor.subprocess, "run", raise_missing)
    missing = doctor.check_docker()
    assert missing.status == "warn"
    assert missing.required is False
    assert "not found" in missing.detail

    def fake_daemon_down(args, **kwargs):
        if args[:2] == ["docker", "--version"]:
            return _completed(0, stdout="Docker version 27.0.0\n")
        return _completed(1, stderr="Cannot connect to the Docker daemon")

    monkeypatch.setattr(doctor.subprocess, "run", fake_daemon_down)
    daemon_down = doctor.check_docker()
    assert daemon_down.status == "warn"
    assert daemon_down.required is False
    assert "daemon is not reachable" in daemon_down.detail

    def fake_ready(args, **kwargs):
        if args[:2] == ["docker", "--version"]:
            return _completed(0, stdout="Docker version 27.0.0\n")
        return _completed(0, stdout="27.0.3\n")

    monkeypatch.setattr(doctor.subprocess, "run", fake_ready)
    ready = doctor.check_docker()
    assert ready.status == "ok"
    assert ready.required is False
    assert "27.0.3" in ready.detail


def test_check_llm_states_and_never_leaks_secrets(monkeypatch):
    _clear_llm_env(monkeypatch)

    # 1. Neither httpx nor API key
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    unconfigured = doctor.check_llm()
    assert unconfigured.status == "warn"
    assert unconfigured.required is False
    assert "not configured" in unconfigured.detail

    # 2. Primary API key set without httpx -> warn, zero secret leakage
    secret_primary = "sk-primary-super-secret-value-9876543210"
    monkeypatch.setenv("PR_RISK_LLM_API_KEY", secret_primary)
    no_httpx = doctor.check_llm()
    assert no_httpx.status == "warn"
    assert "PR_RISK_LLM_API_KEY" in no_httpx.detail
    assert "httpx" in no_httpx.detail
    assert secret_primary not in no_httpx.detail
    assert "9876543210" not in no_httpx.detail
    assert "sk-primary" not in no_httpx.detail

    # 3. httpx installed + PR_RISK_LLM_API_KEY -> ok, zero secret leakage
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    ready_primary = doctor.check_llm()
    assert ready_primary.status == "ok"
    assert "PR_RISK_LLM_API_KEY" in ready_primary.detail
    assert secret_primary not in ready_primary.detail
    assert "sk-primary" not in ready_primary.detail

    # 4. OPENAI_API_KEY fallback on default OpenAI URL -> ok, zero secret leakage
    monkeypatch.delenv("PR_RISK_LLM_API_KEY", raising=False)
    secret_openai = "sk-openai-fallback-secret-abcdef123456"
    monkeypatch.setenv("OPENAI_API_KEY", secret_openai)
    ready_openai = doctor.check_llm()
    assert ready_openai.status == "ok"
    assert "OPENAI_API_KEY" in ready_openai.detail
    assert secret_openai not in ready_openai.detail
    assert "abcdef123456" not in ready_openai.detail

    # 5. OPENAI_API_KEY with custom base URL -> warn (not forwarded), zero secret leakage
    monkeypatch.setenv("PR_RISK_LLM_BASE_URL", "https://custom.llm.example.com/v1?token=QUERY_SECRET_TOKEN")
    custom_no_primary = doctor.check_llm()
    assert custom_no_primary.status == "warn"
    assert "PR_RISK_LLM_API_KEY" in custom_no_primary.detail
    assert "not forwarded" in custom_no_primary.detail
    assert secret_openai not in custom_no_primary.detail
    assert "QUERY_SECRET_TOKEN" not in custom_no_primary.detail

    # 6. Custom base URL with embedded credentials -> warn (invalid config), zero secret leakage
    monkeypatch.setenv("PR_RISK_LLM_BASE_URL", "https://user:EMBEDDED_PASS_999@custom.llm.example.com/v1")
    embedded_creds = doctor.check_llm()
    assert embedded_creds.status == "warn"
    assert "invalid LLM configuration" in embedded_creds.detail
    assert "EMBEDDED_PASS_999" not in embedded_creds.detail
    assert secret_openai not in embedded_creds.detail

    # 7. Invalid timeout -> warn (invalid config)
    monkeypatch.delenv("PR_RISK_LLM_BASE_URL", raising=False)
    monkeypatch.setenv("PR_RISK_LLM_TIMEOUT", "not-a-number")
    bad_timeout = doctor.check_llm()
    assert bad_timeout.status == "warn"
    assert "invalid LLM configuration" in bad_timeout.detail
    assert secret_openai not in bad_timeout.detail


def test_provider_readiness_object_has_no_api_key_attribute(monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("PR_RISK_LLM_API_KEY", "sk-never-expose-me")
    readiness = llm_provider.check_provider_readiness()
    assert readiness.api_key_configured is True
    assert readiness.api_key_source == "PR_RISK_LLM_API_KEY"
    assert not hasattr(readiness, "api_key")
    assert "sk-never-expose-me" not in repr(readiness)


def test_doctor_report_health_and_isolation():
    healthy_with_warnings = doctor.DoctorReport(
        checks=(
            doctor.DoctorCheck("python", "ok", True, "Python 3.12.0"),
            doctor.DoctorCheck("git", "ok", True, "git version 2.45"),
            doctor.DoctorCheck("repository", "ok", True, "repo ok"),
            doctor.DoctorCheck("docker", "warn", False, "missing"),
            doctor.DoctorCheck("llm", "warn", False, "not configured"),
        )
    )
    assert healthy_with_warnings.healthy is True
    assert healthy_with_warnings.required_failures == 0
    assert healthy_with_warnings.warnings == 2
    rendered = doctor.render_doctor_report(healthy_with_warnings)
    assert "core environment healthy (2 warning(s))" in rendered

    unhealthy = doctor.DoctorReport(
        checks=(
            doctor.DoctorCheck("python", "ok", True, "Python 3.12.0"),
            doctor.DoctorCheck("git", "error", True, "git missing"),
        )
    )
    assert unhealthy.healthy is False
    assert unhealthy.required_failures == 1
    assert "1 required check(s) failed" in doctor.render_doctor_report(unhealthy)


def test_init_config_has_no_llm_imports_and_doctor_imports_llm_lazily():
    src_dir = Path(__file__).resolve().parents[1] / "src" / "pr_risk"
    init_tree = ast.parse((src_dir / "init_config.py").read_text(encoding="utf-8"))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "llm" not in alias.name and "httpx" not in alias.name
        elif isinstance(node, ast.ImportFrom):
            assert "llm" not in (node.module or "")
            assert not any("llm" in alias.name or "httpx" in alias.name for alias in node.names)

    for lazy_module in ("doctor.py", "cli.py"):
        tree = ast.parse((src_dir / lazy_module).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in node.names]
                module = getattr(node, "module", "") or ""
                assert "llm_provider" not in module and "llm_provider" not in names, lazy_module
                assert "llm_summary" not in module and "llm_summary" not in names, lazy_module
                assert "httpx" not in module and "httpx" not in names, lazy_module

    # Core deterministic modules must remain completely free of LLM/httpx imports
    core_modules = (
        "api_change.py",
        "cmake_analysis.py",
        "config.py",
        "diff_stats.py",
        "docker_runner.py",
        "git_diff.py",
        "patch.py",
        "recommendation.py",
        "risk.py",
        "runner.py",
    )
    for filename in core_modules:
        tree = ast.parse((src_dir / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "llm" not in alias.name and "httpx" not in alias.name, filename
            elif isinstance(node, ast.ImportFrom):
                assert "llm" not in (node.module or ""), filename
                assert not any("llm" in alias.name or "httpx" in alias.name for alias in node.names), filename


def test_check_repository_edge_cases_bare_subdir_file_and_head_timeout(tmp_path, monkeypatch):
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("hi", encoding="utf-8")
    file_check = doctor.check_repository(regular_file)
    assert file_check.status == "error"
    assert "not a directory" in file_check.detail

    git_missing = doctor.check_repository(tmp_path, git_available=False)
    assert git_missing.status == "error"
    assert "git executable is unavailable" in git_missing.detail

    # Bare Git repository must fail working-tree check
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    bare_check = doctor.check_repository(bare)
    assert bare_check.status == "error"
    assert "Not a Git working tree" in bare_check.detail

    # Subdirectory inside a real Git repository must pass
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)
    subdir = repo / "src" / "nested"
    subdir.mkdir(parents=True)
    (subdir / "main.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial"], check=True, capture_output=True)

    subdir_check = doctor.check_repository(subdir)
    assert subdir_check.status == "ok"
    assert "HEAD" in subdir_check.detail

    # Timeout during HEAD verification must report error, not false "no commits yet" warning
    def fake_probe(args):
        if "--is-inside-work-tree" in args:
            return _completed(0, stdout="true\n"), None
        if "--show-toplevel" in args:
            return _completed(0, stdout=str(repo) + "\n"), None
        return None, "git command timed out after 10s"

    monkeypatch.setattr(doctor, "_run_probe", fake_probe)
    timeout_check = doctor.check_repository(repo)
    assert timeout_check.status == "error"
    assert "timed out" in timeout_check.detail


def test_check_llm_malformed_url_and_invalid_port_do_not_crash_or_leak_secrets(monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())

    monkeypatch.setenv("PR_RISK_LLM_BASE_URL", "https://user:SECRET_IPV6_PASS@[bad")
    malformed = doctor.check_llm()
    assert malformed.status == "warn"
    assert malformed.required is False
    assert "invalid LLM configuration" in malformed.detail
    assert "SECRET_IPV6_PASS" not in malformed.detail

    monkeypatch.setenv("PR_RISK_LLM_BASE_URL", "https://custom.example.com:badport/v1?key=SECRET_PORT_KEY")
    bad_port = doctor.check_llm()
    assert bad_port.status == "warn"
    assert "invalid LLM configuration" in bad_port.detail
    assert "SECRET_PORT_KEY" not in bad_port.detail

    # httpx installed + default endpoint + no key
    monkeypatch.delenv("PR_RISK_LLM_BASE_URL", raising=False)
    no_key = doctor.check_llm()
    assert no_key.status == "warn"
    assert "PR_RISK_LLM_API_KEY or OPENAI_API_KEY" in no_key.detail
