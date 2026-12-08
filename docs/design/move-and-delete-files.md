# Moving lines and deleting files: a design

> **Status: built, 2026-11-23; `rename` and `delete_folder` built
> 2026-12-08 (issue #832).** Written for the owner's review. It adds
> operations to the Developer's edit tool, `move` and `delete`, then `rename`
> and `delete_folder`, and carries a deletion from the edit session to the
> delivery, the commit, the undo and the Verifier's evidence. Every rule of
> [`docs/POSITIONING.md`](../POSITIONING.md) applies unchanged.

## Why

In sprint 6 (2026-11-23) a Developer had to split a 642-line test file into
two files under the 600-line limit. It could not do it:

1. **It could only retype the code.** The edit tool changes an existing file
   and a delivery writes a file whole. Moving 434 lines meant typing them
   again. The model wrote tests from memory instead: they called functions
   that do not exist (`stack_image.dockerfile`, `services.workspace.docker_image`),
   and 19 tests failed. After three reworks the task was blocked.
2. **It could not remove the original.** No delivery deletes a file. A split
   always left the 642-line original in place.

The same two gaps block any refactor that moves code between files.

## What it does

Two new operations on `workspace.edit`, the daemon's edit session. They
travel on the same subject, so no NATS subject or permission changes.

### `move`

```json
{"op": "move", "path": "tests/test_a.py", "start_line": 40, "end_line": 120,
 "to_path": "tests/test_b.py", "to_line": 31}
```

- Cuts lines `start_line..end_line` of `path` and inserts them, byte for byte,
  before line `to_line` of `to_path`. Without `to_line` they go at the end.
- `to_path` may be a new file. The daemon creates it, with its folders, inside
  the project.
- The move is applied to both files or to neither. Both must still parse
  (`check_syntax`). Otherwise nothing changes and the reply says which file
  would break.
- The same rules as an edit apply to both files: inside the project, never
  VCS metadata, never a file that may hold secrets, a text file of at most
  `EDIT_MAX_BYTES`, at most `EDIT_MAX_FILES` files per session, and a file
  type a delivery writes.
- A move within one file (`to_path` = `path`) is allowed. `to_line` then
  counts in the file as it was before the cut, and a target inside the moved
  range is refused.

The observation the daemon returns, read back from disk:

| Field | What |
|---|---|
| `moved_lines` | How many lines moved |
| `moved_sha256` | sha256 of the moved bytes, as read from the source |
| `source` | `path`, `sha256_before`, `sha256_after`, `lines` |
| `target` | `path`, `sha256_before` (`null` for a new file), `sha256_after`, `lines`, `created` |

The daemon checks, before replying, that the target's bytes at the insertion
point equal the moved bytes. The `moved_sha256` is computed by the daemon,
never taken from the model (rule 6).

### `delete`

```json
{"op": "delete", "path": "tests/test_a.py"}
```

- Deletes a file **only when nothing is left in it**: empty, or whitespace
  only. Its lines must have been moved out first (or removed with edits, which
  are already observed one by one).
- A file with content is refused: *"tests/test_a.py still has 212 lines.
  Move them out first; a file is deleted only once it is empty. A person
  deletes a file that still has content."*
- The observation: `path`, `sha256_before` (the file's original bytes when
  the session started), `deleted: true`.

This rule is the core of the safety argument. Code cannot disappear through
`delete`. Every line that leaves a file either goes somewhere else through a
`move`, with its bytes checked, or goes away through an edit, which is
recorded with its before and after hashes. A deleted test file therefore
shows up in the evidence as moves, with their hashes, followed by the deletion
of an empty file.

### `rename` (issue #832)

```json
{"op": "rename", "path": "tests/test_a.py", "to_path": "tests/unit/test_a.py"}
```

Moving a whole file used to take a move of every line and a delete of the
emptied file: two calls or more, line numbers to get right, and a syntax
check that could refuse a half-moved file. `rename` does it in one step,
still with every byte observed:

- The daemon reads `path`, writes the same bytes to `to_path` (created with
  its folders), reads them back, and only then removes `path`. A write or a
  read-back that fails removes the new file and its new folders: both or
  neither.
- `to_path` must not exist: a rename never replaces a file (move lines into
  an existing file with `move`). A secret-looking target is refused before
  that check, so the reply never says whether such a file exists.
- Both ends follow an edit's rules: inside the project, never VCS metadata,
  never a file that may hold secrets, a UTF-8 text file of at most
  `EDIT_MAX_BYTES`, `EDIT_MAX_FILES` per session, a file type a delivery
  writes. Both paths must be plain: no symlink or `..` along the way. The file
  must parse under its new name (`check_syntax`): a `.md` renamed `.py` is
  checked as Python.

The observation: `moved_sha256` (the daemon's sha256 of the bytes it read),
`bytes`, `lines`, `checked`, `source` (`path`, `sha256_before`,
`sha256_after: null`, `deleted: true`) and `target` (`path`,
`sha256_before: null`, `sha256_after`, `lines`, `created: true`). At finish
the source is `deleted` (with `sha256_original`) and the target `created`
(with its text), so the delivery deletes and writes them with the entries
that already exist. The test definitions the delivery removes from the old
path come back under the new one, so `tests_removed` counts none lost.

A rename keeps the core rule: the bytes that leave `path` arrive at `to_path`
and the daemon checks they are the same before it removes anything.

### `delete_folder` (issue #832)

```json
{"op": "delete_folder", "path": "tests/old"}
```

- Deletes a folder **only when nothing is left in it but folders and files
  this session created**, each still holding the bytes the session last wrote.
  An empty folder qualifies.
- A file that existed before the session is never removed with its folder:
  the reply names it and asks for `delete` first, which removes it only once
  it is empty. So every project file that goes away is still its own
  observation with its original hash.
- A symlink inside the folder refuses it (named, never followed or removed);
  the folder itself must be reached with no symlink or `..`. Never the
  project folder, VCS metadata or a folder that may hold secrets. At most 200
  entries are walked, top-down, so a large tree is refused before it is read.
- The observation: `deleted: true`, `existed` (whether the folder existed
  before the session: one the session made itself is removed at finish
  anyway), `folders` (every folder removed, deepest first) and `files` (each
  file the session created there, with the `sha256` and `lines` the daemon
  read before removing it).

The session records each folder removed. At finish, every folder that existed
before the session is put back (shallowest first, after the files are put
back; a file written back into a removed folder makes its folder first), and
those still gone are reported under `folders` with `deleted: true`.

A folder holding a file the session created with content may be deleted:
those bytes came into the file by a `move` or a `rename` (whose sources'
diffs show them leaving) or by an `edit`, each recorded, so the delivery's
effect is the same as an edit that removed those lines, which the daemon's
diff of the source shows and `tests_removed` counts.

### The session

The session already keeps each touched file's original bytes and puts them
back at `workspace.edit.finish`. It now also handles a file the session
created, which is removed at finish, and a file it deleted, which is written
back at finish. For each file, `finish` answers with one of three outcomes:

| Outcome | Fields |
|---|---|
| Changed | `content`, `sha256`, `changed: true` (as today) |
| Created | the same, with `created: true` |
| Deleted | `deleted: true`, `sha256_original`, no `content` |

## From the session to the delivery

1. **Backend, `workspace_edits.with_tool_edits`.** A deleted file becomes a
   delivery entry `{"path", "delete": true, "sha256_expected"}`.
   `sha256_expected` is the `sha256_original` that the daemon itself
   reported, never a value from the model.
2. **Daemon, `write_files`.** A `delete` entry unlinks the file only if:
   - it exists and is a regular file;
   - it is not a file that may hold secrets;
   - it is not a protected existing document;
   - its bytes still hash to `sha256_expected`.

   Its status is then `deleted`, with `sha256_before`. Otherwise the status is
   `rejected_delete`, with the reason.
3. **Git (`git_workspace.deliver`).** Deleted paths are staged with
   `git rm --cached --ignore-unmatch`, so the task's commit holds the
   deletion. (`git add` of a path Git never tracked, such as an ignored file,
   fails and would fail the whole delivery.)
4. **Undo without Git (`delivery_snapshot`).** The snapshot already keeps the
   bytes of every path it is asked to write. A deleted file is recorded as
   changed with `after_sha256: null`, and undo writes it back if the path is
   still empty.
5. **A folder (issue #832).** A folder reported `deleted` at finish becomes
   a delivery entry `{"path", "delete_folder": true}`
   (`workspace_edits.folder_deletions`), sent after the file deletions,
   deepest first. The daemon takes these entries last whatever their order
   (`workspace_tree.in_order`) and removes the folder only if it is a real
   folder reached with no symlink, may not hold secrets and is empty
   (`rmdir`, which refuses anything else): `deleted_folder`, or
   `rejected_delete_folder` with the reason. Git keeps no folders, so a Git
   delivery stages nothing for it. Without Git the snapshot keeps it as
   `folder: true` and undo makes it again before writing any file back into
   it; something else at its path is a conflict.
6. **"ok"** means every entry is `written`, `deleted` or `deleted_folder`.

## The evidence and the Verifier

- `tool_calls` records each `move`, `delete`, `rename` and `delete_folder`
  with the fields above, like every edit (`read_only: false`). The folders a
  delivery deletes are also on the evidence as `tool_edit_folder_deletions`,
  and `files_written` passes a `deleted_folder` and refutes a
  `rejected_delete_folder`.
- `workspace_writes` carries the delivery's `deleted` entries.
  `protected_check.observed_paths` counts a deletion as a change. Deleting a
  protected path (a test the evidence context owns, a check script, a
  workflow) is therefore held for a person, exactly like changing it.
- `rewritten_by_delivery` (a check the delivery rewrote is not evidence) also
  counts a deleted check script as rewritten.
- QA's acceptance test files are checked before the tests run
  (`delivery_checks.guard_test_files`): one that is missing is restored and the
  delivery refuted, so deleting one gains nothing.
- **Tests removed (`tests_removed`, 2026-11-24).** On 2026-11-24 (sprint 6,
  task 27) a Developer went around "only an empty file is deleted" without
  `delete` at all: it delivered `backend/tests/test_browser_image.py` whole
  with empty content (`additions 0, deletions 642`) and rewrote two other test
  files from memory, the old tests gone. The Verifier now counts test
  definitions in every test file the delivery wrote or deleted, from the
  daemon's diffs (`services/evidence/tests_removed.py`). A deleted file's
  report carries the diff of the bytes the daemon removed, so the lines that
  left with an edit are counted too. The names are summed over the whole
  delivery: a test moved to another test file of the delivery is not lost. A
  name removed and not added back anywhere holds the task for a person
  (`risk_tier` high, area `tests`), as a protected path does; a test file
  modified or deleted with no diff to count is unverifiable.
- **Residual risk.** Still not caught: a test hollowed out under its own name
  (`assert True`), a removed test replaced by a new one under the same name,
  tests removed by a console producer (its report has no diffs), test files
  outside the name patterns (`test_*.py`, `*_test.py`, `*.test.*`,
  `*.spec.*`), and tests generated at run time (parametrisation, loops). A
  renamed test counts as removed: a person decides. A count of collected
  tests per delivery would close more of the gap. Not built.

## Older daemons

The daemon announces the new operations as features (`PROTOCOL.md` §5.1):
`"workspace.edit": ["move", "delete"]` and `"workspace.generate": ["delete"]`.
The backend offers the `workspace__move` and `workspace__delete` tools only
when every connected daemon announces both features. An older daemon never
sees an operation it would misread.

`rename` and `delete_folder` are announced apart (§5.1.6):
`"workspace.edit": [..., "rename", "delete_folder"]` and
`"workspace.generate": [..., "delete_folder"]`. `workspace__rename` needs
`rename` and the delivery's `delete`; `workspace__delete_folder` needs
`delete_folder` on both subjects. Each is offered on its own, so a daemon
that announces only move and delete keeps them, and `tools_offered.withheld`
says why a tool was not offered.

## Threat model (STRIDE, the agent as the adversary)

| Threat | Example | Mitigation |
|---|---|---|
| Tampering: make failing tests vanish | Delete `test_x.py` | `delete` only removes an empty file. Emptying a file needs moves (bytes kept elsewhere, hash checked) or edits (each recorded). A deleted protected path is held for a person; a missing acceptance test is restored and refutes the delivery. A test file a delivery wrote or deleted has its test definitions counted from the daemon's diffs; a name lost from the whole delivery holds the task for a person (`tests_removed`). Residual: a test hollowed out under its own name, or removed by a console producer. |
| Tampering: hollow out a check | Delete `scripts/check_file_sizes.py` | Same as above. A check script the delivery rewrote or deleted is not evidence about it (`rewritten_by_delivery`). |
| Tampering: write outside the project | `to_path: ../../etc/x` | The daemon's resolver, as for every edit: no `..`, no symlink escape, no VCS metadata. |
| Information disclosure | Move lines from `.env` into a tracked file | `is_sensitive` refuses both ends of a move, as for read and edit. |
| Spoofing a hash | The model claims `moved_sha256` | Every hash is computed by the daemon from disk. The delivery's `sha256_expected` comes from the daemon's own `finish` reply. |
| Denial of service | A move that copies a huge range | `EDIT_MAX_BYTES` on both files, `EDIT_MAX_FILES` per session. |
| Repudiation | A deletion nobody can trace | The tool call, the delivery's `deleted` status, the commit and the undo snapshot all record it. |
| A deletion that wipes a person's work | The file changed after the session | The delivery deletes only bytes that still hash to `sha256_expected`. Otherwise `rejected_delete`. |

The same model for `rename` and `delete_folder` (issue #832):

| Threat | Example | Mitigation |
|---|---|---|
| Tampering: make tests vanish by a rename | Rename `test_x.py` to `notes.md` | A delivery writes only the file types it takes (`_deliverable`), and the target must parse under its new name. The old path's deletion is a change of that path (a protected test is held for a person), and `tests_removed` counts the names the old path lost against those the new path gained: a test file renamed to a name outside the test patterns loses them, which holds the task. |
| Tampering: overwrite a file through a rename | `to_path` an existing check script | Refused: a rename never replaces a file (409). |
| Tampering: make files vanish with their folder | `delete_folder` on `tests/` | Refused while anything in it existed before the session; each such file must be deleted on its own, only once empty. Only the session's own files go with the folder, each with the sha256 the daemon read. |
| Tampering: hollow out a folder through a symlink | A symlink in the folder to the person's home | Never followed or removed: a symlink inside refuses the deletion, a folder reached through one is refused, and the delivery's `rmdir` removes only an empty real folder reached by its own name. |
| Tampering: write outside the project | `to_path: ../../x.py`, `delete_folder` on `.` or `.git` | The daemon's resolver, as for every edit, and plain paths only; the project folder itself is refused. |
| Information disclosure | Rename `.env` to `env.py`; probe whether `.env` exists | `is_sensitive` refuses either end before anything else, so the reply never says whether a secret-looking file exists. Folders named like secrets (`.ssh`, `.aws`…) are never deleted. |
| Spoofing a hash | The model claims `moved_sha256` or a removed file's sha256 | Every hash is the daemon's, from the bytes it read; the rename checks the bytes it read back at the new path before it removes the old one. |
| Denial of service | A folder deletion on `node_modules` | At most 200 entries walked, top-down, refused before a large tree is read; `EDIT_MAX_BYTES` and `EDIT_MAX_FILES` bound a rename. |
| Repudiation | A folder gone with nobody to say why | The tool call (folders and files removed), the finish report, the delivery's `deleted_folder`, `tool_edit_folder_deletions` and the undo snapshot all record it. |
| A deletion that wipes a person's work | A file saved into the folder after the session | The delivery's `rmdir` refuses a folder that is not empty: `rejected_delete_folder`, the delivery is not `ok` and `files_written` refutes it. |

Residual risks: a renamed file is written by the delivery with the default
permissions, as every delivered file is, so an executable bit does not
follow it; a case-only rename on a case-insensitive file system is refused as
an existing target; a folder holding generated files a test run left (a
`__pycache__`) is refused until a person removes them.

## Not built

- Renaming a folder in one step. Renaming its files one by one and deleting
  the emptied folder does the same, with every byte observed.
- Removing generated files (a `__pycache__`, a test cache) with their folder.
  They are not the session's own files, so the folder is refused.
