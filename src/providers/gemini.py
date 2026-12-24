"""Google Gemini through its generateContent web address."""
import base64
import io
import json
import logging
import os
import re

from .base import Provider, ProviderError, Unavailable, UsedUp, post, post_patiently

URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
log = logging.getLogger("backflip")


def _quota(answer):
    """Reads a "too many requests" answer: (is it the daily limit, seconds to wait, the limit)."""
    daily, wait, limit = False, 20.0, None
    for detail in answer.get("error", {}).get("details", []):
        for violation in detail.get("violations", []):
            if "PerDay" in violation.get("quotaId", ""):
                daily, limit = True, violation.get("quotaValue")
        delay = re.fullmatch(r"([\d.]+)s", detail.get("retryDelay", ""))
        if delay:
            wait = float(delay[1])
    return daily, wait, limit


class Gemini(Provider):
    name = "Gemini"

    def __init__(self, models, count=lambda *said, **more: None, post=post, smart=None, thinking="medium"):
        self.key = os.getenv("GEMINI_API_KEY", "").strip()
        if not self.key:
            raise ProviderError("There is no Gemini key in the .env file yet.")
        self.models, self.count, self._post = list(models), count, post
        self.smart, self.thinking = smart, thinking
        self._used_up = UsedUp()

    def decide(self, system, text, image, schema, switch, picture_optional=False, hard=False):
        parts = [{"text": text}]
        if image:
            data = io.BytesIO()
            image.save(data, "JPEG", quality=80)
            parts.append({"inlineData": {"mimeType": "image/jpeg",
                                         "data": base64.b64encode(data.getvalue()).decode()}})
        first = [self.smart] if hard and self.smart else []
        return self._ask(system, parts, schema, switch, [*first, *self.models], self.thinking)

    def listen(self, system, wav, schema, switch):
        """Like decide, but for a sound recording."""
        sound = {"mimeType": "audio/ogg" if wav[:4] == b"OggS" else "audio/wav", "data": base64.b64encode(wav).decode()}
        return self._ask(system, [{"inlineData": sound}], schema, switch, self.models, "minimal")

    def _ask(self, system, parts, schema, switch, models, thinking):
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema,
                                 "thinkingConfig": {"thinkingLevel": thinking}},
        }
        problem = "Gemini's free limit for today is used up."
        for model in models:
            if model in self._used_up:
                continue
            for last_try in (False, True):
                self.count(model)
                status, answer, _ = post_patiently(
                    lambda: self._post(URL.format(model), body, {"x-goog-api-key": self.key}), switch)
                if status == 200:
                    log.info("gemini: %s used %s tokens", model,
                             answer.get("usageMetadata", {}).get("totalTokenCount"))
                    return self._read(answer)
                message = answer.get("error", {}).get("message", "")
                log.warning("gemini: %s answered %s: %s", model, status, message[:300])
                if status in (401, 403) or "API key" in message:
                    raise ProviderError("Google did not accept the Gemini key. Check it in the .env file.")
                if status == 429:
                    daily, wait, limit = _quota(answer)
                    if daily:
                        self._used_up.add(model)
                        self.count(model, limit=limit, used_up=True)
                    else:
                        problem = "Gemini is getting too many requests."
                        if wait <= 15 and not last_try:
                            switch.sleep(wait + 1)
                            continue
                elif status == 404 or status >= 500:
                    problem = "Gemini isn't available right now."
                else:
                    raise ProviderError(f"Gemini rejected the request (error {status}). Details are in the log.")
                break  # try the next model
        raise Unavailable(problem)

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
