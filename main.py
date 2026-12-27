from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path

# Ensure local modules can be imported regardless of current working directory
APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from ui import KeyMacroApp
from win32_engine import enable_dpi_awareness


def main() -> None:
    enable_dpi_awareness()
    root = tk.Tk()
    KeyMacroApp(root, data_dir=APP_DIR, entry_script=str(Path(__file__).resolve()))
    root.mainloop()


if __name__ == "__main__":
    main()
