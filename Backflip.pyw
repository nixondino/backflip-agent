"""Double-click to open Backflip without a command prompt window."""
import sys
import tkinter.messagebox

try:
    from src.main import main
except ImportError as error:
    tkinter.messagebox.showerror("Backflip", f"{error}\n\nOpen Backflip with start.bat once, so it installs what is missing.")
    sys.exit(1)

if __name__ == "__main__":
    main()
