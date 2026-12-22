class FrameError(ValueError):
    """A frame that breaks the protocol. `field` is set only for BAD_FIELD and BAD_HMAC."""

    def __init__(self, code: str, field: str | None = None):
        super().__init__(f"{code}: {field}" if field else code)
        self.code = code
        self.field = field
