"""Opt-in identity gate for the dashboard behind private Tailscale Serve."""

from dataclasses import dataclass
from email.header import decode_header, make_header
import json
from pathlib import Path
import re

CONFIG = Path.home() / "Library/Application Support/BTC Research Workspace/tailnet.json"
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOSTNAME = re.compile(rf"{LABEL}\.{LABEL}\.ts\.net")


@dataclass(frozen=True)
class PrivateAccess:
    hostname: str
    login: str

    def __post_init__(self):
        if not isinstance(self.hostname, str) or not HOSTNAME.fullmatch(self.hostname):
            raise ValueError("Invalid private Tailscale hostname.")
        if (not isinstance(self.login, str) or not 1 <= len(self.login) <= 320
                or not self.login.isprintable() or self.login != self.login.strip()):
            raise ValueError("Invalid private Tailscale identity.")

    @classmethod
    def load(cls, path=CONFIG):
        try:
            with path.open(encoding="utf-8") as file:
                settings = json.load(file)
            return cls(hostname=settings["hostname"], login=settings["login"])
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            return None


def allowed_origin(request, local_host, private_access):
    """Authenticate local traffic or one verified identity on a fixed HTTPS host."""
    if request.client_address[0] != "127.0.0.1":
        return None

    def one(name):
        values = request.headers.get_all(name, [])
        if len(values) > 1:
            raise ValueError("Ambiguous gateway header.")
        return values[0] if values else None

    try:
        host = one("Host")
        forwarded_host = one("X-Forwarded-Host")
        protocol = one("X-Forwarded-Proto")
        identity = one("Tailscale-User-Login")
        proxy_address = one("X-Forwarded-For")
        forwarded = one("Forwarded")
        if host == local_host and all(
            value is None for value in (forwarded_host, protocol, identity, proxy_address, forwarded)
        ):
            return f"http://{local_host}"
        if (not private_access or forwarded is not None or protocol != "https"
                or host not in (local_host, private_access.hostname)
                or (forwarded_host or host) != private_access.hostname or not identity):
            return None
        login = str(make_header(decode_header(identity)))
        if login != private_access.login:
            return None
        return f"https://{private_access.hostname}"
    except (ValueError, LookupError, UnicodeError):
        return None
