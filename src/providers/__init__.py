"""AI providers. config.yaml decides which are used, and in what order."""
import os

from .base import Chain, ProviderError


def make_provider(config, count=lambda name: None, tell=lambda text: None):
    """count(name) is called for every request, tell(text) when a backup takes over."""
    from .gemini import Gemini
    from .groq import Groq

    known, providers = {"gemini": Gemini, "groq": Groq}, []
    for name in config["ai"]["providers"]:
        if name not in known:
            raise ProviderError(f"Unknown AI provider in config.yaml: {name}")
        if providers and not os.getenv(f"{name.upper()}_API_KEY"):
            continue  # a backup without a key is simply not used
        more = {k: v for k, v in config["ai"][name].items() if k in ("smart", "thinking")}
        providers.append(known[name](config["ai"][name]["models"], count, **more))
    return Chain(providers, tell)
