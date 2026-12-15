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
