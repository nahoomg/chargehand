"""A stand-in for agy in tests: tests/fake_agent.py as the agy kind (SPEC §9.2)."""

import sys

from fake_agent import QUOTA_ERROR, SCENARIOS, USAGE, main

__all__ = ["QUOTA_ERROR", "SCENARIOS", "USAGE"]

if __name__ == "__main__":
    sys.exit(main("agy", sys.argv[1:]))
