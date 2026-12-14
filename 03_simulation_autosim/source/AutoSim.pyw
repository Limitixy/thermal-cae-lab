# -*- coding: utf-8 -*-
"""AutoSim launcher — double-click this file.

The window is implemented in ``app/gui.py``; this file only makes sure the
package root is importable when Windows starts the script from anywhere.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.gui import main  # noqa: E402

if __name__ == '__main__':
    main()
