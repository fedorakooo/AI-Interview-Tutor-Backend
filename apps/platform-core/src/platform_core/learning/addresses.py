import ipaddress
from urllib.parse import urlsplit


def get_public_host(url: str) -> str:
    """Return the host of a link that a server may open by itself. Raises ValueError for any other address."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.username is not None or parts.password is not None:
        raise ValueError("Only https without credentials is allowed")
    if parts.port not in (None, 443):
        raise ValueError("Only the standard port is allowed")
    # A name without a dot belongs to the local network.
    if "." not in host.strip(".") or _is_ip_address(host):
        raise ValueError("A public name of the host is needed")
    return host


def _is_ip_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        # The last label of a name is never a number, but the short forms of an IPv4 address end with one.
        last = host.rstrip(".").rsplit(".", 1)[-1]
        return last.isdigit() or last.startswith("0x")
    return True
