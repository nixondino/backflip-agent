"""Groq, the backup. Its free tier allows few tokens per minute, so pictures
are left out when they are not needed."""
import base64
import io
import json
import logging
import os

from .base import Provider, ProviderError, Unavailable, UsedUp, post, post_patiently

URL = "https://api.groq.com/openai/v1/chat/completions"
log = logging.getLogger("backflip")


def strict(schema):
    """Groq's strict mode needs every field present, so optional ones may be null."""
    needed, fields = schema["required"], {}
    for name, field in schema["properties"].items():
        field = dict(field)
        if name not in needed:
            field["type"] = [field["type"], "null"]
            if "enum" in field:
                field["enum"] = [*field["enum"], None]
        fields[name] = field
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


class Groq(Provider):
    name = "Groq"

    def __init__(self, models, count=lambda *said, **more: None, post=post):
        self.key = os.getenv("GROQ_API_KEY", "").strip()
        if not self.key:
            raise ProviderError("There is no Groq key in the .env file yet.")
        self.models, self.count, self._post = list(models), count, post
        self._used_up = UsedUp()

    def decide(self, system, text, image, schema, switch, picture_optional=False, hard=False):
        content = [{"type": "text", "text": text}]
        if image and not picture_optional:
            data = io.BytesIO()
            image.save(data, "JPEG", quality=80)
            url = "data:image/jpeg;base64," + base64.b64encode(data.getvalue()).decode()
            content.append({"type": "image_url", "image_url": {"url": url}})
        problem = "Groq's free limit for today is used up."
        for model in self.models:
            if model in self._used_up:
                continue
            body = {
                "model": model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                "reasoning_effort": "none",
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "next_action", "strict": True, "schema": strict(schema)}},
            }
            waited = False
            for _ in range(3):
                self.count(model)
                status, answer, headers = post_patiently(
                    lambda: self._post(URL, body, {"Authorization": f"Bearer {self.key}"}), switch)
                self.count(model, headers=headers)
                if status == 200:
                    log.info("groq: %s used %s tokens", model, answer.get("usage", {}).get("total_tokens"))
                    result = json.loads(answer["choices"][0]["message"]["content"] or "")
                    if not isinstance(result, dict):
                        raise ValueError("The answer must be one JSON object")
                    result = {k: v for k, v in result.items() if v is not None}
                    if result.get("control_id") == 0:  # Groq fills unused numbers with 0
                        del result["control_id"]
                        if not result.get("x") and not result.get("y"):
                            result.pop("x", None)
                            result.pop("y", None)
                    return result
                message = answer.get("error", {}).get("message", "")
                log.warning("groq: %s answered %s: %s", model, status, message[:300])
                if status in (401, 403):
                    raise ProviderError("Groq did not accept the key. Check it in the .env file.")
                if status == 400 and body["response_format"]["type"] == "json_schema":
                    # Ask for plain JSON instead. The app checks the answer anyway.
                    body["response_format"] = {"type": "json_object"}
                    body["messages"][0] = {"role": "system", "content":
                                           f"{system}\n\nAnswer with one JSON object that fits this schema:\n"
                                           + json.dumps(schema)}
                    continue
                if status == 429:
                    wait = float(headers.get("retry-after") or 30)
                    if wait <= 65 and not waited:  # the limit per minute, which passes
                        waited = True
                        switch.sleep(wait + 1)
                        continue
                    if wait > 65:
                        self._used_up.add(model)
                    else:
                        problem = "Groq is getting too many requests."
                elif status == 404 or status >= 500:
                    problem = "Groq isn't available right now."
                else:
                    raise ProviderError(f"Groq rejected the request (error {status}). Details are in the log.")
                break
        raise Unavailable(problem)
