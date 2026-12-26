"""Fetches one private https address, and refuses to be led anywhere else.

The address is a secret: whoever has it can read the calendar. So no error here repeats it, or the server's words.
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit

from ..collect import TIMED_OUT, SourceError

NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Not on the open internet, but some versions of Python say they are (CVE-2024-4032 among them).
REFUSED = tuple(map(ipaddress.ip_network, ("198.18.0.0/15", "64:ff9b:1::/48", "100::/64")))


def public(address: str) -> bool:
    """Is this on the open internet? Not this computer, the home or office network, or a cloud's own services."""
    ip = ipaddress.ip_address(address)
    if ip.version == 6:  # an IPv4 address can hide inside an IPv6 one
        inner = ip.ipv4_mapped or ip.sixtofour or (ipaddress.ip_address(int(ip) & 0xFFFFFFFF) if ip in NAT64 else None)
        if inner:
            return public(str(inner))
        if ip.is_site_local:
            return False
    if any(ip in network for network in REFUSED):
        return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


class _Connection(http.client.HTTPSConnection):
    """Looks the name up once, checks every answer, and connects to an address it has checked.

    Looking it up again to connect would let the name lead somewhere else the second time.
    """

    def __init__(self, host: str, port: int, timeout: float):
        self._tls = ssl.create_default_context()
        super().__init__(host, port, timeout=timeout, context=self._tls)

    def connect(self) -> None:
        found = [info[4][0] for info in socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)]
        if not found or not all(public(address) for address in found):
            raise SourceError("the address leads to a private network, so it was refused")
        for n, address in enumerate(found):
            try:
                plain = socket.create_connection((address, self.port), self.timeout)
                break
            except OSError:
                if n == len(found) - 1:
                    raise
        try:
            self.sock = self._tls.wrap_socket(plain, server_hostname=self.host)
        except BaseException:
            plain.close()
            raise


def check(address: str) -> tuple[str, int, str]:
    """Host, port and the rest of an https address, or an error. Nothing is connected or looked up."""
    try:
        url = urlsplit(address)
        host, port = url.hostname, 443 if url.port is None else url.port
        address.encode("ascii")
    except ValueError:
        raise SourceError("the address is not a web address") from None
    if url.scheme != "https":
        raise SourceError("the address must start with https://")
    if not host or port == 0 or url.username is not None or url.password is not None or any(ch <= " " or ch == "\x7f" for ch in address):
        raise SourceError("the address is not a web address")
    return host, port, (url.path or "/") + (f"?{url.query}" if url.query else "")


def fetch(address: str, limit: int, timeout: float) -> bytes:
    host, port, target = check(address)
    connection, answer = _Connection(host, port, timeout), None
    try:
        connection.request("GET", target,
                           headers={"User-Agent": "turiya-assistant", "Accept": "text/calendar"})
        answer = connection.getresponse()
        if 300 <= answer.status < 400:  # it could lead to a private network
            raise SourceError("the server points to another address, and that is not followed")
        if answer.status != 200:
            raise SourceError(f"the server answered with code {answer.status}")
        data = answer.read(limit + 1)
    except (socket.timeout, TimeoutError):  # two names on Python 3.9
        raise SourceError(TIMED_OUT) from None
    except ssl.SSLCertVerificationError:
        raise SourceError("the server's certificate is not valid") from None
    except (OSError, http.client.HTTPException, ValueError):
        raise SourceError("the server could not be reached, or its answer made no sense") from None
    finally:
        if answer is not None:
            answer.close()
        connection.close()
    if len(data) > limit:
        raise SourceError(f"the answer is larger than {limit // 1_000_000} MB")
    return data
