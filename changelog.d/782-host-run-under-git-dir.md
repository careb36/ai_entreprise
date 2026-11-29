Fixed

* **A host-mode test run from a worktree under `.git` now says so.** Task and sprint worktrees live under `.git/fabrique-worktrees/`, where Vite's default `server.fs.deny` (`**/.git/**`) makes Vitest with jsdom fail every file. The platform's sandboxed runs (container and bwrap) mount the worktree at `/workspace` and are not affected; a host run is, so the daemon's sandbox report adds `workdir_under_git_dir: true`, and the Verifier's `sandbox` record and the integration's pull request body say a failure may come from where it ran (issue #782).
