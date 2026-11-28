"""A reply cut off inside a file block never writes that file
(``contracts/manifest.close_unterminated_block``, used by the worker's
``_sanitize_deliverable_text``).

In the #780 rerun (task 20, version 6) a Developer retyped the 409-line
``TaskDetails.test.tsx`` in one block; its reply stopped at line 58, in the
middle of a statement. The worker closed the open fence to "repair" the
formatting, the block parsed as a whole file, and the file lost 16 tests.
"""

from __future__ import annotations

from services.contracts.manifest import (
    TRUNCATED_BLOCK_NOTE,
    close_unterminated_block,
    parse_file_manifest,
)
from services.loop.worker.execute import _sanitize_deliverable_text

EDIT = (
    "```json path=frontend/src/i18n/en.json edit\n"
    "<<<<<<< SEARCH\n"
    '  "taskDetails": {\n'
    "=======\n"
    '  "taskDetails": {\n'
    '    "asideLabel": "Task resources",\n'
    ">>>>>>> REPLACE\n"
    "```\n"
)
CUT = (
    "```tsx path=frontend/src/pages/TaskDetails.test.tsx\n"
    "import { render, screen } from '@testing-library/react'\n"
    "\n"
    "  it('names the task and the searched sprint', () => {\n"
    "    expect(screen.queryByRole('button', { name:"
)


def test_a_file_block_the_reply_was_cut_off_in_is_dropped_with_a_note():
    text, cut = close_unterminated_block(f"Restoring the tests.\n\n{EDIT}\n{CUT}")

    assert cut == "frontend/src/pages/TaskDetails.test.tsx"
    assert "TaskDetails.test.tsx\nimport" not in text
    assert text.endswith(TRUNCATED_BLOCK_NOTE.format(path=cut))
    assert text.startswith("Restoring the tests.")


def test_the_worker_writes_the_edits_before_it_and_never_the_cut_file():
    files = parse_file_manifest(_sanitize_deliverable_text(f"{EDIT}\n{CUT}"))

    assert [f["path"] for f in files] == ["frontend/src/i18n/en.json"]
    assert files[0]["edits"]


def test_a_reply_that_is_only_the_cut_block_leaves_only_the_note():
    text, cut = close_unterminated_block(CUT)

    assert text == TRUNCATED_BLOCK_NOTE.format(path=cut)
    assert parse_file_manifest(text) == []


def test_a_fence_left_open_outside_a_file_block_is_still_closed():
    text, cut = close_unterminated_block("Run it:\n```bash\nnpm test")

    assert cut is None
    assert text == "Run it:\n```bash\nnpm test\n```"


def test_a_reply_with_its_fences_closed_is_unchanged():
    text = f"Done.\n\n{EDIT}"
    assert close_unterminated_block(text) == (text, None)
    assert _sanitize_deliverable_text(text) == text.strip()
