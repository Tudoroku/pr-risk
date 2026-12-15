from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys


MIN_PYTHON_VERSION = (3, 11)
_SUBPROCESS_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    status: str  # "ok", "warn", or "error"
    required: bool
    detail: str


@dataclass(frozen=True)
class DoctorReport:
    checks: tuple[DoctorCheck, ...]

    @property
    def healthy(self) -> bool:
        return all(check.status != "error" for check in self.checks if check.required)

    @property
    def required_failures(self) -> int:
        return sum(1 for check in self.checks if check.required and check.status == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for check in self.checks if check.status == "warn")


def check_python(version_info: tuple[int, ...] | None = None) -> DoctorCheck:
    version = version_info if version_info is not None else sys.version_info
    major, minor, micro = version[0], version[1], version[2]
    req_label = f">={MIN_PYTHON_VERSION[0]}.{MIN_PYTHON_VERSION[1]}"
    if (major, minor) >= MIN_PYTHON_VERSION:
        return DoctorCheck(
            name="python",
            status="ok",
            required=True,
            detail=f"Python {major}.{minor}.{micro} (requires {req_label})",
        )
    return DoctorCheck(
        name="python",
        status="error",
        required=True,
        detail=f"Python {major}.{minor}.{micro} is unsupported (requires {req_label})",
    )


def check_git() -> DoctorCheck:
    completed, error_message = _run_probe(["git", "--version"])
    if error_message is not None:
        return DoctorCheck(
            name="git",
            status="error",
            required=True,
            detail=error_message,
        )
    assert completed is not None
    if completed.returncode != 0:
        detail = _first_line(completed.stderr) or _first_line(completed.stdout) or "git --version failed"
        return DoctorCheck(
            name="git",
            status="error",
            required=True,
            detail=detail,
        )
    version_line = _first_line(completed.stdout) or "git available"
    return DoctorCheck(
        name="git",
        status="ok",
        required=True,
        detail=version_line,
    )


def check_repository(repo_path: Path, *, git_available: bool = True) -> DoctorCheck:
    if not repo_path.exists():
        return DoctorCheck(
            name="repository",
            status="error",
            required=True,
            detail=f"Repository path does not exist: {repo_path}",
        )
    if not repo_path.is_dir():
        return DoctorCheck(
            name="repository",
            status="error",
            required=True,
            detail=f"Repository path is not a directory: {repo_path}",
        )
    if not git_available:
        return DoctorCheck(
            name="repository",
            status="error",
            required=True,
            detail="Cannot inspect repository because git executable is unavailable",
        )

    completed, error_message = _run_probe(
        ["git", "-C", str(repo_path), "rev-parse", "--is-inside-work-tree"]
    )
    if error_message is not None:
        return DoctorCheck(
            name="repository",
            status="error",
            required=True,
            detail=error_message,
        )
    assert completed is not None
    if completed.returncode != 0 or completed.stdout.strip().lower() != "true":
        return DoctorCheck(
            name="repository",
            status="error",
            required=True,
            detail=f"Not a Git working tree: {repo_path}",
        )

    toplevel = str(repo_path.resolve())
    top_result, _ = _run_probe(["git", "-C", str(repo_path), "rev-parse", "--show-toplevel"])
    if top_result is not None and top_result.returncode == 0 and top_result.stdout.strip():
        toplevel = top_result.stdout.strip()

    head_result, head_error = _run_probe(
        ["git", "-C", str(repo_path), "rev-parse", "--short", "--verify", "HEAD"]
    )
    if head_error is not None:
        return DoctorCheck(
            name="repository",
            status="error",
            required=True,
            detail=f"Git working tree detected ({toplevel}), but could not inspect HEAD ({head_error})",
        )
    if head_result is None or head_result.returncode != 0 or not head_result.stdout.strip():
        return DoctorCheck(
            name="repository",
            status="warn",
            required=True,
            detail=f"Git working tree detected ({toplevel}), but HEAD has no commits yet",
        )

    head_short = head_result.stdout.strip()
    return DoctorCheck(
        name="repository",
        status="ok",
        required=True,
        detail=f"Git repository healthy ({toplevel}, HEAD {head_short})",
    )


def check_docker() -> DoctorCheck:
    version_result, error_message = _run_probe(["docker", "--version"])
    if error_message is not None:
        return DoctorCheck(
            name="docker",
            status="warn",
            required=False,
            detail=f"Optional (--executor docker): {error_message}",
        )
    assert version_result is not None
    if version_result.returncode != 0:
        detail = (
            _first_line(version_result.stderr)
            or _first_line(version_result.stdout)
            or "docker --version failed"
        )
        return DoctorCheck(
            name="docker",
            status="warn",
            required=False,
            detail=f"Optional (--executor docker): {detail}",
        )

    cli_version = _first_line(version_result.stdout) or "docker CLI available"
    info_result, info_error = _run_probe(["docker", "info", "--format", "{{.ServerVersion}}"])
    if info_error is not None:
        return DoctorCheck(
            name="docker",
            status="warn",
            required=False,
            detail=f"Optional (--executor docker): {cli_version}, but Docker daemon check failed ({info_error})",
        )
    assert info_result is not None
    if info_result.returncode != 0:
        return DoctorCheck(
            name="docker",
            status="warn",
            required=False,
            detail=(
                f"Optional (--executor docker): {cli_version}, "
                "but Docker daemon is not reachable"
            ),
        )

    server_version = _first_line(info_result.stdout)
    if server_version:
        return DoctorCheck(
            name="docker",
            status="ok",
            required=False,
            detail=f"Docker daemon available (server {server_version})",
        )
    return DoctorCheck(
        name="docker",
        status="ok",
        required=False,
        detail=f"Docker daemon available ({cli_version})",
    )


def check_llm() -> DoctorCheck:
    """Check optional LLM readiness lazily without ever printing secret values."""
    from pr_risk import llm_provider

    readiness = llm_provider.check_provider_readiness()

    if not readiness.config_valid:
        suffix = ""
        if not readiness.httpx_installed:
            suffix = "; optional dependency 'httpx' is also not installed"
        return DoctorCheck(
            name="llm",
            status="warn",
            required=False,
            detail=f"Optional (--explain): invalid LLM configuration ({readiness.error}){suffix}",
        )

    endpoint_label = "default endpoint" if readiness.uses_default_endpoint else "custom endpoint"

    if readiness.httpx_installed and readiness.api_key_configured:
        return DoctorCheck(
            name="llm",
            status="ok",
            required=False,
            detail=(
                f"Ready for --explain (provider={readiness.provider}, "
                f"model={readiness.model}, {endpoint_label}, "
                f"credentials via {readiness.api_key_source}, httpx installed)"
            ),
        )

    if readiness.api_key_configured and not readiness.httpx_installed:
        return DoctorCheck(
            name="llm",
            status="warn",
            required=False,
            detail=(
                f"Optional (--explain): credentials configured via {readiness.api_key_source}, "
                "but 'httpx' is not installed (install with: pip install 'pr-risk[llm]')"
            ),
        )

    if readiness.httpx_installed and not readiness.api_key_configured:
        if readiness.uses_default_endpoint:
            key_hint = "set PR_RISK_LLM_API_KEY or OPENAI_API_KEY"
        else:
            key_hint = (
                "set PR_RISK_LLM_API_KEY for custom endpoints "
                "(OPENAI_API_KEY is not forwarded)"
            )
        return DoctorCheck(
            name="llm",
            status="warn",
            required=False,
            detail=f"Optional (--explain): httpx installed, but no API key configured ({key_hint})",
        )

    if readiness.uses_default_endpoint:
        setup_hint = "install 'pr-risk[llm]' and set PR_RISK_LLM_API_KEY or OPENAI_API_KEY"
    else:
        setup_hint = "install 'pr-risk[llm]' and set PR_RISK_LLM_API_KEY for custom endpoints"
    return DoctorCheck(
        name="llm",
        status="warn",
        required=False,
        detail=f"Optional (--explain): not configured ({setup_hint})",
    )


def run_doctor(repo_path: Path) -> DoctorReport:
    """Run deterministic environment diagnostics without executing build/test checks."""
    python_check = check_python()
    git_check = check_git()
    repo_check = check_repository(repo_path, git_available=(git_check.status == "ok"))
    docker_check = check_docker()
    llm_check = check_llm()
    return DoctorReport(
        checks=(python_check, git_check, repo_check, docker_check, llm_check)
    )


def render_doctor_report(report: DoctorReport) -> str:
    tags = {"ok": "[OK]", "warn": "[WARN]", "error": "[ERROR]"}
    lines = ["pr-risk doctor", ""]
    for check in report.checks:
        tag = tags.get(check.status, "[INFO]").ljust(7)
        scope = "" if check.required else " (optional)"
        lines.append(f"  {tag} {check.name}{scope}: {check.detail}")

    lines.append("")
    if report.healthy:
        if report.warnings:
            lines.append(
                f"Doctor summary: core environment healthy ({report.warnings} warning(s))."
            )
        else:
            lines.append("Doctor summary: all checks passed.")
    else:
        lines.append(
            f"Doctor summary: {report.required_failures} required check(s) failed."
        )
    return "\n".join(lines) + "\n"


def _run_probe(
    args: list[str],
) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
    executable = args[0]
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_SUBPROCESS_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return None, f"{executable} executable not found on PATH"
    except subprocess.TimeoutExpired:
        return None, f"{executable} command timed out after {_SUBPROCESS_TIMEOUT_SECONDS}s"
    except OSError as exc:
        return None, f"could not run {executable}: {exc.strerror or exc}"
    return completed, None


def _first_line(text: str | None) -> str:
    if not text:
        return ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""
