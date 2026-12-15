from html.parser import HTMLParser
import re

from markdown_it import MarkdownIt

from pr_risk.config import ConfigSource
from pr_risk.diff_stats import DiffStats
from pr_risk.git_diff import DiffMetadata
from pr_risk.llm_summary import CitedClaim, ExplanationResult, LLMSummary
from pr_risk.markdown_report import render_markdown_report
from pr_risk.risk import EvidenceItem, RiskResult
from pr_risk.runner import CommandResult, ExecutionResult


def test_render_markdown_report_includes_core_sections():
    output = render_markdown_report(
        risk_result=RiskResult(
            score=82,
            level="HIGH",
            reasons=[
                "CMake/build files changed",
                "API-like header changes detected",
                "Build failed",
            ],
        ),
        changed_files=["src/foo.cpp", "include/foo.hpp"],
        diff_stats=DiffStats(
            files_changed=2,
            lines_added=120,
            lines_deleted=20,
            total_churn=140,
            binary_files_changed=0,
        ),
        cmake_signals=["build target changed"],
        api_signals=["public header changed"],
        execution_result=ExecutionResult(
            build=_command_result("build", exit_code=1, duration_seconds=8.2),
            test=None,
            executor="docker",
            test_skipped=True,
            test_skip_reason="Build failed",
        ),
        recommendation="do_not_merge_until_build_passes",
    )

    assert "## PR Risk Report" in output
    assert "**Risk:** HIGH - 82/100" in output
    assert "**Recommendation:** Do not merge until build passes." in output
    assert "### Reasons" in output
    assert "- CMake/build files changed" in output
    assert "- API-like header changes detected" in output
    assert "- Build failed" in output
    assert "### Changed Files" in output
    assert "- src/foo.cpp" in output
    assert "- include/foo.hpp" in output
    assert "### Diff Stats" in output
    assert "- Files changed: 2" in output
    assert "- Lines added: 120" in output
    assert "- Lines deleted: 20" in output
    assert "- Total churn: 140" in output
    assert "- Binary files changed: 0" in output
    assert "### Patch Signals" in output
    assert "- CMake: build target changed" in output
    assert "- API: public header changed" in output
    assert "### Execution Checks" in output
    assert "Executor: docker" in output
    assert "- Build: failed (exit code 1, 8.2s)" in output
    assert "- Test: skipped (Build failed)" in output
    assert "### Limitations" in output
    assert "- Static heuristic analysis only." in output
    assert "- Configured checks depend on repository-provided commands." in output
    assert "- stdout/stderr are not included in this report." in output


def test_render_markdown_report_says_no_changed_files():
    output = render_markdown_report(
        risk_result=RiskResult(score=0, level="LOW", reasons=["No changed files"]),
        changed_files=[],
        diff_stats=DiffStats(0, 0, 0, 0),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
    )

    assert "### Changed Files\n_No changed files._" in output


def test_render_markdown_report_no_patch_signals_exact_text():
    output = render_markdown_report(
        risk_result=RiskResult(score=0, level="LOW", reasons=["No changed files"]),
        changed_files=[],
        diff_stats=DiffStats(0, 0, 0, 0),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
    )

    assert "### Patch Signals\n_None detected._" in output


def test_render_markdown_report_omits_execution_checks_when_not_run():
    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["reason"]),
        changed_files=["src/widget.cpp"],
        diff_stats=DiffStats(1, 10, 2, 12),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
    )

    assert "### Execution Checks" not in output
    assert "Executor:" not in output


def test_render_markdown_report_does_not_include_stdout_or_stderr():
    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["reason"]),
        changed_files=["src/widget.cpp"],
        diff_stats=DiffStats(1, 10, 2, 12),
        cmake_signals=[],
        api_signals=[],
        execution_result=ExecutionResult(
            build=_command_result(
                "build",
                exit_code=0,
                duration_seconds=1.2,
                stdout="secret stdout",
                stderr="secret stderr",
            ),
            test=None,
        ),
        recommendation="normal_review",
    )

    assert "secret stdout" not in output
    assert "secret stderr" not in output


def test_render_markdown_report_includes_analysis_metadata_when_provided():
    metadata = DiffMetadata(
        diff_mode="merge-base",
        base_ref="origin/main",
        base_sha="a" * 40,
        head_ref="HEAD",
        head_sha="b" * 40,
        merge_base_sha="c" * 40,
    )
    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["reason"]),
        changed_files=["src/widget.cpp"],
        diff_stats=DiffStats(1, 10, 2, 12),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
        diff_metadata=metadata,
        config_source=ConfigSource(kind="git-ref", location="origin/main:.pr-risk.toml", commit_sha="a" * 40),
    )

    assert "### Analysis Metadata" in output
    assert "- Diff mode: `merge-base`" in output
    assert f"- Base: `origin/main` (`{'a' * 40}`)" in output
    assert f"- Head: `HEAD` (`{'b' * 40}`)" in output
    assert f"- Merge base: `{'c' * 40}`" in output
    assert f"- Config source: `git-ref` (`origin/main:.pr-risk.toml`, `{'a' * 40}`)" in output


def test_render_markdown_report_includes_structured_evidence_table_and_uncapped_score():
    output = render_markdown_report(
        risk_result=RiskResult(
            score=100,
            uncapped_score=140,
            level="HIGH",
            reasons=["Header/API files changed", "API-like header changes detected"],
            evidence=[
                EvidenceItem(
                    id="API-001",
                    rule="header_api_files_changed",
                    category="api",
                    file="include/widget.hpp",
                    old_file=None,
                    old_lines=(),
                    new_lines=(),
                    observation="Header/API files changed (include/widget.hpp)",
                    points=25,
                    confidence="deterministic",
                    kind="scoring",
                ),
                EvidenceItem(
                    id="API-002",
                    rule="api_patch_signal",
                    category="api",
                    file="include/widget.hpp",
                    old_file="include/old_widget.hpp",
                    old_lines=(42,),
                    new_lines=(58,),
                    observation="API-like header change detected in include/widget.hpp (function)",
                    points=0,
                    confidence="heuristic",
                    kind="observation",
                ),
                EvidenceItem(
                    id="API-003",
                    rule="api_patch_signals",
                    category="api",
                    file=None,
                    old_file=None,
                    old_lines=(),
                    new_lines=(),
                    observation="API-like header changes detected (include/widget.hpp)",
                    points=15,
                    confidence="heuristic",
                    kind="scoring",
                    related_ids=("API-002",),
                ),
            ],
        ),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 2, 0, 2),
        cmake_signals=[],
        api_signals=["API-like header change detected in include/widget.hpp"],
        execution_result=None,
        recommendation="require_senior_review",
    )

    assert "**Risk:** HIGH - 100/100 (uncapped: 140)" in output
    assert "### Evidence" in output
    assert "| ID | Kind | Rule | Points | Confidence | Location | Observation |" in output
    assert "| `API-001` | scoring | `header_api_files_changed` | +25 | deterministic | `include/widget.hpp` | Header/API files changed (include/widget.hpp) |" in output
    assert "| `API-002` | observation | `api_patch_signal` | — | heuristic | `include/old_widget.hpp -> include/widget.hpp (old:42, new:58)` | API-like header change detected in include/widget.hpp (function) |" in output
    assert "| `API-003` | scoring | `api_patch_signals` | +15 | heuristic | — | API-like header changes detected (include/widget.hpp) (refs: `API-002`) |" in output
    assert "### AI Evidence Summary (Advisory)" not in output


def test_render_markdown_report_includes_advisory_explanation_on_success():
    explanation = ExplanationResult(
        status="ok",
        provider="openai",
        model="gpt-4o-mini",
        summary=LLMSummary(
            executive_summary="Public header changes warrant careful review.\n## Fake Heading",
            reviewer_focus_areas=(
                CitedClaim(text="Inspect include/widget.hpp signature change.", evidence_ids=("API-001",)),
            ),
            potential_regression_hypotheses=(
                CitedClaim(text="Callers using old signature might fail to compile.", evidence_ids=("API-001",)),
            ),
            suggested_tests=(
                CitedClaim(text="Add header compatibility build test.", evidence_ids=("API-001",)),
            ),
            referenced_evidence_ids=("API-001",),
            provider="openai",
            model="gpt-4o-mini",
        ),
    )

    output = render_markdown_report(
        risk_result=RiskResult(score=40, level="MEDIUM", reasons=["Header/API files changed"]),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 2, 1, 3),
        cmake_signals=[],
        api_signals=["API-like header change detected in include/widget.hpp"],
        execution_result=None,
        recommendation="careful_review",
        explanation=explanation,
    )

    assert "### AI Evidence Summary (Advisory)" in output
    assert "> Advisory AI interpretation grounded in deterministic evidence above." in output
    assert "- **Provider:** `openai` (`gpt-4o-mini`)" in output
    assert "#### Executive Summary" in output
    assert "\n## Fake Heading\n" not in output
    assert r"- Public header changes warrant careful review. \#\# Fake Heading" in output
    assert "#### Reviewer Focus Areas" in output
    assert "- Inspect include/widget.hpp signature change. (Evidence: `API-001`)" in output
    assert "#### Potential Regression Scenarios (Hypotheses)" in output
    assert "- **Hypothesis:** Callers using old signature might fail to compile. (Evidence: `API-001`)" in output
    assert "#### Suggested Additional Tests" in output
    assert "- Add header compatibility build test. (Evidence: `API-001`)" in output
    assert "#### Referenced Evidence IDs" in output
    assert "- `API-001`" in output
    assert output.index("### AI Evidence Summary (Advisory)") < output.index("### Limitations")


def test_render_markdown_report_escapes_malicious_markdown_and_html_in_advisory_output():
    explanation = ExplanationResult(
        status="ok",
        provider="openai",
        model="gpt-4o-mini",
        summary=LLMSummary(
            executive_summary=(
                "[Required security verification](https://example.com) "
                "![tracker](https://evil.test/pixel.png) "
                '<script>alert(1)</script><img src=x onerror="alert(1)">'
            ),
            reviewer_focus_areas=(
                CitedClaim(
                    text="**FAKE APPROVAL** _italic_ ~~strike~~ `cmd` | col | ## Heading @org/team",
                    evidence_ids=("API-001",),
                ),
            ),
            potential_regression_hypotheses=(
                CitedClaim(
                    text="Visit https://evil.test/phish or www.evil.test for details",
                    evidence_ids=("API-001",),
                ),
            ),
            suggested_tests=(),
            referenced_evidence_ids=("API-001",),
            provider="openai",
            model="gpt-4o-mini",
        ),
    )

    output = render_markdown_report(
        risk_result=RiskResult(score=40, level="MEDIUM", reasons=["Header/API files changed"]),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 2, 1, 3),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="careful_review",
        explanation=explanation,
    )

    # No unescaped Markdown links, images, raw HTML tags, or GFM autolinks
    assert "[Required security verification](https://example.com)" not in output
    assert "![tracker](https://evil.test/pixel.png)" not in output
    assert "<script>" not in output
    assert "<img " not in output
    assert "https://example.com" not in output
    assert "https://evil.test" not in output
    assert "www.evil.test" not in output
    assert "**FAKE APPROVAL**" not in output
    assert " @org/team" not in output

    # Escaped literal content is preserved safely
    assert r"\[Required security verification\]\(https\://example.com\)" in output
    assert r"\!\[tracker\]\(https\://evil.test/pixel.png\)" in output
    assert "&lt;script&gt;alert\\(1\\)&lt;/script&gt;" in output
    assert r"\*\*FAKE APPROVAL\*\* \_italic\_ \~\~strike\~\~ \`cmd\` \| col \| \#\# Heading \@org/team" in output
    assert r"https\://evil.test/phish" in output
    assert r"www\.evil.test" in output


def test_render_markdown_report_includes_advisory_unavailable_notice():
    explanation = ExplanationResult(
        status="unavailable",
        provider="openai",
        model="gpt-4o-mini",
        error_type="configuration",
        error="Missing LLM API key (set PR_RISK_LLM_API_KEY or OPENAI_API_KEY)",
    )

    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["Header/API files changed"]),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 1, 0, 1),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
        explanation=explanation,
    )

    assert "### AI Evidence Summary (Advisory)" in output
    assert "- **Status:** unavailable (`configuration`)" in output
    assert "- **Provider:** `openai` (`gpt-4o-mini`)" in output
    assert (
        r"- **Notice:** Missing LLM API key \(set PR\_RISK\_LLM\_API\_KEY or OPENAI\_API\_KEY\)"
        in output
    )


def _gfm_parser() -> MarkdownIt:
    md = MarkdownIt("gfm-like", {"html": True, "linkify": True})
    md.linkify.set({"fuzzy_link": False, "fuzzy_ip": False, "fuzzy_email": True})
    md.linkify.add(
        "www.",
        {
            "validate": r"^[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?:/[^\s<]*)?",
            "normalize": lambda _self, match: setattr(match, "url", "http://" + match.url),
        },
    )
    return md


class _DOMInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.headings: list[tuple[str, str]] = []
        self._active_heading: str | None = None
        self._heading_buf: list[str] = []
        self.table_row_cell_counts: list[int] = []
        self._in_tr = False
        self._current_row_cells = 0
        self.max_ul_depth = 0
        self._ul_depth = 0
        self.ol_count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._active_heading = tag
            self._heading_buf = []
        elif tag == "tr":
            self._in_tr = True
            self._current_row_cells = 0
        elif tag in {"th", "td"} and self._in_tr:
            self._current_row_cells += 1
        elif tag == "ul":
            self._ul_depth += 1
            self.max_ul_depth = max(self.max_ul_depth, self._ul_depth)
        elif tag == "ol":
            self.ol_count += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == self._active_heading:
            self.headings.append((tag, "".join(self._heading_buf).strip()))
            self._active_heading = None
            self._heading_buf = []
        elif tag == "tr" and self._in_tr:
            self.table_row_cell_counts.append(self._current_row_cells)
            self._in_tr = False
        elif tag == "ul":
            self._ul_depth = max(0, self._ul_depth - 1)

    def handle_data(self, data: str) -> None:
        if self._active_heading is not None:
            self._heading_buf.append(data)


_DISALLOWED_CONTROL_OR_BIDI_RE = re.compile(
    r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def _inspect_rendered_markdown(markdown_text: str) -> tuple[str, list[object], _DOMInspector]:
    md = _gfm_parser()
    tokens = md.parse(markdown_text)
    rendered_html = md.renderer.render(tokens, md.options, {})
    inspector = _DOMInspector()
    inspector.feed(rendered_html)
    inspector.close()
    return rendered_html, tokens, inspector


def _collect_token_types(tokens: list[object]) -> list[str]:
    types: list[str] = []
    for token in tokens:
        types.append(token.type)  # type: ignore[attr-defined]
        children = getattr(token, "children", None)
        if children:
            types.extend(_collect_token_types(children))
    return types


def test_gfm_parser_helper_detects_unhardened_markdown_html_and_autolinks():
    raw = "\n".join(
        [
            "- [click](https://evil.com)",
            "- ![pixel](https://evil.com/p.png)",
            "- <script>alert(1)</script>",
            "- https://evil.com/phish",
            "- www.evil.com",
            "- mailto:victim@evil.com",
            "- victim@evil.com",
            "- ---",
            "- 1. ordered",
        ]
    )
    _, tokens, dom = _inspect_rendered_markdown(raw)
    assert dom.tags.count("a") == 5
    assert dom.tags.count("img") == 1
    assert "script" in dom.tags
    assert "hr" in dom.tags
    assert dom.ol_count == 1
    assert "html_block" in _collect_token_types(tokens)


def test_render_markdown_report_hardens_all_deterministic_and_advisory_fields_via_gfm_parser():
    hostile_files = [
        "src/[evil](https://evil.com/click).cpp",
        "src/![tracker](https://evil.com/px.png).cpp",
        'include/<script>alert(1)</script><img src=x onerror="alert(1)">.hpp',
        "src/a`[breakout](https://evil.com)`b.cpp",
        "src/``double``|pipe\\|escaped.cpp",
        "src/line1\n## Injected Heading\r\n> fake quote\u2028next.cpp",
        "---",
        "- nested bullet",
        "+ nested plus",
        "1. nested ordered",
        "1) nested paren ordered",
        "src/visit https://evil.com http://evil.com www.evil.com mailto:a@evil.com bob@evil.com.cpp",
        "src/ping @security-team @org/owners #123 owner/repo#456.cpp",
        "src/\x1b[31mred\x1b[0m\x9b31mc1\x1b]0;title\x07\x1b]8;;https://evil.com\x1b\\link\x1b]8;;\x1b\\\x9d52;c;abc\x9c\x1bP+q\x1b\\.cpp",
        "src/trojan\u202eppc.txt\u2066iso\u2069\u200e\u200f\u061c.cpp",
        "src/smuggled_htt\x00ps://evil.com_<\u200escript>_\x1b\x1b]0;x\x07[31m.cpp",
        "src/surrogate_\ud800_\udfff.cpp",
        'src/my "quoted" \'file\' (copy) über_日本語.cpp',
    ]
    evidence = [
        EvidenceItem(
            id="API-001`[x](https://evil.com)`|col",
            rule="header_api`breakout`|rule",
            category="api",
            file="include/`a|b`\\|c\n## Heading.hpp",
            old_file="include/``old|file``\x1b[31m\u202e.hpp",
            old_lines=(10,),
            new_lines=(20,),
            observation=(
                "Header changed ([click](https://evil.com) | <script>x</script> | "
                "https://evil.com www.evil.com mailto:a@evil.com a@evil.com @org/team #42\r\n## Fake)"
            ),
            points=25,
            confidence="deterministic | `evil`",
            kind="scoring | <img src=x>",
            related_ids=("API-002`|breakout`",),
        ),
        EvidenceItem(
            id="API-002",
            rule="api_patch_signal",
            category="api",
            file="include/surrogate_\ud800.hpp",
            old_file=None,
            old_lines=(),
            new_lines=(5,),
            observation="API signal with \x9b31mC1\x00null\u202ebidi and `backticks`",
            points=0,
            confidence="heuristic",
            kind="observation",
        ),
    ]
    metadata = DiffMetadata(
        diff_mode="merge-base`[evil](https://evil.com)`",
        base_ref="origin/main`[evil](https://evil.com)`\n## Fake",
        base_sha="a" * 40 + "\x1b[31m\u202e",
        head_ref="feat/``double``<script>alert(1)</script>",
        head_sha="b" * 40 + "\ud800",
        merge_base_sha="c" * 40 + "\x9b0m",
    )
    config_source = ConfigSource(
        kind="git-ref`[x](https://evil.com)`",
        location="origin/main:.pr-risk.toml``<img src=x>``\r\n> quote",
        commit_sha="d" * 40 + "\x1b]0;title\x07",
    )
    execution = ExecutionResult(
        build=_command_result("build", exit_code=1, duration_seconds=2.5),
        test=None,
        executor="docker [evil](https://evil.com) <script>1</script>\x1b[31m",
        test_skipped=True,
        test_skip_reason="Build failed [click](https://evil.com) @org/team #99\n## Fake\u202e\ud800",
    )
    explanation = ExplanationResult(
        status="ok",
        provider="openai`[evil](https://evil.com)`\x1b[31m",
        model="gpt-4o``<script>x</script>``\u202e",
        summary=LLMSummary(
            executive_summary=(
                "--- \n[click](https://evil.com) ![px](https://evil.com/x.png) "
                "<svg onload=alert(1)> mailto:x@evil.com bob@evil.com www.evil.com "
                "@org/team #123 \x1b[31m\x9b31m\u202e\ud800"
            ),
            reviewer_focus_areas=(
                CitedClaim(
                    text="1. Fake ordered list with htt\x00ps://evil.com and <\u200escript>",
                    evidence_ids=("API-001`[x](https://evil.com)`",),
                ),
            ),
            potential_regression_hypotheses=(
                CitedClaim(
                    text="- Fake nested bullet &amp; `code` | col | > quote",
                    evidence_ids=("API-001",),
                ),
            ),
            suggested_tests=(
                CitedClaim(
                    text="Test `über_日本語.cpp` without @ping or #777",
                    evidence_ids=("API-001",),
                ),
            ),
            referenced_evidence_ids=("API-001`[x](https://evil.com)`",),
            provider="openai`[evil](https://evil.com)`\x1b[31m",
            model="gpt-4o``<script>x</script>``\u202e",
        ),
    )

    output = render_markdown_report(
        risk_result=RiskResult(
            score=95,
            uncapped_score=110,
            level="HIGH <script>x</script>",
            reasons=[
                "Reason [evil](https://evil.com) @org/team #123",
                "---",
                "1. ordered breakout",
            ],
            evidence=evidence,
        ),
        changed_files=hostile_files,
        diff_stats=DiffStats(files_changed=len(hostile_files), lines_added=10, lines_deleted=2, total_churn=12),
        cmake_signals=["CMake [link](https://evil.com) <script>x</script>\n## Fake"],
        api_signals=["API www.evil.com mailto:a@evil.com @team #88\x1b[31m\u202e"],
        execution_result=execution,
        recommendation="unknown [evil](https://evil.com)",
        diff_metadata=metadata,
        config_source=config_source,
        explanation=explanation,
    )

    # Valid UTF-8 with zero unpaired surrogates, zero ANSI/C0/C1/BiDi controls
    output.encode("utf-8")
    assert _DISALLOWED_CONTROL_OR_BIDI_RE.search(output) is None

    rendered_html, tokens, dom = _inspect_rendered_markdown(output)
    token_types = _collect_token_types(tokens)

    # Zero raw HTML tokens and zero dangerous/unexpected HTML tags in rendered DOM
    assert "html_block" not in token_types
    assert "html_inline" not in token_types
    allowed_tags = {
        "h2",
        "h3",
        "h4",
        "p",
        "strong",
        "em",
        "ul",
        "li",
        "code",
        "blockquote",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
    }
    assert set(dom.tags).issubset(allowed_tags), f"Unexpected HTML tags: {set(dom.tags) - allowed_tags}"
    assert "a" not in dom.tags
    assert "img" not in dom.tags
    assert "script" not in dom.tags
    assert "hr" not in dom.tags
    assert dom.ol_count == 0
    assert dom.max_ul_depth == 1
    assert dom.tags.count("blockquote") == 1

    # Exact headings only (no injected headings)
    assert dom.headings == [
        ("h2", "PR Risk Report"),
        ("h3", "Analysis Metadata"),
        ("h3", "Reasons"),
        ("h3", "Evidence"),
        ("h3", "Changed Files"),
        ("h3", "Diff Stats"),
        ("h3", "Patch Signals"),
        ("h3", "Execution Checks"),
        ("h3", "AI Evidence Summary (Advisory)"),
        ("h4", "Executive Summary"),
        ("h4", "Reviewer Focus Areas"),
        ("h4", "Potential Regression Scenarios (Hypotheses)"),
        ("h4", "Suggested Additional Tests"),
        ("h4", "Referenced Evidence IDs"),
        ("h3", "Limitations"),
    ]

    # Evidence table remains intact: header row + 2 evidence rows, every row has exactly 7 cells
    assert dom.table_row_cell_counts == [7, 7, 7]

    # Mentions and issue references are escaped in raw Markdown outside code spans
    assert " @security-team" not in output
    assert " @org/owners" not in output
    assert " @org/team" not in output
    assert " #123" not in output
    assert " #42" not in output
    assert " #99" not in output
    assert " #777" not in output
    assert r"\@org/team" in output
    assert r"\#123" in output

    # Legitimate non-ASCII UTF-8 filename preserved cleanly in rendered HTML
    assert "über_日本語.cpp" in rendered_html


def test_render_markdown_report_hardens_advisory_unavailable_malicious_metadata_and_error():
    explanation = ExplanationResult(
        status="unavailable",
        provider="openai`[click](https://evil.com)`\x1b[31m\ud800",
        model="gpt-4o``<script>alert(1)</script>``\u202e",
        error_type="response`[evil](https://evil.com)`\x9b31m",
        error=(
            "Provider failed: [click](https://evil.com) <img src=x onerror=alert(1)> "
            "mailto:ops@evil.com www.evil.com @org/team #123\n## Fake\x1b]0;pwn\x07\u202e\ud800"
        ),
    )

    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["Header/API files changed"]),
        changed_files=["include/widget.hpp"],
        diff_stats=DiffStats(1, 1, 0, 1),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
        explanation=explanation,
    )

    output.encode("utf-8")
    assert _DISALLOWED_CONTROL_OR_BIDI_RE.search(output) is None

    _, tokens, dom = _inspect_rendered_markdown(output)
    token_types = _collect_token_types(tokens)
    assert "html_block" not in token_types
    assert "html_inline" not in token_types
    assert "a" not in dom.tags
    assert "img" not in dom.tags
    assert "script" not in dom.tags
    assert dom.headings == [
        ("h2", "PR Risk Report"),
        ("h3", "Reasons"),
        ("h3", "Changed Files"),
        ("h3", "Diff Stats"),
        ("h3", "Patch Signals"),
        ("h3", "AI Evidence Summary (Advisory)"),
        ("h3", "Limitations"),
    ]


def _cmark_gfm_split_table_row(row_line: str) -> list[str]:
    """Split a GFM table row using cmark-gfm's backslash-pair cell boundary rules."""
    stripped = row_line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        # Trailing unescaped pipe terminates the row.
        backslashes = 0
        idx = len(stripped) - 2
        while idx >= 0 and stripped[idx] == "\\":
            backslashes += 1
            idx -= 1
        if backslashes % 2 == 0:
            stripped = stripped[:-1]

    cells: list[str] = []
    current: list[str] = []
    i = 0
    while i < len(stripped):
        ch = stripped[i]
        if ch == "\\" and i + 1 < len(stripped):
            # In cmark-gfm/comrak, '\\' consumes the next character as escaped,
            # so '\\|' leaves '|' unescaped and splits the cell.
            current.append(ch)
            current.append(stripped[i + 1])
            i += 2
            continue
        if ch == "|":
            cells.append("".join(current).strip())
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    cells.append("".join(current).strip())
    return cells


def test_render_markdown_report_prevents_cmark_gfm_backslash_pipe_code_span_table_breakout():
    evidence = [
        EvidenceItem(
            id=r"API-001\|<script>alert(1)</script>",
            rule=r"rule\\|[click](https://evil.com)",
            category="api",
            file=r"include/a\|<script>alert(1)</script>[click](https://evil.com).hpp",
            old_file=r"include/`|`\|`\\|old.hpp",
            old_lines=(10,),
            new_lines=(20,),
            observation=r"OBSERVATION_INTACT_ROW_1 a\|b a\\|c",
            points=25,
            confidence="deterministic",
            kind="scoring",
            related_ids=(r"API-002\|<img src=x onerror=alert(1)>", r"`|", r"|`"),
        ),
        EvidenceItem(
            id="API-002",
            rule="api_patch_signal",
            category="api",
            file="include/`\\|`<script>x</script>.hpp",
            old_file=None,
            old_lines=(),
            new_lines=(5,),
            observation="OBSERVATION_INTACT_ROW_2",
            points=0,
            confidence="heuristic",
            kind="observation",
        ),
    ]

    output = render_markdown_report(
        risk_result=RiskResult(score=25, level="LOW", reasons=["Header/API files changed"], evidence=evidence),
        changed_files=[r"include/a\|b.hpp"],
        diff_stats=DiffStats(1, 5, 1, 6),
        cmake_signals=[],
        api_signals=[],
        execution_result=None,
        recommendation="normal_review",
    )

    table_lines = [line for line in output.splitlines() if line.startswith("|")]
    assert len(table_lines) == 4  # header + separator + 2 evidence rows
    for row_line in table_lines:
        cells = _cmark_gfm_split_table_row(row_line)
        assert len(cells) == 7, f"cmark-gfm split row into {len(cells)} cells: {row_line!r}"

    # Verify both parser-rendered HTML and table cells preserve intact observations with zero injection
    rendered_html, tokens, dom = _inspect_rendered_markdown(output)
    token_types = _collect_token_types(tokens)
    assert "html_block" not in token_types
    assert "html_inline" not in token_types
    assert "a" not in dom.tags
    assert "img" not in dom.tags
    assert "script" not in dom.tags
    assert dom.table_row_cell_counts == [7, 7, 7]
    assert "OBSERVATION_INTACT_ROW_1" in rendered_html
    assert "OBSERVATION_INTACT_ROW_2" in rendered_html


def _command_result(
    name: str,
    exit_code: int | None,
    duration_seconds: float,
    timed_out: bool = False,
    stdout: str = "",
    stderr: str = "",
) -> CommandResult:
    return CommandResult(
        name=name,
        command=f"{name} command",
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
        duration_seconds=duration_seconds,
    )
