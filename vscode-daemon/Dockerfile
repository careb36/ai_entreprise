# The base image by tag and digest (issue #842, CIS Docker Benchmark 4.2).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    git \
    && rm -rf /var/lib/apt/lists/*

# The lock compiled from requirements.in, every package checked against its
# sha256: a changed or substituted file on the index fails the build. nkeys,
# in the lock, signs the connection when the daemon uses a .creds file or an
# nkey seed (NATS_CREDS_FILE / NATS_NKEY_SEED, nats_connect.py).
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /app/requirements.txt

COPY abilities.py agent_instructions.py app_run.py atomic_write.py browser_probe.py code_graph.py code_lookup.py command_policy.py console_run.py daemon.py daemon_status.py daemon_stop.py delivery.py delivery_journal.py delivery_snapshot.py document_text.py exit_cleanup.py file_diff.py file_edits.py file_hash.py forge_gate.py git_audit_tag.py git_auto_resolve.py git_base.py git_boundary.py git_commit.py git_diff.py git_env.py git_local.py git_lock.py git_overlap.py git_read_at.py git_rerere.py git_resolve.py git_resolve_checks.py git_sync.py git_view.py git_workspace.py host_folders.py host_process.py js_test_scan.py junit_report.py line_endings.py local_merge.py lock_files.py lock_regen.py lsp_lookup.py lsp_server.py lsp_wire.py manifest_deps.py merge_mark.py nats_connect.py nats_scope.py operator_limits.py planted_faults.py platform_reviews.py playwright_pin.py program_run.py project_facts.py project_lock.py repo_map.py run_logs.py sandbox.py sandbox_cache.py sandbox_image.py security_probe.py self_host_checkout.py self_host_git.py shell_exec.py signatures.py sprint_integration.py stack_image.py win_job.py workspace_edit.py workspace_move.py workspace_read.py workspace_tree.py worktree_read.py /app/

COPY images/browser/probe-browser.js /app/images/browser/probe-browser.js

# A fixed, unprivileged user (issue #842, CIS Docker Benchmark 4.1). Run it
# with `--user <the projects' owner uid>:<gid>` so files it writes are theirs.
RUN groupadd --system --gid 10001 fabrique \
    && useradd --system --uid 10001 --gid 10001 --home-dir /home/fabrique \
        --create-home --shell /usr/sbin/nologin fabrique
USER 10001:10001

CMD ["python", "/app/daemon.py"]
