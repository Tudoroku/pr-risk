from dataclasses import dataclass
import subprocess


VALID_DIFF_MODES = ("working-tree", "merge-base")


class GitDiffError(Exception):
    pass


@dataclass(frozen=True)
class DiffMetadata:
    diff_mode: str
    base_ref: str
    base_sha: str
    head_ref: str | None = None
    head_sha: str | None = None
    merge_base_sha: str | None = None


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


def _rev_parse_commit(repo: str, ref: str) -> str:
    return _run_git(repo, ["rev-parse", "--verify", f"{ref}^{{commit}}"]).strip()


def read_file_at_ref(repo: str, ref: str, file_path: str) -> tuple[str, bytes | None]:
    """Read raw bytes of a tracked file from a Git commit ref.

    Returns (resolved_commit_sha, content_bytes_or_None_if_absent).
    Raises GitDiffError if the repository or ref is invalid, or if the path is not a regular blob.
    """
    commit_sha = _rev_parse_commit(repo, ref)
    tree_output = _run_git(repo, ["ls-tree", "-z", commit_sha, "--", file_path])
    entries = [entry for entry in tree_output.split("\0") if entry]
    if not entries:
        return commit_sha, None

    header = entries[0].split("\t", maxsplit=1)[0]
    header_parts = header.split()
    if len(header_parts) < 2 or header_parts[1] != "blob":
        raise GitDiffError(f"{ref}:{file_path} is not a regular file")

    try:
        result = subprocess.run(
            ["git", "-C", repo, "show", f"{commit_sha}:{file_path}"],
            check=True,
            capture_output=True,
        )
    except FileNotFoundError as exc:
        raise GitDiffError("git executable was not found") from exc
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or b"").decode("utf-8", errors="replace").strip()
        stdout = (exc.stdout or b"").decode("utf-8", errors="replace").strip()
        raise GitDiffError(stderr or stdout or f"failed to read {ref}:{file_path}") from exc

    return commit_sha, result.stdout


def _try_rev_parse_commit(repo: str, ref: str) -> str | None:
    try:
        return _rev_parse_commit(repo, ref)
    except GitDiffError:
        return None


def _merge_base(repo: str, base_sha: str, head_sha: str) -> str:
    try:
        output = _run_git(repo, ["merge-base", base_sha, head_sha]).strip()
    except GitDiffError as exc:
        if str(exc) == "failed to read git diff":
            raise GitDiffError(f"no merge base found between {base_sha} and {head_sha}") from exc
        raise
    if not output:
        raise GitDiffError(f"no merge base found between {base_sha} and {head_sha}")
    return output


def resolve_diff_metadata(
    repo: str,
    base: str,
    *,
    head: str | None = None,
    diff_mode: str = "working-tree",
) -> DiffMetadata:
    if diff_mode not in VALID_DIFF_MODES:
        raise ValueError(f"Unsupported diff mode: {diff_mode}")

    base_sha = _rev_parse_commit(repo, base)
    if diff_mode == "working-tree":
        return DiffMetadata(
            diff_mode="working-tree",
            base_ref=base,
            base_sha=base_sha,
            head_ref=None,
            head_sha=_try_rev_parse_commit(repo, "HEAD"),
            merge_base_sha=None,
        )

    effective_head = head or "HEAD"
    head_sha = _rev_parse_commit(repo, effective_head)
    merge_base_sha = _merge_base(repo, base_sha, head_sha)
    return DiffMetadata(
        diff_mode="merge-base",
        base_ref=base,
        base_sha=base_sha,
        head_ref=effective_head,
        head_sha=head_sha,
        merge_base_sha=merge_base_sha,
    )


def _diff_revision_args(
    repo: str,
    base: str,
    *,
    head: str | None = None,
    diff_mode: str = "working-tree",
) -> list[str]:
    if diff_mode == "working-tree":
        return [base]
    if diff_mode == "merge-base":
        metadata = resolve_diff_metadata(repo, base, head=head, diff_mode=diff_mode)
        assert metadata.merge_base_sha is not None
        assert metadata.head_sha is not None
        return [metadata.merge_base_sha, metadata.head_sha]
    raise ValueError(f"Unsupported diff mode: {diff_mode}")


def get_changed_files(
    repo: str,
    base: str,
    *,
    head: str | None = None,
    diff_mode: str = "working-tree",
) -> list[str]:
    revisions = _diff_revision_args(repo, base, head=head, diff_mode=diff_mode)
    output = _run_git(repo, ["diff", "--name-only", "-z", *revisions, "--"])
    if "\0" in output:
        return [entry for entry in output.split("\0") if entry]
    return [line.strip() for line in output.splitlines() if line.strip()]


def get_diff_numstat(
    repo: str,
    base: str,
    *,
    head: str | None = None,
    diff_mode: str = "working-tree",
) -> str:
    revisions = _diff_revision_args(repo, base, head=head, diff_mode=diff_mode)
    return _run_git(repo, ["diff", "--numstat", "-z", *revisions, "--"])


def get_diff_patch(
    repo: str,
    base: str,
    *,
    head: str | None = None,
    diff_mode: str = "working-tree",
) -> str:
    revisions = _diff_revision_args(repo, base, head=head, diff_mode=diff_mode)
    return _run_git(repo, ["diff", "--unified=0", *revisions, "--"])
