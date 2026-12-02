"""The tests a JS or TS test file declares, read by a scanner that skips comments and strings (issue #781).

``git_resolve_checks.missing_tests`` needs the tests each side of a merge
holds and the tests a resolution keeps. A pattern over the raw text counts a
suite inside ``/* ... */`` or a string as kept, and stops at the first ``)``
of ``it.each(Object.entries(cases))``; this scanner does neither:

- comments (``//``, ``/* */``), strings (``'``, ``"``), template literals
  (with ``${...}`` nested) and regular expression literals are single tokens,
  so a call inside them is never counted;
- a declaration is ``describe``, ``it`` or ``test`` (not a member such as
  ``x.it``), with modifiers (``.only``, ``.skip``, ``.each(...)``, ...) whose
  arguments are read with balanced brackets, then a call;
- each test is named by its suites and its title (``A > B > works``), and
  counted: two suites with a test titled ``works`` hold two tests, and the
  same title twice in one suite counts twice. A title that is not a plain
  string is named by its source text, whitespace collapsed.

When the file cannot be read this way (an unterminated string, comment,
template or regular expression, unbalanced brackets, nesting too deep), the
scan raises ``Unverifiable``: the caller refuses the resolution rather than
report tests kept. JSX text is not parsed as such: an apostrophe in it may
make the file unverifiable (the safe direction).
"""

import re
from collections import Counter
from typing import Dict, List, Optional, Tuple

DECLARES = ("describe", "it", "test")
SUITE = "describe"
MODIFIERS = {"only", "skip", "todo", "concurrent", "sequential", "fails", "each", "skipIf", "runIf", "for"}
TAKES_ARGUMENTS = {"each", "skipIf", "runIf", "for"}
MAX_NESTING = 64
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_NUMBER = re.compile(r"\d[\w.]*")
# After these a ``/`` starts a regular expression, not a division.
_BEFORE_REGEX = set("(,=:[!&|?{};+-*%<>~^")
_KEYWORDS_BEFORE_REGEX = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete",
                          "void", "throw", "instanceof", "yield", "await"}
_OPEN, _CLOSE = "([{", ")]}"

# A token: (kind, text, start, end); kind is "id", "str", "tpl" or "punct".
Token = Tuple[str, str, int, int]


class Unverifiable(ValueError):
    """The file's tests cannot be established by this scanner."""


def _string(src: str, i: int) -> int:
    quote, j = src[i], i + 1
    while j < len(src):
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == quote:
            return j + 1
        if c == "\n":
            break
        j += 1
    raise Unverifiable(f"an unterminated string at offset {i}")


def _template(src: str, i: int, depth: int) -> int:
    j = i + 1
    while j < len(src):
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "`":
            return j + 1
        if c == "$" and src.startswith("${", j):
            _, j = tokenize(src, j + 2, depth + 1, until_brace=True)
            continue
        j += 1
    raise Unverifiable(f"an unterminated template literal at offset {i}")


def _regex(src: str, i: int) -> int:
    j, in_class = i + 1, False
    while j < len(src):
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "\n":
            break
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            j += 1
            while j < len(src) and (src[j].isalnum() or src[j] == "_"):
                j += 1
            return j
        j += 1
    raise Unverifiable(f"an unterminated regular expression at offset {i}")


def _regex_allowed(previous: Optional[Token]) -> bool:
    if previous is None:
        return True
    kind, text = previous[0], previous[1]
    if kind == "punct":
        return text in _BEFORE_REGEX
    return kind == "id" and text in _KEYWORDS_BEFORE_REGEX


def _jsx_slash(src: str, i: int, tokens: List[Token]) -> bool:
    """A JSX ``/>`` or ``</``: punctuation, never the start of a regular expression.

    ``/>`` after an attribute (a name, a string, ``}``) closes a tag; after
    ``(``, ``,`` or an operator it starts a regular expression such as ``/>/g``.
    """
    previous = tokens[-1] if tokens else None
    if previous is not None and previous[1] == "<" and previous[3] == i:
        return True
    if src.startswith("/>", i):
        return not (previous and previous[0] == "punct" and previous[1] in _BEFORE_REGEX - {"}"})
    return False


def tokenize(src: str, i: int = 0, depth: int = 0, until_brace: bool = False) -> Tuple[List[Token], int]:
    """The tokens of *src* from *i*; with *until_brace*, up to the ``}`` that closes a template's ``${``."""
    if depth > MAX_NESTING:
        raise Unverifiable("template literals nested too deep")
    tokens: List[Token] = []
    braces = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
        elif src.startswith("//", i):
            end = src.find("\n", i)
            i = n if end < 0 else end + 1
        elif src.startswith("/*", i):
            end = src.find("*/", i + 2)
            if end < 0:
                raise Unverifiable(f"an unterminated comment at offset {i}")
            i = end + 2
        elif c in "'\"":
            end = _string(src, i)
            tokens.append(("str", src[i + 1:end - 1], i, end))
            i = end
        elif c == "`":
            end = _template(src, i, depth)
            tokens.append(("tpl", src[i + 1:end - 1], i, end))
            i = end
        elif c == "/" and not _jsx_slash(src, i, tokens) and _regex_allowed(tokens[-1] if tokens else None):
            i = _regex(src, i)
        elif _IDENT.match(src, i):
            m = _IDENT.match(src, i)
            tokens.append(("id", m.group(), i, m.end()))
            i = m.end()
        elif _NUMBER.match(src, i):
            i = _NUMBER.match(src, i).end()
        else:
            if until_brace and c == "{":
                braces += 1
            elif until_brace and c == "}":
                if braces == 0:
                    return tokens, i + 1
                braces -= 1
            tokens.append(("punct", c, i, i + 1))
            i += 1
    if until_brace:
        raise Unverifiable("an unterminated ${ in a template literal")
    return tokens, i


def _pairs(tokens: List[Token]) -> Dict[int, int]:
    """Each opening bracket's index to the index of the one that closes it."""
    pairs: Dict[int, int] = {}
    stack: List[Tuple[str, int]] = []
    for j, (kind, text, _s, _e) in enumerate(tokens):
        if kind != "punct":
            continue
        if text in _OPEN:
            stack.append((_CLOSE[_OPEN.index(text)], j))
        elif text in _CLOSE:
            if not stack or stack[-1][0] != text:
                raise Unverifiable("unbalanced brackets")
            pairs[stack.pop()[1]] = j
    if stack:
        raise Unverifiable("unbalanced brackets")
    return pairs


def _call_open(tokens: List[Token], pairs: Dict[int, int], i: int) -> Optional[int]:
    """The index of the ``(`` that calls the declaration at *i*, or ``None`` when it is not a call."""
    j = i + 1
    while j + 1 < len(tokens) and tokens[j][1] == "." and tokens[j + 1][0] == "id":
        modifier = tokens[j + 1][1]
        if modifier not in MODIFIERS:
            return None
        j += 2
        if modifier in TAKES_ARGUMENTS and j < len(tokens):
            if tokens[j][1] == "(" and tokens[j][0] == "punct":
                j = pairs[j] + 1
            elif tokens[j][0] == "tpl":
                j += 1
    if j < len(tokens) and tokens[j][0] == "punct" and tokens[j][1] == "(":
        return j
    return None


def _title(src: str, tokens: List[Token], pairs: Dict[int, int], k: int) -> str:
    """The first argument of the call opened at *k*: a string's text, else its source."""
    end = pairs[k]
    j, stack = k + 1, 0
    first: List[Token] = []
    while j < end:
        kind, text = tokens[j][0], tokens[j][1]
        if kind == "punct" and text in _OPEN:
            stack += 1
        elif kind == "punct" and text in _CLOSE:
            stack -= 1
        elif kind == "punct" and text == "," and stack == 0:
            break
        first.append(tokens[j])
        j += 1
    if len(first) == 1 and first[0][0] in ("str", "tpl"):
        return first[0][1]
    if not first:
        return ""
    return " ".join(src[first[0][2]:first[-1][3]].split())


def declared_tests(src: str) -> Counter:
    """Each test *src* declares, named ``suite > ... > title``, with how many times."""
    tokens, _ = tokenize(src)
    pairs = _pairs(tokens)
    calls = {}
    for i, (kind, text, _s, _e) in enumerate(tokens):
        if kind != "id" or text not in DECLARES:
            continue
        if i > 0 and tokens[i - 1][1] in (".", "?."):
            continue
        k = _call_open(tokens, pairs, i)
        if k is not None:
            calls[k] = (text, _title(src, tokens, pairs, k))
    found: Counter = Counter()
    suites: List[Tuple[str, int]] = []
    depth = 0
    for k, (kind, text, _s, _e) in enumerate(tokens):
        if kind != "punct":
            continue
        if text == "(":
            if k in calls:
                declared, title = calls[k]
                if declared == SUITE:
                    suites.append((title, depth))
                else:
                    found[" > ".join([name for name, _ in suites] + [title])] += 1
            depth += 1
        elif text == ")":
            depth -= 1
            while suites and suites[-1][1] >= depth:
                suites.pop()
    return found
