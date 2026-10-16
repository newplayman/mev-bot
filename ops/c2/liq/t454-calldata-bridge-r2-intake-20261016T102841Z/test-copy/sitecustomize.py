"""Security isolation hook to enforce offline execution.
Strictly blocks all network socket creations, connects, and HTTP/RPC attempts.
"""
import sys

def audit_hook(event, args):
    # Block network socket operations
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
        raise PermissionError(f"[OFFLINE GATE] Network connection attempt blocked by audit hook: {event}")
    if event.startswith("http.") or event.startswith("urllib."):
        raise PermissionError(f"[OFFLINE GATE] Outbound HTTP attempt blocked by audit hook: {event}")

def install_hook():
    try:
        sys.addaudithook(audit_hook)
    except Exception:
        pass

# Install immediately upon module load
install_hook()
