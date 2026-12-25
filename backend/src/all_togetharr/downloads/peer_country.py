"""Country lookup for peer addresses, using a local MaxMind database."""

import ipaddress
import logging
from pathlib import Path

import maxminddb

logger = logging.getLogger("all_togetharr.downloads.peer_country")


class PeerCountryLookup:
    def __init__(self, path: Path | None, *, opener=maxminddb.open_database):
        self._reader = None
        if path is None:
            return
        try:
            self._reader = opener(path)
        except Exception as exc:
            logger.warning(
                "Could not open country database (%s); peer country lookup disabled",
                type(exc).__name__,
            )
            self._reader = None

    def country(self, address: str) -> str | None:
        if self._reader is None:
            return None
        try:
            host = _host_from_address(address)
            if host is None:
                return None
            ip = ipaddress.ip_address(host)
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            if not ip.is_global:
                return None
            code = self._reader.get(str(ip))["country"]["iso_code"]
            if not isinstance(code, str):
                return None
            code = code.upper()
            if len(code) != 2 or not all("A" <= char <= "Z" for char in code):
                return None
            return code
        except Exception:
            return None


def _is_port(text: str) -> bool:
    return text.isascii() and text.isdigit() and int(text) <= 65535


def _host_from_address(address: str) -> str | None:
    if address.startswith("["):
        end = address.find("]")
        if end == -1:
            return None
        rest = address[end + 1 :]
        if rest and not (rest.startswith(":") and _is_port(rest[1:])):
            return None
        return address[1:end]
    if ":" in address:
        candidate, _, port = address.rpartition(":")
        if _is_port(port):
            try:
                ipaddress.ip_address(candidate)
            except ValueError:
                pass
            else:
                return candidate
    try:
        ipaddress.ip_address(address)
    except ValueError:
        return None
    return address
