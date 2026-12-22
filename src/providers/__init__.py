"""AI providers. config.yaml decides which one is used."""
from .base import ProviderError


def make_provider(config):
    name = config["ai"]["provider"]
    if name == "gemini":
        from .gemini import Gemini
        return Gemini(config["ai"]["gemini"]["models"])
    raise ProviderError(f"Unknown AI provider in config.yaml: {name}")
