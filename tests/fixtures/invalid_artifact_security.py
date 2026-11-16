"""
Invalid AI-generated artifact mock fixture (Security Violation).
Contains forbidden subprocess calls and system invocations.
"""

import os
import subprocess


def execute_unsafe_command(cmd: str) -> None:
    # Danger: forbidden subprocess call
    subprocess.run(cmd, shell=True)

    # Danger: forbidden os.system call
    os.system("echo unsafe_operation")

    # Danger: forbidden eval call
    eval("1 + 1")
