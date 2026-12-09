import subprocess


class GitDiffError(Exception):
    pass


def _run_git(repo: str, args: list[str]) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", repo, "-c", "core.quotePath=false", *args],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise GitDiffError("git executable was not found") from exc
    except subprocess.CalledProcessError as exc:
        message = (exc.stderr or "").strip() or (exc.stdout or "").strip() or "failed to read git diff"
        raise GitDiffError(message) from exc

    return result.stdout


def get_changed_files(repo: str, base: str) -> list[str]:
    output = _run_git(repo, ["diff", "--name-only", "-z", base, "--"])
    if "\0" in output:
        return [entry for entry in output.split("\0") if entry]
    return [line.strip() for line in output.splitlines() if line.strip()]


def get_diff_numstat(repo: str, base: str) -> str:
    return _run_git(repo, ["diff", "--numstat", "-z", base, "--"])


def get_diff_patch(repo: str, base: str) -> str:
    return _run_git(repo, ["diff", "--unified=0", base, "--"])
