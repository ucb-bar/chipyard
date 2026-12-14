#!/usr/bin/env python3
"""Concurrent Chipyard setup. Normally run through scripts/build-setup.sh."""
import os
import sys

if sys.version_info < (3, 8):
    sys.exit("Chipyard setup needs Python 3.8 or newer (python3 is %s)" % sys.version.split()[0])

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cysetup.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
