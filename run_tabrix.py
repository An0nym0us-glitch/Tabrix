"""Launch TABRIX from a source checkout: ``python run_tabrix.py [file]``."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from tabrix.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
