"""Automated tests for AST validation node and ASTValidator."""

from src.nodes.ast_validation_node import ast_validation_node
from src.validation.ast_validator import ASTValidator


def test_ac_ast_val_01_valid_code():
    """AC-AST-01: Valid python code passes AST validation node."""
    state = {
        "artifact_id": "ast_01",
        "artifact_code": "def double(x):\n    return x * 2",
    }

    res_state = ast_validation_node(state)

    assert res_state["status"] == "ast_validation_passed"
    assert res_state["ast_validation"]["is_valid"] is True
    assert len(res_state["ast_validation"]["errors"]) == 0


def test_ac_ast_val_02_syntax_error():
    """AC-AST-02: Syntax error detected by AST validation node."""
    state = {
        "artifact_id": "ast_02",
        "artifact_code": "class Foo",
    }

    res_state = ast_validation_node(state)

    assert res_state["status"] == "ast_validation_failed"
    assert res_state["ast_validation"]["is_valid"] is False
    assert any("SyntaxError" in err for err in res_state["ast_validation"]["errors"])


def test_ac_ast_val_03_forbidden_call():
    """AC-AST-03: Forbidden call eval is detected by ASTValidator."""
    validator = ASTValidator()
    result = validator.validate("eval('2 + 2')")

    assert not result["is_valid"]
    assert any("Forbidden call 'eval'" in err for err in result["errors"])


def test_ac_ast_val_04_forbidden_import():
    """AC-AST-04: Forbidden import pty is detected by ASTValidator."""
    validator = ASTValidator()
    result = validator.validate("import pty")

    assert not result["is_valid"]
    assert any("Forbidden module import 'pty'" in err for err in result["errors"])


def test_ac_ast_val_05_empty_code():
    """AC-AST-05: Empty code string returns invalid status."""
    validator = ASTValidator()
    result = validator.validate("")

    assert not result["is_valid"]
    assert "Empty artifact content." in result["errors"]
