"""Scope human-readable messages to one invocation, including nested calls."""

from contextlib import contextmanager
from contextvars import ContextVar

# Keep existing Python callers and structured report strings in their original locale.
_language = ContextVar("language", default="pt-BR")


@contextmanager
def language(lang: str):
    token = _language.set(lang)
    try:
        yield
    finally:
        _language.reset(token)


def tr(en: str, pt: str) -> str:
    return en if _language.get() == "en" else pt
