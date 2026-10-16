#!/usr/bin/env python3
"""Run the CLI behind a Python audit hook that rejects socket operations."""
import runpy
import sys

cli_path = sys.argv[1]
cli_args = sys.argv[2:]
def deny_network(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.bind", "socket.listen"):
        raise RuntimeError("OFFLINE_SOCKET_GUARD:" + event)
sys.addaudithook(deny_network)
sys.argv = [cli_path] + cli_args
runpy.run_path(cli_path, run_name="__main__")
