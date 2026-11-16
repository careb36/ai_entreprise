"""CLI entrypoint for validating AI artifacts in CI pipelines."""

import argparse
from pathlib import Path
import sys
from typing import List, Optional

from src.la_fabrique.validation.node import ArtifactValidationNode, ValidationInput


def run_cli(args: Optional[List[str]] = None) -> int:
    """Run validation CLI on target artifact files or directories."""
    parser = argparse.ArgumentParser(
        description="Validate AI-generated code artifacts for syntax and security violations."
    )
    parser.add_argument("path", help="Path to artifact file or directory to validate")
    parser.add_argument("--strict", action="store_true", help="Fail on warnings")

    parsed_args = parser.parse_args(args)
    target_path = Path(parsed_args.path)

    if not target_path.exists():
        print(f"Error: Path {target_path} does not exist.", file=sys.stderr)
        return 1

    node = ArtifactValidationNode()
    files_to_check: List[Path] = []

    if target_path.is_file():
        files_to_check.append(target_path)
    else:
        files_to_check.extend(target_path.glob("**/*.py"))

    if not files_to_check:
        print(f"No validation target files found in {target_path}.")
        return 0

    has_failures = False
    for file_path in files_to_check:
        code = file_path.read_text(encoding="utf-8")
        result = node.process(
            ValidationInput(
                artifact_id=file_path.name,
                code_content=code,
                language="python" if file_path.suffix == ".py" else "text",
            )
        )

        if not result.is_valid:
            has_failures = True
            print(f"[FAIL] {file_path}")
            for err in result.errors:
                print(f"  - Error: {err}")
        else:
            print(f"[PASS] {file_path}")

    return 1 if has_failures else 0


if __name__ == "__main__":
    sys.exit(run_cli())
