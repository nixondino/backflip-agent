"""The app window, the "agent is active" pop-up and the confirm popup.

tkinter may only be used from the main thread. Other threads hand it work
through run_on_ui().
"""
import queue
import threading
import tkinter as tk

from . import overlay
from .config import ICON
from .windows import float_over

BG, PANEL, TEXT, MUTED = "#15171c", "#20242c", "#f2f4f8", "#9aa3b2"
ACCENT, DANGER = "#5b8cff", "#e5484d"
FONT = "Segoe UI"


def _button(parent, text, command, color=PANEL):
    return tk.Button(
        parent, text=text, command=command, bg=color, fg=TEXT, activebackground=color,
        activeforeground=TEXT, relief="flat", bd=0, padx=14, pady=7, font=(FONT, 10), cursor="hand2",
    )


class App:
    def __init__(self, on_command, on_stop, on_test, confirm_timeout=60, on_live=lambda: None, on_phone=lambda: None):
        self.on_command, self.on_stop = on_command, on_stop
        self.confirm_timeout = confirm_timeout
        self._queue = queue.Queue()
        self._confirm = None  # (popup, finish) while a question is open

        self.root = root = tk.Tk()
        root.title("Backflip")
        try:
            root.iconbitmap(default=str(ICON))
        except tk.TclError:
            pass  # only Windows can use this kind of icon
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)

        tk.Label(root, text="Backflip", bg=BG, fg=TEXT, font=(FONT, 18, "bold")).pack(
            anchor="w", padx=20, pady=(16, 0))
        line = tk.Frame(root, bg=BG)
        line.pack(fill="x", padx=20)
        self.status = tk.Label(line, text="Ready", bg=BG, fg=MUTED, font=(FONT, 10), anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        self.note = tk.Label(root, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left")
        self.note.pack(fill="x", padx=20)

        # The bottom rows are packed first so that a small window never hides them.
        tests = tk.Frame(root, bg=BG)
        tests.pack(side="bottom", fill="x", padx=20, pady=(6, 16))
        for name, label in (("stop", "Test stop key"), ("confirm", "Test confirm"),
                            ("block", "Test blocklist"), ("control", "Test control"), ("groq", "Test Groq"),
                            ("tasks", "Test tasks")):
            _button(tests, label, lambda n=name: on_test(n)).pack(side="left", padx=(0, 8))

        row = tk.Frame(root, bg=BG)
        row.pack(side="bottom", fill="x", padx=20, pady=6)
        _button(row, "Run", self._submit, ACCENT).pack(side="right", padx=(8, 0))
        self.listen = _button(row, "Listen", on_live)
        self.listen.configure(width=13)  # room for the longer text
        self.listen.pack(side="right", padx=(8, 0))
        self.phone = _button(row, "Phone", on_phone)
        self.phone.configure(width=9)  # room for the longer text
        self.phone.pack(side="right", padx=(8, 0))
        self.entry = tk.Entry(row, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                              font=(FONT, 11))
        self.entry.pack(side="left", fill="x", expand=True, ipady=8)
        self.entry.bind("<Return>", lambda _e: self._submit())
        self.entry.focus_set()

        self.output = tk.Text(root, bg=PANEL, fg=TEXT, relief="flat", wrap="word", width=40, height=8,
                              font=(FONT, 10), padx=12, pady=10, state="disabled")
        self.output.pack(fill="both", expand=True, padx=20, pady=10)

        # Text is bigger at higher Windows display scaling, so measure instead of guessing.
        root.update_idletasks()
        width, height = root.winfo_reqwidth(), root.winfo_reqheight()
        root.minsize(width, height)
        root.geometry(f"{width}x{height + 120}")

        self.card = overlay.Card(root, {
            "background": BG, "panel": PANEL, "text": TEXT, "muted": MUTED, "accent": ACCENT, "font": FONT,
            "button": _button})
        self._build_banner()
        root.after(30, self._drain)

    def _build_banner(self):
        self.banner_low = False
        self.banner = banner = tk.Toplevel(self.root, bg=PANEL)
        banner.withdraw()
        banner.overrideredirect(True)
        banner.attributes("-topmost", True)
        tk.Label(banner, text="●", bg=PANEL, fg=DANGER, font=(FONT, 12)).pack(
            side="left", padx=(14, 6), pady=8)
        self.banner_text = tk.Label(banner, bg=PANEL, fg=TEXT, font=(FONT, 10))
        self.banner_text.pack(side="left")
        _button(banner, "Stop", self.on_stop, DANGER).pack(side="left", padx=12, pady=8)

    # ---- safe from any thread ----
    def run_on_ui(self, func, *args):
        self._queue.put((func, args))

    def say(self, text):
        self.run_on_ui(self._say, text)

    def set_active(self, text):
        """Shows the pop-up with this text, or hides it when text is None."""
        self.run_on_ui(self._set_active, text)

    def set_live(self, on):
        """Shows on the button whether listening is on."""
        color = DANGER if on else PANEL
        self.run_on_ui(lambda: self.listen.configure(
            text="Stop listening" if on else "Listen", bg=color, activebackground=color))

    def set_phone(self, on):
        """Shows on the button whether the phone is connected."""
        self.run_on_ui(lambda: self.phone.configure(text="Phone: on" if on else "Phone"))

    def move_banner(self):
        """Moves the pop-up to the other end of the screen, when it covers something the agent has to click."""
        self.run_on_ui(self._move_banner)

    def cancel_confirm(self):
        self.run_on_ui(self._cancel_confirm)

    def ask(self, question, listen=None, timeout=None):
        """Waits for Yes or No. Closing, stopping or no answer all mean No.
        listen(ended) can give the answer instead of a click. It must return when ended is set."""
        return self._wait_for_answer(question, False, timeout or self.confirm_timeout, listen)

    def ask_text(self, question, listen=None, secret=False):
        """Waits for a typed answer. Returns None if there is none.
        listen(ended, offer) can give it by voice. ended is also set when the user starts typing.
        offer(text, seconds) puts what was heard in the box."""
        return self._wait_for_answer(question, True, 300, listen, secret) or None

    def minimise(self):
        """Gets out of the way, so that the user's own window is the active one."""
        self.run_on_ui(self.root.iconify)

    def show_reply(self, text, title="Backflip"):
        """Shows an answer on the screen, for long enough to read it."""
        self.run_on_ui(self.card.show, title[:60], text, (), max(8, len(text) / 12))

    def draw(self, rect, shape, text):
        self.run_on_ui(overlay.draw, self.root, rect, shape, text, FONT)

    def show_heard(self, heard, seconds, switch, unsure_seconds=60, listen=None):
        """Shows what was heard. Returns "run", "cancel" or "edit".

        When it was clear, no answer means "run". When it was not, it means "cancel".
        listen(ended, busy) can give True for run or False for cancel. The time stands still while busy is set.
        """
        answer, answered, busy = ["run" if heard.clear else "cancel"], threading.Event(), threading.Event()
        text = heard.command

        def choose(choice):
            answer[0] = choice
            answered.set()
            if choice == "edit":
                self._bring_back()
                self.entry.delete(0, "end")
                self.entry.insert(0, text)
                self.entry.focus_force()

        title = f"I'll do this in {seconds} seconds" if heard.clear else "I'm not sure I understood. Is this right?"
        shown = text if heard.words == text else f"{text}\n\nYou said: {heard.words}"
        if listen:
            shown += "\n\nI'm listening: say \"yes\" or \"no\"."
        buttons = [("Cancel", lambda: choose("cancel")), ("Edit", lambda: choose("edit")),
                   ("Run", lambda: choose("run"))]
        self.run_on_ui(self.card.show, title, shown, buttons)
        if not heard.clear:
            seconds = unsure_seconds

        def hear():
            value = listen(answered, busy)
            busy.clear()
            if value is not None and not answered.is_set():
                choose("run" if value else "cancel")

        if listen:
            threading.Thread(target=hear, daemon=True).start()
        try:
            left, longest = int(seconds * 10), int(seconds * 10) + 200
            while left > 0 and longest > 0 and not answered.is_set():
                switch.sleep(0.1)
                left, longest = left - (not busy.is_set()), longest - 1
        finally:
            answered.set()  # also ends the listening
            self.run_on_ui(self.card.close)
        return answer[0]

    def set_note(self, text):
        """Small text under the title."""
        self.run_on_ui(lambda: self.note.configure(text=text))

    def bring_back(self):
        self.run_on_ui(self._bring_back)

    def _wait_for_answer(self, question, typed, timeout, listen=None, secret=False):
        answered, answer, spoken = threading.Event(), [], []
        quiet = threading.Event()  # no need to listen any more

        def finish(value):
            if not answered.is_set():
                answer.append(value)
                quiet.set()
                answered.set()

        def offer(text, seconds):
            self.run_on_ui(self._offer, quiet, text, seconds)

        def hear():
            value = listen(quiet, offer) if typed else listen(quiet)
            if value is not None and not quiet.is_set():
                spoken.append(value)
                finish(value)

        self.run_on_ui(self._show_confirm, question, finish, typed, quiet if listen else None, secret)
        if listen:
            threading.Thread(target=hear, daemon=True).start()
        if not answered.wait(timeout):
            finish(False)
            self.cancel_confirm()
        elif spoken:  # nobody clicked, so the popup is still there
            self.cancel_confirm()
        return answer[0]

    # ---- main thread only ----
    def _drain(self):
        try:
            while True:
                func, args = self._queue.get_nowait()
                func(*args)
        except queue.Empty:
            pass
        self.root.after(30, self._drain)

    def _submit(self):
        text = self.entry.get().strip()
        if text:
            self.entry.delete(0, "end")
            self.on_command(text)

    def _say(self, text):
        self.output.configure(state="normal")
        self.output.insert("end", text + "\n")
        self.output.see("end")
        self.output.configure(state="disabled")

    def _set_active(self, text):
        self.status.configure(text="Ready" if not text else "Listening" if text.startswith("Listening") else "Working")
        if text is None:
            self.banner.withdraw()
            self.banner_low = False
            return
        self.banner_text.configure(text=text)
        self.banner.update_idletasks()
        x = (self.root.winfo_screenwidth() - self.banner.winfo_reqwidth()) // 2
        low = self.root.winfo_screenheight() - self.banner.winfo_reqheight() - 80  # above the taskbar
        self.banner.geometry(f"+{x}+{low if self.banner_low else 16}")
        self.banner.deiconify()
        self.banner.lift()
        float_over(self.banner)

    def _move_banner(self):
        self.banner_low = not self.banner_low
        if self.banner.winfo_viewable():
            self._set_active(self.banner_text.cget("text"))

    def _bring_back(self):
        self.root.deiconify()
        self.root.lift()

    def _show_confirm(self, question, finish, typed=False, quiet=None, secret=False):
        self._cancel_confirm()
        popup = tk.Toplevel(self.root, bg=BG)
        popup.title("Backflip has a question" if typed else "Backflip needs your OK")
        popup.attributes("-topmost", True)
        popup.resizable(False, False)

        def close(value):
            finish(value)
            self._confirm = None
            popup.destroy()

        self._confirm = (popup, close)
        popup.protocol("WM_DELETE_WINDOW", lambda: close(False))
        tk.Label(popup, text=question, bg=BG, fg=TEXT, font=(FONT, 11), wraplength=360,
                 justify="left").pack(padx=24, pady=(20, 14), anchor="w")
        if typed:
            focus = tk.Entry(popup, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                             font=(FONT, 11), width=40, show="•" if secret else "")
            focus.pack(padx=24, pady=(0, 14), fill="x", ipady=6)
            focus.bind("<Return>", lambda _e: close(focus.get().strip()))
            if quiet:
                self.hint = tk.Label(popup, text="I'm listening: just say your answer, or type it.", bg=BG, fg=MUTED,
                                     font=(FONT, 9), wraplength=360, justify="left", anchor="w")
                self.hint.pack(padx=24, pady=(0, 14), fill="x")
                self.answer_box = focus

                def by_hand(_event):
                    if not quiet.is_set():
                        quiet.set()
                        self.hint.configure(text="Press Enter when your answer is ready.")

                focus.bind("<Key>", by_hand)
                focus.bind("<Button-1>", by_hand)
        row = tk.Frame(popup, bg=BG)
        row.pack(padx=24, pady=(0, 20), anchor="e")
        no = _button(row, "Cancel" if typed else "No", lambda: close(False))
        no.pack(side="left", padx=(0, 8))
        _button(row, "Answer" if typed else "Yes, do it",
                lambda: close(focus.get().strip() if typed else True), ACCENT).pack(side="left")
        if not typed:
            focus = no  # a stray key press must never mean Yes
        popup.bind("<Escape>", lambda _e: close(False))
        popup.update_idletasks()
        x = (popup.winfo_screenwidth() - popup.winfo_reqwidth()) // 2
        y = (popup.winfo_screenheight() - popup.winfo_reqheight()) // 3
        popup.geometry(f"+{x}+{y}")
        popup.lift()
        focus.focus_force()

    def _offer(self, quiet, text, seconds):
        """Shows what was heard as the answer, unless the user is typing or has answered."""
        if quiet.is_set():
            return
        self.answer_box.delete(0, "end")
        self.answer_box.insert(0, text)
        self.hint.configure(text="OK. Say it again, or type it." if not text else
                            f"I'll use this in {seconds} seconds. Say it again to change it, or click it to edit." if seconds
                            else "Is this right? Say \"yes\", say it again, or click it to edit.")

    def _cancel_confirm(self):
        if self._confirm:
            self._confirm[1](False)

    def close(self):
        self.on_stop()
        self._cancel_confirm()
        self.root.destroy()

    def run(self):
        self.root.mainloop()
