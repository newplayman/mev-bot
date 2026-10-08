#!/usr/bin/env python3
"""Build with an external official host sysroot; never compile on the node."""
import argparse
import os
from pathlib import Path
import subprocess

p=argparse.ArgumentParser();p.add_argument('--sysroot',required=True);p.add_argument('--target-dir',required=True);p.add_argument('--cargo-home',required=True);p.add_argument('--cargo-zigbuild',required=True);a=p.parse_args()
for value in [a.sysroot,a.target_dir,a.cargo_home]:
 if not str(Path(value).resolve()).startswith('/Volumes/My Passport/'):
  p.error('sysroot, target and cache must be on external disk')
root=Path(__file__).resolve().parent
cache=Path(a.cargo_home);temp=Path(a.target_dir)/'tmp';temp.mkdir(parents=True,exist_ok=True)
e=os.environ.copy();e.update(CARGO_HOME=str(cache),CARGO_TARGET_DIR=a.target_dir,TMPDIR=str(temp),RUSTC=str(Path(a.sysroot)/'bin/rustc'),CARGO_ENCODED_RUSTFLAGS='--sysroot\x1f'+a.sysroot);e.pop('RUSTFLAGS',None)
r=subprocess.run([a.cargo_zigbuild,'zigbuild','--offline','--release','--manifest-path',str(root/'Cargo.toml'),'--target','x86_64-unknown-linux-gnu.2.31','-j2'],env=e)
raise SystemExit(r.returncode)
