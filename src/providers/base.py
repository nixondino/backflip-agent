"""What every AI provider has to offer, and the web request they share."""
import json
import logging
import time
import urllib.error
import urllib.request

log = logging.getLogger("backflip")


class ProviderError(Exception):
    """Something the user should be told. Never contains a key."""


class Unavailable(ProviderError):
    """This provider can't answer now, so the next one should be tried."""


class Provider:
    name = ""

    def decide(self, system, text, image, schema, switch, picture_optional=False, hard=False):
        """Returns the model's answer as a dict that follows the schema.

        image is a PIL picture or None. switch lets the user stop any waiting.
        picture_optional means the text alone is probably enough.
        hard means that the last step failed, so a smarter model is worth it.
        """
        raise NotImplementedError


def post(url, body, headers, timeout=20):
    """Sends JSON. Returns (status, answer, answer headers)."""
    request = urllib.request.Request(
        url, json.dumps(body).encode(),
        {"Content-Type": "application/json", "User-Agent": "backflip-agent", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.load(response), response.headers
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error), error.headers
        except ValueError:
            return error.code, {}, error.headers
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise Unavailable("I couldn't reach the AI. Check the internet connection.") from error


def post_patiently(send, switch):
    """Sends again, after 2 seconds, if the connection or the server failed. An answer normally takes
    a few seconds, but now and then a request hangs, and then a new one is much faster than waiting."""
    for tries_left in (2, 1, 0):
        try:
            result = switch.wait_for(send)
            if result[0] < 500 or tries_left < 2:
                return result
        except Unavailable:
            if not tries_left:
                raise
            log.info("the AI did not answer, so I ask again")
        switch.sleep(2)


class UsedUp:
    """Remembers for an hour which models have hit their daily limit."""

    def __init__(self):
        self._until = {}

    def add(self, model):
        self._until[model] = time.monotonic() + 3600

    def __contains__(self, model):
        return time.monotonic() < self._until.get(model, 0)


class Chain(Provider):
    """Uses the first provider, and moves on when one is unavailable."""

    def __init__(self, providers, tell=lambda text: None):
        self.providers, self.tell = providers, tell
        self._told = False

    def decide(self, *args, **kwargs):
        problems = []
        for i, provider in enumerate(self.providers):
            try:
                answer = provider.decide(*args, **kwargs)
                self._told = self._told and i > 0
                return answer
            except Unavailable as problem:
                problems.append(str(problem))
                if i + 1 < len(self.providers) and not self._told:
                    self._told = True
                    self.tell(f"{problem} Using {self.providers[i + 1].name} instead.")
        raise Unavailable(" ".join(dict.fromkeys(problems)))
