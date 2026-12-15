import argparse
import importlib.metadata
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

from pr_risk import (
    api_change,
    cmake_analysis,
    config,
    diff_stats,
    doctor,
    git_diff,
    init_config,
    markdown_report,
    recommendation,
    report,
    risk,
    runner,
)

JSON_SCHEMA_VERSION = "1.0"


def app(argv: list[str] | None = None) -> int:
    parser, subparsers = _build_parser()
    args = parser.parse_args(argv)

    if args.version:
        print(_get_version())
        return 0

    if args.command == "analyze":
        analyze_parser = subparsers["analyze"]
        try:
            executor = _validate_executor(args.executor)
        except ValueError as exc:
            analyze_parser.error(f"argument --executor: {exc}")
        if args.fail_on is not None and not args.ci:
            analyze_parser.error("argument --fail-on: requires --ci")
        if args.head is not None and args.diff_mode != "merge-base":
            analyze_parser.error("argument --head: requires --diff-mode merge-base")
        if args.config is not None and args.config_ref is not None:
            analyze_parser.error("argument --config-ref: not allowed with argument --config")
        return _run_analyze(
            args.repo,
            args.base,
            args.format,
            args.run_checks,
            executor,
            args.ci,
            args.fail_on,
            diff_mode=args.diff_mode,
            head=args.head,
            config_path=args.config,
            config_ref=args.config_ref,
            explain=args.explain,
        )

    if args.command == "init":
        return _run_init(args.repo, force=args.force)

    if args.command == "config":
        if args.config_command == "validate":
            if args.config is not None and args.config_ref is not None:
                subparsers["config_validate"].error(
                    "argument --config-ref: not allowed with argument --config"
                )
            return _run_config_validate(
                args.repo,
                config_path=args.config,
                config_ref=args.config_ref,
            )
        subparsers["config"].print_help()
        return 1

    if args.command == "doctor":
        return _run_doctor(args.repo)

    parser.print_help()
    return 1


def _build_parser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    parser = argparse.ArgumentParser(prog="pr-risk")
    parser.add_argument("--version", action="store_true", help="show package version and exit")
    subparsers = parser.add_subparsers(dest="command")

    analyze_parser = subparsers.add_parser(
        "analyze",
        help="analyze Git diff risk and optionally run configured checks",
    )
    analyze_parser.add_argument("--repo", default=".")
    analyze_parser.add_argument("--base", default="main")
    analyze_parser.add_argument("--head", default=None)
    analyze_parser.add_argument("--diff-mode", choices=git_diff.VALID_DIFF_MODES, default="working-tree")
    analyze_parser.add_argument("--config", default=None)
    analyze_parser.add_argument("--config-ref", default=None)
    analyze_parser.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    analyze_parser.add_argument("--run-checks", action="store_true", default=False)
    analyze_parser.add_argument("--executor", default=None)
    analyze_parser.add_argument("--ci", action="store_true", default=False)
    analyze_parser.add_argument("--fail-on", choices=("never", "medium", "high"), default=None)
    analyze_parser.add_argument(
        "--explain",
        action="store_true",
        default=False,
        help="generate an opt-in advisory AI evidence summary (never alters score or CI exit status)",
    )

    init_parser = subparsers.add_parser(
        "init",
        help="generate a commented starter .pr-risk.toml with basic CMake preset detection",
    )
    init_parser.add_argument(
        "--repo",
        default=".",
        help="path to repository directory (default: .)",
    )
    init_parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="overwrite an existing .pr-risk.toml",
    )

    config_parser = subparsers.add_parser(
        "config",
        help="inspect and validate .pr-risk.toml configuration",
    )
    config_subparsers = config_parser.add_subparsers(dest="config_command")
    config_validate_parser = config_subparsers.add_parser(
        "validate",
        help="validate .pr-risk.toml policy, execution, docker, and CI settings",
    )
    config_validate_parser.add_argument(
        "--repo",
        default=".",
        help="path to repository directory (default: .)",
    )
    config_validate_parser.add_argument(
        "--config",
        default=None,
        help="path to an explicit configuration file to validate",
    )
    config_validate_parser.add_argument(
        "--config-ref",
        default=None,
        help="Git ref to read .pr-risk.toml from (e.g. origin/main)",
    )

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="check local Python, Git, optional Docker, and optional LLM readiness",
    )
    doctor_parser.add_argument(
        "--repo",
        default=".",
        help="path to repository directory to inspect (default: .)",
    )

    return parser, {
        "analyze": analyze_parser,
        "init": init_parser,
        "config": config_parser,
        "config_validate": config_validate_parser,
        "doctor": doctor_parser,
    }


def _get_version() -> str:
    return importlib.metadata.version("pr-risk")


def _validate_executor(executor: str | None) -> str | None:
    if executor is None:
        return None
    if executor not in {"local", "docker"}:
        raise ValueError("must be one of: local, docker")
    return executor


def _run_analyze(
    repo: str,
    base: str,
    output_format: str,
    run_checks: bool,
    executor: str | None = None,
    ci: bool = False,
    fail_on: str | None = None,
    *,
    diff_mode: str = "working-tree",
    head: str | None = None,
    config_path: str | None = None,
    config_ref: str | None = None,
    explain: bool = False,
) -> int:
    try:
        diff_metadata = git_diff.resolve_diff_metadata(
            repo=repo, base=base, head=head, diff_mode=diff_mode
        )
        if diff_metadata is not None:
            file_changes = git_diff.get_file_changes(
                repo=repo, base=base, metadata=diff_metadata
            )
            numstat_text = git_diff.get_diff_numstat(
                repo=repo, base=base, metadata=diff_metadata
            )
            patch_text = git_diff.get_diff_patch(
                repo=repo, base=base, metadata=diff_metadata
            )
        else:
            file_changes = git_diff.get_file_changes(repo=repo, base=base)
            numstat_text = git_diff.get_diff_numstat(repo=repo, base=base)
            patch_text = git_diff.get_diff_patch(repo=repo, base=base)
        changed_files = git_diff.changed_files_from_changes(file_changes)
    except git_diff.GitDiffError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    stats = diff_stats.parse_numstat(numstat_text)
    cmake_signal_details = cmake_analysis.analyze_cmake_change_details(patch_text)
    cmake_signals = cmake_analysis.signals_from_details(cmake_signal_details)
    api_signal_details = api_change.analyze_api_change_details(patch_text)
    api_signals = api_change.signals_from_details(api_signal_details)
    execution_result = None
    repo_path = Path(repo)

    resolved_config_sha = None
    if config_ref is not None and diff_metadata is not None:
        if config_ref == diff_metadata.base_ref:
            resolved_config_sha = diff_metadata.base_sha
        elif config_ref == diff_metadata.head_ref and diff_metadata.head_sha is not None:
            resolved_config_sha = diff_metadata.head_sha

    try:
        policy, execution_config, config_source = config.load_analysis_config_with_source(
            repo_path,
            include_execution=run_checks,
            include_ci=ci and fail_on is None,
            config_path=Path(config_path) if config_path is not None else None,
            config_ref=config_ref,
            resolved_config_sha=resolved_config_sha,
        )
    except config.ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if run_checks:
        assert execution_config is not None
        if diff_mode == "merge-base" and diff_metadata is not None and diff_metadata.head_sha is not None:
            try:
                git_diff.verify_checkout_matches_commit(repo=repo, expected_sha=diff_metadata.head_sha)
            except git_diff.GitDiffError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        if executor is not None:
            execution_config = replace(execution_config, executor=executor)
        try:
            execution_result = runner.run_execution_checks(repo_path, execution_config)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    risk_kwargs: dict[str, object] = {}
    if file_changes:
        risk_kwargs["file_changes"] = file_changes
    if cmake_signals and cmake_signal_details:
        risk_kwargs["cmake_signal_details"] = cmake_signal_details
    if api_signals and api_signal_details:
        risk_kwargs["api_signal_details"] = api_signal_details

    result = risk.calculate_risk(
        changed_files,
        stats,
        cmake_signals,
        api_signals,
        execution_result=execution_result,
        policy=policy,
        **risk_kwargs,
    )

    review_recommendation = recommendation.recommend_review(result, execution_result)
    explanation = None
    if explain:
        from pr_risk import llm_summary

        explanation = llm_summary.generate_advisory_explanation(
            risk_result=result,
            recommendation=review_recommendation,
            changed_files=changed_files,
            diff_stats=stats,
            execution_result=execution_result,
        )

    include_config_source = diff_metadata is not None or config_source.kind in {"file", "git-ref"}
    report_config_source = config_source if include_config_source else None

    if output_format == "json":
        print(
            json.dumps(
                _json_report(
                    changed_files,
                    result,
                    stats,
                    cmake_signals,
                    api_signals,
                    run_checks,
                    execution_config,
                    execution_result,
                    diff_metadata=diff_metadata,
                    config_source=report_config_source,
                    explanation=explanation,
                ),
                allow_nan=False,
            )
        )
    elif output_format == "markdown":
        md_kwargs: dict[str, object] = {}
        if diff_metadata is not None:
            md_kwargs["diff_metadata"] = diff_metadata
        if report_config_source is not None:
            md_kwargs["config_source"] = report_config_source
        if explanation is not None:
            md_kwargs["explanation"] = explanation
        _write_stdout_text(
            markdown_report.render_markdown_report(
                result,
                changed_files,
                stats,
                cmake_signals,
                api_signals,
                execution_result,
                review_recommendation,
                **md_kwargs,
            )
        )
    elif run_checks:
        report_kwargs: dict[str, object] = {}
        if diff_metadata is not None:
            report_kwargs["diff_metadata"] = diff_metadata
        if report_config_source is not None:
            report_kwargs["config_source"] = report_config_source
        if explanation is not None:
            report_kwargs["explanation"] = explanation
        report.print_report(
            changed_files, result, stats, cmake_signals, api_signals, execution_result, **report_kwargs
        )
    else:
        report_kwargs = {}
        if diff_metadata is not None:
            report_kwargs["diff_metadata"] = diff_metadata
        if report_config_source is not None:
            report_kwargs["config_source"] = report_config_source
        if explanation is not None:
            report_kwargs["explanation"] = explanation
        report.print_report(changed_files, result, stats, cmake_signals, api_signals, **report_kwargs)
    if ci:
        configured_fail_on = execution_config.ci_fail_on if execution_config is not None else "never"
        return _ci_exit_code(result.level, fail_on or configured_fail_on)
    return 0


def _ci_exit_code(risk_level: str, fail_on: str) -> int:
    if fail_on == "never":
        return 0

    rank = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}
    threshold = rank[fail_on.upper()]
    return 1 if rank.get(risk_level, 0) >= threshold else 0


def _json_report(
    changed_files: list[str],
    result: risk.RiskResult,
    stats: diff_stats.DiffStats,
    cmake_signals: list[str],
    api_signals: list[str],
    run_checks: bool,
    execution_config: config.ExecutionConfig | None,
    execution_result: runner.ExecutionResult | None,
    *,
    diff_metadata: git_diff.DiffMetadata | None = None,
    config_source: config.ConfigSource | None = None,
    explanation: object | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "score": result.score,
        "uncapped_score": result.uncapped_score,
        "level": result.level,
        "recommendation": recommendation.recommend_review(result, execution_result),
        "changed_files": changed_files,
        "diff_stats": asdict(stats),
        "reasons": result.reasons,
        "evidence": [_json_evidence_item(item) for item in result.evidence],
        "patch_signals": {
            "cmake": cmake_signals,
            "api": api_signals,
        },
        "execution": _json_execution(run_checks, execution_config, execution_result),
    }
    if diff_metadata is not None or config_source is not None:
        metadata: dict[str, object] = asdict(diff_metadata) if diff_metadata is not None else {}
        if config_source is not None:
            metadata["config_source"] = asdict(config_source)
        payload["metadata"] = metadata
    if explanation is not None:
        payload["explanation"] = explanation.to_dict()  # type: ignore[attr-defined]
    return _sanitize_json_value(payload)  # type: ignore[return-value]


def _write_stdout_text(text: str) -> None:
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding:
        try:
            text.encode(encoding)
        except UnicodeEncodeError:
            text = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        except LookupError:
            pass
    print(text, end="")


def _replace_unpaired_surrogates(text: str) -> str:
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", errors="replace").decode("utf-8")


def _sanitize_json_value(value: object) -> object:
    if isinstance(value, str):
        return _replace_unpaired_surrogates(value)
    if isinstance(value, list):
        return [_sanitize_json_value(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_json_value(item) for item in value]
    if isinstance(value, dict):
        return {
            _replace_unpaired_surrogates(str(key)): _sanitize_json_value(item)
            for key, item in value.items()
        }
    return value


def _json_evidence_item(item: risk.EvidenceItem) -> dict[str, object]:
    return {
        "id": item.id,
        "kind": item.kind,
        "rule": item.rule,
        "category": item.category,
        "file": item.file,
        "old_file": item.old_file,
        "old_lines": list(item.old_lines),
        "new_lines": list(item.new_lines),
        "observation": item.observation,
        "points": item.points,
        "confidence": item.confidence,
        "related_ids": list(item.related_ids),
    }


def _json_execution(
    run_checks: bool,
    execution_config: config.ExecutionConfig | None,
    execution_result: runner.ExecutionResult | None,
) -> dict[str, object]:
    if not run_checks:
        return {"run": False}

    if execution_config is None or execution_result is None:
        return {"run": True}

    return {
        "run": True,
        "executor": execution_result.executor,
        "build": _json_build_execution(execution_config, execution_result),
        "test": _json_test_execution(execution_config, execution_result),
    }


def _json_build_execution(
    execution_config: config.ExecutionConfig,
    execution_result: runner.ExecutionResult,
) -> dict[str, object]:
    if execution_config.build_command is None:
        return {"configured": False}

    return _json_command_execution(execution_result.build, execution_config.build_command)


def _json_test_execution(
    execution_config: config.ExecutionConfig,
    execution_result: runner.ExecutionResult,
) -> dict[str, object]:
    if execution_config.test_command is None:
        return {
            "configured": False,
            "skipped": False,
            "skip_reason": None,
        }

    if execution_result.test_skipped:
        return {
            "configured": True,
            "command": execution_config.test_command,
            "exit_code": None,
            "timed_out": False,
            "duration_seconds": None,
            "skipped": True,
            "skip_reason": execution_result.test_skip_reason,
        }

    result = _json_command_execution(execution_result.test, execution_config.test_command)
    result["skipped"] = False
    result["skip_reason"] = None
    return result


def _json_command_execution(
    command_result: runner.CommandResult | None,
    command: str,
) -> dict[str, object]:
    if command_result is None:
        return {
            "configured": True,
            "command": command,
            "exit_code": None,
            "timed_out": False,
            "duration_seconds": None,
        }

    return {
        "configured": True,
        "command": command_result.command,
        "exit_code": command_result.exit_code,
        "timed_out": command_result.timed_out,
        "duration_seconds": command_result.duration_seconds,
    }


def _run_init(repo: str, *, force: bool = False) -> int:
    try:
        result = init_config.init_config_file(Path(repo), force=force)
    except init_config.InitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    verb = "Overwrote" if result.overwritten else "Created"
    print(f"{verb} {result.config_path}")

    detection = result.detection
    if detection.source_files:
        sources = ", ".join(detection.source_files)
        detected_parts: list[str] = []
        if detection.build_presets:
            detected_parts.append(f"build={', '.join(detection.build_presets[:3])}")
        if detection.test_presets:
            detected_parts.append(f"test={', '.join(detection.test_presets[:3])}")
        if detection.configure_presets:
            detected_parts.append(f"configure={', '.join(detection.configure_presets[:3])}")
        if detected_parts:
            print(f"Detected CMake presets ({sources}): {'; '.join(detected_parts)}")

    for warning in detection.warnings:
        print(f"warning: {warning}", file=sys.stderr)

    print("Next step: review the generated file and run 'pr-risk config validate'.")
    return 0


def _run_config_validate(
    repo: str,
    *,
    config_path: str | None = None,
    config_ref: str | None = None,
) -> int:
    result = config.validate_config(
        Path(repo),
        config_path=Path(config_path) if config_path is not None else None,
        config_ref=config_ref,
    )
    source_label = _format_config_source(result.source)

    if not result.valid:
        print(f"Config INVALID ({source_label})", file=sys.stderr)
        for error in result.errors:
            print(f"  - {error}", file=sys.stderr)
        for warning in result.warnings:
            print(f"  warning: {warning}", file=sys.stderr)
        return 1

    assert result.execution is not None
    assert result.policy is not None

    print(f"Config OK ({source_label})")
    print(
        f"  Executor: {result.execution.executor} "
        f"(timeout: {result.execution.timeout_seconds}s)"
    )
    build_status = "configured" if result.execution.build_command else "not configured"
    test_status = "configured" if result.execution.test_command else "not configured"
    print(f"  Commands: build={build_status}, test={test_status}")
    if result.docker is not None:
        print(
            f"  Docker: configured (image={result.docker.image}, "
            f"workdir={result.docker.workdir})"
        )
    else:
        print("  Docker: not configured")
    print(f"  CI fail_on: {result.execution.ci_fail_on}")
    print(
        f"  Policy thresholds: medium={result.policy.thresholds.medium}, "
        f"high={result.policy.thresholds.high}"
    )
    for warning in result.warnings:
        print(f"  warning: {warning}")
    return 0


def _format_config_source(source: config.ConfigSource) -> str:
    if source.kind == "git-ref" and source.location:
        if source.commit_sha:
            return f"{source.location} @ {source.commit_sha[:12]}"
        return source.location
    if source.location:
        return source.location
    return source.kind


def _run_doctor(repo: str) -> int:
    doctor_report = doctor.run_doctor(Path(repo))
    print(doctor.render_doctor_report(doctor_report), end="")
    return 0 if doctor_report.healthy else 1


if __name__ == "__main__":
    raise SystemExit(app())
