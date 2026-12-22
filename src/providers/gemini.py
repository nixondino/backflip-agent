"""Google Gemini through its generateContent web address."""
import base64
import io
import json
import logging
import os
import re
import urllib.error
import urllib.request

from .base import Provider, ProviderError

URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
log = logging.getLogger("backflip")


def _post(url, body, key):
    """Returns (status, answer)."""
    request = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error)
        except ValueError:
            return error.code, {}
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise ProviderError("I couldn't reach Gemini. Check the internet connection.") from error


def _quota(answer):
    """Reads a "too many requests" answer: (is it the daily limit, seconds to wait)."""
    daily, wait = False, 20.0
    for detail in answer.get("error", {}).get("details", []):
        for violation in detail.get("violations", []):
            daily |= "PerDay" in violation.get("quotaId", "")
        delay = re.fullmatch(r"([\d.]+)s", detail.get("retryDelay", ""))
        if delay:
            wait = float(delay[1])
    return daily, wait


class Gemini(Provider):
    def __init__(self, models, post=_post):
        self.key = os.getenv("GEMINI_API_KEY", "").strip()
        if not self.key:
            raise ProviderError("There is no Gemini key in the .env file yet.")
        self.models = list(models)
        self._post = post
        self._used_up = set()

    def decide(self, system, text, image, schema, switch):
        parts = [{"text": text}]
        if image:
            data = io.BytesIO()
            image.save(data, "JPEG", quality=80)
            parts.append({"inlineData": {"mimeType": "image/jpeg",
                                         "data": base64.b64encode(data.getvalue()).decode()}})
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema},
        }
        problem = "Gemini's free limit for today is used up. It resets at midnight Pacific time."
        for model in self.models:
            if model in self._used_up:
                continue
            waited = False
            while True:
                status, answer = switch.wait_for(lambda: self._post(URL.format(model), body, self.key))
                if status == 200:
                    log.info("gemini: %s used %s tokens", model,
                             answer.get("usageMetadata", {}).get("totalTokenCount"))
                    return self._read(answer)
                message = answer.get("error", {}).get("message", "")
                log.warning("gemini: %s answered %s: %s", model, status, message[:300])
                if status in (401, 403) or "API key" in message:
                    raise ProviderError("Google did not accept the Gemini key. Check it in the .env file.")
                if status == 429:
                    daily, wait = _quota(answer)
                    if not daily and not waited and wait <= 60:
                        waited = True
                        switch.sleep(wait + 1)
                        continue
                    if daily:
                        self._used_up.add(model)
                    else:
                        problem = "Gemini is getting too many requests. Try again in a minute."
                elif status == 404 or status >= 500:
                    problem = "Gemini isn't available right now. Try again in a few minutes."
                else:
                    raise ProviderError(f"Gemini rejected the request (error {status}). Details are in the log.")
                break  # try the next model
        raise ProviderError(problem)

    @staticmethod
    def _read(answer):
        """Returns the dict, or raises ValueError if the model did not send one."""
        candidates = answer.get("candidates") or []
        if not candidates:
            raise ProviderError("Gemini refused to answer because of its safety filter.")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        result = json.loads(text)
        if not isinstance(result, dict):
            raise ValueError("The answer must be one JSON object")
        return result
