from dataclasses import FrozenInstanceError

import pytest

from pr_risk.api_change import ApiSignalDetail
from pr_risk.cmake_analysis import CMakeSignalDetail
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import FileChange
from pr_risk.risk import (
    EvidenceItem,
    RiskLimits,
    RiskPolicy,
    RiskResult,
    RiskThresholds,
    RiskWeights,
    calculate_risk,
)
from pr_risk.runner import CommandResult, ExecutionResult


class ExecutionResultStub:
    def __init__(self, build=None, test=None):
        self.build = build
        self.test = test


class CommandResultStub:
    def __init__(self, exit_code=None, timed_out=False):
        self.exit_code = exit_code
        self.timed_out = timed_out


@pytest.mark.parametrize(
    ("command", "timed_out", "penalty", "reason"),
    [
        ("build", False, 31, "Build failed"),
        ("test", False, 34, "Tests failed"),
        ("build", True, 12, "Build command timed out"),
        ("test", True, 17, "Test command timed out"),
    ],
)
@pytest.mark.parametrize("files", [[], ["tests/test_only.py"]])
def test_policy_execution_weights_apply_per_outcome(files, command, timed_out, penalty, reason):
    policy = RiskPolicy(
        weights=RiskWeights(build_failure=31, test_failure=34, build_timeout=12, test_timeout=17),
        thresholds=RiskThresholds(medium=10, high=30),
    )
    execution_result = ExecutionResultStub(
        **{command: CommandResultStub(exit_code=1, timed_out=timed_out)}
    )

    result = calculate_risk(files, execution_result=execution_result, policy=policy)

    assert (result.score, result.level, result.reasons) == (
        penalty,
        "HIGH" if penalty >= 30 else "MEDIUM",
        [reason] if files else ["No changed files", reason],
    )
    assert sum(item.points for item in result.evidence) == penalty


def test_no_changed_files_has_no_tests_risk():
    result = calculate_risk([])

    assert result == RiskResult(
        score=0,
        level="LOW",
        reasons=["No changed files"],
    )
    assert "No test files changed" not in result.reasons


def test_empty_diff_with_no_commands_configured_keeps_no_changed_files_reason():
    result = calculate_risk(
        [],
        execution_result=ExecutionResultStub(build=None, test=None),
    )

    assert result == RiskResult(
        score=0,
        level="LOW",
        reasons=["No changed files"],
    )


def test_empty_diff_with_build_failure_adds_execution_risk():
    result = calculate_risk(
        [],
        execution_result=ExecutionResultStub(build=CommandResultStub(exit_code=1)),
    )

    assert result.score == 30
    assert result.level == "LOW"
    assert result.reasons == ["No changed files", "Build failed"]


def test_empty_diff_with_test_failure_adds_execution_risk():
    result = calculate_risk(
        [],
        execution_result=ExecutionResultStub(test=CommandResultStub(exit_code=1)),
    )

    assert result.score == 25
    assert result.level == "LOW"
    assert result.reasons == ["No changed files", "Tests failed"]


def test_empty_diff_with_build_timeout_adds_execution_risk():
    result = calculate_risk(
        [],
        execution_result=ExecutionResultStub(build=CommandResultStub(timed_out=True)),
    )

    assert result.score == 20
    assert result.level == "LOW"
    assert result.reasons == ["No changed files", "Build command timed out"]


def test_empty_diff_with_test_timeout_adds_execution_risk():
    result = calculate_risk(
        [],
        execution_result=ExecutionResultStub(test=CommandResultStub(timed_out=True)),
    )

    assert result.score == 20
    assert result.level == "LOW"
    assert result.reasons == ["No changed files", "Test command timed out"]


def test_cmake_header_and_source_files_add_expected_score():
    result = calculate_risk(
        [
            "CMakeLists.txt",
            "include/widget.hpp",
            "src/widget.cpp",
            "tests/test_widget.cpp",
        ]
    )

    assert result.score == 65
    assert result.level == "MEDIUM"
    assert result.reasons == [
        "Build system files changed",
        "Header/API files changed",
        "Source implementation files changed",
        "Production code changed",
        "Public API directory changed",
    ]


def test_build_system_files_add_expected_reason():
    result = calculate_risk(["src/CMakeLists.txt", "cmake/toolchain.cmake", "tests/build.py"])

    assert result.score == 35
    assert result.level == "LOW"
    assert result.reasons == [
        "Build system files changed",
        "Production code changed",
        "Build configuration directory changed",
    ]


def test_header_api_files_add_expected_reason():
    result = calculate_risk(
        [
            "include/a.h",
            "include/b.hpp",
            "include/c.hh",
            "include/d.hxx",
            "tests/test_headers.py",
        ]
    )

    assert result.score == 30
    assert result.level == "LOW"
    assert result.reasons == [
        "Header/API files changed",
        "Public API directory changed",
    ]


def test_source_implementation_files_add_expected_reason():
    result = calculate_risk(
        [
            "src/a.c",
            "src/b.cc",
            "src/c.cpp",
            "src/d.cxx",
            "tests/test_sources.py",
        ]
    )

    assert result.score == 30
    assert result.level == "LOW"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
    ]


def test_source_file_score_is_capped_at_25():
    result = calculate_risk(
        [
            "src/a.cpp",
            "src/b.cc",
            "src/c.cxx",
            "src/d.c",
            "src/e.cpp",
            "src/f.cpp",
            "tests/test_sources.cpp",
        ]
    )

    assert result.score == 35
    assert result.level == "LOW"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
    ]


def test_no_test_files_changed_adds_10_points():
    result = calculate_risk(["src/widget.cpp"])

    assert result.score == 25
    assert result.level == "LOW"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "No test files changed",
    ]


def test_non_empty_low_risk_files_return_low_with_reason():
    result = calculate_risk(["tests/test_only.py"])

    assert result.score == 0
    assert result.level == "LOW"
    assert result.reasons == ["Only low-risk files changed"]


def test_production_directories_add_expected_reason():
    result = calculate_risk(["lib/widget.txt", "tests/test_widget.py"])

    assert result.score == 10
    assert result.level == "LOW"
    assert result.reasons == ["Production code changed"]


def test_public_api_directory_adds_expected_reason():
    result = calculate_risk(["include/api.txt", "tests/test_api.py"])

    assert result.score == 10
    assert result.level == "LOW"
    assert result.reasons == ["Public API directory changed"]


def test_build_configuration_directory_adds_expected_reason():
    result = calculate_risk(["cmake/presets.txt", "tests/test_build.py"])

    assert result.score == 10
    assert result.level == "LOW"
    assert result.reasons == ["Build configuration directory changed"]


def test_vendor_dependency_directories_add_expected_reason():
    result = calculate_risk(["third_party/package.txt", "vendor/lib.txt", "tests/test_deps.py"])

    assert result.score == 10
    assert result.level == "LOW"
    assert result.reasons == ["Vendor/dependency files changed"]


def test_docs_only_changes_stay_low_without_missing_test_reason():
    result = calculate_risk(["docs/guide.txt", "README", "notes.md", "nested/readme.markdown"])

    assert result.score == 0
    assert result.level == "LOW"
    assert result.reasons == ["Only documentation files changed"]
    assert "No test files changed" not in result.reasons


def test_docs_only_changes_stay_low_with_churn_stats():
    result = calculate_risk(
        ["docs/guide.md", "README.md"],
        DiffStats(files_changed=2, lines_added=900, lines_deleted=100, total_churn=1000),
    )

    assert result.score == 0
    assert result.level == "LOW"
    assert result.reasons == ["Only documentation files changed"]


def test_no_patch_signals_preserves_existing_behavior():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        cmake_signals=[],
        api_signals=[],
    )

    assert result.score == 20
    assert result.level == "LOW"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
    ]


def test_one_non_sensitive_cmake_signal_adds_category_score():
    result = calculate_risk(["tests/test_only.py"], cmake_signals=["CMake minimum version changed"])

    assert result.score == 15
    assert result.level == "LOW"
    assert result.reasons == ["CMake patch signals detected"]


def test_multiple_non_sensitive_cmake_signals_are_not_overcounted():
    result = calculate_risk(
        ["tests/test_only.py"],
        cmake_signals=[
            "CMake minimum version changed",
            "Compiler options changed",
            "Install rules changed",
        ],
    )

    assert result.score == 15
    assert result.reasons == ["CMake patch signals detected"]


def test_one_sensitive_cmake_signal_adds_category_and_sensitive_score():
    result = calculate_risk(["tests/test_only.py"], cmake_signals=["Link dependencies changed"])

    assert result.score == 35
    assert result.level == "LOW"
    assert result.reasons == [
        "CMake patch signals detected",
        "Build/link/package configuration changed",
    ]


def test_multiple_sensitive_cmake_signals_are_not_overcounted():
    result = calculate_risk(
        ["tests/test_only.py"],
        cmake_signals=[
            "Library target changed",
            "Executable target changed",
            "Link dependencies changed",
            "Package dependency changed",
        ],
    )

    assert result.score == 35
    assert result.reasons == [
        "CMake patch signals detected",
        "Build/link/package configuration changed",
    ]


def test_one_api_signal_adds_category_score():
    result = calculate_risk(
        ["tests/test_only.py"],
        api_signals=["API-like header change detected in include/widget.hpp"],
    )

    assert result.score == 15
    assert result.level == "LOW"
    assert result.reasons == ["API-like header changes detected"]


def test_multiple_api_signals_are_not_overcounted():
    result = calculate_risk(
        ["tests/test_only.py"],
        api_signals=[
            "API-like header change detected in include/widget.hpp",
            "API-like header change detected in include/gadget.hpp",
            "API-like header change detected in include/detail.hpp",
        ],
    )

    assert result.score == 15
    assert result.reasons == ["API-like header changes detected"]


def test_cmake_and_api_signals_score_together():
    result = calculate_risk(
        ["tests/test_only.py"],
        cmake_signals=["Link dependencies changed"],
        api_signals=["API-like header change detected in include/widget.hpp"],
    )

    assert result.score == 50
    assert result.level == "MEDIUM"
    assert result.reasons == [
        "CMake patch signals detected",
        "Build/link/package configuration changed",
        "API-like header changes detected",
    ]


def test_score_cap_still_applies_with_patch_signal_scoring():
    result = calculate_risk(
        [
            "cmake/toolchain.cmake",
            "include/widget.h",
            "src/a.cpp",
            "src/b.cpp",
            "src/c.cpp",
            "src/d.cpp",
            "src/e.cpp",
        ],
        cmake_signals=["Link dependencies changed"],
        api_signals=["API-like header change detected in include/widget.h"],
    )

    assert result.score == 100
    assert result.level == "HIGH"
    assert result.reasons == [
        "Build system files changed",
        "Header/API files changed",
        "Source implementation files changed",
        "Production code changed",
        "Public API directory changed",
        "Build configuration directory changed",
        "No test files changed",
        "CMake patch signals detected",
        "Build/link/package configuration changed",
        "API-like header changes detected",
    ]


def test_empty_diff_ignores_patch_signals():
    result = calculate_risk(
        [],
        cmake_signals=["Link dependencies changed"],
        api_signals=["API-like header change detected in include/widget.hpp"],
    )

    assert result == RiskResult(score=0, level="LOW", reasons=["No changed files"])


def test_docs_only_changes_stay_low_with_patch_signals():
    result = calculate_risk(
        ["README.md", "docs/guide.md"],
        cmake_signals=["Link dependencies changed"],
        api_signals=["API-like header change detected in include/widget.hpp"],
    )

    assert result.score == 0
    assert result.level == "LOW"
    assert result.reasons == ["Only documentation files changed"]


def test_tests_directory_counts_as_test_file_change():
    result = calculate_risk(["tests/widget.cpp"])

    assert result.score == 5
    assert result.level == "LOW"
    assert result.reasons == ["Source implementation files changed"]


def test_test_prefix_counts_as_test_file_change():
    result = calculate_risk(["src/test_widget.cpp"])

    assert result.score == 15
    assert result.level == "LOW"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
    ]


def test_test_suffixes_count_as_test_file_changes():
    cases = [
        ("src/widget_test.c", 15, "LOW", ["Source implementation files changed", "Production code changed"]),
        ("src/widget_test.cc", 15, "LOW", ["Source implementation files changed", "Production code changed"]),
        ("src/widget_test.cpp", 15, "LOW", ["Source implementation files changed", "Production code changed"]),
        ("src/widget_test.cxx", 15, "LOW", ["Source implementation files changed", "Production code changed"]),
        ("include/widget_test.h", 30, "LOW", ["Header/API files changed", "Public API directory changed"]),
        ("include/widget_test.hpp", 30, "LOW", ["Header/API files changed", "Public API directory changed"]),
        ("include/widget_test.hh", 30, "LOW", ["Header/API files changed", "Public API directory changed"]),
        ("include/widget_test.hxx", 30, "LOW", ["Header/API files changed", "Public API directory changed"]),
        ("tools/widget_test.py", 0, "LOW", ["Only low-risk files changed"]),
    ]

    for path, score, level, reasons in cases:
        result = calculate_risk([path])

        assert result.score == score
        assert result.level == level
        assert result.reasons == reasons
        assert "No test files changed" not in result.reasons


def test_singular_test_directory_does_not_count_as_test_file_change():
    result = calculate_risk(["test/widget.cpp"])

    assert result.score == 15
    assert result.level == "LOW"
    assert result.reasons == [
        "Source implementation files changed",
        "No test files changed",
    ]


def test_score_is_capped_at_100_and_high_risk():
    result = calculate_risk(
        [
            "cmake/toolchain.cmake",
            "include/widget.h",
            "src/a.cpp",
            "src/b.cpp",
            "src/c.cpp",
            "src/d.cpp",
            "src/e.cpp",
        ]
    )

    assert result.score == 100
    assert result.level == "HIGH"
    assert result.reasons == [
        "Build system files changed",
        "Header/API files changed",
        "Source implementation files changed",
        "Production code changed",
        "Public API directory changed",
        "Build configuration directory changed",
        "No test files changed",
    ]


def test_total_churn_thresholds_are_tiered():
    cases = [
        (99, 20, ["Source implementation files changed", "Production code changed"]),
        (
            100,
            30,
            [
                "Source implementation files changed",
                "Production code changed",
                "Large diff: 100 changed lines",
            ],
        ),
        (
            300,
            40,
            [
                "Source implementation files changed",
                "Production code changed",
                "Large diff: 300 changed lines",
            ],
        ),
        (
            700,
            50,
            [
                "Source implementation files changed",
                "Production code changed",
                "Large diff: 700 changed lines",
            ],
        ),
    ]

    for total_churn, expected_score, expected_reasons in cases:
        result = calculate_risk(
            ["src/widget.cpp", "tests/test_widget.cpp"],
            DiffStats(files_changed=2, lines_added=total_churn, lines_deleted=0, total_churn=total_churn),
        )

        assert result.score == expected_score
        assert result.reasons == expected_reasons


def test_total_churn_thresholds_are_not_cumulative():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        DiffStats(files_changed=2, lines_added=800, lines_deleted=0, total_churn=800),
    )

    assert result.score == 50
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Large diff: 800 changed lines",
    ]


def test_files_changed_thresholds_are_tiered():
    cases = [
        (9, 0, ["Only low-risk files changed"]),
        (
            10,
            15,
            [
                "Many files changed: 10 files",
            ],
        ),
        (
            25,
            25,
            [
                "Many files changed: 25 files",
            ],
        ),
    ]

    for files_changed, expected_score, expected_reasons in cases:
        result = calculate_risk(
            ["tests/test_only.py"],
            DiffStats(files_changed=files_changed, lines_added=1, lines_deleted=0, total_churn=1),
        )

        assert result.score == expected_score
        assert result.reasons == expected_reasons


def test_files_changed_thresholds_are_not_cumulative():
    result = calculate_risk(
        ["tests/test_only.py"],
        DiffStats(files_changed=30, lines_added=1, lines_deleted=0, total_churn=1),
    )

    assert result.score == 25
    assert result.reasons == ["Many files changed: 30 files"]


def test_score_cap_still_applies_with_churn_scoring():
    result = calculate_risk(
        [
            "cmake/toolchain.cmake",
            "include/widget.h",
            "src/a.cpp",
            "src/b.cpp",
            "src/c.cpp",
            "src/d.cpp",
            "src/e.cpp",
        ],
        DiffStats(files_changed=30, lines_added=800, lines_deleted=0, total_churn=800),
    )

    assert result.score == 100
    assert result.level == "HIGH"
    assert result.reasons == [
        "Build system files changed",
        "Header/API files changed",
        "Source implementation files changed",
        "Production code changed",
        "Public API directory changed",
        "Build configuration directory changed",
        "No test files changed",
        "Large diff: 800 changed lines",
        "Many files changed: 30 files",
    ]


def test_build_failure_increases_score():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            build=CommandResultStub(exit_code=1),
        ),
    )

    assert result.score == 50
    assert result.level == "MEDIUM"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Build failed",
    ]


def test_execution_scoring_works_with_docker_executor_result():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResult(
            build=CommandResult(
                name="build",
                command="build",
                exit_code=1,
                stdout="",
                stderr="",
                timed_out=False,
                duration_seconds=1.0,
            ),
            test=None,
            executor="docker",
        ),
    )

    assert result.score == 50
    assert result.level == "MEDIUM"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Build failed",
    ]


def test_test_failure_increases_score():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            test=CommandResultStub(exit_code=1),
        ),
    )

    assert result.score == 45
    assert result.level == "MEDIUM"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Tests failed",
    ]


def test_build_timeout_increases_score():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            build=CommandResultStub(timed_out=True),
        ),
    )

    assert result.score == 40
    assert result.level == "MEDIUM"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Build command timed out",
    ]


def test_test_timeout_increases_score():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            test=CommandResultStub(timed_out=True),
        ),
    )

    assert result.score == 40
    assert result.level == "MEDIUM"
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Test command timed out",
    ]


def test_timeout_is_not_double_counted_as_failure():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            build=CommandResultStub(exit_code=1, timed_out=True),
            test=CommandResultStub(exit_code=1, timed_out=True),
        ),
    )

    assert result.score == 60
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Build command timed out",
        "Test command timed out",
    ]


def test_build_passes_and_test_times_out_adds_timeout_only():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            build=CommandResultStub(exit_code=0),
            test=CommandResultStub(timed_out=True),
        ),
    )

    assert result.score == 40
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Test command timed out",
    ]


def test_build_times_out_and_test_skipped_adds_build_timeout_only():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            build=CommandResultStub(timed_out=True),
            test=None,
        ),
    )

    assert result.score == 40
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Build command timed out",
    ]


def test_test_skipped_because_build_failed_does_not_add_test_penalty():
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(
            build=CommandResultStub(exit_code=1),
            test=None,
        ),
    )

    assert result.score == 50
    assert result.reasons == [
        "Source implementation files changed",
        "Production code changed",
        "Build failed",
    ]


def test_execution_result_none_leaves_score_unchanged():
    baseline = calculate_risk(["src/widget.cpp", "tests/test_widget.cpp"])
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=None,
    )

    assert result == baseline


def test_no_commands_configured_leaves_score_unchanged():
    baseline = calculate_risk(["src/widget.cpp", "tests/test_widget.cpp"])
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        execution_result=ExecutionResultStub(build=None, test=None),
    )

    assert result == baseline


def test_score_cap_still_applies_with_execution_scoring():
    result = calculate_risk(
        [
            "cmake/toolchain.cmake",
            "include/widget.h",
            "src/a.cpp",
            "src/b.cpp",
            "src/c.cpp",
            "src/d.cpp",
            "src/e.cpp",
        ],
        execution_result=ExecutionResultStub(
            build=CommandResultStub(exit_code=1),
            test=CommandResultStub(exit_code=1),
        ),
    )

    assert result.score == 100
    assert result.level == "HIGH"
    assert result.reasons == [
        "Build system files changed",
        "Header/API files changed",
        "Source implementation files changed",
        "Production code changed",
        "Public API directory changed",
        "Build configuration directory changed",
        "No test files changed",
        "Build failed",
        "Tests failed",
    ]


def test_level_boundaries():
    assert calculate_risk(["tests/test_only.py"]).level == "LOW"
    assert calculate_risk(["src/a.cpp", "tests/test_a.cpp"]).level == "LOW"
    assert (
        calculate_risk(["CMakeLists.txt", "include/a.hpp", "tests/test_a.py"]).level
        == "MEDIUM"
    )
    assert calculate_risk(["CMakeLists.txt", "include/a.hpp", "src/a.cpp"]).level == "HIGH"


def test_policy_applies_file_weights_and_source_cap_without_removing_reasons():
    policy = RiskPolicy(
        weights=RiskWeights(cmake=11, header_api=12, source_file=10, missing_tests=0),
        limits=RiskLimits(max_source_score=20),
    )

    result = calculate_risk(
        ["CMakeLists.txt", "widget.hpp", "a.cpp", "b.cpp", "c.cpp"],
        policy=policy,
    )

    assert (result.score, result.level, result.reasons) == (
        43,
        "MEDIUM",
        [
            "Build system files changed",
            "Header/API files changed",
            "Source implementation files changed",
            "No test files changed",
        ],
    )
    assert sum(item.points for item in result.evidence) == 43
    assert any(item.rule == "missing_tests" and item.points == 0 for item in result.evidence)


@pytest.mark.parametrize("score, level", [(29, "LOW"), (30, "MEDIUM"), (59, "MEDIUM"), (60, "HIGH")])
def test_policy_threshold_boundaries(score, level):
    policy = RiskPolicy(
        weights=RiskWeights(missing_tests=score),
        thresholds=RiskThresholds(medium=30, high=60),
    )

    result = calculate_risk(["settings.ini"], policy=policy)
    assert (result.score, result.level, result.reasons) == (score, level, ["No test files changed"])
    assert sum(item.points for item in result.evidence) == score


@pytest.mark.parametrize("files, score, level, reasons", [
    ([], 85, "HIGH", ["No changed files", "Build failed"]),
    (["README.md"], 85, "HIGH", ["Only documentation files changed", "Build failed"]),
    (["widget.hpp"], 100, "HIGH", ["Header/API files changed", "No test files changed", "Build failed"]),
])
def test_policy_preserves_empty_diff_docs_only_and_score_cap(files, score, level, reasons):
    policy = RiskPolicy(
        weights=RiskWeights(build_failure=85),
        thresholds=RiskThresholds(medium=40, high=80),
    )

    result = calculate_risk(
        files,
        execution_result=ExecutionResultStub(build=CommandResultStub(exit_code=1)),
        policy=policy,
    )
    assert (result.score, result.level, result.reasons) == (score, level, reasons)
    assert min(sum(item.points for item in result.evidence), 100) == score
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_evidence_items_separate_scoring_from_observations_and_expose_uncapped_score():
    cmake_details = [
        CMakeSignalDetail(
            signal="Link dependencies changed",
            command="target_link_libraries",
            file_path="CMakeLists.txt",
            old_lines=(10,),
            new_lines=(12, 18),
        ),
        CMakeSignalDetail(
            signal="Package dependency changed",
            command="find_package",
            file_path="cmake/deps.cmake",
            new_lines=(4,),
        ),
    ]
    api_details = [
        ApiSignalDetail(
            signal="API-like header change detected in include/network.hpp",
            file_path="include/network.hpp",
            old_lines=(42,),
            new_lines=(58,),
            declaration_kinds=("function",),
            old_file_path="include/old_net.hpp",
        ),
        ApiSignalDetail(
            signal="API-like header change detected in include/auth.hpp",
            file_path="include/auth.hpp",
            new_lines=(9,),
            declaration_kinds=("struct",),
        ),
    ]
    kwargs = dict(
        changed_files=["CMakeLists.txt", "include/network.hpp", "include/auth.hpp", "src/widget.cpp"],
        diff_stats=DiffStats(files_changed=12, lines_added=200, lines_deleted=150, total_churn=350),
        cmake_signals=["Link dependencies changed", "Package dependency changed"],
        api_signals=[d.signal for d in api_details],
        execution_result=ExecutionResultStub(build=CommandResultStub(exit_code=1)),
        cmake_signal_details=cmake_details,
        api_signal_details=api_details,
    )

    first = calculate_risk(**kwargs)
    second = calculate_risk(**kwargs)

    assert first == second
    assert first.score == 100
    # Uncapped: cmake(15) + header(20) + src(5) + dir_src(10) + dir_inc(10) + missing_tests(10)
    #           + cmake_patch(15) + sensitive_cmake(20) + api_patch(15) + large_diff(20) + many_files(15) + build_fail(30) = 185
    assert first.uncapped_score == 185
    assert sum(item.points for item in first.evidence) == 185
    assert sum(item.points for item in first.evidence if item.kind == "scoring") == 185
    assert all(item.points == 0 for item in first.evidence if item.kind == "observation")

    by_id = {item.id: item for item in first.evidence}
    assert by_id["CMAKE-001"].kind == "scoring"
    assert by_id["CMAKE-001"].rule == "cmake_files_changed"
    assert by_id["CMAKE-001"].file == "CMakeLists.txt"
    assert by_id["CMAKE-001"].points == 15
    assert by_id["CMAKE-001"].confidence == "deterministic"

    # CMake observations carry old/new line references and 0 points; scoring items reference them
    assert by_id["CMAKE-002"].kind == "observation"
    assert by_id["CMAKE-002"].file == "CMakeLists.txt"
    assert by_id["CMAKE-002"].old_lines == (10,)
    assert by_id["CMAKE-002"].new_lines == (12, 18)
    assert by_id["CMAKE-002"].points == 0

    assert by_id["CMAKE-003"].kind == "observation"
    assert by_id["CMAKE-003"].file == "cmake/deps.cmake"
    assert by_id["CMAKE-003"].new_lines == (4,)
    assert by_id["CMAKE-003"].points == 0

    assert by_id["CMAKE-004"].kind == "scoring"
    assert by_id["CMAKE-004"].rule == "cmake_patch_signals"
    assert by_id["CMAKE-004"].file is None
    assert by_id["CMAKE-004"].points == 15
    assert by_id["CMAKE-004"].related_ids == ("CMAKE-002", "CMAKE-003")

    assert by_id["CMAKE-005"].kind == "scoring"
    assert by_id["CMAKE-005"].rule == "sensitive_cmake_patch_signals"
    assert by_id["CMAKE-005"].file is None
    assert by_id["CMAKE-005"].points == 20
    assert by_id["CMAKE-005"].related_ids == ("CMAKE-002", "CMAKE-003")

    # API observations treat both headers symmetrically (0 points each); category rule carries +15
    assert by_id["API-002"].kind == "observation"
    assert by_id["API-002"].file == "include/network.hpp"
    assert by_id["API-002"].old_file == "include/old_net.hpp"
    assert by_id["API-002"].old_lines == (42,)
    assert by_id["API-002"].new_lines == (58,)
    assert by_id["API-002"].points == 0

    assert by_id["API-003"].kind == "observation"
    assert by_id["API-003"].file == "include/auth.hpp"
    assert by_id["API-003"].old_file is None
    assert by_id["API-003"].old_lines == ()
    assert by_id["API-003"].new_lines == (9,)
    assert by_id["API-003"].points == 0

    assert by_id["API-004"].kind == "scoring"
    assert by_id["API-004"].rule == "api_patch_signals"
    assert by_id["API-004"].file is None
    assert by_id["API-004"].points == 15
    assert by_id["API-004"].related_ids == ("API-002", "API-003")

    assert by_id["EXEC-001"].kind == "scoring"
    assert by_id["EXEC-001"].rule == "build_failed"
    assert by_id["EXEC-001"].points == 30
    assert by_id["EXEC-001"].confidence == "execution"

    with pytest.raises(FrozenInstanceError):
        first.evidence[0].points = 0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("command", "timed_out", "expected_score", "expected_reason", "expected_rule"),
    [
        ("build", False, 30, "Build failed", "build_failed"),
        ("test", False, 25, "Tests failed", "tests_failed"),
        ("build", True, 20, "Build command timed out", "build_timed_out"),
        ("test", True, 20, "Test command timed out", "test_timed_out"),
    ],
)
def test_docs_only_applies_execution_penalties_and_emits_exec_evidence(
    command, timed_out, expected_score, expected_reason, expected_rule
):
    execution_result = ExecutionResultStub(
        **{command: CommandResultStub(exit_code=None if timed_out else 1, timed_out=timed_out)}
    )

    result = calculate_risk(
        ["README.md", "docs/guide.md"],
        diff_stats=DiffStats(files_changed=2, lines_added=900, lines_deleted=100, total_churn=1000),
        execution_result=execution_result,
    )

    assert result.score == expected_score
    assert result.uncapped_score == expected_score
    assert result.level == "LOW"
    assert result.reasons == ["Only documentation files changed", expected_reason]
    assert len(result.evidence) == 1
    assert result.evidence[0].id == "EXEC-001"
    assert result.evidence[0].rule == expected_rule
    assert result.evidence[0].points == expected_score
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_docs_only_passing_execution_stays_zero_without_static_penalties():
    result = calculate_risk(
        ["README.md", "docs/guide.md"],
        diff_stats=DiffStats(files_changed=2, lines_added=900, lines_deleted=100, total_churn=1000),
        execution_result=ExecutionResultStub(
            build=CommandResultStub(exit_code=0),
            test=CommandResultStub(exit_code=0),
        ),
    )

    assert result == RiskResult(
        score=0,
        level="LOW",
        reasons=["Only documentation files changed"],
        evidence=[],
        uncapped_score=0,
    )


@pytest.mark.parametrize(
    ("path", "expected_reason"),
    [
        ("docs/CMakeLists.txt", "Build system files changed"),
        ("docs/helpers.cmake", "Build system files changed"),
        ("docs/example.cpp", "Source implementation files changed"),
        ("docs/example.hpp", "Header/API files changed"),
        ("README.cpp", "Source implementation files changed"),
    ],
)
def test_non_doc_build_and_cpp_files_under_docs_are_not_treated_as_docs_only(path, expected_reason):
    result = calculate_risk([path])

    assert "Only documentation files changed" not in result.reasons
    assert expected_reason in result.reasons
    assert "No test files changed" in result.reasons
    assert result.score > 0
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_renamed_source_file_is_not_double_counted_when_file_changes_provided():
    changes = [FileChange(status="R", path="src/new.cpp", old_path="src/old.cpp")]
    result = calculate_risk(
        ["src/old.cpp", "src/new.cpp"],
        DiffStats(files_changed=1, lines_added=0, lines_deleted=0, total_churn=0),
        file_changes=changes,
    )

    # 1 logical source file (+5) + src/ dir (+10) + missing_tests (+10) = 25 (not 30)
    assert result.score == 25
    assert result.uncapped_score == 25
    assert result.level == "LOW"
    src_evidence = [item for item in result.evidence if item.rule == "source_files_changed"]
    assert len(src_evidence) == 1
    assert src_evidence[0].points == 5
    assert src_evidence[0].file == "src/new.cpp"
    assert src_evidence[0].old_file == "src/old.cpp"
    assert src_evidence[0].observation == "Source implementation files changed (src/old.cpp -> src/new.cpp)"
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_deleting_test_file_does_not_waive_missing_tests():
    changes = [
        FileChange(status="M", path="src/widget.cpp"),
        FileChange(status="D", path="tests/test_widget.cpp"),
    ]
    result = calculate_risk(
        ["src/widget.cpp", "tests/test_widget.cpp"],
        file_changes=changes,
    )

    # 2 source files (+10) + src/ dir (+10) + missing_tests (+10) = 30
    assert result.score == 30
    assert result.level == "LOW"
    assert "No test files changed" in result.reasons
    assert any(item.rule == "missing_tests" and item.points == 10 for item in result.evidence)
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_renaming_test_file_out_of_tests_does_not_waive_missing_tests():
    changes = [FileChange(status="R", path="docs/notes.md", old_path="tests/test_widget.cpp")]
    result = calculate_risk(
        ["tests/test_widget.cpp", "docs/notes.md"],
        file_changes=changes,
    )

    # 1 logical source file (+5) + missing_tests (+10) = 15
    assert result.score == 15
    assert "No test files changed" in result.reasons
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_renaming_test_file_within_tests_waives_missing_tests_without_double_counting_source():
    changes = [FileChange(status="R", path="tests/test_new.cpp", old_path="tests/test_old.cpp")]
    result = calculate_risk(
        ["tests/test_old.cpp", "tests/test_new.cpp"],
        file_changes=changes,
    )

    # 1 logical source file (+5), missing_tests waived
    assert result.score == 5
    assert "No test files changed" not in result.reasons
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_zero_weights_and_zero_max_source_score_preserve_reasons_and_evidence_invariant():
    policy = RiskPolicy(
        weights=RiskWeights(
            cmake=0,
            header_api=0,
            source_file=0,
            missing_tests=0,
            build_failure=0,
            test_failure=0,
            build_timeout=0,
            test_timeout=0,
        ),
        limits=RiskLimits(max_source_score=0),
    )

    result = calculate_risk(
        ["CMakeLists.txt", "widget.hpp", "widget.cpp"],
        execution_result=ExecutionResultStub(build=CommandResultStub(exit_code=1)),
        policy=policy,
    )

    assert result.score == 0
    assert result.uncapped_score == 0
    assert result.level == "LOW"
    assert "Only low-risk files changed" not in result.reasons
    assert result.reasons == [
        "Build system files changed",
        "Header/API files changed",
        "Source implementation files changed",
        "No test files changed",
        "Build failed",
    ]
    assert all(item.kind == "scoring" and item.points == 0 for item in result.evidence)
    assert sum(item.points for item in result.evidence) == result.uncapped_score


@pytest.mark.parametrize(
    ("medium", "high", "score", "expected_level"),
    [
        (1, 2, 0, "LOW"),
        (1, 2, 1, "MEDIUM"),
        (1, 2, 2, "HIGH"),
        (99, 100, 98, "LOW"),
        (99, 100, 99, "MEDIUM"),
        (99, 100, 100, "HIGH"),
    ],
)
def test_extreme_threshold_boundaries(medium, high, score, expected_level):
    policy = RiskPolicy(
        weights=RiskWeights(missing_tests=score),
        thresholds=RiskThresholds(medium=medium, high=high),
    )
    result = calculate_risk(["settings.ini"], policy=policy)
    assert result.score == score
    assert result.level == expected_level
    assert sum(item.points for item in result.evidence) == result.uncapped_score


def test_rename_source_edge_cases_non_source_to_source_multiple_and_empty_path():
    # Non-source -> source rename counts as 1 logical source file with old_file provenance
    non_src_to_src = calculate_risk(
        ["docs/draft.txt", "src/new.cpp"],
        file_changes=[FileChange(status="R", path="src/new.cpp", old_path="docs/draft.txt")],
    )
    src_ev = [item for item in non_src_to_src.evidence if item.rule == "source_files_changed"]
    assert len(src_ev) == 1
    assert src_ev[0].points == 5
    assert src_ev[0].file == "src/new.cpp"
    assert src_ev[0].old_file == "docs/draft.txt"
    assert src_ev[0].observation == "Source implementation files changed (docs/draft.txt -> src/new.cpp)"
    assert sum(item.points for item in non_src_to_src.evidence) == non_src_to_src.uncapped_score

    # Multiple renames count once each with file=None, old_file=None
    multi_rename = calculate_risk(
        ["src/old1.cpp", "src/new1.cpp", "src/old2.cpp", "src/new2.cpp"],
        file_changes=[
            FileChange(status="R", path="src/new1.cpp", old_path="src/old1.cpp"),
            FileChange(status="R", path="src/new2.cpp", old_path="src/old2.cpp"),
        ],
    )
    multi_ev = [item for item in multi_rename.evidence if item.rule == "source_files_changed"]
    assert len(multi_ev) == 1
    assert multi_ev[0].points == 10
    assert multi_ev[0].file is None
    assert multi_ev[0].old_file is None
    assert multi_ev[0].observation == (
        "Source implementation files changed (2 files: src/old1.cpp -> src/new1.cpp, src/old2.cpp -> src/new2.cpp)"
    )
    assert sum(item.points for item in multi_rename.evidence) == multi_rename.uncapped_score

    # Degenerate rename with empty destination path normalizes file=None without trailing arrow
    missing_new = calculate_risk(
        ["src/old.cpp"],
        file_changes=[FileChange(status="R", path="", old_path="src/old.cpp")],
    )
    missing_ev = [item for item in missing_new.evidence if item.rule == "source_files_changed"]
    assert len(missing_ev) == 1
    assert missing_ev[0].points == 5
    assert missing_ev[0].file is None
    assert missing_ev[0].old_file == "src/old.cpp"
    assert missing_ev[0].observation == "Source implementation files changed (src/old.cpp)"
    assert sum(item.points for item in missing_new.evidence) == missing_new.uncapped_score

    # Degenerate rename with identical paths sets old_file=None
    same_path = calculate_risk(
        ["src/same.cpp"],
        file_changes=[FileChange(status="R", path="src/same.cpp", old_path="src/same.cpp")],
    )
    same_ev = [item for item in same_path.evidence if item.rule == "source_files_changed"]
    assert len(same_ev) == 1
    assert same_ev[0].file == "src/same.cpp"
    assert same_ev[0].old_file is None
    assert same_ev[0].observation == "Source implementation files changed (src/same.cpp)"
    assert sum(item.points for item in same_path.evidence) == same_path.uncapped_score


def test_copy_status_test_file_waiver_semantics():
    # Copy into tests/ waives missing_tests
    copy_to_test = calculate_risk(
        ["src/widget.cpp", "tests/test_copy.cpp"],
        file_changes=[
            FileChange(status="M", path="src/widget.cpp"),
            FileChange(status="C", path="tests/test_copy.cpp", old_path="src/widget.cpp"),
        ],
    )
    assert "No test files changed" not in copy_to_test.reasons
    assert sum(item.points for item in copy_to_test.evidence) == copy_to_test.uncapped_score

    # Copy from tests/ to docs/ does not waive missing_tests
    copy_from_test_to_docs = calculate_risk(
        ["src/widget.cpp", "docs/notes.md"],
        file_changes=[
            FileChange(status="M", path="src/widget.cpp"),
            FileChange(status="C", path="docs/notes.md", old_path="tests/test_widget.cpp"),
        ],
    )
    assert "No test files changed" in copy_from_test_to_docs.reasons
    assert sum(item.points for item in copy_from_test_to_docs.evidence) == copy_from_test_to_docs.uncapped_score


def test_v091_calibrated_defaults_ranking_and_thresholds():
    # Frozen v0.9.1 calibrated defaults (see BENCHMARKS.md)
    assert RiskWeights() == RiskWeights(
        cmake=15,
        header_api=20,
        source_file=5,
        missing_tests=10,
        build_failure=30,
        test_failure=25,
        build_timeout=20,
        test_timeout=20,
    )
    assert RiskThresholds() == RiskThresholds(medium=40, high=70)
    assert RiskLimits() == RiskLimits(max_source_score=25)

    # Trivial CMake edit without patch signals stays LOW (15 + 10 = 25);
    # adding a CMake patch signal elevates it to MEDIUM (40).
    trivial_cmake = calculate_risk(["CMakeLists.txt"])
    assert (trivial_cmake.score, trivial_cmake.level) == (25, "LOW")

    cmake_with_signal = calculate_risk(
        ["CMakeLists.txt"],
        cmake_signals=["Compile definitions changed"],
    )
    assert (cmake_with_signal.score, cmake_with_signal.level) == (40, "MEDIUM")

    # Untested public header edit stays MEDIUM (20 + 10 + 10 = 40),
    # while a tested public header API change ranks strictly higher (20 + 5 + 10 + 15 = 50).
    trivial_header = calculate_risk(["include/widget.hpp"])
    assert (trivial_header.score, trivial_header.level) == (40, "MEDIUM")

    tested_api_change = calculate_risk(
        ["include/widget.hpp", "tests/test_widget.cpp"],
        api_signals=["API-like header change detected in include/widget.hpp"],
    )
    assert (tested_api_change.score, tested_api_change.level) == (50, "MEDIUM")
    assert tested_api_change.score > trivial_header.score
