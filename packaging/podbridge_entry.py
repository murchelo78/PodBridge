"""Entry script for the packaged (PyInstaller) build."""
import sys

from podbridge.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
