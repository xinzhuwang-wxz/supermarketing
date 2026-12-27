"""Anonymous public HTTPS reads for the news and subscription skills (standard library)."""

from __future__ import annotations

from http.client import HTTPSConnection, HTTPException
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit, parse_qsl

MAX_BYTES = 4 * 1024 * 1024


class ReadError(ValueError):
    """Only an operator-safe reason, never the original URL, cookies or request parameters."""


def _address(host):
    addresses = [
        ipaddress.ip_address(row[4][0]) for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or isinstance(ip, ipaddress.IPv6Address)
        and (ip.ipv4_mapped or ip.sixtofour or ip.teredo)
        for ip in addresses
    ):
        raise ReadError("来源包含非公开地址，未读取")
    return str(next((ip for ip in addresses if ip.version == 4), addresses[0]))


class _Direct(HTTPSConnection):
    def connect(self):
        # Pin the checked IP. The TLS name and the HTTP Host header stay on the actual origin.
        sock = socket.create_connection((_address(self.host), 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def public_bytes(url, timeout=15):
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.port not in (None, 443)
            or parsed.username is not None
            or parsed.password is not None
            or "\\" in url
            or "%" in parsed.hostname
            or any(
                k.lower()
                in {
                    "access_token",
                    "token",
                    "signature",
                    "apikey",
                    "api_key",
                    "password",
                    "secret",
                    "cookie",
                }
                for k, _ in parse_qsl(parsed.query, keep_blank_values=True)
            )
        ):
            raise ReadError("仅接受无需登录的公开 HTTPS 地址")
        host = parsed.hostname.encode("idna").decode("ascii")
        path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
        connection = _Direct(host, timeout=timeout, context=ssl.create_default_context())
        try:
            connection.request(
                "GET", path, headers={"User-Agent": "SuperMarketing/1.0", "Accept-Encoding": "identity"}
            )
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ReadError(f"返回 HTTP {response.status}，未跟随跳转或重试")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise ReadError("来源返回压缩内容，未采用")
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise ReadError("来源超过 4 MiB，未采用")
                if not data.strip() or response.length:
                    raise ReadError("来源正文为空或接收不完整")
                return data
        finally:
            connection.close()
    except ReadError:
        raise
    except ssl.SSLError:
        raise ReadError("TLS 证书或连接校验失败，未采用") from None
    except TimeoutError:
        raise ReadError("读取超时") from None
    except (OSError, HTTPException, ValueError, TypeError):
        raise ReadError("来源地址或连接不可用") from None
