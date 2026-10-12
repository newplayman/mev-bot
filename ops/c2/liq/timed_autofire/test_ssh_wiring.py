import json, shlex, subprocess
from pathlib import Path
from unittest.mock import patch
import mirror_daemon as mirror

def test_ssh_key_and_quoted_remote_append(tmp_path):
    source=tmp_path/"source.jsonl"
    source.write_bytes(b'{"pred_id":"p1"}\n')
    remote=tmp_path/"remote.jsonl"
    cfg={"source":str(source),"ssh_bin":"ssh","ssh_args":["-i","/explicit/identity"],"destination":"host","remote_path":str(remote)}
    state={"offset":0}
    real_run=subprocess.run
    def execute(cmd, **kwargs):
        assert cmd[cmd.index("-i")+1] == "/explicit/identity"
        return real_run(shlex.split(cmd[-1]), **kwargs)
    with patch.object(mirror.subprocess,"run",side_effect=execute):
        mirror.sync_once(cfg,state)
    inode=remote.stat().st_ino
    with source.open("ab") as f:f.write(b'{"status":"UPDATED"}\n')
    with patch.object(mirror.subprocess,"run",side_effect=execute):
        mirror.sync_once(cfg,state)
    assert remote.stat().st_ino==inode
    assert remote.read_bytes()==source.read_bytes()
