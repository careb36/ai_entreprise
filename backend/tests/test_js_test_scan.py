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


# The shapes of the project's own frontend test files that a first version of
# the scanner misread (JSX fragments, `/>` after `}`, templates holding JSX
# and ternaries, regular expressions with `<` and `>` inside a template), kept
# here as a fixture so this backend test reads no frontend path.
FRONTEND_SHAPES = """\
import { render, screen, within } from '@testing-library/react'

function Harness({ folder, choice }: Props) {
  return (
    <>
      <output data-testid="payload">{JSON.stringify(remoteChoiceFor(folder, choice, 'publish'))}</output>
      <output>{`${fades.left ? 'left' : ''}|${fades.right ? 'right' : ''}`}</output>
    </>
  )
}

describe('the Settings area', () => {
  it.each(Object.entries(LEGACY_SETTINGS_ROUTES))('redirects %s to %s', async (from, to) => {
    open(from)
    expect(links.filter(link => link.getAttribute('aria-current') === 'page')
      .map(link => link.getAttribute('href'))).toEqual([to])
  })

  describe('states', () => {
    it('shows spinners', () => {
      const { container } = render(<><Spinner /><Spinner size={13} /><LoadingLine>Loading wiki</LoadingLine></>)
      expect(container.querySelectorAll('svg')).toHaveLength(2)
    })
  })

  it('shows escaped record text as text', () => {
    render(<PackMarkdown markdown={`Name: ${EVIL.replace(/</g, '&lt;').replace(/>/g, '&gt;')}`} />)
    expect(screen.getByTestId('pack-markdown')).toHaveTextContent('<script>alert(2)</script>')
  })

  test.each([[1, 2], [3, 4]])('adds %i and %i', (a, b) => {
    expect(a / b).toBeLessThan(1)
  })
})
"""


def test_the_shapes_of_the_frontend_test_files_are_read():
    assert declared_tests(FRONTEND_SHAPES) == Counter(
        {
            "the Settings area > redirects %s to %s": 1,
            "the Settings area > states > shows spinners": 1,
            "the Settings area > shows escaped record text as text": 1,
            "the Settings area > adds %i and %i": 1,
        }
    )
    assert js_test_scan.MAX_NESTING > 0
