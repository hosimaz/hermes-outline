"""Outline plugin for Hermes Agent.

Gives each Hermes profile its own Outline account: agent tools to search,
read, write and comment on the wiki under a collection allowlist, with
revision-checked edits, duplicate-safe creates and an audit log; and
``outline-cli`` for the agent's terminal and its coding sub-agents.

Modules (standard library only):
  * ``plugin``      — ``register(ctx)``: tools, skill, ``hermes outline …``
  * ``tools``       — the agent tools
  * ``ops``         — operations with the plugin's rules (shared by tools and CLI)
  * ``client``      — the HTTP client (no redirects, safe retries)
  * ``account``     — which account the active profile uses
  * ``profile_env`` — reading a setting for the active Hermes profile
  * ``cli``         — ``outline-cli``
  * ``env_scrub``   — keeps the API key out of the agent's shell
"""
from __future__ import annotations

try:  # keep OUTLINE_API_TOKEN out of the agent's shell; never block loading
    from . import env_scrub as _env_scrub  # noqa: F401
except Exception:  # pragma: no cover
    pass

from .plugin import register  # noqa: E402,F401

__all__ = ["register"]
