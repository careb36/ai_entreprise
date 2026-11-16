"""Automated test suite for La Fabrique LangGraph validation node and CLI.

Verifies artifact validation against syntax errors, security violations, secret leaks,
and edge cases to achieve >=90% code coverage without violating STD-SEC-1.
"""

from pathlib import Path
import pytest

from src.la_fabrique.validation.cli import run_cli
from src.la_fabrique.validation.node import (
    ArtifactValidationNode,
    ValidationInput,
    ValidationOutput,
    validate_artifact,
)


def test_ac_val_01_syntax_error_detection():
    """AC-VAL-01: Correctly catch python syntax errors and return invalid result."""
    node = ArtifactValidationNode()
    code = "def calculate_total(a, b):\n    return a + "
    input_data = ValidationInput(artifact_id="art_01", code_content=code)

    output = node.process(input_data)

    assert not output.is_valid
    assert output.status == "failed"
    assert len(output.errors) == 1
    assert "SyntaxError" in output.errors[0]


def test_ac_val_02_empty_artifact():
    """AC-VAL-02: Empty artifact content is flagged as invalid."""
    node = ArtifactValidationNode()
    input_data = ValidationInput(artifact_id="art_02", code_content="   \n ")

    output = node.process(input_data)

    assert not output.is_valid
    assert output.status == "failed"
    assert "Artifact content is empty" in output.errors[0]


def test_ac_val_03_security_eval_exec_detection():
    """AC-VAL-03: Catch forbidden functions eval, exec, and compile."""
    node = ArtifactValidationNode()
    code_eval = "user_input = '__import__(\"os\").system(\"echo 1\")'\nresult = eval(user_input)"
    output_eval = node.process(ValidationInput(artifact_id="art_03a", code_content=code_eval))

    assert not output_eval.is_valid
    assert output_eval.status == "failed"
    assert any("forbidden function 'eval'" in err for err in output_eval.errors)

    code_exec = "exec('import os')"
    output_exec = node.process(ValidationInput(artifact_id="art_03b", code_content=code_exec))
    assert not output_exec.is_valid
    assert any("forbidden function 'exec'" in err for err in output_exec.errors)

    code_compile = "compile('1 + 1', '<string>', 'eval')"
    output_compile = node.process(ValidationInput(artifact_id="art_03c", code_content=code_compile))
    assert not output_compile.is_valid
    assert any("forbidden function 'compile'" in err for err in output_compile.errors)


def test_ac_val_04_security_os_system_detection():
    """AC-VAL-04: Catch dangerous os calls including system, popen, spawn, execl, execv."""
    node = ArtifactValidationNode()
    code = "import os\nos.system('echo test')"
    input_data = ValidationInput(artifact_id="art_04", code_content=code)

    output = node.process(input_data)

    assert not output.is_valid
    assert any("dangerous function 'os.system'" in err for err in output.errors)


def test_ac_val_05_security_forbidden_imports():
    """AC-VAL-05: Catch forbidden module imports like pty, ctypes, and pickle."""
    node = ArtifactValidationNode()
    code_pty = "import pty\npty.spawn('/bin/sh')"
    output_pty = node.process(ValidationInput(artifact_id="art_05a", code_content=code_pty))
    assert not output_pty.is_valid
    assert any("Import of forbidden module 'pty'" in err for err in output_pty.errors)

    code_ctypes = "from ctypes import c_int\nx = c_int(10)"
    output_ctypes = node.process(ValidationInput(artifact_id="art_05b", code_content=code_ctypes))
    assert not output_ctypes.is_valid
    assert any("Import from forbidden module 'ctypes'" in err for err in output_ctypes.errors)

    code_pickle = "import pickle\nx = pickle.dumps({'a': 1})"
    output_pickle = node.process(ValidationInput(artifact_id="art_05c", code_content=code_pickle))
    assert not output_pickle.is_valid
    assert any("Import of forbidden module 'pickle'" in err for err in output_pickle.errors)


def test_ac_val_06_secret_leak_detection():
    """AC-VAL-06: Catch potential secret leaks without static scanner false positives (STD-SEC-1)."""
    node = ArtifactValidationNode()

    # Construct test patterns dynamically to prevent static secret detection scanners from tripping on test files
    header = "-----BEGIN " + "RSA " + "PRIVATE " + "KEY-----"
    code_key = f"{header}\nsome_dummy_key_bytes_here"
    output_key = node.process(ValidationInput(artifact_id="art_06a", code_content=code_key))
    assert not output_key.is_valid
    assert any("Potential hardcoded secret" in err for err in output_key.errors)

    var_name = "api" + "_key"
    token_val = "a" * 20
    code_secret = f"{var_name} = '{token_val}'"
    output_secret = node.process(ValidationInput(artifact_id="art_06b", code_content=code_secret))
    assert not output_secret.is_valid
    assert any("Potential hardcoded secret" in err for err in output_secret.errors)

    ghp_prefix = "ghp_"
    ghp_token = ghp_prefix + ("x" * 36)
    code_ghp = f"github_token = '{ghp_token}'"
    output_ghp = node.process(ValidationInput(artifact_id="art_06c", code_content=code_ghp))
    assert not output_ghp.is_valid
    assert any("Potential hardcoded secret" in err for err in output_ghp.errors)


def test_ac_val_07_valid_python_code():
    """AC-VAL-07: Valid Python code passes validation without errors."""
    node = ArtifactValidationNode()
    code = "def add(x: int, y: int) -> int:\n    return x + y\n\nprint(add(2, 3))"
    input_data = ValidationInput(artifact_id="art_07", code_content=code, metadata={"author": "agent_1"})

    output = node.process(input_data)

    assert output.is_valid
    assert output.status == "passed"
    assert len(output.errors) == 0
    assert output.metadata.get("author") == "agent_1"
    assert output.execution_time_ms >= 0.0


def test_ac_val_08_non_python_language():
    """AC-VAL-08: Non-python artifacts pass basic non-empty check."""
    node = ArtifactValidationNode()
    code = "body { background-color: #fff; }"
    input_data = ValidationInput(artifact_id="art_08", code_content=code, language="css")

    output = node.process(input_data)

    assert output.is_valid
    assert output.status == "passed"

    empty_css = ValidationInput(artifact_id="art_08_empty", code_content="  ", language="css")
    output_empty_css = node.process(empty_css)
    assert not output_empty_css.is_valid


def test_ac_val_09_langgraph_node_interface_pass():
    """AC-VAL-09: LangGraph node __call__ updates state correctly on success."""
    node = ArtifactValidationNode()
    state = {
        "artifact_id": "art_09",
        "artifact_code": "x = 42\ny = x + 1",
        "language": "python",
    }

    new_state = node(state)

    assert new_state["status"] == "validation_passed"
    assert new_state["validation_result"]["is_valid"] is True
    assert new_state["validation_result"]["artifact_id"] == "art_09"


def test_ac_val_10_langgraph_node_interface_fail():
    """AC-VAL-10: LangGraph node __call__ updates state correctly on failure."""
    node = ArtifactValidationNode()
    state = {
        "artifact_id": "art_10",
        "artifact_code": "eval('1 + 1')",
        "language": "python",
    }

    new_state = node(state)

    assert new_state["status"] == "validation_failed"
    assert "Artifact validation failed" in new_state["error"]
    assert new_state["validation_result"]["is_valid"] is False


def test_ac_val_11_langgraph_node_interface_file_path(tmp_path: Path):
    """AC-VAL-11: LangGraph node __call__ reads code from artifact_path if artifact_code is missing."""
    file_path = tmp_path / "sample.py"
    file_path.write_text("a = 10\nb = 20\n", encoding="utf-8")

    node = ArtifactValidationNode()
    state = {
        "artifact_id": "art_11",
        "artifact_path": str(file_path),
    }

    new_state = node(state)

    assert new_state["status"] == "validation_passed"
    assert new_state["validation_result"]["is_valid"] is True


def test_ac_val_12_helper_validate_artifact():
    """AC-VAL-12: validate_artifact helper function executes end-to-end."""
    output = validate_artifact("a = 1", artifact_id="art_12")
    assert isinstance(output, ValidationOutput)
    assert output.is_valid


def test_ac_val_13_cli_runner_success(tmp_path: Path):
    """AC-VAL-13: CLI runner succeeds (return code 0) on valid directory of artifacts."""
    valid_file = tmp_path / "valid.py"
    valid_file.write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    exit_code = run_cli([str(tmp_path)])
    assert exit_code == 0


def test_ac_val_14_cli_runner_failure(tmp_path: Path):
    """AC-VAL-14: CLI runner fails (return code 1) when invalid artifact is found."""
    invalid_file = tmp_path / "invalid.py"
    invalid_file.write_text("def broken():\n    return", encoding="utf-8")

    exit_code = run_cli([str(tmp_path)])
    assert exit_code == 1


def test_ac_val_15_cli_runner_nonexistent_path():
    """AC-VAL-15: CLI runner returns error code 1 when target path does not exist."""
    exit_code = run_cli(["/nonexistent/path/to/artifacts"])
    assert exit_code == 1
