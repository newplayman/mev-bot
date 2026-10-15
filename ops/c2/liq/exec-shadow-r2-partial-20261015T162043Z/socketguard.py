"""Socket guard for testing subprocess network isolation.
Allows only whitelisted endpoints: Ohio internal node (172.31.20.134) and local loopback (127.0.0.1 / localhost).
Blocks any arbitrary external connection.
"""
import socket
from typing import Any

ALLOWED_HOSTS = {"172.31.20.134", "127.0.0.1", "localhost"}
_orig_connect = socket.socket.connect

class NetworkAccessBlocked(PermissionError):
    pass

def guarded_connect(self: socket.socket, address: Any) -> None:
    host = address[0] if isinstance(address, (tuple, list)) else address
    if host not in ALLOWED_HOSTS:
        raise NetworkAccessBlocked(f"Network access blocked to unapproved destination: {host}")
    return _orig_connect(self, address)

def install_socket_guard() -> None:
    socket.socket.connect = guarded_connect

def uninstall_socket_guard() -> None:
    socket.socket.connect = _orig_connect
