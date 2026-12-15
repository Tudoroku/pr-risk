import subprocess
from unittest.mock import Mock

import pytest

from pr_risk import git_diff
from pr_risk.git_diff import (
    GitDiffError,
    get_changed_files,
    get_diff_numstat,
    get_diff_patch,
)


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def test_get_changed_files_detects_local_modified_tracked_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    tracked_file = repo / "src" / "widget.cpp"
    tracked_file.parent.mkdir()
    tracked_file.write_text("int main() { return 0; }\n", encoding="utf-8")

    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", "src/widget.cpp")
    _git(repo, "commit", "-m", "initial")

    tracked_file.write_text("int main() { return 1; }\n", encoding="utf-8")

    assert get_changed_files(str(repo), "main") == ["src/widget.cpp"]


def test_get_diff_numstat_runs_git_diff_numstat(monkeypatch):
    completed = Mock(stdout="2\t1\tsrc/widget.cpp\0")
    run = Mock(return_value=completed)
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    assert get_diff_numstat("repo-path", "main") == "2\t1\tsrc/widget.cpp\0"
    run.assert_called_once_with(
        ["git", "-C", "repo-path", "-c", "core.quotePath=false", "diff", "--numstat", "-z", "main", "--"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_get_diff_numstat_wraps_missing_git(monkeypatch):
    run = Mock(side_effect=FileNotFoundError())
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    with pytest.raises(GitDiffError, match="git executable was not found"):
        get_diff_numstat("repo-path", "main")


def test_get_diff_numstat_uses_stderr_for_git_failure(monkeypatch):
    run = Mock(
        side_effect=subprocess.CalledProcessError(
            returncode=128,
            cmd=["git"],
            stderr="fatal: bad revision\n",
            output="",
        )
    )
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    with pytest.raises(GitDiffError, match="fatal: bad revision"):
        get_diff_numstat("repo-path", "missing-base")


def test_get_diff_numstat_uses_stdout_fallback_for_git_failure(monkeypatch):
    run = Mock(
        side_effect=subprocess.CalledProcessError(
            returncode=128,
            cmd=["git"],
            stderr="",
            output="stdout failure\n",
        )
    )
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    with pytest.raises(GitDiffError, match="stdout failure"):
        get_diff_numstat("repo-path", "missing-base")


def test_get_diff_patch_extracts_local_modified_tracked_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    tracked_file = repo / "src" / "widget.cpp"
    tracked_file.parent.mkdir()
    tracked_file.write_text("int value() { return 0; }\n", encoding="utf-8")

    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", "src/widget.cpp")
    _git(repo, "commit", "-m", "initial")

    tracked_file.write_text("int value() { return 1; }\n", encoding="utf-8")

    patch = get_diff_patch(str(repo), "main")

    assert "diff --git a/src/widget.cpp b/src/widget.cpp" in patch
    assert "@@ -1 +1 @@" in patch
    assert "-int value() { return 0; }" in patch
    assert "+int value() { return 1; }" in patch


def test_get_diff_patch_returns_empty_output(monkeypatch):
    completed = Mock(stdout="")
    run = Mock(return_value=completed)
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    assert get_diff_patch("repo-path", "main") == ""


def test_get_diff_patch_wraps_missing_git(monkeypatch):
    run = Mock(side_effect=FileNotFoundError())
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    with pytest.raises(GitDiffError, match="git executable was not found"):
        get_diff_patch("repo-path", "main")


def test_get_diff_patch_uses_stderr_for_git_failure(monkeypatch):
    run = Mock(
        side_effect=subprocess.CalledProcessError(
            returncode=128,
            cmd=["git"],
            stderr="fatal: bad revision\n",
            output="",
        )
    )
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    with pytest.raises(GitDiffError, match="fatal: bad revision"):
        get_diff_patch("repo-path", "missing-base")


def test_get_diff_patch_uses_stdout_fallback_for_git_failure(monkeypatch):
    run = Mock(
        side_effect=subprocess.CalledProcessError(
            returncode=128,
            cmd=["git"],
            stderr="",
            output="stdout failure\n",
        )
    )
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    with pytest.raises(GitDiffError, match="stdout failure"):
        get_diff_patch("repo-path", "missing-base")


def test_get_diff_patch_command_uses_unified_zero_and_base_ref(monkeypatch):
    completed = Mock(stdout="patch output")
    run = Mock(return_value=completed)
    monkeypatch.setattr(git_diff.subprocess, "run", run)

    assert get_diff_patch("repo-path", "main") == "patch output"
    run.assert_called_once_with(
        ["git", "-C", "repo-path", "-c", "core.quotePath=false", "diff", "--unified=0", "main", "--"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_git_diff_handles_renames_deletions_spaces_and_unicode(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")

    old_file = repo / "src" / "old name.cpp"
    old_file.parent.mkdir()
    old_file.write_text("int a() { return 1; }\nint b() { return 2; }\n", encoding="utf-8")

    deleted_file = repo / "src" / "remove_me.cpp"
    deleted_file.write_text("int gone() { return 0; }\n", encoding="utf-8")

    unicode_file = repo / "include" / "café b" / "header.hpp"
    unicode_file.parent.mkdir(parents=True)
    unicode_file.write_text("class Cafe;\n", encoding="utf-8")

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    # Rename with modification, delete one file, edit unicode/space/" b/" path
    new_file = repo / "src" / "new name.cpp"
    _git(repo, "mv", "src/old name.cpp", "src/new name.cpp")
    new_file.write_text("int a() { return 1; }\nint b() { return 3; }\n", encoding="utf-8")
    _git(repo, "rm", "src/remove_me.cpp")
    unicode_file.write_text("class Cafe;\nvoid brew();\n", encoding="utf-8")
    _git(repo, "add", "-A")

    changed = get_changed_files(str(repo), "main")
    numstat = get_diff_numstat(str(repo), "main")
    patch = get_diff_patch(str(repo), "main")

    assert sorted(changed) == [
        "include/café b/header.hpp",
        "src/new name.cpp",
        "src/old name.cpp",
        "src/remove_me.cpp",
    ]
    assert "\0" in numstat
    assert "include/café b/header.hpp" in patch
    assert "+void brew();" in patch


def test_merge_base_mode_isolates_diverged_branch_changes(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")

    base_file = repo / "src" / "base.cpp"
    base_file.parent.mkdir()
    base_file.write_text("int base() { return 0; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    # Branch off main and make a PR commit
    _git(repo, "checkout", "-b", "feature")
    feature_file = repo / "src" / "feature.cpp"
    feature_file.write_text("int feature() { return 1; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add feature")

    # Advance main with an unrelated commit after divergence
    _git(repo, "checkout", "main")
    main_only = repo / "CMakeLists.txt"
    main_only.write_text("add_library(main_only src/base.cpp)\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "advance main")

    # Switch back to feature and also dirty the working tree
    _git(repo, "checkout", "feature")
    dirty_file = repo / "src" / "base.cpp"
    dirty_file.write_text("int base() { return 999; }\n", encoding="utf-8")

    # Working-tree mode sees main divergence + dirty file + feature
    wt_files = get_changed_files(str(repo), "main")
    assert "CMakeLists.txt" in wt_files
    assert "src/base.cpp" in wt_files

    # Merge-base mode isolates ONLY the committed feature branch change
    mb_files = get_changed_files(str(repo), "main", diff_mode="merge-base")
    mb_numstat = get_diff_numstat(str(repo), "main", diff_mode="merge-base")
    mb_patch = get_diff_patch(str(repo), "main", diff_mode="merge-base")
    metadata = git_diff.resolve_diff_metadata(str(repo), "main", diff_mode="merge-base")

    assert mb_files == ["src/feature.cpp"]
    assert "src/feature.cpp" in mb_numstat
    assert "CMakeLists.txt" not in mb_numstat
    assert "src/feature.cpp" in mb_patch
    assert "CMakeLists.txt" not in mb_patch
    assert metadata.diff_mode == "merge-base"
    assert metadata.base_ref == "main"
    assert metadata.head_ref == "HEAD"
    assert len(metadata.base_sha) == 40
    assert len(metadata.head_sha) == 40
    assert len(metadata.merge_base_sha) == 40
    assert metadata.merge_base_sha != metadata.base_sha
    assert metadata.merge_base_sha != metadata.head_sha


def test_merge_base_mode_supports_explicit_head_ref_and_errors_on_unrelated_history(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "README.md").write_text("# main\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "main commit")

    _git(repo, "checkout", "-b", "topic")
    (repo / "src").mkdir()
    (repo / "src" / "topic.cpp").write_text("int topic();\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "topic commit")

    # Stay on main, compare main vs explicit --head topic
    _git(repo, "checkout", "main")
    assert get_changed_files(str(repo), "main", head="topic", diff_mode="merge-base") == ["src/topic.cpp"]

    # Create orphan branch with unrelated history
    _git(repo, "checkout", "--orphan", "orphan-branch")
    _git(repo, "rm", "-rf", ".")
    (repo / "orphan.txt").write_text("unrelated\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "orphan")

    with pytest.raises(GitDiffError):
        git_diff.resolve_diff_metadata(str(repo), "main", head="orphan-branch", diff_mode="merge-base")


def test_rename_public_header_to_docs_retains_source_and_destination_paths(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")

    header = repo / "include" / "api.hpp"
    header.parent.mkdir()
    header.write_text("class PublicApi;\nvoid compute(int value);\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add public header")

    (repo / "docs").mkdir()
    _git(repo, "mv", "include/api.hpp", "docs/api.md")
    _git(repo, "commit", "-m", "rename header to docs")

    changed = get_changed_files(str(repo), "HEAD~1", head="HEAD", diff_mode="merge-base")
    assert changed == ["include/api.hpp", "docs/api.md"]


def test_diff_collection_reuses_resolved_metadata_shas_without_reresolving(monkeypatch):
    seen_cmds = []

    def fake_run(cmd, **kwargs):
        seen_cmds.append(cmd)
        if "--name-status" in cmd:
            return Mock(stdout="M\0src/widget.cpp\0")
        if "--numstat" in cmd:
            return Mock(stdout="1\t0\tsrc/widget.cpp\0")
        return Mock(stdout="")

    monkeypatch.setattr(git_diff.subprocess, "run", fake_run)

    wt_meta = git_diff.DiffMetadata(
        diff_mode="working-tree",
        base_ref="main",
        base_sha="a" * 40,
        head_ref=None,
        head_sha="b" * 40,
        merge_base_sha=None,
    )
    assert get_changed_files("repo", "main", metadata=wt_meta) == ["src/widget.cpp"]
    assert get_diff_numstat("repo", "main", metadata=wt_meta) == "1\t0\tsrc/widget.cpp\0"
    assert get_diff_patch("repo", "main", metadata=wt_meta) == ""

    assert all("rev-parse" not in cmd and "merge-base" not in cmd for cmd in seen_cmds)
    assert seen_cmds[0][-2:] == ["a" * 40, "--"]
    assert seen_cmds[1][-2:] == ["a" * 40, "--"]
    assert seen_cmds[2][-2:] == ["a" * 40, "--"]

    seen_cmds.clear()
    mb_meta = git_diff.DiffMetadata(
        diff_mode="merge-base",
        base_ref="main",
        base_sha="a" * 40,
        head_ref="feature",
        head_sha="b" * 40,
        merge_base_sha="c" * 40,
    )
    assert get_changed_files("repo", "main", metadata=mb_meta) == ["src/widget.cpp"]
    assert get_diff_numstat("repo", "main", metadata=mb_meta) == "1\t0\tsrc/widget.cpp\0"
    assert get_diff_patch("repo", "main", metadata=mb_meta) == ""

    assert all("rev-parse" not in cmd and "merge-base" not in cmd for cmd in seen_cmds)
    assert seen_cmds[0][-3:] == ["c" * 40, "b" * 40, "--"]
    assert seen_cmds[1][-3:] == ["c" * 40, "b" * 40, "--"]
    assert seen_cmds[2][-3:] == ["c" * 40, "b" * 40, "--"]


def test_get_file_changes_preserves_status_for_add_modify_delete_rename_and_copy(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "diff.renames", "copies")

    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "include").mkdir()
    (repo / "docs").mkdir()
    (repo / "src" / "old.cpp").write_text("int a() { return 1; }\nint b() { return 2; }\n", encoding="utf-8")
    (repo / "tests" / "test_old.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    lines = "\n".join(f"int fn_{i}(int x);" for i in range(20)) + "\n"
    (repo / "include" / "api.hpp").write_text(lines, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    _git(repo, "mv", "src/old.cpp", "src/new.cpp")
    _git(repo, "rm", "tests/test_old.cpp")
    (repo / "include" / "api.hpp").write_text(lines + "// comment\n", encoding="utf-8")
    (repo / "docs" / "snippet.txt").write_text(lines + "int extra(int y);\n", encoding="utf-8")
    (repo / "src" / "added.cpp").write_text("int c() { return 3; }\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "mixed changes")

    changes = git_diff.get_file_changes(str(repo), "HEAD~1", head="HEAD", diff_mode="merge-base")
    by_path = {change.path: change for change in changes}
    assert by_path["src/new.cpp"] == git_diff.FileChange(status="R", path="src/new.cpp", old_path="src/old.cpp")
    assert by_path["tests/test_old.cpp"] == git_diff.FileChange(status="D", path="tests/test_old.cpp")
    assert by_path["docs/snippet.txt"] == git_diff.FileChange(
        status="C", path="docs/snippet.txt", old_path="include/api.hpp"
    )
    assert by_path["include/api.hpp"] == git_diff.FileChange(status="M", path="include/api.hpp")
    assert by_path["src/added.cpp"] == git_diff.FileChange(status="A", path="src/added.cpp")

    flattened = git_diff.changed_files_from_changes(changes)
    assert "src/old.cpp" in flattened
    assert "src/new.cpp" in flattened
    assert "docs/snippet.txt" in flattened


def test_verify_checkout_matches_commit_allows_detached_head_ignored_and_untracked_rejects_staged(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")

    (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    head_sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    # Detached HEAD at matching commit succeeds
    _git(repo, "checkout", "--detach", head_sha)
    git_diff.verify_checkout_matches_commit(str(repo), head_sha)

    # Ignored build/ artifacts and untracked files (e.g. redirected reports) remain allowed
    (repo / "build").mkdir()
    (repo / "build" / "CMakeCache.txt").write_text("cache\n", encoding="utf-8")
    (repo / "pr-risk.md").write_text("report\n", encoding="utf-8")
    git_diff.verify_checkout_matches_commit(str(repo), head_sha)

    # Staged tracked modification is rejected
    (repo / "src" / "app.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")
    _git(repo, "add", "src/app.cpp")
    with pytest.raises(GitDiffError, match="uncommitted tracked changes"):
        git_diff.verify_checkout_matches_commit(str(repo), head_sha)
