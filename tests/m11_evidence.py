"""m11 · 结构化证据核验：合法正对照、错误引用负对照、上下文预算同源。"""
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from playtest.evidence import (
    _numbered_sources_with_context,
    numbered_sources,
    source_files,
    validate_evidence,
)

SOURCES = {
    "index.html": "<main>\n<button>Start</button>\n</main>\n",
    "game.js": "const state = {};\nfunction start() { state.running = true; }\n",
}
TRACE = [
    {"i": 0, "action": "click:button:Start", "hash_before": "sha256:a", "hash_after": "sha256:b"},
    {"i": 1, "action": "wait", "hash_before": "sha256:b", "hash_after": "sha256:b"},
    {"i": 2, "action": "ArrowRight", "hash_before": "sha256:b", "hash_after": "sha256:c"},
]
REASONS = {
    "missing_evidence", "unknown_type", "source_not_in_context", "source_bad_range",
    "source_excerpt_mismatch", "behavior_trace_unavailable", "behavior_bad_range",
    "behavior_discontinuous", "behavior_relation_mismatch",
}


def source(start=2, end=2, excerpt="function start() { state.running = true; }", path="game.js"):
    return {"type": "source", "path": path, "line_start": start, "line_end": end, "excerpt": excerpt}


def behavior(start=2, end=2, relation="unchanged"):
    return {"type": "behavior", "start_step": start, "end_step": end, "relation": relation}


def expect_invalid(ref, reason, *, sources=SOURCES, trace=TRACE):
    result = validate_evidence(ref, sources, trace)
    assert not result.valid, f"错误引用被接受: {ref!r}"
    assert result.reason == reason, (ref, result)
    assert result.reason in REASONS and result.display == "", result


def test_source_exact_single_line_and_multiline_ranges():
    single = validate_evidence(source(), SOURCES, TRACE)
    assert single.valid and single.reason == ""
    assert "game.js" in single.display and "2-2" in single.display
    assert "function start() { state.running = true; }" in single.display

    multi = validate_evidence(source(1, 2, "const state = {};\nfunction start() { state.running = true; }"),
                              SOURCES, TRACE)
    assert multi.valid and "1-2" in multi.display

    spaced_sources = {"game.js": "  first\n\nthird  \n"}
    spaced = validate_evidence(source(1, 3, "  first\n\nthird  ", path="game.js"),
                               spaced_sources, TRACE)
    assert spaced.valid, "空行与行首尾空格也是源码的一部分"
    expect_invalid(source(1, 3, "  first\n\nthird  \n"), "source_excerpt_mismatch",
                   sources=spaced_sources)


def test_source_rejects_wrong_or_empty_excerpt():
    expect_invalid(source(excerpt="function start() { state.running = false; }"),
                   "source_excerpt_mismatch")
    expect_invalid(source(excerpt=""), "source_excerpt_mismatch")
    expect_invalid(source(excerpt=None), "source_excerpt_mismatch")


def test_source_rejects_paths_outside_model_context():
    expect_invalid(source(path="../game.js"), "source_not_in_context")
    expect_invalid(source(path="missing.js"), "source_not_in_context")
    expect_invalid(source(path="/game.js"), "source_not_in_context")
    expect_invalid(source(path="js\\game.js"), "source_not_in_context")
    expect_invalid(source(path=2), "source_not_in_context")


def test_source_rejects_bad_ranges_and_non_integer_bounds():
    for start, end in [(0, 2), (2, 0), (2, 99), (3, 2), (True, 2), (1, False),
                       (1.0, 2), (1, "2"), (None, 2)]:
        expect_invalid(source(start, end), "source_bad_range")
    expect_invalid({"type": "source", "path": "game.js", "line_start": 1,
                    "excerpt": "const state = {};"}, "source_bad_range")


def test_missing_and_unknown_evidence_types():
    for ref in [None, [], "", {}, {"path": "game.js"}, {"type": None}, {"type": "source"}]:
        reason = "source_not_in_context" if ref == {"type": "source"} else "missing_evidence"
        expect_invalid(ref, reason)
    expect_invalid({"type": "grounding"}, "unknown_type")
    expect_invalid(behavior(relation="sometimes"), "unknown_type")
    expect_invalid({"type": "behavior", "start_step": 1, "end_step": 1}, "missing_evidence")


def test_behavior_accepts_single_step_and_changed_interval():
    single = validate_evidence(behavior(2, 2, "unchanged"), SOURCES, TRACE)
    assert single.valid and single.reason == ""
    assert "2-2" in single.display and "unchanged" in single.display
    assert "wait" in single.display and "sha256:b" in single.display

    changed = validate_evidence(behavior(1, 3, "changed"), SOURCES, TRACE)
    assert changed.valid, changed
    assert "1-3" in changed.display and "changed" in changed.display
    assert "click:button:Start" in changed.display and "ArrowRight" in changed.display
    assert "sha256:a" in changed.display and "sha256:c" in changed.display


def test_behavior_rejects_relation_mismatch():
    expect_invalid(behavior(1, 3, "unchanged"), "behavior_relation_mismatch")
    expect_invalid(behavior(2, 2, "changed"), "behavior_relation_mismatch")


def test_behavior_rejects_bad_ranges_and_non_integer_steps():
    for start, end in [(0, 2), (2, 0), (1, 4), (4, 4), (3, 2), (True, 2),
                       (1, False), (1.0, 2), (1, "2"), (None, 2)]:
        expect_invalid(behavior(start, end), "behavior_bad_range")


def test_behavior_requires_nonempty_trace_list():
    for trace in [None, [], (), {}, "trace"]:
        expect_invalid(behavior(), "behavior_trace_unavailable", trace=trace)


def test_behavior_rejects_broken_hashes_and_step_indices():
    broken = [dict(row) for row in TRACE]
    broken[1]["hash_before"] = "sha256:broken"
    expect_invalid(behavior(1, 3), "behavior_discontinuous", trace=broken)

    for field, value in [("i", 2), ("i", True), ("hash_before", None), ("hash_after", 7)]:
        malformed = [dict(row) for row in TRACE]
        malformed[1][field] = value
        expect_invalid(behavior(1, 3), "behavior_discontinuous", trace=malformed)
    malformed = [dict(row) for row in TRACE]
    malformed[1] = None
    expect_invalid(behavior(1, 3), "behavior_discontinuous", trace=malformed)


def test_numbered_sources_uses_core_priority_and_exact_line_numbers():
    text = numbered_sources(SOURCES)
    assert text == (
        "--- game.js ---\n"
        "1: const state = {};\n"
        "2: function start() { state.running = true; }\n\n"
        "--- index.html ---\n"
        "1: <main>\n"
        "2: <button>Start</button>\n"
        "3: </main>"
    )
    text = numbered_sources({"polyfill.js": "old\n", "game.js": "logic\n",
                             "style.css": "body {}\n", "index.html": "<main>\n",
                             "js/game_manager.js": "manager\n"})
    headers = [line for line in text.splitlines() if line.startswith("---")]
    assert headers == ["--- js/game_manager.js ---", "--- game.js ---",
                       "--- index.html ---", "--- style.css ---", "--- polyfill.js ---"]


def test_budget_only_exposes_displayed_files_and_complete_lines():
    sources = {"game_manager.js": "one\ntwo\nthree\n", "later.js": "secret\n"}
    first_line = "--- game_manager.js ---\n1: one"
    text, context = _numbered_sources_with_context(sources, limit=len(first_line))
    assert text == first_line
    assert context == {"game_manager.js": "one"}
    assert validate_evidence(source(1, 1, "one", path="game_manager.js"), context, TRACE).valid
    expect_invalid(source(2, 2, "two", path="game_manager.js"), "source_bad_range", sources=context)
    expect_invalid(source(1, 1, "secret", path="later.js"), "source_not_in_context", sources=context)

    text, context = _numbered_sources_with_context(sources, limit=len("--- game_manager.js ---"))
    assert text == "" and context == {}, "不能暴露一个没有显示任何源码行的文件头"
    assert numbered_sources(sources, limit=0) == ""


def test_budget_preserves_displayed_trailing_blank_line():
    sources = {"game_manager.js": "first\n\nsecret\n", "later.js": "hidden\n"}
    prefix = "--- game_manager.js ---\n1: first\n2: "
    text, context = _numbered_sources_with_context(sources, limit=len(prefix))
    assert text == prefix
    visible = validate_evidence(source(2, 2, "", path="game_manager.js"), context, TRACE)
    assert visible.valid, visible
    assert context == {"game_manager.js": "first\n\n"}
    expect_invalid(source(3, 3, "secret", path="game_manager.js"),
                   "source_bad_range", sources=context)
    expect_invalid(source(1, 1, "hidden", path="later.js"),
                   "source_not_in_context", sources=context)


def test_budget_keeps_whole_later_blocks_when_they_fit():
    sources = {"game.js": "logic\n", "index.html": "<main>\n</main>\n"}
    text, context = _numbered_sources_with_context(sources, limit=1000)
    assert context == sources
    assert text == numbered_sources(sources, limit=1000)


def test_source_files_reads_only_supported_files_with_forward_slash_keys():
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        (root / "js").mkdir()
        (root / "js" / "game_manager.js").write_text("manager\n", encoding="utf-8")
        (root / "index.html").write_text("<main>\n", encoding="utf-8")
        (root / "style.css").write_text("body {}\n", encoding="utf-8")
        (root / "ignored.txt").write_text("secret\n", encoding="utf-8")
        files = source_files(root)
        assert files == {"js/game_manager.js": "manager\n", "index.html": "<main>\n",
                         "style.css": "body {}\n"}
        assert list(files) == ["js/game_manager.js", "index.html", "style.css"]


def test_analyze_prompt_receives_numbered_sources():
    from playtest.analyze import analyze_game

    class FakeClient:
        cfg = type("C", (), {"available": lambda self: True})()

        def __init__(self):
            self.messages = None

        def complete(self, messages, **kwargs):
            self.messages = messages
            return '{"summary":"x","suggestions":[]}'

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        (root / "game.js").write_text("const state = {};\n", encoding="utf-8")
        client = FakeClient()
        report = analyze_game(root, None, client)
        assert not report.degraded and report.suggestions == []
        prompt = client.messages[1]["content"]
        assert "--- game.js ---\n1: const state = {};" in prompt


def test_source_relocates_misnumbered_verbatim_excerpt():
    # 模型行号写错但摘录逐字正确：在可见上下文内唯一重定位，不丢弃可用建议。
    result = validate_evidence(source(1, 1, "function start() { state.running = true; }"),
                               SOURCES, TRACE)
    assert result.valid, result
    assert "2-2" in result.display
    assert "function start() { state.running = true; }" in result.display

    uniq = {"game.js": "x\ny\nfunction start() { state.running = true; }\n"}
    relocated = validate_evidence(source(1, 1, "function start() { state.running = true; }"),
                                  uniq, TRACE)
    assert relocated.valid and "3-3" in relocated.display


def test_source_relocation_rejects_ambiguous_absent_and_unseen():
    dup = {"game.js": "a\nb\na\nb\n"}
    expect_invalid(source(1, 1, "a\nb", path="game.js"), "source_excerpt_mismatch", sources=dup)
    expect_invalid(source(1, 1, "not-present", path="game.js"), "source_excerpt_mismatch", sources=dup)
    sources = {"game_manager.js": "one\ntwo\nthree\n"}
    _, context = _numbered_sources_with_context(sources, limit=len("--- game_manager.js ---\n1: one"))
    expect_invalid(source(1, 1, "two", path="game_manager.js"), "source_excerpt_mismatch", sources=context)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("m11_evidence: PASS")
