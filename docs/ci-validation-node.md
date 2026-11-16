# LangGraph AI Artifact Validation CI Pipeline

## Overview
This documentation describes the integration of the LangGraph validation node into La Fabrique's GitHub Actions CI pipeline (`.github/workflows/ai-artifact-validation.yml`).

The automated check triggers on self-generated pull requests (e.g., branches prefixed with `ai/` or `la-fabrique-bot/`, PRs labeled `ai-generated`, or PRs created by automated bots).

## Architecture & Workflow Steps
1. **Trigger Phase**: Inspects PR metadata (branch prefix, author, or labels) or manual `workflow_dispatch`.
2. **Dry-Run Self-Test Phase**: Runs `pytest tests/test_ci_validation.py` against both valid and invalid mock fixtures. The step verifies that bad mock data (security AST violations, syntax errors) is caught and correctly rejected prior to evaluating PR diffs.
3. **Artifact Analysis Phase**: Invokes `scripts/validate_ai_artifacts.py` against modified files in the PR diff.
4. **LangGraph Security Node Inspection**:
   - Performs Python AST parsing.
   - Detects blacklisted imports (`subprocess`, `ctypes`, `pickle`, `socket`).
   - Rejects dangerous calls (`eval`, `exec`, `os.system`, `subprocess.run`).
   - Scans for hardcoded credential patterns (`STD-SEC-1`).
5. **Execution Gate**: Returns exit status `0` if approved (`status: APPROVED`) or non-zero if rejected (`status: REJECTED`), blocking invalid AI code from merging.

## Local Execution & Dry-Run Verification
Developers and automated tasks can run local validation using:

```bash
# Run unit & fixture integration tests
pytest tests/test_ci_validation.py -v

# Run artifact validation against target files
python scripts/validate_ai_artifacts.py --files tests/fixtures/invalid_artifact_security.py
