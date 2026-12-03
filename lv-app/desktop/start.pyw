"""Console-free Explorer and taskbar entry point."""
import os
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
os.chdir(root)
sys.path.insert(0, str(root))
os.environ.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1",
                  PYTHONPATH=str(root))

from desktop.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
