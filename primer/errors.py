"""Errors that carry a message safe to show directly to the user."""


class PrimerError(Exception):
    """Base class for expected, user-facing errors."""


class ConfigError(PrimerError):
    pass


class LLMError(PrimerError):
    def __init__(self, message: str, code: int = 0) -> None:
        super().__init__(message)
        self.code = code


class TranscriptError(PrimerError):
    pass


class RepoError(PrimerError):
    pass
