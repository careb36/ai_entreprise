"""Unsafe code fixture for testing security rule validation."""

import os


def dangerous_operation(path: str) -> None:
    """Uses forbidden eval and os.system calls."""
    eval("print('dangerous evaluation')")
    os.system(f"rm -rf {path}")
