"""Entry point of the bundled Omega Lab app (PyInstaller builds it into Omega Lab / Omega Lab.exe)."""
import multiprocessing
import sys

from omega.launch import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
