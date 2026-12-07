"""Deterministic synthetic demo dataset for the Glazed Co. demo (standard library only).

See ``data/README.md`` and ``odd/tasks/glazed-demo-dataset.md``.
"""
from __future__ import annotations

from .cli import DEFAULT_DAYS, DEFAULT_SEED, DEFAULT_STORES, default_end, generate
from .writer import HEADERS, TABLES

__all__ = ["DEFAULT_DAYS", "DEFAULT_SEED", "DEFAULT_STORES", "HEADERS", "TABLES", "default_end", "generate"]
__version__ = "1.0.0"
