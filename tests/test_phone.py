"""The phone, with a pretend Telegram."""
import json
import threading
import time

import pytest

from src import voice
from src.phone import Phone, PhoneError, save_token

OWNER, OTHER = 11, 22


class FakeTelegram:
    def __init__(self, token="t"):
        self.sent, self.updates, self.asked = [], [], []

    def call(self, method, within=20, **fields):
        if method == "getMe":
            return {"username": "asha_pc_bot"}
        if method == "getUpdates":
            self.asked.append(fields)
            time.sleep(0.01)
            found = [u for u in self.updates if fields["offset"] < 0 or u["update_id"] >= fields["offset"]]
            return found[-1:] if fields["offset"] < 0 else found
        self.sent.append((method, fields))
        return {"message_id": len(self.sent)}

    def download(self, file_id):
        return b"OggS" + file_id.encode()

    def texts(self):
        return [f["text"] for m, f in self.sent if m == "sendMessage"]


@pytest.fixture
def phone(tmp_path):
    done = []
    p = Phone(lambda t: done.append(("text", t)), lambda s: done.append(("voice", s)), lambda: done.append("stop"),
              lambda sound: "yes, delete it", lambda t: done.append(("pc", t)), tmp_path / "logs" / "phone.json", FakeTelegram)
    p.telegram, p.done = FakeTelegram(), done
    yield p
    p.stop()


def message(text=None, who=OWNER, chat="private", age=0, **more):
    return {"update_id": 1, "message": {"from": {"id": who}, "chat": {"id": who if chat == "private" else -5, "type": chat},
                                        "date": time.time() - age, **({"text": text} if text else {}), **more}}


def press(data, who=OWNER):
    return {"update_id": 1, "callback_query": {"id": "q", "from": {"id": who}, "data": data}}


def wait(until):
    end = time.monotonic() + 3
    while not until() and time.monotonic() < end:
        time.sleep(0.01)
    assert until()


def asking(phone, understand=voice.yes_or_no, choices=(("Yes", True), ("No", False))):
    got, ended = [], threading.Event()
    threading.Thread(target=lambda: got.append(phone.ask("Send it?", ended, understand, choices)), daemon=True).start()
    wait(lambda: phone.question and phone.question.message)
    return got, ended


def test_only_the_right_code_connects_a_phone(phone):
    phone.handle(message("open notepad"))
    phone.handle(message("000000"))
    assert phone.owner is None  # no code was shown yet
    code = phone.new_code()
    phone.handle(message(code, chat="group"))
    phone.handle(message("/start"))
    phone.handle(message("nope"))
    assert phone.owner is None and not phone.telegram.sent
    phone.handle(message(code))
    assert phone.owner == OWNER and json.loads(phone.path.read_text()) == {"owner": OWNER}
    phone.handle(message(code, OTHER))
    assert phone.owner == OWNER


def test_a_code_stops_working_after_wrong_tries_or_time(phone):
    code = phone.new_code()
    for _ in range(5):
        phone.handle(message("123", OTHER))
    phone.handle(message(code))
    assert phone.owner is None
    code = phone.new_code()
    phone.now = lambda: time.time() + 601
    phone.handle(message(code))
    assert phone.owner is None


def test_commands_come_only_from_the_owner_and_only_when_fresh(phone):
    phone.owner = OWNER
    phone.handle(message("open notepad", OTHER))
    phone.handle(message("open notepad", chat="group"))
    phone.handle(message("open notepad", age=500))
    phone.handle(message("open notepad"), late=True)
    assert phone.done == [] and len(phone.telegram.sent) == 2
    phone.handle(message("open notepad"))
    phone.handle(message("/stop", age=500))
    assert phone.done == [("text", "open notepad"), "stop"]


def test_a_button_answers_only_its_own_question(phone):
    phone.owner = OWNER
    got, _ = asking(phone)
    old = f"{phone.question.id}:0"
    phone.handle(press(old, OTHER))
    phone.handle(press("x:0"))
    phone.handle(press(old.replace(":0", ":9")))
    assert not got
    phone.handle(press(old.replace(":0", ":1")))
    wait(lambda: got)
    assert got == [False]
    got, ended = asking(phone)
    phone.handle(press(old))  # an old Yes must not approve the new question
    time.sleep(0.2)
    assert not got
    ended.set()
    wait(lambda: got)
    assert got == [None]


def test_a_risky_step_needs_the_full_phrase(phone):
    phone.owner = OWNER
    got, _ = asking(phone, voice.yes_with("delete"))
    phone.handle(message("yes"))
    time.sleep(0.2)
    assert not got and phone.done == []
    phone.handle(message(voice={"file_id": "a", "duration": 2}))
    wait(lambda: got)
    assert got == [True] and "I heard: yes, delete it" in phone.telegram.texts()


def test_a_voice_message_is_a_command_when_nothing_was_asked(phone):
    phone.owner = OWNER
    phone.handle(message(voice={"file_id": "a", "duration": 200}))
    phone.handle(message(voice={"file_id": "b", "duration": 2}))
    wait(lambda: phone.done)
    assert phone.done == [("voice", b"OggSb")]
    assert voice._to_wav(b"OggSb") == b"OggSb"
    assert b'speech.ogg' in voice._form({}, b"OggSb")[0]


def test_it_skips_what_was_sent_before_it_opened(phone):
    phone.owner, made = OWNER, FakeTelegram()
    old, new = message("open notepad"), message("open paint")
    new["update_id"] = 2
    made.updates = [old]
    phone._connect = lambda token: made
    phone.start("t")
    wait(lambda: len(made.asked) > 1)
    assert phone.on and phone.name == "asha_pc_bot" and phone.done == []
    made.updates.append(new)
    wait(lambda: phone.done)
    time.sleep(0.1)
    assert phone.done == [("text", "open paint")]


def test_a_refused_token_stops_it(phone):
    phone.owner, made = OWNER, FakeTelegram()
    phone._connect = lambda token: made

    def refuse(method, **fields):
        if method == "getMe":
            return {"username": "x"}
        raise PhoneError("no")

    made.call = refuse
    phone.start("t")
    wait(lambda: phone.done)
    assert phone.done == [("pc", "no")] and not phone.on


def test_forget_disconnects(phone):
    phone.handle(message(phone.new_code()))
    phone.forget()
    assert not phone.on and not phone.path.exists()


def test_the_token_is_saved_and_other_keys_stay(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    path, token = tmp_path / ".env", "12345678:" + "a" * 35
    path.write_text("GEMINI_API_KEY=abc\nTELEGRAM_BOT_TOKEN=\n")
    save_token(token, path)
    assert path.read_text() == f"GEMINI_API_KEY=abc\nTELEGRAM_BOT_TOKEN={token}\n"
    with pytest.raises(PhoneError):
        save_token("hello", path)


def test_errors_never_show_the_token():
    from src import phone as module
    secret = "12345678:" + "b" * 35
    telegram = module.Telegram(secret)
    module_api, module.API = module.API, "http://127.0.0.1:9/"
    try:
        with pytest.raises(ConnectionError) as error:
            telegram.call("getMe")
    finally:
        module.API = module_api
    assert secret not in str(error.value)
