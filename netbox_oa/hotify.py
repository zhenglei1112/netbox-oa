"""Hotify server policy and direct HTTPS transport for user-supplied servers."""

import ipaddress
import socket
from http.client import HTTPSConnection
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator


def _validate_url(url):
    if (
        len(url) > 512
        or not url.isascii()
        or any(c in url for c in "@?#\\%")
        or not url.startswith("https://")
    ):
        raise ValueError
    URLValidator(schemes=["https"])(url)
    parts = urlsplit(url)
    if parts.port == 0 or parts.netloc.endswith(":"):
        raise ValueError
    return parts


def hotify_server_urls():
    """None allows public servers. An invalid nonempty policy must fail closed."""
    config = getattr(settings, "PLUGINS_CONFIG", {}).get("netbox_oa", {})
    urls = config.get("hotify_server_urls", [])
    if not isinstance(urls, (list, tuple)):
        return []
    if not urls:
        return None
    trusted = []
    for item in urls:
        if not isinstance(item, str):
            continue
        url = item.strip().rstrip("/")
        try:
            _validate_url(url)
        except (ValidationError, ValueError):
            continue
        if url not in trusted:
            trusted.append(url)
    return trusted


def _public(address):
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and (ip.is_site_local or ip.ipv4_mapped or ip.sixtofour or ip.teredo):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def clean_hotify_server(value, *, required):
    server = (value or "").strip().rstrip("/")
    if not required and not server:
        return ""
    trusted = hotify_server_urls()
    if trusted is not None:
        if server not in trusted:
            raise ValidationError({"hotify_server_url": "请选择管理员配置的 Hotify 服务器。"})
        return server
    try:
        parts = _validate_url(server)
    except (ValidationError, ValueError):
        raise ValidationError(
            {"hotify_server_url": "请填写有效的 Hotify HTTPS 服务器地址。"}
        ) from None
    host = parts.hostname.rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if (address and not _public(address)) or host == "localhost" or host.endswith(".localhost"):
        raise ValidationError(
            {"hotify_server_url": "请填写公网 Hotify 地址，内网服务需管理员配置。"}
        )
    return server


class PrivateAddressError(ValueError):
    pass


def _connect_public(address, timeout, source_address):
    # Check every DNS answer and connect to a checked numeric address, keeping
    # the original hostname for TLS verification and the Host header.
    host, port = address
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not answers or any(not _public(info[4][0]) for info in answers):
        raise PrivateAddressError
    for index, (family, kind, proto, _, sockaddr) in enumerate(answers):
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(sockaddr)
            return sock
        except OSError:
            sock.close()
            if index == len(answers) - 1:
                raise


class _PublicHTTPSConnection(HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public


class PublicHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PublicHTTPSConnection, req)
