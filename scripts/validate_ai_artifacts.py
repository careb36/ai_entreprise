#!/usr/bin/env python3
"""
CLI Script for GitHub Actions CI Pipeline to validate AI-generated code artifacts
using the LangGraph validation node logic.
"""

import argparse
import subprocess
import sys
from pathlib import Path
from typing import List

# Ensure src module resolution
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.validation.node import ValidationState, langgraph_validation_node


def get_changed_files(base_sha: str, head_sha: str) -> List[str]:
    """Retrieve list of modified Python files between git SHAs."""
    try:
        cmd = ["git", "diff", "--name-only", "--diff-filter=d", f"{base_sha}...{head_sha}"]
        output = subprocess.check_output(cmd, text=True)
        return [f.strip() for f in output.splitlines() if f.strip().endswith(".py")]
    except Exception as e:
        print(f"Warning: Failed to query git diff between {base_sha} and {head_sha}: {e}")
        return []


def validate_file(file_path: Path) -> bool:
    """Invokes the LangGraph validation node against a file on disk."""
    if not file_path.exists():
        print(f"File not found: {file_path}")
        return False

    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception as e:
        print(f"Failed to read file {file_path}: {e}")
        return False

    initial_state: ValidationState = {
        "artifact_code": content,
        "artifact_path": str(file_path),
    }

    result_state = langgraph_validation_node(initial_state)
    val_res = result_state["validation_result"]

    print(f"\n--- Validating Artifact: {file_path} ---")
    if val_res["valid"]:
        print(f"🟢 PASSED (AST Nodes: {val_res['metrics'].get('node_count', 0)})")
        return True
    else:
        print(f"🔴 REJECTED - Errors found by LangGraph Validation Node:")
        for err in val_res["errors"]:
            print(f"  ❌ {err}")
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Artifact CI Validation Runner")
    parser.add_argument("--base-sha", help="Base commit SHA for PR diff comparison")
    parser.add_argument("--head-sha", help="Head commit SHA for PR diff comparison")
    parser.add_argument("--files", nargs="*", help="Explicit list of files to validate")
    parser.add_argument("--all", action="store_true", help="Validate all python files in src/")

    args = parser.parse_args()
    files_to_validate: List[Path] = []

    if args.files:
        files_to_validate = [Path(f) for f in args.files]
    elif args.base_sha and args.head_sha:
        changed = get_changed_files(args.base_sha, args.head_sha)
        files_to_validate = [Path(f) for f in changed]
    elif args.all:
        files_to_validate = list(Path("src").rglob("*.py"))
    else:
        files_to_validate = list(Path("src").rglob("*.py"))

    if not files_to_validate:
        print("No Python files found or specified for AI artifact validation.")
        sys.exit(0)

    print(f"Starting LangGraph validation check on {len(files_to_validate)} file(s)...")

    failed_files: List[Path] = []
    for file_path in files_to_validate:
        if not validate_file(file_path):
            failed_files.append(file_path)

    print("\n================ LangGraph Validation Summary ================")
    if failed_files:
        print(f"❌ Validation FAILED on {len(failed_files)} file(s):")
        for f in failed_files:
            print(f"  - {f}")
        sys.exit(1)
    else:
        print("✅ All AI artifacts passed LangGraph validation checks successfully.")
        sys.exit(0)


if __name__ == "__main__":
    main()
