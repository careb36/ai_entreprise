"""Integration tests for CI pipeline execution of artifact validation."""

import subprocess
import sys
from pathlib import Path
from fixtures.mock_artifacts import INVALID_SYNTAX_ARTIFACT, VALID_PYTHON_ARTIFACT
from la_fabrique.validation.cli import run_mock_fail_test


def test_cli_mock_fail_test():
    """Verify dry-run mock fail test returns exit code 0 (confirming bad data is correctly rejected)."""
    exit_code = run_mock_fail_test()
    assert exit_code == 0


def test_cli_valid_code_invocation(tmp_path):
    """Test CLI execution with a valid Python file."""
    valid_file = tmp_path / "valid_sample.py"
    valid_file.write_text(VALID_PYTHON_ARTIFACT, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "la_fabrique.validation.cli", "--path", str(valid_file)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "PASSED" in result.stdout


def test_cli_invalid_code_invocation(tmp_path):
    """Test CLI execution with an invalid Python file."""
    invalid_file = tmp_path / "invalid_sample.py"
    invalid_file.write_text(INVALID_SYNTAX_ARTIFACT, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "la_fabrique.validation.cli", "--path", str(invalid_file)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "FAILED" in result.stdout
