"""Mock artifact constants and loader helpers for validation tests."""

from pathlib import Path

VALID_PYTHON_ARTIFACT = """
def process_data(items: list[int]) -> int:
    \"\"\"Sum even numbers in input array.\"\"\"
    return sum(item for item in items if item % 2 == 0)
"""

INVALID_SYNTAX_ARTIFACT = """
def invalid_syntax_function(:
    pass
"""

UNSAFE_SECURITY_ARTIFACT = """
import os

def dangerous_function(cmd: str):
    eval("print('executing')")
    os.system(cmd)
"""


def get_fixture_path(filename: str) -> Path:
    """Return path to fixture file."""
    return Path(__file__).parent / filename
