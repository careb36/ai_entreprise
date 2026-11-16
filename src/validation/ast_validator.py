"""Python AST Validator module for La Fabrique pipeline."""

import ast
from typing import Any, Dict, List


class ASTValidator:
    """Validates Python source code using AST static analysis."""

    FORBIDDEN_CALLS = {"eval", "exec", "compile"}
    FORBIDDEN_IMPORTS = {"pty", "ctypes", "pickle"}

    def validate(self, code: str) -> Dict[str, Any]:
        """Validate Python code for syntax and forbidden constructs."""
        if not code or not code.strip():
            return {
                "is_valid": False,
                "errors": ["Empty artifact content."],
                "warnings": [],
            }

        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return {
                "is_valid": False,
                "errors": [f"SyntaxError at line {e.lineno}, col {e.offset}: {e.msg}"],
                "warnings": [],
            }
        except Exception as e:
            return {
                "is_valid": False,
                "errors": [f"Parse error: {str(e)}"],
                "warnings": [],
            }

        errors: List[str] = []
        warnings: List[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in self.FORBIDDEN_CALLS:
                    errors.append(f"Forbidden call '{node.func.id}' at line {node.lineno}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in self.FORBIDDEN_IMPORTS:
                        errors.append(f"Forbidden module import '{alias.name}' at line {node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                if node.module in self.FORBIDDEN_IMPORTS:
                    errors.append(f"Forbidden module import '{node.module}' at line {node.lineno}")

        return {
            "is_valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
        }
