"""Asking the user something and waiting for the answer. Both windows share this.

The window itself has to offer run_on_ui, _show_confirm, _offer, _cancel_confirm, _edit and a card.
"""
import threading

IDLE, PLANNING, EXECUTING, PAUSED, COMPLETED = "Idle", "Planning", "Executing", "Paused", "Completed"


class Questions:
    state, _chat = IDLE, None

    # ---- only the new window shows these ----
    def set_status(self, state):
        self.state = state

    def open_chat(self, first_words):
        """Returns the chat to use, and makes one if there is none."""
        if not self._chat:
            self._chat = self.history.new_chat(first_words)
        return self._chat

    def begin_task(self, goal, chat):
        pass

    def step(self, text):
        self.say(f"  {text}")

    def show_plan(self, tasks):
        """tasks is a list of (agent, text, state). It is called again each time a state changes."""
        if all(state == "waiting" for _, _, state in tasks) and len(tasks) > 1:
            self.say("Plan:\n" + "\n".join(f"{i}. {text} ({agent})" for i, (agent, text, _) in enumerate(tasks, 1)))

    def set_pausing(self, on):
        pass

    # ---- safe from any thread, but not from the main one ----
    def ask(self, question, listen=None, timeout=None):
        """Waits for Yes or No. Closing, stopping or no answer all mean No.
        listen(ended) can give the answer instead of a click. It must return when ended is set."""
        return self._wait_for_answer(question, False, timeout or self.confirm_timeout, listen)

    def ask_text(self, question, listen=None, secret=False):
        """Waits for a typed answer. Returns None if there is none.
        listen(ended, offer) can give it by voice. ended is also set when the user starts typing.
        offer(text, seconds) puts what was heard in the box."""
        return self._wait_for_answer(question, True, 300, listen, secret) or None

    def show_heard(self, heard, seconds, switch, unsure_seconds=60, listen=None, title=None):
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
                self._edit(text)

        title = title or (f"I'll do this in {seconds} seconds" if heard.clear else "I'm not sure I understood. Is this right?")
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

        before = self.state
        self.set_status(PAUSED)
        self.run_on_ui(self._show_confirm, question, finish, typed, quiet if listen else None, secret)
        if listen:
            threading.Thread(target=hear, daemon=True).start()
        if not answered.wait(timeout):
            finish(False)
            self.cancel_confirm()
        elif spoken:  # nobody clicked, so the popup is still there
            self.cancel_confirm()
        self.set_status(before)
        return answer[0]
