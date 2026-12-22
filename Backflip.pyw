"""Double-click to open Backflip without a command prompt window."""
import sys
import tkinter.messagebox

try:
    from src.main import main
except ImportError as error:
    tkinter.messagebox.showerror("Backflip", f"{error}\n\nRun setup.bat first, then open Backflip with start.bat.")
    sys.exit(1)

if __name__ == "__main__":
    main()
