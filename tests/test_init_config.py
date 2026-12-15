import json
import subprocess
import tomllib

import pytest

from pr_risk import config, init_config


def test_detect_cmake_presets_empty_directory(tmp_path):
    detection = init_config.detect_cmake_presets(tmp_path)

    assert detection == init_config.CMakePresetDetection()


def test_detect_cmake_presets_parses_presets_and_skips_hidden(tmp_path):
    (tmp_path / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n", encoding="utf-8")
    (tmp_path / "CMakePresets.json").write_text(
        json.dumps(
            {
                "version": 6,
                "configurePresets": [
                    {"name": "base", "hidden": True},
                    {"name": "default"},
                ],
                "buildPresets": [
                    {"name": "hidden-build", "hidden": True},
                    {"name": "ninja-debug"},
                    {"name": "ninja-release"},
                ],
                "testPresets": [
                    {"name": "ctest-debug"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "CMakeUserPresets.json").write_text(
        json.dumps(
            {
                "version": 6,
                "buildPresets": [
                    {"name": "ninja-debug"},
                    {"name": "local-dev"},
                ],
                "testPresets": [
                    {"name": "ctest-local"},
                ],
            }
        ),
        encoding="utf-8",
    )

    detection = init_config.detect_cmake_presets(tmp_path)

    assert detection.has_cmakelists is True
    assert detection.source_files == ("CMakePresets.json", "CMakeUserPresets.json")
    assert detection.configure_presets == ("default",)
    assert detection.build_presets == ("ninja-debug", "ninja-release", "local-dev")
    assert detection.test_presets == ("ctest-debug", "ctest-local")
    assert detection.warnings == ()


def test_detect_cmake_presets_handles_malformed_json_and_bad_shapes(tmp_path):
    (tmp_path / "CMakePresets.json").write_text("{not valid json", encoding="utf-8")
    (tmp_path / "CMakeUserPresets.json").write_text(
        json.dumps(
            {
                "configurePresets": "not-a-list",
                "buildPresets": [
                    "not-an-object",
                    {"name": 123},
                    {"name": "   "},
                    {"name": "bad\npreset"},
                    {"name": "good-build"},
                ],
                "testPresets": {"unexpected": True},
            }
        ),
        encoding="utf-8",
    )

    detection = init_config.detect_cmake_presets(tmp_path)

    assert detection.source_files == ("CMakeUserPresets.json",)
    assert detection.build_presets == ("good-build",)
    assert detection.configure_presets == ()
    assert detection.test_presets == ()
    assert any("CMakePresets.json" in warning and "invalid JSON" in warning for warning in detection.warnings)
    assert any("configurePresets" in warning for warning in detection.warnings)
    assert any("testPresets" in warning for warning in detection.warnings)
    assert any("unsafe preset name" in warning for warning in detection.warnings)


def test_detect_cmake_presets_handles_non_object_json_and_directory_preset_path(tmp_path):
    (tmp_path / "CMakePresets.json").mkdir()
    (tmp_path / "CMakeUserPresets.json").write_text('["not", "an", "object"]', encoding="utf-8")

    detection = init_config.detect_cmake_presets(tmp_path)

    assert detection.source_files == ()
    assert len(detection.warnings) == 2
    assert "directory" in detection.warnings[0]
    assert "top-level JSON value must be an object" in detection.warnings[1]


def test_init_config_file_generates_valid_starter_config_passing_validate(tmp_path, monkeypatch):
    def fail_subprocess(*args, **kwargs):
        raise AssertionError("init must never execute subprocesses")

    monkeypatch.setattr(subprocess, "run", fail_subprocess)

    result = init_config.init_config_file(tmp_path)

    assert result.config_path == tmp_path / ".pr-risk.toml"
    assert result.overwritten is False
    content = result.config_path.read_text(encoding="utf-8")
    parsed = tomllib.loads(content)
    assert parsed["execution"]["executor"] == "local"
    assert parsed["execution"]["timeout_seconds"] == 300
    assert parsed["ci"]["fail_on"] == "never"
    assert '# build = "cmake --build build"' in content
    assert '# test = "ctest --test-dir build --output-on-failure"' in content

    validation = config.validate_config(tmp_path)
    assert validation.valid is True
    assert validation.errors == ()


def test_init_config_file_suggests_detected_preset_commands_and_quotes_spaces(tmp_path):
    (tmp_path / "CMakePresets.json").write_text(
        json.dumps(
            {
                "version": 6,
                "buildPresets": [{"name": "Debug Build"}],
                "testPresets": [{"name": "unit-tests"}],
            }
        ),
        encoding="utf-8",
    )

    result = init_config.init_config_file(tmp_path)
    content = result.config_path.read_text(encoding="utf-8")

    assert '# build = "cmake --build --preset \\"Debug Build\\""' in content
    assert '# test = "ctest --preset unit-tests --output-on-failure"' in content
    assert config.validate_config(tmp_path).valid is True


def test_init_config_file_includes_configure_tip_when_only_configure_presets_exist(tmp_path):
    (tmp_path / "CMakePresets.json").write_text(
        json.dumps({"version": 6, "configurePresets": [{"name": "linux-clang"}]}),
        encoding="utf-8",
    )

    result = init_config.init_config_file(tmp_path)
    content = result.config_path.read_text(encoding="utf-8")

    assert "cmake --preset linux-clang" in content
    assert '# build = "cmake --build build"' in content
    assert config.validate_config(tmp_path).valid is True


def test_init_config_file_refuses_overwrite_without_force_and_allows_with_force(tmp_path):
    existing = tmp_path / ".pr-risk.toml"
    existing.write_text("# custom existing config\n", encoding="utf-8")

    with pytest.raises(init_config.InitError, match="already exists"):
        init_config.init_config_file(tmp_path)

    assert existing.read_text(encoding="utf-8") == "# custom existing config\n"

    result = init_config.init_config_file(tmp_path, force=True)
    assert result.overwritten is True
    assert "Generated by `pr-risk init`" in existing.read_text(encoding="utf-8")


def test_init_config_file_errors_on_missing_or_invalid_paths(tmp_path):
    with pytest.raises(init_config.InitError, match="does not exist"):
        init_config.init_config_file(tmp_path / "missing")

    regular_file = tmp_path / "file.txt"
    regular_file.write_text("hi", encoding="utf-8")
    with pytest.raises(init_config.InitError, match="not a directory"):
        init_config.init_config_file(regular_file)

    dir_config = tmp_path / ".pr-risk.toml"
    dir_config.mkdir()
    with pytest.raises(init_config.InitError, match="is a directory"):
        init_config.init_config_file(tmp_path, force=True)


def test_detect_cmake_presets_handles_utf8_bom_invalid_encoding_and_unsafe_names(tmp_path):
    # UTF-8 BOM in CMakePresets.json must parse cleanly
    bom_payload = json.dumps(
        {
            "version": 6,
            "buildPresets": [{"name": "bom-build"}],
            "testPresets": [{"name": "bom-test"}],
        }
    ).encode("utf-8")
    (tmp_path / "CMakePresets.json").write_bytes(b"\xef\xbb\xbf" + bom_payload)

    # Invalid UTF-8 bytes in CMakeUserPresets.json emit a warning without failing
    (tmp_path / "CMakeUserPresets.json").write_bytes(b"\xff\xfe\x00not-utf8")

    detection = init_config.detect_cmake_presets(tmp_path)
    assert detection.source_files == ("CMakePresets.json",)
    assert detection.build_presets == ("bom-build",)
    assert detection.test_presets == ("bom-test",)
    assert any("CMakeUserPresets.json" in w and "could not read file" in w for w in detection.warnings)

    # Trailing/leading control chars, Unicode line breaks, C1 controls, and unpaired surrogates
    # must all be rejected without crashing write_text(encoding="utf-8")
    (tmp_path / "CMakeUserPresets.json").unlink()
    (tmp_path / "CMakePresets.json").write_text(
        '{"version": 6, "buildPresets": ['
        '{"name": "trailing\\n"}, '
        '{"name": "\\tleading"}, '
        '{"name": "line\\u2028sep"}, '
        '{"name": "nel\\u0085ctrl"}, '
        '{"name": "\\ud800"}, '
        '{"name": "safe-build"}'
        "]}",
        encoding="utf-8",
    )

    result = init_config.init_config_file(tmp_path)
    assert result.detection.build_presets == ("safe-build",)
    assert len(result.detection.warnings) == 5
    assert all("unsafe preset name" in w for w in result.detection.warnings)
    assert config.validate_config(tmp_path).valid is True


def test_init_config_uncommented_commands_are_valid_toml_for_special_and_unicode_presets(tmp_path):
    (tmp_path / "CMakePresets.json").write_text(
        json.dumps(
            {
                "version": 6,
                "buildPresets": [{"name": 'Debug "Fast" \\x64 🚀'}],
                "testPresets": [{"name": "Test Suite (Release)"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = init_config.init_config_file(tmp_path)
    content = result.config_path.read_text(encoding="utf-8")
    uncommented = content.replace("# build = ", "build = ").replace("# test = ", "test = ")

    parsed = tomllib.loads(uncommented)
    assert "Debug" in parsed["commands"]["build"]
    assert "🚀" in parsed["commands"]["build"]
    assert parsed["commands"]["test"] == 'ctest --preset "Test Suite (Release)" --output-on-failure'

    result.config_path.write_text(uncommented, encoding="utf-8")
    assert config.validate_config(tmp_path).valid is True


def test_init_config_handles_symlinks_safely(tmp_path):
    target_outside = tmp_path / "outside.toml"
    target_outside.write_text("# external file\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()

    broken_preset = repo / "CMakePresets.json"
    config_link = repo / ".pr-risk.toml"
    try:
        broken_preset.symlink_to(tmp_path / "does-not-exist.json")
        config_link.symlink_to(target_outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not permitted in this environment")

    # Existing symlink without --force must be refused
    with pytest.raises(init_config.InitError, match="already exists"):
        init_config.init_config_file(repo)

    # With --force, replace the symlink itself without modifying the external target
    result = init_config.init_config_file(repo, force=True)
    assert result.overwritten is True
    assert not config_link.is_symlink()
    assert target_outside.read_text(encoding="utf-8") == "# external file\n"
    assert any("CMakePresets.json" in w and "broken symlink" in w for w in result.detection.warnings)

    # Broken symlink for .pr-risk.toml must also be refused without --force and replaced with --force
    config_link.unlink()
    config_link.symlink_to(tmp_path / "nonexistent-dir" / "target.toml")
    with pytest.raises(init_config.InitError, match="already exists"):
        init_config.init_config_file(repo)

    forced = init_config.init_config_file(repo, force=True)
    assert forced.overwritten is True
    assert not config_link.is_symlink()
    assert config.validate_config(repo).valid is True
