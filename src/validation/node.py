"""
LangGraph Validation Node for AI Artifact Execution.
Secures, analyzes, and validates AI-generated code artifacts prior to state progression.
"""

import ast
import logging
from typing import Any, Dict, List, TypedDict

logger = logging.getLogger(__name__)

# Security blacklists for static AST analysis
FORBIDDEN_MODULES = {
    "subprocess",
    "ctypes",
    "pickle",
    "pty",
    "socket",
}

FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
}

SECRET_PATTERNS = [
    "AWS_SECRET_ACCESS_KEY",
    "BEGIN RSA PRIVATE KEY",
    "BEGIN PRIVATE KEY",
    "ghp_",
    "github_pat_",
]


class ValidationResult(TypedDict):
    valid: bool
    errors: List[str]
    warnings: List[str]
    metrics: Dict[str, Any]


class ValidationState(TypedDict, total=False):
    artifact_code: str
    artifact_path: str
    validation_result: ValidationResult
    status: str
    error_messages: List[str]


class SecurityASTVisitor(ast.NodeVisitor):
    """AST Visitor to detect unsafe imports and function calls in Python code."""

    def __init__(self) -> None:
        self.errors: List[str] = []
        self.warnings: List[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name in FORBIDDEN_MODULES:
                self.errors.append(
                    f"Forbidden module import detected: '{alias.name}' at line {node.lineno}"
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        if module in FORBIDDEN_MODULES:
            self.errors.append(
                f"Forbidden module import detected: '{module}' at line {node.lineno}"
            )
        for alias in node.names:
            full_name = f"{module}.{alias.name}" if module else alias.name
            if alias.name in {"system", "popen"} and module in {"os", "os.path"}:
                self.errors.append(
                    f"Forbidden OS call import detected: '{full_name}' at line {node.lineno}"
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name):
            if node.func.id in FORBIDDEN_CALLS:
                self.errors.append(
                    f"Forbidden built-in function invocation: '{node.func.id}()' at line {node.lineno}"
                )
        elif isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name):
                func_name = f"{node.func.value.id}.{node.func.attr}"
                if func_name in {"os.system", "os.popen", "subprocess.run", "subprocess.Popen", "subprocess.call"}:
                    self.errors.append(
                        f"Forbidden system execution call: '{func_name}()' at line {node.lineno}"
                    )
        self.generic_visit(node)


def validate_code_security(code_content: str, filename: str = "<unknown>") -> ValidationResult:
    """
    Performs static AST, security scan, and syntax validation on Python artifacts.
    Returns a ValidationResult object detailing safety and validity.
    """
    errors: List[str] = []
    warnings: List[str] = []

    # 1. Syntax Parsing check
    try:
        tree = ast.parse(code_content, filename=filename)
    except SyntaxError as e:
        errors.append(f"Syntax error in {filename}:{e.lineno}:{e.offset or 0}: {e.msg}")
        return ValidationResult(
            valid=False,
            errors=errors,
            warnings=warnings,
            metrics={"node_count": 0, "has_syntax_error": True},
        )

    # 2. AST Security Inspection
    visitor = SecurityASTVisitor()
    visitor.visit(tree)
    errors.extend(visitor.errors)
    warnings.extend(visitor.warnings)

    # 3. Secret Pattern Scanning (STD-SEC-1)
    for idx, line in enumerate(code_content.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("#") or "pragma: allowlist secret" in stripped:
            continue
        for pattern in SECRET_PATTERNS:
            if pattern in line:
                errors.append(f"Hardcoded secret pattern '{pattern}' detected in {filename}:{idx}")

    node_count = len(list(ast.walk(tree)))
    is_valid = len(errors) == 0

    return ValidationResult(
        valid=is_valid,
        errors=errors,
        warnings=warnings,
        metrics={"node_count": node_count, "has_syntax_error": False},
    )


def langgraph_validation_node(state: ValidationState) -> ValidationState:
    """
    LangGraph node entrypoint for validating AI code artifacts.
    Evaluates artifact safety and updates graph state prior to execution.
    """
    code = state.get("artifact_code", "")
    path = state.get("artifact_path", "<in-memory>")

    res = validate_code_security(code, filename=path)

    updated_state: ValidationState = {
        **state,
        "validation_result": res,
        "status": "APPROVED" if res["valid"] else "REJECTED",
        "error_messages": res["errors"],
    }
    return updated_state
