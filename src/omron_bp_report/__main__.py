"""Allow running the tool as ``python -m omron_bp_report``."""

import sys

from omron_bp_report.cli import main

if __name__ == "__main__":
    sys.exit(main())
