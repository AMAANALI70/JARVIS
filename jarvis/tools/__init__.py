"""Importing this package registers every tool with the shared registry."""
from . import desktop, dev, files, personal, web  # noqa: F401
from .registry import registry

__all__ = ["registry"]
