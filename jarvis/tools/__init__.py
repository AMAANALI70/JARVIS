"""Importing this package registers every tool with the shared registry."""
from . import brain_tools, desktop, dev, files, personal, screen, skill_tools, utility, web  # noqa: F401
from .registry import registry

__all__ = ["registry"]
