"""The tests a JS or TS test file declares, as the daemon counts them (issue #781).

``vscode-daemon/js_test_scan.py`` feeds ``git_resolve_checks.missing_tests``:
a merge resolution that loses a test either side holds is refused. Copilot's
review of #807 found the first, pattern-based inventory counting a suite
inside ``/* */``, missing ``it.each(Object.entries(cases))`` and collapsing
the same title in two suites; each case is here.
"""

import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_resolve_checks
import js_test_scan
from js_test_scan import Unverifiable, declared_tests

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_a_suite_in_a_comment_or_a_string_is_not_counted():
    src = (
        "describe('page', () => {\n"
        "  it('kept', () => {})\n"
        "  /* it('hidden', () => {}) */\n"
        "  // it('also hidden', () => {})\n"
        "  const s = \"it('in a string', () => {})\"\n"
        "  const t = `it('in a template ${'x'}', () => {})`\n"
        "  const r = /it\\('in a regex'\\)/\n"
        "})\n"
    )
    assert declared_tests(src) == Counter({"page > kept": 1})
    # A whole suite wrapped in a comment: nothing is declared.
    suite = "describe('page', () => {\n  it('a', () => {})\n  it('b', () => {})\n})\n"
    assert sum(declared_tests(suite).values()) == 2
    assert declared_tests("/*\n" + suite + "*/\n") == Counter()


def test_each_arguments_are_read_with_balanced_brackets():
    src = (
        "describe('Settings', () => {\n"
        "  it.each(Object.entries(cases))('redirects %s to %s', (a, b) => {})\n"
        "  test.each`\n  a | b\n`('table $a', () => {})\n"
        "  it.skipIf(isWindows())('skipped', () => {})\n"
        "  describe.each([[1], [2]])('row %i', () => { it('inner', () => {}) })\n"
        "})\n"
    )
    assert declared_tests(src) == Counter(
        {
            "Settings > redirects %s to %s": 1,
            "Settings > table $a": 1,
            "Settings > skipped": 1,
            "Settings > row %i > inner": 1,
        }
    )


def test_the_same_title_in_two_suites_is_two_tests():
    a = "describe('A', () => { it('works', () => {}) })\n"
    b = "describe('B', () => { it('works', () => {}) })\n"
    assert declared_tests(a + b) == Counter({"A > works": 1, "B > works": 1})
    twice = "describe('A', () => { it('works', () => {}); it('works', () => {}) })\n"
    assert declared_tests(twice) == Counter({"A > works": 2})
    # Both suites kept, one of the tests deleted: reported missing.
    seen = git_resolve_checks.missing_tests(
        "x.test.ts", a + b, a + b, a + b, a + "describe('B', () => {})\n"
    )
    assert seen["missing"] == ["B > works"] and seen["required"] == 2


def test_members_and_other_calls_are_not_declarations():
    src = "x.it('no', () => {})\nfoo('no')\nit\n('yes', () => {})\ntest.extend({})\n"
    assert declared_tests(src) == Counter({"yes": 1})


def test_jsx_and_regular_expressions_are_told_apart():
    src = (
        "it('renders', () => {\n"
        "  render(<><A x={1} /><L>Loading</L></>)\n"
        "  expect(t.replace(/</g, '&lt;').replace(/>/g, '&gt;')).toBe(a / b)\n"
        "})\n"
    )
    assert declared_tests(src) == Counter({"renders": 1})


@pytest.mark.parametrize(
    "src",
    [
        "it('open, () => {})\n",
        "/* it('x', () => {})\n",
        "it(`x ${y`, () => {})\n",
        "it('x', () => { expect(/abc).toBe(1) })\n",
        "describe('x', () => { it('y', () => {})\n",
    ],
)
def test_a_file_that_cannot_be_read_is_unverifiable(src):
    with pytest.raises(Unverifiable):
        declared_tests(src)


def test_every_frontend_test_file_is_read():
    # The project's own test files: none is unverifiable, and every `it(` or
    # `test(` that starts a line is counted.
    files = sorted(FRONTEND.rglob("*.test.ts*"))
    assert files
    for path in files:
        src = path.read_text(encoding="utf-8")
        found = sum(declared_tests(src).values())
        starts = sum(
            1
            for line in src.splitlines()
            if line.lstrip().startswith(("it(", "it.", "test(", "test."))
        )
        assert found >= starts, path
    assert js_test_scan.MAX_NESTING > 0
