from dataclasses import FrozenInstanceError

import pytest

from pr_risk.config import (
    ConfigError,
    ConfigSource,
    ConfigValidationResult,
    DockerConfig,
    ExecutionConfig,
    load_analysis_config,
    load_analysis_config_with_source,
    load_config,
    load_policy,
    validate_config,
)
from pr_risk.risk import RiskLimits, RiskPolicy, RiskThresholds, RiskWeights


@pytest.mark.parametrize("contents", [None, "", "[policy]", "[policy.weights]"])
def test_load_policy_defaults(tmp_path, contents):
    if contents is not None:
        _write_config(tmp_path, contents)

    assert load_policy(tmp_path) == RiskPolicy(
        weights=RiskWeights(15, 20, 5, 10, 30, 25, 20, 20),
        thresholds=RiskThresholds(40, 70),
        limits=RiskLimits(25),
    )


def test_load_policy_partial_overrides_use_remaining_defaults(tmp_path):
    _write_config(
        tmp_path,
        "[policy.weights]\nmissing_tests = 0\nsource_file = 100\n"
        "[policy.thresholds]\nhigh = 100\n"
        "[policy.limits]\nmax_source_score = 0\n",
    )

    policy = load_policy(tmp_path)
    assert policy == RiskPolicy(
        weights=RiskWeights(missing_tests=0, source_file=100),
        thresholds=RiskThresholds(high=100),
        limits=RiskLimits(max_source_score=0),
    )
    assert load_analysis_config(tmp_path, include_execution=True) == (policy, load_config(tmp_path))


def test_loaded_policy_and_its_sections_are_immutable(tmp_path):
    policy = load_policy(tmp_path)
    for section, attribute in (
        (policy, "weights"),
        (policy.weights, "cmake"),
        (policy.thresholds, "medium"),
        (policy.limits, "max_source_score"),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(section, attribute, 11)


@pytest.mark.parametrize("section,key", [
    ("weights", "cmake"),
    ("limits", "max_source_score"),
    ("thresholds", "medium"),
])
@pytest.mark.parametrize("value", ["false", "10.0", '"10"', "-1", "101"])
def test_load_policy_rejects_invalid_values(tmp_path, section, key, value):
    _write_config(tmp_path, f"[policy.{section}]\n{key} = {value}\n")

    with pytest.raises(ConfigError, match=rf"policy\.{section}\.{key} must be an integer"):
        load_policy(tmp_path)


@pytest.mark.parametrize("thresholds, message", [
    ("medium = 0", r"policy\.thresholds\.medium"),
    ("medium = 70", "medium < high"),
    ("high = 39", "medium < high"),
    ("medium = 60\nhigh = 30", "medium < high"),
    ("medium = 1\nhigh = 0", r"policy\.thresholds\.high"),
])
def test_load_policy_validates_effective_thresholds(tmp_path, thresholds, message):
    _write_config(tmp_path, f"[policy.thresholds]\n{thresholds}\n")

    with pytest.raises(ConfigError, match=message):
        load_policy(tmp_path)


@pytest.mark.parametrize("contents, setting", [
    ("[policy]\nweight = 10", "policy.weight"),
    ("[policy.weights]\nheaders = 10", "policy.weights.headers"),
    ("[policy.thresholds]\nlow = 10", "policy.thresholds.low"),
    ("[policy.limits.extra]", "policy.limits.extra"),
])
def test_load_policy_rejects_unknown_settings(tmp_path, contents, setting):
    _write_config(tmp_path, contents)

    with pytest.raises(ConfigError) as error:
        load_policy(tmp_path)

    assert str(error.value) == f"Unknown policy setting {setting}"


@pytest.mark.parametrize("contents, section", [
    ("policy = false", "policy"),
    ("[policy]\nweights = []", "policy.weights"),
    ('[policy]\nthresholds = "default"', "policy.thresholds"),
    ("[[policy.limits]]", "policy.limits"),
])
def test_load_policy_requires_tables(tmp_path, contents, section):
    _write_config(tmp_path, contents)

    with pytest.raises(ConfigError) as error:
        load_policy(tmp_path)

    assert str(error.value) == f"Config section [{section}] must be a table"


def _write_config(tmp_path, contents):
    config_path = tmp_path / ".pr-risk.toml"
    config_path.write_text(contents, encoding="utf-8")
    return config_path


def test_load_config_defaults_when_no_config_file(tmp_path):
    assert load_config(tmp_path) == ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=300,
    )
    assert load_config(tmp_path).ci_fail_on == "never"


def test_load_config_reads_build_command_only(tmp_path):
    _write_config(
        tmp_path,
        '[commands]\nbuild = "cmake --build build"\n',
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command="cmake --build build",
        test_command=None,
        timeout_seconds=300,
    )


def test_load_config_reads_test_command_only(tmp_path):
    _write_config(
        tmp_path,
        '[commands]\ntest = "ctest --test-dir build --output-on-failure"\n',
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command=None,
        test_command="ctest --test-dir build --output-on-failure",
        timeout_seconds=300,
    )


def test_load_config_reads_both_commands(tmp_path):
    _write_config(
        tmp_path,
        "[commands]\n"
        'build = "cmake --build build"\n'
        'test = "ctest --test-dir build --output-on-failure"\n',
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command="cmake --build build",
        test_command="ctest --test-dir build --output-on-failure",
        timeout_seconds=300,
    )


def test_load_config_reads_custom_timeout(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        "timeout_seconds = 120\n",
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=120,
    )


def test_load_config_defaults_executor_to_local(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        "timeout_seconds = 120\n",
    )

    assert load_config(tmp_path).executor == "local"


def test_load_config_parses_ci_fail_on(tmp_path):
    _write_config(
        tmp_path,
        "[ci]\n"
        'fail_on = "high"\n',
    )

    assert load_config(tmp_path).ci_fail_on == "high"


def test_load_config_rejects_invalid_ci_fail_on(tmp_path):
    _write_config(
        tmp_path,
        "[ci]\n"
        'fail_on = "low"\n',
    )

    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_load_config_preserves_v0_5_1_config_behavior(tmp_path):
    _write_config(
        tmp_path,
        "[commands]\n"
        'build = "cmake --build build"\n'
        'test = "ctest --test-dir build --output-on-failure"\n'
        "\n"
        "[execution]\n"
        "timeout_seconds = 300\n",
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command="cmake --build build",
        test_command="ctest --test-dir build --output-on-failure",
        timeout_seconds=300,
        executor="local",
        docker=None,
    )


def test_load_config_parses_docker_executor(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "docker"\n'
        "\n"
        "[docker]\n"
        'image = "my-cpp-cmake-image:latest"\n',
    )

    assert load_config(tmp_path).executor == "docker"


def test_load_config_parses_docker_image(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "docker"\n'
        "\n"
        "[docker]\n"
        'image = "my-cpp-cmake-image:latest"\n',
    )

    assert load_config(tmp_path).docker == DockerConfig(
        image="my-cpp-cmake-image:latest",
        workdir="/workspace",
    )


def test_load_config_parses_docker_workdir(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "docker"\n'
        "\n"
        "[docker]\n"
        'image = "my-cpp-cmake-image:latest"\n'
        'workdir = "/src"\n',
    )

    assert load_config(tmp_path).docker == DockerConfig(
        image="my-cpp-cmake-image:latest",
        workdir="/src",
    )


def test_load_config_defaults_docker_workdir(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "docker"\n'
        "\n"
        "[docker]\n"
        'image = "my-cpp-cmake-image:latest"\n',
    )

    assert load_config(tmp_path).docker == DockerConfig(
        image="my-cpp-cmake-image:latest",
        workdir="/workspace",
    )


def test_load_config_allows_missing_commands_section(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        "timeout_seconds = 60\n",
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=60,
    )


def test_load_config_allows_missing_execution_section(tmp_path):
    _write_config(
        tmp_path,
        "[commands]\n"
        'build = "cmake --build build"\n',
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command="cmake --build build",
        test_command=None,
        timeout_seconds=300,
    )


def test_load_config_raises_config_error_for_invalid_toml(tmp_path):
    _write_config(tmp_path, "[commands\n")

    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_load_config_raises_config_error_for_zero_timeout(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        "timeout_seconds = 0\n",
    )

    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_load_config_raises_config_error_for_negative_timeout(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        "timeout_seconds = -1\n",
    )

    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_load_config_rejects_invalid_executor(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "podman"\n',
    )

    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_load_config_rejects_docker_executor_without_docker_image(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "docker"\n',
    )

    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_load_config_allows_missing_docker_section_for_local_executor(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "local"\n',
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=300,
        executor="local",
        docker=None,
    )


def test_load_config_ignores_docker_section_for_local_executor(tmp_path):
    _write_config(
        tmp_path,
        "[execution]\n"
        'executor = "local"\n'
        "\n"
        "[docker]\n"
        'image = "my-cpp-cmake-image:latest"\n'
        'workdir = "/src"\n',
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=300,
        executor="local",
        docker=None,
    )


def test_load_config_treats_blank_command_strings_as_missing(tmp_path):
    _write_config(
        tmp_path,
        "[commands]\n"
        'build = "   "\n'
        'test = ""\n',
    )

    assert load_config(tmp_path) == ExecutionConfig(
        build_command=None,
        test_command=None,
        timeout_seconds=300,
    )


def test_load_analysis_config_with_source_external_file_ignores_checkout(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _write_config(repo_dir, "[policy.weights]\nmissing_tests = 0\n")

    external = tmp_path / "trusted.toml"
    external.write_text(
        "[policy.weights]\nmissing_tests = 50\n[ci]\nfail_on = \"high\"\n",
        encoding="utf-8",
    )

    policy, exec_cfg, source = load_analysis_config_with_source(
        repo_dir, include_execution=True, config_path=external
    )

    assert policy.weights.missing_tests == 50
    assert exec_cfg is not None and exec_cfg.ci_fail_on == "high"
    assert source == ConfigSource(kind="file", location=str(external))


def test_load_analysis_config_with_source_missing_explicit_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="Config file not found"):
        load_analysis_config_with_source(
            tmp_path, include_execution=False, config_path=tmp_path / "missing.toml"
        )


def test_load_analysis_config_with_source_rejects_both_path_and_ref(tmp_path):
    with pytest.raises(ConfigError, match="Cannot specify both"):
        load_analysis_config_with_source(
            tmp_path,
            include_execution=False,
            config_path=tmp_path / "trusted.toml",
            config_ref="main",
        )


def test_load_analysis_config_with_source_reads_git_ref_and_handles_missing_config(tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "README.md").write_text("# repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial without config"], check=True, capture_output=True)

    # Valid ref with no .pr-risk.toml falls back cleanly to defaults
    policy, exec_cfg, source = load_analysis_config_with_source(
        repo, include_execution=True, config_ref="main"
    )
    assert policy == RiskPolicy()
    assert exec_cfg == ExecutionConfig(None, None, 300)
    assert source.kind == "default"
    assert source.location == "main:.pr-risk.toml"
    assert source.commit_sha is not None and len(source.commit_sha) == 40

    # Commit trusted config on main
    _write_config(repo, "[policy.weights]\ncmake = 45\n")
    subprocess.run(["git", "-C", str(repo), "add", ".pr-risk.toml"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add trusted config"], check=True, capture_output=True)

    # Tamper with working tree .pr-risk.toml
    _write_config(repo, "[policy.weights]\ncmake = 0\n")

    policy2, _exec2, source2 = load_analysis_config_with_source(
        repo, include_execution=False, config_ref="main"
    )
    assert policy2.weights.cmake == 45
    assert source2.kind == "git-ref"
    assert source2.location == "main:.pr-risk.toml"
    assert source2.commit_sha is not None and len(source2.commit_sha) == 40

    # Invalid ref raises ConfigError
    with pytest.raises(ConfigError, match="Could not read missing-ref:.pr-risk.toml"):
        load_analysis_config_with_source(repo, include_execution=False, config_ref="missing-ref")


def test_load_analysis_config_include_ci_only_ignores_inactive_execution_errors(tmp_path):
    _write_config(
        tmp_path,
        '[execution]\nexecutor = "docker"\ntimeout_seconds = "invalid"\n'
        '[commands]\nbuild = 123\n'
        '[ci]\nfail_on = "medium"\n'
        '[policy.weights]\nmissing_tests = 0\n',
    )

    policy, exec_cfg, source = load_analysis_config_with_source(
        tmp_path, include_execution=False, include_ci=True
    )

    assert policy.weights.missing_tests == 0
    assert exec_cfg is not None
    assert exec_cfg.ci_fail_on == "medium"
    assert exec_cfg.build_command is None
    assert exec_cfg.test_command is None
    assert source == ConfigSource(kind="checkout", location=".pr-risk.toml")

    # Enabling execution still validates [commands]/[execution]/[docker]
    with pytest.raises(ConfigError):
        load_analysis_config_with_source(tmp_path, include_execution=True, include_ci=True)

    # include_ci still rejects invalid [ci].fail_on while ignoring inactive execution settings
    _write_config(
        tmp_path,
        '[execution]\nexecutor = "docker"\n[ci]\nfail_on = "bogus"\n',
    )
    with pytest.raises(ConfigError, match="ci.fail_on must be one of: never, medium, high"):
        load_analysis_config_with_source(tmp_path, include_execution=False, include_ci=True)

    # Explicit config_path also isolates [ci].fail_on from inactive execution settings
    external_cfg = tmp_path / "trusted.toml"
    external_cfg.write_text(
        '[execution]\nexecutor = "docker"\n[commands]\nbuild = 42\n[ci]\nfail_on = "high"\n',
        encoding="utf-8",
    )
    ext_policy, ext_exec_cfg, ext_source = load_analysis_config_with_source(
        tmp_path, include_execution=False, include_ci=True, config_path=external_cfg
    )
    assert ext_policy == RiskPolicy()
    assert ext_exec_cfg is not None and ext_exec_cfg.ci_fail_on == "high"
    assert ext_source == ConfigSource(kind="file", location=str(external_cfg))


def test_validate_config_requires_existing_file(tmp_path):
    result = validate_config(tmp_path)

    assert isinstance(result, ConfigValidationResult)
    assert result.valid is False
    assert any("Config file not found" in err and "pr-risk init" in err for err in result.errors)


def test_validate_config_accepts_full_valid_configuration(tmp_path):
    _write_config(
        tmp_path,
        "[commands]\n"
        'build = "cmake --build build"\n'
        'test = "ctest --test-dir build --output-on-failure"\n'
        "[execution]\n"
        "timeout_seconds = 180\n"
        'executor = "docker"\n'
        "[docker]\n"
        'image = "cpp-ci:latest"\n'
        'workdir = "/src"\n'
        "[ci]\n"
        'fail_on = "high"\n'
        "[policy.weights]\n"
        "cmake = 30\n"
        "[policy.thresholds]\n"
        "medium = 35\n"
        "high = 75\n"
        "[policy.limits]\n"
        "max_source_score = 20\n",
    )

    result = validate_config(tmp_path)

    assert result.valid is True
    assert result.errors == ()
    assert result.warnings == ()
    assert result.execution is not None
    assert result.execution.executor == "docker"
    assert result.execution.timeout_seconds == 180
    assert result.execution.ci_fail_on == "high"
    assert result.docker == DockerConfig(image="cpp-ci:latest", workdir="/src")
    assert result.policy is not None
    assert result.policy.weights.cmake == 30
    assert result.policy.thresholds == RiskThresholds(35, 75)


def test_validate_config_checks_docker_section_even_when_executor_is_local(tmp_path):
    # Valid [docker] alongside executor = "local" is allowed and reported
    _write_config(
        tmp_path,
        '[execution]\nexecutor = "local"\n[docker]\nimage = "cpp-ci:latest"\nworkdir = "/work"\n',
    )
    ok_result = validate_config(tmp_path)
    assert ok_result.valid is True
    assert ok_result.execution is not None and ok_result.execution.docker is None
    assert ok_result.docker == DockerConfig(image="cpp-ci:latest", workdir="/work")

    # Invalid [docker] alongside executor = "local" is caught
    _write_config(
        tmp_path,
        '[execution]\nexecutor = "local"\n[docker]\nimage = ""\nworkdir = ""\nunknown_opt = true\n',
    )
    bad_result = validate_config(tmp_path)
    assert bad_result.valid is False
    assert any("docker.image" in err for err in bad_result.errors)
    assert any("docker.workdir" in err for err in bad_result.errors)
    assert any("Unknown setting docker.unknown_opt" in err for err in bad_result.errors)

    # [docker] without image alongside executor = "local" emits warning but stays valid
    _write_config(
        tmp_path,
        '[execution]\nexecutor = "local"\n[docker]\nworkdir = "/work"\n',
    )
    warn_result = validate_config(tmp_path)
    assert warn_result.valid is True
    assert any("without docker.image" in warn for warn in warn_result.warnings)


def test_validate_config_rejects_unknown_sections_and_collects_multiple_errors(tmp_path):
    _write_config(
        tmp_path,
        "[extra]\nfoo = 1\n"
        "[commands]\nbuild = 123\nlint = \"clang-tidy\"\n"
        "[execution]\ntimeout_seconds = 0\nexecutor = \"podman\"\nretries = 2\n"
        "[ci]\nfail_on = \"low\"\nstrict = true\n"
        "[policy.thresholds]\nmedium = 80\nhigh = 50\n",
    )

    result = validate_config(tmp_path)

    assert result.valid is False
    assert any("Unknown top-level config section 'extra'" in err for err in result.errors)
    assert any("Unknown setting commands.lint" in err for err in result.errors)
    assert any("Command build must be a string" in err for err in result.errors)
    assert any("execution.timeout_seconds" in err for err in result.errors)
    assert any("execution.executor" in err for err in result.errors)
    assert any("Unknown setting execution.retries" in err for err in result.errors)
    assert any("ci.fail_on" in err for err in result.errors)
    assert any("Unknown setting ci.strict" in err for err in result.errors)
    assert any("medium < high" in err for err in result.errors)


def test_validate_config_supports_explicit_file_and_git_ref(tmp_path):
    import subprocess

    external = tmp_path / "external.toml"
    external.write_text('[commands]\nbuild = "  "\n[ci]\nfail_on = "medium"\n', encoding="utf-8")
    ext_result = validate_config(tmp_path, config_path=external)
    assert ext_result.valid is True
    assert ext_result.source == ConfigSource(kind="file", location=str(external))
    assert any("commands.build is blank" in warn for warn in ext_result.warnings)

    dir_result = validate_config(tmp_path, config_path=tmp_path)
    assert dir_result.valid is False
    assert any("is a directory" in err for err in dir_result.errors)

    with pytest.raises(ConfigError, match="Cannot specify both"):
        validate_config(tmp_path, config_path=external, config_ref="main")

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["init", "-b", "main"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test User"],
    ):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, capture_output=True)

    (repo / "README.md").write_text("# repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "no config yet"], check=True, capture_output=True)

    missing_at_ref = validate_config(repo, config_ref="main")
    assert missing_at_ref.valid is False
    assert any("Config file not found at main:.pr-risk.toml" in err for err in missing_at_ref.errors)

    _write_config(repo, '[ci]\nfail_on = "high"\n')
    subprocess.run(["git", "-C", str(repo), "add", ".pr-risk.toml"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add config"], check=True, capture_output=True)

    valid_at_ref = validate_config(repo, config_ref="main")
    assert valid_at_ref.valid is True
    assert valid_at_ref.source.kind == "git-ref"
    assert valid_at_ref.source.commit_sha is not None

    bad_ref = validate_config(repo, config_ref="nonexistent-ref")
    assert bad_ref.valid is False
    assert any("Could not read nonexistent-ref:.pr-risk.toml" in err for err in bad_ref.errors)


def test_validate_config_handles_invalid_executor_with_docker_section(tmp_path):
    # Invalid executor + invalid [docker] fields collects both errors
    _write_config(
        tmp_path,
        '[execution]\nexecutor = "podman"\n'
        '[docker]\nimage = ""\nworkdir = ""\nextra = 1\n',
    )
    res_bad = validate_config(tmp_path)
    assert res_bad.valid is False
    assert any("execution.executor" in err for err in res_bad.errors)
    assert any("docker.image" in err for err in res_bad.errors)
    assert any("docker.workdir" in err for err in res_bad.errors)
    assert any("Unknown setting docker.extra" in err for err in res_bad.errors)

    # Invalid executor + [docker] without image reports executor error and missing-image warning
    _write_config(
        tmp_path,
        '[execution]\nexecutor = "podman"\n'
        '[docker]\nworkdir = "/work"\n',
    )
    res_warn = validate_config(tmp_path)
    assert res_warn.valid is False
    assert any("execution.executor" in err for err in res_warn.errors)
    assert any("without docker.image" in warn for warn in res_warn.warnings)


def test_validate_config_rejects_non_table_sections_invalid_toml_and_bad_policy_values(tmp_path):
    # Invalid TOML syntax
    _write_config(tmp_path, "[broken\n")
    bad_toml = validate_config(tmp_path)
    assert bad_toml.valid is False
    assert any("Invalid TOML" in err for err in bad_toml.errors)

    # Non-table sections
    _write_config(
        tmp_path,
        'policy = "bad"\n'
        'commands = ["cmake"]\n'
        'execution = 123\n'
        'docker = "cpp:latest"\n'
        "ci = true\n",
    )
    non_tables = validate_config(tmp_path)
    assert non_tables.valid is False
    for section in ("policy", "commands", "execution", "docker", "ci"):
        assert any(f"Config section [{section}] must be a table" in err for err in non_tables.errors)

    # Unknown policy subsection, non-table subsection, bool weight, and out-of-range limit
    _write_config(
        tmp_path,
        "[policy]\n"
        "extra_sub = 1\n"
        'weights = "not-a-table"\n'
        "[policy.thresholds]\n"
        "medium = 0\n"
        "unknown_thresh = 10\n"
        "[policy.limits]\n"
        "max_source_score = true\n"
        "extra_limit = 5\n",
    )
    bad_policy = validate_config(tmp_path)
    assert bad_policy.valid is False
    assert any("Unknown policy setting policy.extra_sub" in err for err in bad_policy.errors)
    assert any("Config section [policy.weights] must be a table" in err for err in bad_policy.errors)
    assert any("policy.thresholds.medium" in err for err in bad_policy.errors)
    assert any("Unknown policy setting policy.thresholds.unknown_thresh" in err for err in bad_policy.errors)
    assert any("policy.limits.max_source_score" in err for err in bad_policy.errors)
    assert any("Unknown policy setting policy.limits.extra_limit" in err for err in bad_policy.errors)

    # Checkout .pr-risk.toml is a directory
    dir_repo = tmp_path / "dir_repo"
    dir_repo.mkdir()
    (dir_repo / ".pr-risk.toml").mkdir()
    dir_checkout = validate_config(dir_repo)
    assert dir_checkout.valid is False
    assert any("is a directory" in err for err in dir_checkout.errors)
