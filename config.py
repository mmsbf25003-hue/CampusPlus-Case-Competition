"""Campus+ deployment settings. Python 3.10+, standard library only.

All settings come from environment variables, never from request headers.
Render (or any proxy) forwards the public Host header, but proxy forwarding
headers are never trusted. The public address is configured once, here.

  APP_BASE_URL  Public address, for example https://campusplus.onrender.com
                (must be https unless it is localhost). Required on Render.
  PORT          Port to listen on. Render sets this itself.
  HOST          Address to bind. Defaults to 0.0.0.0 when PORT is set or the
                app runs on Render, otherwise 127.0.0.1 (local development).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

CALLBACK_PATH = "/oauth/callback"
LOCAL_HOSTS = ("localhost", "127.0.0.1")
DEFAULT_LOCAL_PORT = 8765


class ConfigError(Exception):
    """A deployment setting is missing or unsafe. The message is safe to print."""


@dataclass(frozen=True)
class Config:
    base_url: str          # https://campusplus.onrender.com   (no trailing slash)
    origin: str            # same as base_url; compared to the Origin header
    host: str              # campusplus.onrender.com           (compared to Host)
    secure: bool           # True when the public address is https
    callback: str          # base_url + /oauth/callback
    bind: str              # address the server listens on
    port: int              # port the server listens on
    cookie_name: str
    idle_seconds: int = 30 * 60
    max_age_seconds: int = 8 * 60 * 60
    max_sessions: int = 5000

    def host_ok(self, header: str | None) -> bool:
        return isinstance(header, str) and header.strip().lower() == self.host


def _port(raw: str, name: str) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ConfigError(f"{name} must be a whole number.") from None
    if not 1 <= value <= 65535:
        raise ConfigError(f"{name} must be between 1 and 65535.")
    return value


def parse_base_url(raw: str) -> tuple[str, str, bool]:
    """Return (origin, host, secure) for a public address, or raise ConfigError."""
    try:
        parts = urlsplit(raw.strip())
        hostname, port = parts.hostname, parts.port
    except ValueError:
        raise ConfigError("APP_BASE_URL is not a valid address.") from None
    if parts.scheme not in ("http", "https") or not hostname:
        raise ConfigError("APP_BASE_URL must look like https://your-service.onrender.com")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ConfigError("APP_BASE_URL must be only the site address, with no path, query or login.")
    local = hostname in LOCAL_HOSTS
    if parts.scheme == "http" and not local:
        raise ConfigError("APP_BASE_URL must use https. Plain http is only allowed for localhost.")
    default = 443 if parts.scheme == "https" else 80
    host = hostname.lower() + ("" if port in (None, default) else f":{port}")
    return f"{parts.scheme}://{host}", host, parts.scheme == "https"


def from_env(env=None, port_override: int | None = None, bind_override: str | None = None) -> Config:
    env = os.environ if env is None else env
    on_render = env.get("RENDER", "").lower() == "true"
    has_port = bool(env.get("PORT"))
    if port_override is not None:
        port = port_override
    elif has_port:
        port = _port(env["PORT"], "PORT")
    else:
        port = DEFAULT_LOCAL_PORT

    base = env.get("APP_BASE_URL", "").strip()
    if not base and on_render:
        # Render sets this itself. APP_BASE_URL is still the documented setting.
        base = env.get("RENDER_EXTERNAL_URL", "").strip()
    if not base:
        if on_render:
            raise ConfigError("APP_BASE_URL is not set. Add it in the Render dashboard "
                              "(for example https://your-service.onrender.com).")
        base = f"http://localhost:{port}"      # local development only
    origin, host, secure = parse_base_url(base)

    bind = bind_override or env.get("HOST", "").strip() or ("0.0.0.0" if (has_port or on_render) else "127.0.0.1")
    return Config(
        base_url=origin, origin=origin, host=host, secure=secure,
        callback=origin + CALLBACK_PATH, bind=bind, port=port,
        # __Host- needs Secure, Path=/ and no Domain, so a sibling site cannot plant a cookie.
        cookie_name="__Host-cp_session" if secure else "cp_session",
    )
