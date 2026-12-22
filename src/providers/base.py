"""What every AI provider has to offer."""


class ProviderError(Exception):
    """Something the user should be told. Never contains a key."""


class Provider:
    def decide(self, system, text, image, schema, switch):
        """Returns the model's answer as a dict that follows the schema.

        image is a PIL picture or None. switch lets the user stop any waiting.
        """
        raise NotImplementedError
