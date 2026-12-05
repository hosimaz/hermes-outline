"""Which Outline account the active Hermes profile uses, and its settings.

Every Hermes profile has its own Outline account, in that profile's ``.env``::

    OUTLINE_URL=https://docs.example.com
    OUTLINE_API_TOKEN_FILE=outline/token       # relative to the profile's folder
    OUTLINE_COLLECTIONS=Engineering,Runbooks   # optional allowlist

All ``OUTLINE_*`` values come from ONE source, never a mix:

1. the profile's secret scope, when the runtime installs one (authoritative);
2. the profile's own ``HERMES_HOME/.env``, when it sets ``OUTLINE_URL``;
3. the process environment, for the **default profile only**.

A named profile without its own ``OUTLINE_URL`` is "not configured": it never
falls back to the environment, which belongs to whichever profile started the
gateway. The ``outline-cli`` command applies the same rule from the agent's
terminal, where Hermes sets ``HERMES_HOME`` to the profile being served.

Standard library only: this module also runs outside Hermes (the CLI).
"""
from __future__ import annotations

import ipaddress
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from . import profile_env

URL = "OUTLINE_URL"
KEYS = (
    "OUTLINE_URL",
    "OUTLINE_API_TOKEN",
    "OUTLINE_API_TOKEN_FILE",
    "OUTLINE_CA_FILE",
    "OUTLINE_ALLOW_HTTP",
    "OUTLINE_COLLECTIONS",
    "OUTLINE_WRITE_COLLECTIONS",
    "OUTLINE_TOOLS",
    "OUTLINE_PUBLISH",
    "OUTLINE_ALLOW_DELETE",
    "OUTLINE_MAX_CHARS",
    "OUTLINE_TIMEOUT",
    "OUTLINE_AUDIT_LOG",
)
TOOL_MODES = ("all", "read", "off")
_TRUE = ("1", "true", "yes", "on")


class ConfigError(Exception):
    """The profile's Outline settings are missing or invalid. Safe to show."""


@dataclass
class Account:
    home: Path
    source: str
    values: Dict[str, str] = field(default_factory=dict)

    def get(self, key: str, default: str = "") -> str:
        value = self.values.get(key)
        return default if value is None else str(value).strip()

    def flag(self, key: str, default: bool) -> bool:
        value = self.get(key)
        return default if value == "" else value.lower() in _TRUE

    @property
    def url(self) -> str:
        return self.get(URL).rstrip("/")

    @property
    def tool_mode(self) -> str:
        mode = self.get("OUTLINE_TOOLS", "all").lower()
        return mode if mode in TOOL_MODES else "all"

    @property
    def publish(self) -> bool:
        return self.flag("OUTLINE_PUBLISH", True)

    @property
    def allow_delete(self) -> bool:
        return self.flag("OUTLINE_ALLOW_DELETE", False)

    @property
    def max_chars(self) -> int:
        return _int(self.get("OUTLINE_MAX_CHARS"), 60_000, 1_000, 1_000_000)

    @property
    def timeout(self) -> float:
        return float(_int(self.get("OUTLINE_TIMEOUT"), 30, 5, 300))

    @property
    def read_collections(self) -> List[str]:
        return _csv(self.get("OUTLINE_COLLECTIONS"))

    @property
    def write_collections(self) -> List[str]:
        explicit = _csv(self.get("OUTLINE_WRITE_COLLECTIONS"))
        return explicit or self.read_collections

    @property
    def audit_path(self) -> Optional[Path]:
        value = self.get("OUTLINE_AUDIT_LOG", "outline/audit.log")
        if value.lower() in ("off", "false", "0", "none"):
            return None
        return resolve_path(self.home, value)

    @property
    def ca_file(self) -> Optional[str]:
        value = self.get("OUTLINE_CA_FILE")
        return str(resolve_path(self.home, value)) if value else None

    def token(self) -> str:
        """The API token: OUTLINE_API_TOKEN_FILE (preferred) or OUTLINE_API_TOKEN."""
        path_value = self.get("OUTLINE_API_TOKEN_FILE")
        if path_value:
            path = resolve_path(self.home, path_value)
            try:
                mode = path.stat().st_mode
                text = path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ConfigError(f"cannot read OUTLINE_API_TOKEN_FILE {path}: {exc.strerror}") from None
            if mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise ConfigError(f"{path} is readable by other users; run: chmod 600 {path}")
            if not text:
                raise ConfigError(f"{path} is empty")
            return text
        token = self.get("OUTLINE_API_TOKEN")
        if not token:
            raise ConfigError(f"missing OUTLINE_API_TOKEN_FILE or OUTLINE_API_TOKEN ({self.source})")
        return token

    def validate(self) -> None:
        url = self.url
        parsed = urlparse(url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise ConfigError(f"OUTLINE_URL must be an http(s) URL, got {url!r}")
        if parsed.scheme == "http" and not (_is_local(parsed.hostname) or self.flag("OUTLINE_ALLOW_HTTP", False)):
            raise ConfigError(
                "OUTLINE_URL uses plain http, which would send the API token unencrypted. "
                "Use https, or set OUTLINE_ALLOW_HTTP=true for a trusted private network."
            )


def _is_local(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _csv(value: str) -> List[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _int(value: str, default: int, lo: int, hi: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, number))


def resolve_path(home: Path, value: str) -> Path:
    path = Path(os.path.expanduser(value))
    return path if path.is_absolute() else home / path


def default_home() -> Path:
    return Path.home() / ".hermes"


def active_home() -> Path:
    return profile_env.hermes_home() or default_home()


def is_default_home(home: Path) -> bool:
    try:
        return home.expanduser().resolve() == default_home().resolve()
    except OSError:  # pragma: no cover - defensive
        return home.expanduser() == default_home()


def resolve() -> Optional[Account]:
    """The active profile's account, or None when this profile has none."""
    home = active_home()

    scoped: Dict[str, str] = {}
    authoritative = False
    for key in KEYS:
        value, auth = profile_env.scoped(key)
        authoritative = authoritative or auth
        if value is not None:
            scoped[key] = value
    if authoritative:
        if not (scoped.get(URL) or "").strip():
            return None
        return Account(home, "profile secret scope", scoped)

    file_values = profile_env.dotenv()
    if (file_values.get(URL) or "").strip():
        return Account(home, str(home / ".env"), {k: file_values[k] for k in KEYS if k in file_values})

    if is_default_home(home) and (os.environ.get(URL) or "").strip():
        return Account(home, "process environment", {k: os.environ[k] for k in KEYS if k in os.environ})
    return None


def require() -> Account:
    acct = resolve()
    if acct is None:
        raise ConfigError(not_configured_message())
    acct.validate()
    return acct


def not_configured_message(home: Optional[Path] = None) -> str:
    home = home or active_home()
    return (
        "Outline is not configured for this Hermes profile. Set OUTLINE_URL and "
        f"OUTLINE_API_TOKEN_FILE (or OUTLINE_API_TOKEN) in {home / '.env'}, "
        "or run `hermes outline setup`."
    )
