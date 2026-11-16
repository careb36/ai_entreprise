"""Automated unit tests for sandbox execution validation node."""

from src.nodes.validation_node import SandboxExecutor, validate_artifact_node


def test_ac_sandbox_val_01_default_executor():
    """AC-SANDBOX-01: Default sandbox executor validates mock input successfully."""
    state = {
        "validation_input": {
            "artifact_id": "sandbox_01",
            "code_content": "print('hello')",
            "language": "python",
        }
    }

    res = validate_artifact_node(state)

    assert "validation_output" in res
    output = res["validation_output"]
    assert output["artifact_id"] == "sandbox_01"
    assert output["is_valid"] is True


class FailingSandboxExecutor(SandboxExecutor):
    """Mock sandbox executor simulating execution failure."""

    def execute(self, code: str, language: str, timeout: int):
        return {
            "success": False,
            "stdout": "",
            "stderr": "Memory limit exceeded",
            "security_flags": ["OOM_KILLED"],
        }


def test_ac_sandbox_val_02_custom_executor_failure():
    """AC-SANDBOX-02: Failed sandbox execution sets is_valid to False."""
    executor = FailingSandboxExecutor()
    state = {
        "validation_input": {
            "artifact_id": "sandbox_02",
            "code_content": "x = [1] * 10**10",
            "language": "python",
        }
    }

    res = validate_artifact_node(state, executor=executor)

    output = res["validation_output"]
    assert output["is_valid"] is False
    assert "Memory limit exceeded" in output["errors"]
    assert "OOM_KILLED" in output["security_flags"]
