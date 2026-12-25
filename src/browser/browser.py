"""Backflip's own browser window, driven by Playwright.

It uses the Chrome or Edge that is installed, with a profile of its own in data/browser, so it is not
signed in to any of the owner's accounts. Playwright only works in the thread that started it, so the
browser lives in one thread, and every call is handed over to it.
"""
import logging
import queue
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

from ..config import ROOT
from ..providers.base import ProviderError
from ..safety import _has_word

log = logging.getLogger("backflip")
READER = (Path(__file__).parent / "reader.js").read_text(encoding="utf-8")
SEARCH = {"google": "https://www.google.com/search?q=", "bing": "https://www.bing.com/search?q="}
ROBOT_CHECK = re.compile(r"captcha|are you (?:a )?(?:human|robot)|not a robot|unusual traffic|verify you are human|solve the challenge|just a moment", re.IGNORECASE)
PART = 9000  # letters of a page that go to the AI at once


class PageProblem(Exception):
    """Something the agent can read and work around. The browser is still fine."""


@dataclass
class Page:
    """What was read from a page. items: {number: what the reader found out about it}"""
    url: str = ""
    title: str = ""
    text: str = ""
    items: dict = field(default_factory=dict)
    robot_check: bool = False

    @property
    def host(self):
        return (urlsplit(self.url).hostname or "").removeprefix("www.")

    def parts(self):
        """The text in pieces that end at the end of a line."""
        found, rest = [], self.text
        while len(rest) > PART:
            cut = rest.rfind("\n", PART // 2, PART)
            cut = PART if cut < 0 else cut
            found.append(rest[:cut])
            rest = rest[cut:]
        return [*found, rest]


def _line(info, host):
    """How the AI sees something it can use."""
    text = f"[{info['id']} {info['kind']}] {info['name']}"
    if info["kind"] == "link":
        other = (urlsplit(info["href"]).hostname or "").removeprefix("www.")
        text += f" ({other})" if other and other != host else ""
    if info["kind"] in ("box", "list"):
        text += f" = \"{info.get('value', '')}\""
    if info["kind"] == "list":
        text += f" (choices: {'; '.join(info.get('options', []))})"
    if info["kind"] == "tick":
        text += " (ticked)" if info.get("on") else " (not ticked)"
    return text


def to_page(read):
    host = (urlsplit(read["url"]).hostname or "").removeprefix("www.")
    text, items = "", {}
    for part in read["parts"]:
        if "info" in part:
            items[part["info"]["id"]] = part["info"]
            text += f" {_line(part['info'], host)} "
        elif "line" in part:
            text += "\n" + part["line"]
        else:
            text += part["text"]
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n[\n ]*", "\n", text).strip()
    check = bool(re.search(r"/sorry/|/challenge", read["url"]) or len(text) < 3000 and ROBOT_CHECK.search(f"{read['title']} {text}"))
    return Page(read["url"], read["title"][:200], text, items, check)


class Browser:
    def __init__(self, blocked=(), folder=ROOT / "data" / "browser", search="google", launch=None, local=False):
        """launch replaces the way the browser is started, and local allows pages on this PC. Both are for the tests."""
        self.blocked, self.folder, self.search_with = [word.lower() for word in blocked], folder, search
        self.launch, self.local = launch, local
        self._jobs, self._thread, self._context, self._page = queue.Queue(), None, None, None
        self._lock = threading.Lock()

    # ---- used by the agent, from any thread ----
    def open(self, address, switch):
        self._check_address(address)
        return self._call(lambda: self._go(address), switch)

    def search(self, words, switch):
        page = self._call(lambda: self._go(SEARCH[self.search_with] + quote_plus(words[:300])), switch)
        if page.robot_check and self.search_with == "google":  # Google does not want this browser, so leave it alone
            log.info("browser: Google asks for a robot check, so use Bing")
            self.search_with = "bing"
            page = self._call(lambda: self._go(SEARCH["bing"] + quote_plus(words[:300])), switch)
        return page

    def click(self, number, switch):
        return self._call(lambda: self._use(number, lambda e: self._click(e)), switch)

    def fill(self, number, text, switch):
        return self._call(lambda: self._use(number, lambda e: e.fill(text, timeout=5000)), switch)

    def choose(self, number, text, switch):
        return self._call(lambda: self._use(number, lambda e: e.select_option(label=text, timeout=5000)), switch)

    def enter(self, number, switch):
        return self._call(lambda: self._use(number, lambda e: e.press("Enter", timeout=5000)), switch)

    def back(self, switch):
        def go_back():
            self._ready().go_back(wait_until="domcontentloaded", timeout=20000)
            return self._read()

        return self._call(go_back, switch)

    def read(self, switch):
        return self._call(self._read, switch)

    def is_open(self):
        return bool(self._thread and self._context)

    def close(self):
        """Closes the browser window, when Backflip closes."""
        if self._thread:
            self._jobs.put(None)
            self._thread.join(8)

    def why_not(self, address):
        """Why this address may not be opened, or "" when it is fine."""
        parts = urlsplit(address)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or parts.username:
            return "that is not a normal web address"
        if not self.local and not re.fullmatch(r"([a-z0-9-]+\.)+[a-z][a-z0-9-]*[a-z0-9]", host):
            return "that is not a website on the internet"
        if any(word.replace(" ", "") in host for word in self.blocked):
            return "that kind of website is on the blocked list"
        return ""

    # ---- in the browser's own thread ----
    def _call(self, job, switch):
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
        box, done = {}, threading.Event()
        self._jobs.put((job, box, done))

        def wait():
            done.wait(90)
            if not done.is_set():
                raise PageProblem("The page did not answer")
            if "error" in box:
                raise box["error"]
            return box["page"]

        return switch.wait_for(wait)

    def _work(self):
        from playwright.sync_api import Error, sync_playwright
        try:
            with sync_playwright() as self._playwright:
                while (job := self._jobs.get()) is not None:
                    job, box, done = job
                    try:
                        box["page"] = job()
                    except (PageProblem, ProviderError) as error:
                        box["error"] = error
                    except Error as error:
                        log.info("browser: %s", str(error).split("\n")[0][:200])
                        box["error"] = PageProblem(self._explain(str(error)))
                    except Exception as error:  # must never end the thread
                        log.exception("failed: browser")
                        box["error"] = PageProblem(f"The browser had a problem ({type(error).__name__})")
                    done.set()
                if self._context:
                    self._context.close()
        except Exception:
            log.exception("failed: closing the browser")
        finally:
            self._context = self._page = None

    @staticmethod
    def _explain(problem):
        for sign, words in (("ERR_NAME_NOT_RESOLVED", "That website does not exist, or the internet is off"),
                            ("ERR_INTERNET_DISCONNECTED", "The internet is off"), ("ERR_CERT", "That website is not safe: its certificate is wrong"),
                            ("Timeout", "That took too long, or something is in front of it"), ("Download is starting", "That is a download, and I don't download files"),
                            ("closed", "The browser window was closed"), ("net::", "That website did not answer")):
            if sign in problem:
                return words
        return "The page did not allow that"

    def _ready(self):
        """The page in use. Opens the browser if it is not open, or was closed by the owner."""
        if self._context and self._page and not self._page.is_closed():
            return self._page
        if self._context and self._context.pages:
            self._page = self._context.pages[-1]
            return self._page
        if self._context:
            try:
                self._context.close()
            except Exception:
                pass
        self._context = self._start()
        self._context.on("page", self._new_page)
        self._context.on("close", lambda _context: setattr(self, "_context", None))
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        return self._page

    def _start(self):
        from playwright.sync_api import Error
        if self.launch:
            return self.launch(self._playwright)
        self.folder.mkdir(parents=True, exist_ok=True)
        for channel in ("chrome", "msedge"):
            try:
                context = self._playwright.chromium.launch_persistent_context(
                    str(self.folder / channel), channel=channel, headless=False, accept_downloads=False, no_viewport=True,
                    args=["--start-maximized"])
                log.info("browser: opened %s", channel)
                return context
            except Error as error:
                log.warning("browser: %s does not open: %s", channel, str(error).split("\n")[0][:200])
        raise ProviderError("I couldn't open my own browser window. It needs Chrome or Edge.")

    def _new_page(self, page):
        """A link that opens a new tab. The agent goes on there."""
        self._page = page
        if len(self._context.pages) > 6:
            self._context.pages[0].close()

    def _check_address(self, address):
        problem = self.why_not(address)
        if problem:
            raise PageProblem(problem[0].upper() + problem[1:])

    def _go(self, address):
        from playwright.sync_api import Error
        try:
            self._ready().goto(address, wait_until="domcontentloaded", timeout=25000)
        except Error as error:
            if "has been closed" not in str(error):
                raise
            self._context = None  # the owner closed the window a while ago, so open a new one
            self._ready().goto(address, wait_until="domcontentloaded", timeout=25000)
        return self._read()

    def _use(self, number, job):
        """Does something with a numbered element of the page that was read last."""
        page = self._ready()
        element = page.evaluate_handle("number => (window.__backflip || [])[number - 1]", number).as_element()
        if not element or not element.evaluate("e => e.isConnected"):
            raise PageProblem("The page has changed, so that number is old. Look at the new numbers")
        job(element)
        return self._read()

    def _click(self, element):
        from playwright.sync_api import TimeoutError
        address = element.evaluate("e => e.tagName === 'A' && e.href ? String(e.href) : ''")
        if address and not address.startswith(("javascript:", "mailto:", "tel:")):
            self._check_address(address)
        try:
            element.click(timeout=5000)
        except TimeoutError:
            if not address.startswith("http"):
                raise
            self._ready().goto(address, wait_until="domcontentloaded", timeout=25000)  # something covers the link

    def _read(self):
        from playwright.sync_api import Error, TimeoutError
        page = self._ready()
        page.wait_for_timeout(400)  # a click may have started something, or opened a new tab
        page = self._ready()
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
            page.wait_for_load_state("networkidle", timeout=2500)
        except TimeoutError:
            pass  # many pages never become quiet
        if page.url != "about:blank":
            problem = self.why_not(page.url)
            if not problem and _has_word(page.title(), self.blocked):
                problem = "that kind of website is on the blocked list"
            if problem:
                page.goto("about:blank")  # nothing from it is read
                raise PageProblem(f"I left that page, because {problem}")
        for last_try in (False, True):
            try:
                return to_page(page.evaluate(READER))
            except Error:
                if last_try:
                    raise
                page.wait_for_timeout(1000)  # it was just going to another page
