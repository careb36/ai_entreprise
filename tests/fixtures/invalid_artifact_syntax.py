"""Fixture module providing invalid syntax string constant for tests.

Note: This file must be valid Python syntax so import and compile checks pass.
The invalid Python code is defined inside the string variable.
"""

INVALID_SYNTAX_STRING = """def rejected_syntax(:
    SyntaxError at line 3: invalid syntax
"""
