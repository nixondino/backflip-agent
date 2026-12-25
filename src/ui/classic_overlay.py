"""Windows that float over everything: the reply card and drawings.

They never take the keyboard, and they are left out of the agent's pictures.
Main thread only.
"""
import tkinter as tk

from ..windows import float_over

CLEAR = "#010203"  # this exact colour is shown as see-through
INK = "#ff3b5c"


def _floating(root, colour):
    window = tk.Toplevel(root, bg=colour)
    window.withdraw()
    window.overrideredirect(True)
    window.attributes("-topmost", True)
    return window


def draw(root, rect, shape, text, font, seconds=7):
    """Draws around a place on the screen. Clicks go through the drawing."""
    left, top, right, bottom = rect
    pad = 14
    if right - left < 50:  # a tiny target still gets a drawing you can see
        left, right = left - 20, right + 20
    space = 44 if text else 0
    width, height = right - left + pad * 2, bottom - top + pad * 2
    window = _floating(root, CLEAR)
    try:
        window.attributes("-transparentcolor", CLEAR)
    except tk.TclError:
        pass  # only Windows has this
    label_width = min(420, 24 + 11 * len(text)) if text else 0
    arrow = 90 if shape == "arrow" else 0
    full_width = max(width, label_width)
    canvas = tk.Canvas(window, width=full_width, height=height + space + arrow, bg=CLEAR, highlightthickness=0)
    canvas.pack()
    box = (4, 4, width - 4, height - 4)
    if shape == "box":
        canvas.create_rectangle(*box, outline=INK, width=5)
    elif shape == "arrow":
        canvas.create_line(width / 2, height + arrow - 6, width / 2, height - pad + 4, fill=INK, width=7,
                           arrow="last", arrowshape=(22, 26, 11))
    else:
        canvas.create_oval(*box, outline=INK, width=5)
    if text:
        y = height + arrow
        canvas.create_rectangle(0, y + 4, label_width, y + space - 2, fill=INK, outline=INK)
        canvas.create_text(12, y + space / 2 + 1, text=text, anchor="w", fill="white", font=(font, 11, "bold"))
    x, y = left - pad, top - pad
    window.geometry(f"+{x}+{y}")
    window.deiconify()
    float_over(window, click_through=True)
    window.after(int(seconds * 1000), window.destroy)
    return window


class Card:
    """A small message at the bottom right of the screen."""

    def __init__(self, root, style):
        self.root, self.style, self.window = root, style, None

    def show(self, title, text, buttons=(), seconds=None):
        """buttons is a list of (label, function). Any button also closes the card."""
        self.close()
        s = self.style
        self.window = window = _floating(self.root, s["accent"])
        inside = tk.Frame(window, bg=s["panel"])
        inside.pack(padx=(4, 0), fill="both", expand=True)
        tk.Label(inside, text=title, bg=s["panel"], fg=s["muted"], font=(s["font"], 9)).pack(
            anchor="w", padx=16, pady=(12, 0))
        tk.Label(inside, text=text[:1200], bg=s["panel"], fg=s["text"], font=(s["font"], 11), justify="left",
                 wraplength=self.root.winfo_fpixels("1i") * 3.8).pack(anchor="w", padx=16, pady=(2, 10))
        row = tk.Frame(inside, bg=s["panel"])
        row.pack(anchor="e", padx=12, pady=(0, 12))
        for label, function in buttons or [("Close", None)]:
            def press(function=function):
                self.close()
                if function:
                    function()
            s["button"](row, label, press, s["background"]).pack(side="left", padx=4)
        window.update_idletasks()
        x = self.root.winfo_screenwidth() - window.winfo_reqwidth() - 24
        y = self.root.winfo_screenheight() - window.winfo_reqheight() - 80
        window.geometry(f"+{x}+{y}")
        window.deiconify()
        float_over(window)
        if seconds:
            window.after(int(seconds * 1000), lambda: self.close(window))

    def close(self, only=None):
        if self.window and only in (None, self.window):
            self.window.destroy()
            self.window = None
