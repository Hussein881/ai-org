"""The install step's network: package indexes only (S21, D-055 (4)), without root.

The install command runs in the sandbox with *no* network route at all (its own empty network
namespace, loopback only). The one way out is a unix socket bound into the sandbox, which leads
to an HTTP CONNECT proxy on the host. The proxy allows only `CONNECT <allowed host>:443`, resolves
the name itself and connects only to public addresses (no LAN, Tailscale, link-local or host
loopback through a rebinding DNS answer). Inside the sandbox a small forwarder (stdlib Python,
passed with `-c`, nothing mounted) listens on loopback and relays to the socket; HTTPS_PROXY names
it, which pip, uv and npm all honour. Whatever the install command does to the forwarder, it can
only reach the proxy, and the proxy is the allowlist.
"""

import asyncio
import ipaddress
import os
import shutil
import socket
import tempfile
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from app.engineering import sandbox

ALLOWED_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org", "registry.npmjs.org"})
ALLOWED_PORTS = frozenset({443})
SANDBOX_DIR = "/egress"  # where the socket directory is bound inside the sandbox
SOCKET_NAME = "egress.sock"
FORWARD_PORT = 3128
MAX_HEADER = 8192
HEADER_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 15.0
IDLE_TIMEOUT_S = 300.0
MAX_CONNECTIONS = 32
# Node (npm) reserves far more address space than it uses, so the install step gets a larger
# cap than the 2 GB test cap; it still runs code from the task, so it is never uncapped
INSTALL_ADDRESS_SPACE = 16_000_000_000
PROXY_URL = f"http://127.0.0.1:{FORWARD_PORT}"
PROXY_ENV = {
    "HTTPS_PROXY": PROXY_URL,
    "https_proxy": PROXY_URL,
    "HTTP_PROXY": PROXY_URL,
    "http_proxy": PROXY_URL,
    "NO_PROXY": "",
    "npm_config_proxy": PROXY_URL,
    "npm_config_https_proxy": PROXY_URL,
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    # stay below MAX_CONNECTIONS: a refused (503) tunnel fails the whole install
    "UV_CONCURRENT_DOWNLOADS": "8",
    "npm_config_maxsockets": "8",
}

Resolver = Callable[[str, int], Awaitable[list[str]]]


def allowed(host: str, port: int, hosts: frozenset[str] = ALLOWED_HOSTS) -> bool:
    return port in ALLOWED_PORTS and host in hosts


def public_address(addr: str) -> bool:
    """Only globally routable addresses: never loopback, private (LAN), CGNAT (Tailscale),
    link-local or reserved ones."""
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(i[4][0]) for i in infos]


class Proxy:
    """The allowlisting CONNECT proxy, on a unix socket in a private temporary directory, served
    by its own event loop thread. `hosts`, `ports`, `resolve` and `address_ok` exist for tests."""

    def __init__(
        self,
        hosts: frozenset[str] = ALLOWED_HOSTS,
        ports: frozenset[int] = ALLOWED_PORTS,
        resolve: Resolver = _resolve,
        address_ok: Callable[[str], bool] = public_address,
    ) -> None:
        self.hosts, self.ports = hosts, ports
        self._resolve, self._address_ok = resolve, address_ok
        self.dir = Path(tempfile.mkdtemp(prefix="aiorg-egress-"))
        os.chmod(self.dir, 0o700)
        self.socket = self.dir / SOCKET_NAME
        self.refused: list[str] = []  # "host:port" of each refused CONNECT (tests, logs)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._server: asyncio.AbstractServer | None = None
        self._slots = asyncio.Semaphore(MAX_CONNECTIONS)

    def start(self) -> "Proxy":
        self._thread.start()
        fut = asyncio.run_coroutine_threadsafe(
            asyncio.start_unix_server(self._handle, path=str(self.socket)), self._loop
        )
        self._server = fut.result(timeout=10)
        return self

    def stop(self) -> None:
        async def _close() -> None:
            if self._server is not None:
                self._server.close()
            for t in asyncio.all_tasks():
                if t is not asyncio.current_task():
                    t.cancel()

        with suppress(Exception):
            asyncio.run_coroutine_threadsafe(_close(), self._loop).result(timeout=5)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)
        with suppress(Exception):
            self._loop.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    async def _deny(self, writer: asyncio.StreamWriter, code: str, target: str) -> None:
        self.refused.append(target)
        with suppress(Exception):
            writer.write(f"HTTP/1.1 {code}\r\nContent-Length: 0\r\n\r\n".encode())
            await writer.drain()
        writer.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._slots.locked():
            await self._deny(writer, "503 Busy", "-")
            return
        async with self._slots:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEADER_TIMEOUT_S)
            except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                writer.close()
                return
            if len(head) > MAX_HEADER:
                await self._deny(writer, "431 Too Large", "-")
                return
            parts = head.split(b"\r\n", 1)[0].decode("latin-1").split()
            if len(parts) != 3 or parts[0] != "CONNECT":
                await self._deny(writer, "405 Only CONNECT", parts[1] if len(parts) > 1 else "-")
                return
            target = parts[1]
            host, _, port_s = target.rpartition(":")
            host = host.lower().rstrip(".")
            port = int(port_s) if port_s.isdigit() else -1
            if port not in self.ports or host not in self.hosts:
                await self._deny(writer, "403 Not allowed", target)
                return
            try:
                addrs = [a for a in await self._resolve(host, port) if self._address_ok(a)]
            except OSError:
                addrs = []
            if not addrs:
                await self._deny(writer, "403 No public address", target)
                return
            try:
                up_r, up_w = await asyncio.wait_for(_connect_any(addrs, port), CONNECT_TIMEOUT_S)
            except (OSError, TimeoutError):
                await self._deny(writer, "502 Unreachable", target)
                return
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            await asyncio.gather(_pipe(reader, up_w), _pipe(up_r, writer))


async def _connect_any(
    addrs: list[str], port: int
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Connect to the first vetted address that answers, IPv4 first (a host often has no IPv6
    route while DNS lists AAAA answers first). Only addresses from `addrs` are ever tried."""
    ordered = sorted(addrs, key=lambda a: ":" in a)
    last: OSError = OSError("no address")
    for addr in ordered:
        try:
            return await asyncio.open_connection(addr, port)
        except OSError as e:
            last = e
    raise last


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while chunk := await asyncio.wait_for(src.read(65536), IDLE_TIMEOUT_S):
            dst.write(chunk)
            await dst.drain()
    except (OSError, TimeoutError, asyncio.IncompleteReadError):
        pass
    finally:
        with suppress(Exception):
            dst.close()


@contextmanager
def proxy(**kw: object) -> Iterator[Proxy]:
    p = Proxy(**kw).start()  # type: ignore[arg-type]
    try:
        yield p
    finally:
        p.stop()


# Runs inside the sandbox: relay loopback:PORT to the bound unix socket, run the command, exit
# with its status. Standard library only; passed with -c so nothing has to be mounted.
FORWARDER = r"""
import os, socket, subprocess, sys, threading
port, sock_path, cmd = int(sys.argv[1]), sys.argv[2], sys.argv[4:]
def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
def serve(srv):
    while True:
        c, _ = srv.accept()
        u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            u.connect(sock_path)
        except OSError:
            c.close()
            continue
        threading.Thread(target=pipe, args=(c, u), daemon=True).start()
        threading.Thread(target=pipe, args=(u, c), daemon=True).start()
srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", port))
srv.listen(64)
threading.Thread(target=serve, args=(srv,), daemon=True).start()
sys.exit(subprocess.call(cmd))
"""


def forwarder_argv(cmd: list[str]) -> list[str]:
    sock = f"{SANDBOX_DIR}/{SOCKET_NAME}"
    return ["python3", "-c", FORWARDER, str(FORWARD_PORT), sock, "--", *cmd]


def run_install(
    workdir: str | Path,
    cmd: list[str],
    *,
    timeout_s: float,
    cache_dir: Path | None = None,
    proxy_kw: dict[str, object] | None = None,
) -> tuple[int, bytes, bytes]:
    """Run `cmd` in the sandbox (writable `workdir`, no network but the proxy). The package
    cache, when given, is the task's own directory (never shared between tasks)."""
    with proxy(**(proxy_kw or {})) as p:
        return sandbox.run(
            workdir,
            forwarder_argv(cmd),
            timeout_s=timeout_s,
            network=False,
            egress_dir=p.dir,
            cache_dir=cache_dir,
            env=PROXY_ENV,
            address_space=INSTALL_ADDRESS_SPACE,
        )
