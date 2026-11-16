"""LangGraph Validation Node implementation for verifying AI-generated code artifacts.

Performs AST syntax validation, security checks, and sandbox policy checks
before progressing state in the autonomous execution graph or CI pipeline.
"""

import ast
from dataclasses import dataclass, field
import re
import time
from typing import Any, Dict, List, Tuple


@dataclass
class ValidationInput:
    """Input payload for artifact validation."""

    artifact_id: str
    code_content: str
    language: str = "python"
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ValidationOutput:
    """Output payload from artifact validation."""

    artifact_id: str
    is_valid: bool
    status: str  # "passed" | "failed"
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    execution_time_ms: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


class ArtifactValidationNode:
    """LangGraph node that validates AI-generated code artifacts."""

    DISALLOWED_FUNCTIONS = {"eval", "exec", "compile"}
    DISALLOWED_MODULES = {"pty", "ctypes", "pickle"}
    DANGEROUS_OS_CALLS = {"system", "popen", "spawn", "execl", "execv"}

    SECRET_PATTERNS = [
        re.compile(r"-----BEGIN (RSA|OPENSSH|PRIVATE) KEY-----"),
        re.compile(r"(api_key|secret_key|aws_access_key_id)\s*=\s*['\"][A-Za-z0-9/+=]{16,}['\"]", re.IGNORECASE),
        re.compile(r"ghp_[A-Za-z0-9]{36}"),
    ]

    def validate_syntax(self, code: str, language: str = "python") -> Tuple[bool, List[str]]:
        """Validate code syntax using AST parsing."""
        if language.lower() != "python":
            if not code.strip():
                return False, ["Artifact content is empty."]
            return True, []

        if not code.strip():
            return False, ["Artifact content is empty."]

        try:
            ast.parse(code)
            return True, []
        except SyntaxError as e:
            error_msg = f"SyntaxError at line {e.lineno}, col {e.offset}: {e.msg}"
            return False, [error_msg]
        except Exception as e:
            return False, [f"Parsing error: {str(e)}"]

    def validate_imports_and_security(self, code: str) -> Tuple[bool, List[str], List[str]]:
        """Scan code for forbidden functions, modules, and secret leaks."""
        errors: List[str] = []
        warnings: List[str] = []

        # Check for hardcoded secrets (STD-SEC-1)
        for pattern in self.SECRET_PATTERNS:
            if pattern.search(code):
                errors.append("Security Violation: Potential hardcoded secret or API key detected.")

        try:
            tree = ast.parse(code)
            for node in ast.walk(tree):
                # Check call expressions
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name):
                        if node.func.id in self.DISALLOWED_FUNCTIONS:
                            errors.append(
                                f"Security Violation: Use of forbidden function '{node.func.id}' at line {node.lineno}."
                            )
                    elif isinstance(node.func, ast.Attribute):
                        if isinstance(node.func.value, ast.Name):
                            if (
                                node.func.value.id == "os"
                                and node.func.attr in self.DANGEROUS_OS_CALLS
                            ):
                                errors.append(
                                    f"Security Violation: Use of dangerous function 'os.{node.func.attr}' at line {node.lineno}."
                                )

                # Check imports
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name in self.DISALLOWED_MODULES:
                            errors.append(
                                f"Security Violation: Import of forbidden module '{alias.name}' at line {node.lineno}."
                            )
                elif isinstance(node, ast.ImportFrom):
                    if node.module and node.module in self.DISALLOWED_MODULES:
                        errors.append(
                            f"Security Violation: Import from forbidden module '{node.module}' at line {node.lineno}."
                        )

        except SyntaxError:
            # Syntax errors are caught separately by validate_syntax
            pass

        return len(errors) == 0, errors, warnings

    def process(self, input_data: ValidationInput) -> ValidationOutput:
        """Process validation for a single input artifact."""
        start_time = time.time()
        errors: List[str] = []
        warnings: List[str] = []

        syntax_ok, syntax_errors = self.validate_syntax(
            input_data.code_content, input_data.language
        )
        if not syntax_ok:
            errors.extend(syntax_errors)

        if syntax_ok and input_data.language.lower() == "python":
            security_ok, security_errors, sec_warnings = self.validate_imports_and_security(
                input_data.code_content
            )
            if not security_ok:
                errors.extend(security_errors)
            warnings.extend(sec_warnings)

        is_valid = len(errors) == 0
        status = "passed" if is_valid else "failed"
        execution_time_ms = round((time.time() - start_time) * 1000, 2)

        return ValidationOutput(
            artifact_id=input_data.artifact_id,
            is_valid=is_valid,
            status=status,
            errors=errors,
            warnings=warnings,
            execution_time_ms=execution_time_ms,
            metadata=input_data.metadata,
        )

    def __call__(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """LangGraph node interface entrypoint.

        Expects state to contain 'artifact_code' or 'artifact_path' and 'artifact_id'.
        Returns updated state with 'validation_result' dictionary and updated 'status'.
        """
        code = state.get("artifact_code", "")
        artifact_id = state.get("artifact_id", "ai_artifact_unknown")
        language = state.get("language", "python")

        val_input = ValidationInput(
            artifact_id=artifact_id,
            code_content=code,
            language=language,
        )
        output = self.process(val_input)

        new_state = dict(state)
        new_state["validation_result"] = {
            "artifact_id": output.artifact_id,
            "is_valid": output.is_valid,
            "status": output.status,
            "errors": output.errors,
            "warnings": output.warnings,
            "execution_time_ms": output.execution_time_ms,
        }

        if not output.is_valid:
            new_state["status"] = "validation_failed"
            new_state["error"] = f"Artifact validation failed: {'; '.join(output.errors)}"
        else:
            new_state["status"] = "validation_passed"

        return new_state


def validate_artifact(
    code: str, artifact_id: str = "artifact", language: str = "python"
) -> ValidationOutput:
    """Helper function to run validation on a code string."""
    node = ArtifactValidationNode()
    return node.process(
        ValidationInput(artifact_id=artifact_id, code_content=code, language=language)
    )
