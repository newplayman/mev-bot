#!/usr/bin/env python3
"""setsid-equivalent launcher for macOS (no setsid binary). usage: daemonize.py <logfile> <cmd...>; prints the new PID (own session/process group, SIGHUP ignored)."""
import subprocess, sys, signal, os
log = sys.argv[1]; cmd = sys.argv[2:]
f = open(log, "ab")
p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True,
                     preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN), cwd=os.getcwd())
print(p.pid)
