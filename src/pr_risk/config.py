from dataclasses import dataclass, fields
from pathlib import Path
import tomllib

from pr_risk import git_diff
from pr_risk.risk import RiskLimits, RiskPolicy, RiskThresholds, RiskWeights


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class ConfigSource:
    kind: str
    location: str | None = None
    commit_sha: str | None = None


@dataclass(frozen=True)
class DockerConfig:
    image: str | None
    workdir: str = "/workspace"


@dataclass(frozen=True)
class ExecutionConfig:
    build_command: str | None
    test_command: str | None
    timeout_seconds: int
    executor: str = "local"
    docker: DockerConfig | None = None
    ci_fail_on: str = "never"


@dataclass(frozen=True)
class ConfigValidationResult:
    valid: bool
    source: ConfigSource
    policy: RiskPolicy | None = None
    execution: ExecutionConfig | None = None
    docker: DockerConfig | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


_ALLOWED_TOP_LEVEL_SECTIONS = frozenset({"ci", "commands", "docker", "execution", "policy"})
_ALLOWED_COMMANDS_KEYS = frozenset({"build", "test"})
_ALLOWED_EXECUTION_KEYS = frozenset({"timeout_seconds", "executor"})
_ALLOWED_DOCKER_KEYS = frozenset({"image", "workdir"})
_ALLOWED_CI_KEYS = frozenset({"fail_on"})


def load_config(repo_path: Path) -> ExecutionConfig:
    return _parse_execution_config(_read_config(repo_path))


def load_policy(repo_path: Path) -> RiskPolicy:
    return _parse_policy(_read_config(repo_path))


def load_analysis_config(
    repo_path: Path, *, include_execution: bool, include_ci: bool = False
) -> tuple[RiskPolicy, ExecutionConfig | None]:
    """Validate the policy and any active execution or CI settings from one TOML read."""
    policy, execution_config, _source = load_analysis_config_with_source(
        repo_path, include_execution=include_execution, include_ci=include_ci
    )
    return policy, execution_config


def load_analysis_config_with_source(
    repo_path: Path,
    *,
    include_execution: bool,
    include_ci: bool = False,
    config_path: Path | None = None,
    config_ref: str | None = None,
    resolved_config_sha: str | None = None,
) -> tuple[RiskPolicy, ExecutionConfig | None, ConfigSource]:
    """Load and validate policy and active execution or CI settings from checkout, file, or Git ref."""
    if config_path is not None and config_ref is not None:
        raise ConfigError("Cannot specify both config_path and config_ref")

    if config_path is not None:
        config_data, source = _read_explicit_config_file(config_path)
    elif config_ref is not None:
        config_data, source = _read_config_from_ref(
            repo_path, config_ref, resolved_sha=resolved_config_sha
        )
    else:
        config_data, source = _read_checkout_config(repo_path)

    policy = _parse_policy(config_data)
    if include_execution:
        execution_config: ExecutionConfig | None = _parse_execution_config(config_data)
    elif include_ci:
        execution_config = ExecutionConfig(
            build_command=None,
            test_command=None,
            timeout_seconds=300,
            ci_fail_on=_parse_ci_fail_on(config_data),
        )
    else:
        execution_config = None
    return policy, execution_config, source


def _parse_ci_fail_on(config_data: dict[str, object]) -> str:
    return _ci_fail_on(_table(config_data, "ci"))


def _parse_execution_config(config_data: dict[str, object]) -> ExecutionConfig:
    commands = _table(config_data, "commands")
    execution = _table(config_data, "execution")
    ci = _table(config_data, "ci")
    executor = _executor(execution)

    return ExecutionConfig(
        build_command=_optional_command(commands, "build"),
        test_command=_optional_command(commands, "test"),
        timeout_seconds=_timeout_seconds(execution),
        executor=executor,
        docker=_docker_config(config_data, executor),
        ci_fail_on=_ci_fail_on(ci),
    )


def _read_config(repo_path: Path) -> dict[str, object]:
    config_data, _source = _read_checkout_config(repo_path)
    return config_data


def _read_checkout_config(repo_path: Path) -> tuple[dict[str, object], ConfigSource]:
    config_path = repo_path / ".pr-risk.toml"
    try:
        with config_path.open("rb") as config_file:
            return tomllib.load(config_file), ConfigSource(kind="checkout", location=".pr-risk.toml")
    except FileNotFoundError:
        return {}, ConfigSource(kind="default")
    except (ValueError, RecursionError) as exc:
        raise ConfigError(f"Invalid TOML in {config_path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Could not read {config_path}: {exc.strerror}") from exc


def _read_explicit_config_file(config_path: Path) -> tuple[dict[str, object], ConfigSource]:
    try:
        with config_path.open("rb") as config_file:
            return tomllib.load(config_file), ConfigSource(kind="file", location=str(config_path))
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {config_path}") from exc
    except (ValueError, RecursionError) as exc:
        raise ConfigError(f"Invalid TOML in {config_path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Could not read {config_path}: {exc.strerror}") from exc


def _read_config_from_ref(
    repo_path: Path,
    config_ref: str,
    *,
    resolved_sha: str | None = None,
) -> tuple[dict[str, object], ConfigSource]:
    location = f"{config_ref}:.pr-risk.toml"
    lookup_ref = resolved_sha or config_ref
    try:
        commit_sha, raw_bytes = git_diff.read_file_at_ref(str(repo_path), lookup_ref, ".pr-risk.toml")
    except git_diff.GitDiffError as exc:
        raise ConfigError(f"Could not read {location}: {exc}") from exc

    if raw_bytes is None:
        return {}, ConfigSource(kind="default", location=location, commit_sha=commit_sha)

    try:
        text = raw_bytes.decode("utf-8")
        return tomllib.loads(text), ConfigSource(kind="git-ref", location=location, commit_sha=commit_sha)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ConfigError(f"Invalid TOML in {location}: {exc}") from exc


def _parse_policy(config_data: dict[str, object]) -> RiskPolicy:
    policy = _table(config_data, "policy")
    _reject_unknown_keys(policy, "policy", {field.name for field in fields(RiskPolicy)})
    weights = RiskWeights(**_policy_values(policy, "weights", RiskWeights))
    thresholds = RiskThresholds(**_policy_values(policy, "thresholds", RiskThresholds, minimum=1))
    if thresholds.medium >= thresholds.high:
        raise ConfigError("policy.thresholds must satisfy 1 <= medium < high <= 100")
    limits = RiskLimits(**_policy_values(policy, "limits", RiskLimits))
    return RiskPolicy(weights=weights, thresholds=thresholds, limits=limits)


def _policy_values(
    policy: dict[str, object],
    name: str,
    section_type: type[RiskWeights | RiskThresholds | RiskLimits],
    minimum: int = 0,
) -> dict[str, int]:
    section = f"policy.{name}"
    values = _table(policy, name, section=section)
    _reject_unknown_keys(values, section, {field.name for field in fields(section_type)})
    parsed = {}
    for key, value in values.items():
        if type(value) is not int or not minimum <= value <= 100:
            raise ConfigError(f"{section}.{key} must be an integer between {minimum} and 100")
        parsed[key] = value
    return parsed


def _reject_unknown_keys(
    values: dict[str, object],
    section: str,
    allowed_keys: set[str],
) -> None:
    unknown = sorted(values.keys() - allowed_keys)
    if unknown:
        raise ConfigError(f"Unknown policy setting {section}.{unknown[0]}")


def _table(
    config_data: dict[str, object],
    name: str,
    *,
    section: str | None = None,
) -> dict[str, object]:
    value = config_data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"Config section [{section or name}] must be a table")
    return value


def _optional_command(commands: dict[str, object], name: str) -> str | None:
    value = commands.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"Command {name} must be a string")

    command = value.strip()
    if not command:
        return None
    return command


def _timeout_seconds(execution: dict[str, object]) -> int:
    value = execution.get("timeout_seconds", 300)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError("execution.timeout_seconds must be a positive integer")
    if value <= 0:
        raise ConfigError("execution.timeout_seconds must be positive")
    return value


def _executor(execution: dict[str, object]) -> str:
    value = execution.get("executor", "local")
    if not isinstance(value, str):
        raise ConfigError("execution.executor must be one of: local, docker")

    executor = value.strip()
    if executor not in {"local", "docker"}:
        raise ConfigError("execution.executor must be one of: local, docker")
    return executor


def _ci_fail_on(ci: dict[str, object]) -> str:
    value = ci.get("fail_on", "never")
    if not isinstance(value, str):
        raise ConfigError("ci.fail_on must be one of: never, medium, high")

    fail_on = value.strip()
    if fail_on not in {"never", "medium", "high"}:
        raise ConfigError("ci.fail_on must be one of: never, medium, high")
    return fail_on


def _docker_config(config_data: dict[str, object], executor: str) -> DockerConfig | None:
    if executor != "docker":
        return None

    docker = _table(config_data, "docker")
    image = _docker_image(docker)
    return DockerConfig(
        image=image,
        workdir=_docker_workdir(docker),
    )


def _docker_image(docker: dict[str, object]) -> str:
    value = docker.get("image")
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("docker.image is required when execution.executor is docker")
    return value.strip()


def _docker_workdir(docker: dict[str, object]) -> str:
    value = docker.get("workdir", "/workspace")
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("docker.workdir must be a non-empty string")
    return value.strip()


def validate_config(
    repo_path: Path,
    *,
    config_path: Path | None = None,
    config_ref: str | None = None,
) -> ConfigValidationResult:
    """Strictly validate a configuration file from checkout, explicit path, or Git ref.

    Unlike `load_analysis_config_with_source`, a missing configuration file is
    reported as a validation error, unknown keys/sections are rejected, and
    `[docker]` is validated whenever present or selected by `execution.executor`.
    """
    if config_path is not None and config_ref is not None:
        raise ConfigError("Cannot specify both config_path and config_ref")

    try:
        config_data, source = _read_required_config(
            repo_path, config_path=config_path, config_ref=config_ref
        )
    except ConfigError as exc:
        fallback_source = _fallback_source(repo_path, config_path=config_path, config_ref=config_ref)
        return ConfigValidationResult(
            valid=False,
            source=fallback_source,
            errors=(str(exc),),
        )

    errors: list[str] = []
    warnings: list[str] = []

    for unknown_section in sorted(config_data.keys() - _ALLOWED_TOP_LEVEL_SECTIONS):
        errors.append(
            f"Unknown top-level config section '{unknown_section}' "
            "(allowed: ci, commands, docker, execution, policy)"
        )

    policy = _validate_policy_section(config_data, errors)
    build_cmd, test_cmd = _validate_commands_section(config_data, errors, warnings)
    timeout_seconds, executor = _validate_execution_section(config_data, errors)
    docker_cfg = _validate_docker_section(config_data, executor, errors, warnings)
    ci_fail_on = _validate_ci_section(config_data, errors)

    if errors:
        return ConfigValidationResult(
            valid=False,
            source=source,
            errors=tuple(errors),
            warnings=tuple(warnings),
        )

    assert policy is not None
    assert timeout_seconds is not None
    assert executor is not None
    assert ci_fail_on is not None

    execution_config = ExecutionConfig(
        build_command=build_cmd,
        test_command=test_cmd,
        timeout_seconds=timeout_seconds,
        executor=executor,
        docker=docker_cfg if executor == "docker" else None,
        ci_fail_on=ci_fail_on,
    )
    return ConfigValidationResult(
        valid=True,
        source=source,
        policy=policy,
        execution=execution_config,
        docker=docker_cfg,
        errors=(),
        warnings=tuple(warnings),
    )


def _fallback_source(
    repo_path: Path,
    *,
    config_path: Path | None,
    config_ref: str | None,
) -> ConfigSource:
    if config_path is not None:
        return ConfigSource(kind="file", location=str(config_path))
    if config_ref is not None:
        return ConfigSource(kind="git-ref", location=f"{config_ref}:.pr-risk.toml")
    return ConfigSource(kind="checkout", location=str(repo_path / ".pr-risk.toml"))


def _read_required_config(
    repo_path: Path,
    *,
    config_path: Path | None,
    config_ref: str | None,
) -> tuple[dict[str, object], ConfigSource]:
    if config_path is not None:
        if config_path.exists() and config_path.is_dir():
            raise ConfigError(f"Config path is a directory: {config_path}")
        return _read_explicit_config_file(config_path)

    if config_ref is not None:
        config_data, source = _read_config_from_ref(repo_path, config_ref)
        if source.kind == "default":
            raise ConfigError(f"Config file not found at {config_ref}:.pr-risk.toml")
        return config_data, source

    checkout_path = repo_path / ".pr-risk.toml"
    if not checkout_path.exists():
        raise ConfigError(
            f"Config file not found: {checkout_path} (run 'pr-risk init' to create one)"
        )
    if checkout_path.is_dir():
        raise ConfigError(f"Config path is a directory: {checkout_path}")
    return _read_checkout_config(repo_path)


def _collect_unknown_keys(
    values: dict[str, object],
    section: str,
    allowed_keys: set[str] | frozenset[str],
    errors: list[str],
    *,
    label: str = "setting",
) -> None:
    for key in sorted(values.keys() - allowed_keys):
        errors.append(f"Unknown {label} {section}.{key}")


def _validate_policy_section(
    config_data: dict[str, object],
    errors: list[str],
) -> RiskPolicy | None:
    try:
        policy_table = _table(config_data, "policy")
    except ConfigError as exc:
        errors.append(str(exc))
        return None

    allowed_policy_sections = {field.name for field in fields(RiskPolicy)}
    _collect_unknown_keys(
        policy_table, "policy", allowed_policy_sections, errors, label="policy setting"
    )

    weights = _validate_policy_subsection(policy_table, "weights", RiskWeights, errors)
    thresholds = _validate_policy_subsection(
        policy_table, "thresholds", RiskThresholds, errors, minimum=1
    )
    if thresholds is not None and thresholds.medium >= thresholds.high:
        errors.append("policy.thresholds must satisfy 1 <= medium < high <= 100")
    limits = _validate_policy_subsection(policy_table, "limits", RiskLimits, errors)

    if weights is None or thresholds is None or limits is None:
        return None
    return RiskPolicy(weights=weights, thresholds=thresholds, limits=limits)


def _validate_policy_subsection(
    policy_table: dict[str, object],
    name: str,
    section_type: type[RiskWeights | RiskThresholds | RiskLimits],
    errors: list[str],
    *,
    minimum: int = 0,
):
    section = f"policy.{name}"
    try:
        values = _table(policy_table, name, section=section)
    except ConfigError as exc:
        errors.append(str(exc))
        return None

    allowed = {field.name for field in fields(section_type)}
    _collect_unknown_keys(values, section, allowed, errors, label="policy setting")

    parsed: dict[str, int] = {}
    had_value_error = False
    for key, value in values.items():
        if key not in allowed:
            continue
        if type(value) is not int or not minimum <= value <= 100:
            errors.append(f"{section}.{key} must be an integer between {minimum} and 100")
            had_value_error = True
        else:
            parsed[key] = value

    if had_value_error:
        return None
    return section_type(**parsed)


def _validate_commands_section(
    config_data: dict[str, object],
    errors: list[str],
    warnings: list[str],
) -> tuple[str | None, str | None]:
    try:
        commands = _table(config_data, "commands")
    except ConfigError as exc:
        errors.append(str(exc))
        return None, None

    _collect_unknown_keys(commands, "commands", _ALLOWED_COMMANDS_KEYS, errors)

    parsed: dict[str, str | None] = {"build": None, "test": None}
    for name in ("build", "test"):
        raw_value = commands.get(name)
        if isinstance(raw_value, str) and not raw_value.strip():
            warnings.append(f"commands.{name} is blank and will be treated as not configured")
        try:
            parsed[name] = _optional_command(commands, name)
        except ConfigError as exc:
            errors.append(str(exc))
    return parsed["build"], parsed["test"]


def _validate_execution_section(
    config_data: dict[str, object],
    errors: list[str],
) -> tuple[int | None, str | None]:
    try:
        execution = _table(config_data, "execution")
    except ConfigError as exc:
        errors.append(str(exc))
        return None, None

    _collect_unknown_keys(execution, "execution", _ALLOWED_EXECUTION_KEYS, errors)

    timeout_seconds: int | None = None
    try:
        timeout_seconds = _timeout_seconds(execution)
    except ConfigError as exc:
        errors.append(str(exc))

    executor: str | None = None
    try:
        executor = _executor(execution)
    except ConfigError as exc:
        errors.append(str(exc))

    return timeout_seconds, executor


def _validate_docker_section(
    config_data: dict[str, object],
    executor: str | None,
    errors: list[str],
    warnings: list[str],
) -> DockerConfig | None:
    docker_present = "docker" in config_data
    docker_required = executor == "docker"
    if not docker_present and not docker_required:
        return None

    try:
        docker = _table(config_data, "docker")
    except ConfigError as exc:
        errors.append(str(exc))
        return None

    _collect_unknown_keys(docker, "docker", _ALLOWED_DOCKER_KEYS, errors)

    workdir: str | None = None
    try:
        workdir = _docker_workdir(docker)
    except ConfigError as exc:
        errors.append(str(exc))

    image: str | None = None
    if docker_required:
        try:
            image = _docker_image(docker)
        except ConfigError as exc:
            errors.append(str(exc))
    elif "image" in docker:
        raw_image = docker.get("image")
        if not isinstance(raw_image, str) or not raw_image.strip():
            errors.append("docker.image must be a non-empty string")
        else:
            image = raw_image.strip()
    else:
        warnings.append(
            "Config section [docker] is present without docker.image "
            "(required when using --executor docker)"
        )

    if image is None or workdir is None:
        return None
    return DockerConfig(image=image, workdir=workdir)


def _validate_ci_section(
    config_data: dict[str, object],
    errors: list[str],
) -> str | None:
    try:
        ci = _table(config_data, "ci")
    except ConfigError as exc:
        errors.append(str(exc))
        return None

    _collect_unknown_keys(ci, "ci", _ALLOWED_CI_KEYS, errors)

    try:
        return _ci_fail_on(ci)
    except ConfigError as exc:
        errors.append(str(exc))
        return None
