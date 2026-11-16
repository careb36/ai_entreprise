"""LangGraph AST Validation Node implementation."""

from typing import Any, Dict
from src.validation.ast_validator import ASTValidator


def ast_validation_node(state: Dict[str, Any]) -> Dict[str, Any]:
    """LangGraph node function to perform AST validation on state artifact."""
    code = state.get("artifact_code", "")
    artifact_id = state.get("artifact_id", "unknown")

    validator = ASTValidator()
    result = validator.validate(code)

    new_state = dict(state)
    new_state["ast_validation"] = {
        "artifact_id": artifact_id,
        "is_valid": result["is_valid"],
        "errors": result["errors"],
        "warnings": result["warnings"],
    }

    if not result["is_valid"]:
        new_state["status"] = "ast_validation_failed"
        new_state["error"] = f"AST validation failed: {'; '.join(result['errors'])}"
    else:
        new_state["status"] = "ast_validation_passed"

    return new_state
