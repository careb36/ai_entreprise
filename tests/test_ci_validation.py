"""
Unit and Integration tests for CI Validation Node and CLI Runner.
Verifies dry-run behavior for both valid and bad mock data.
"""

import subprocess
import sys
from pathlib import Path

from src.validation.node import ValidationState, langgraph_validation_node

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_validation_node_valid_artifact():
    valid_file = FIXTURES_DIR / "valid_artifact.py"
    code = valid_file.read_text(encoding="utf-8")

    state: ValidationState = {
        "artifact_code": code,
        "artifact_path": str(valid_file),
    }

    res_state = langgraph_validation_node(state)
    assert res_state["status"] == "APPROVED"
    assert res_state["validation_result"]["valid"] is True
    assert len(res_state["error_messages"]) == 0


def test_validation_node_invalid_security_artifact():
    invalid_file = FIXTURES_DIR / "invalid_artifact_security.py"
    code = invalid_file.read_text(encoding="utf-8")

    state: ValidationState = {
        "artifact_code": code,
        "artifact_path": str(invalid_file),
    }

    res_state = langgraph_validation_node(state)
    assert res_state["status"] == "REJECTED"
    assert res_state["validation_result"]["valid"] is False
    assert len(res_state["error_messages"]) >= 3

    errors_text = " ".join(res_state["error_messages"])
    assert "subprocess" in errors_text
    assert "os.system" in errors_text
    assert "eval" in errors_text


def test_validation_node_invalid_syntax_artifact():
    invalid_file = FIXTURES_DIR / "invalid_artifact_syntax.py"
    code = invalid_file.read_text(encoding="utf-8")

    state: ValidationState = {
        "artifact_code": code,
        "artifact_path": str(invalid_file),
    }

    res_state = langgraph_validation_node(state)
    assert res_state["status"] == "REJECTED"
    assert res_state["validation_result"]["valid"] is False
    assert any("Syntax error" in err for err in res_state["error_messages"])


def test_cli_runner_pass_on_valid_artifact():
    valid_file = FIXTURES_DIR / "valid_artifact.py"
    cmd = [sys.executable, "scripts/validate_ai_artifacts.py", "--files", str(valid_file)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0
    assert "PASSED" in res.stdout


def test_cli_runner_fail_on_invalid_artifact():
    invalid_file = FIXTURES_DIR / "invalid_artifact_security.py"
    cmd = [sys.executable, "scripts/validate_ai_artifacts.py", "--files", str(invalid_file)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode != 0
    assert "REJECTED" in res.stdout
    assert "Validation FAILED" in res.stdout
