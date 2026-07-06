"""
tests/conftest.py — pytest configuration for ScrapeForge test suite.

Excludes non-test files that pytest would otherwise try to collect
(self_test.py, *.txt output files) and ensures the project root is on sys.path.
"""
import sys
from pathlib import Path

# Ensure project root is importable for all test modules
root = Path(__file__).parent.parent
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

# Prevent pytest from trying to collect standalone scripts and output files
collect_ignore = ["self_test.py"]
collect_ignore_glob = ["*.txt"]
