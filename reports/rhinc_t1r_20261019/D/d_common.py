import sys, os
sys.path.insert(0, '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/rh-atomic-arbitrage-expansion-91d583/reports/rhinc_t1r_20261019')
import t1r_rpc
t1r_rpc.LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'D_rpc_log.jsonl')
t1r_rpc.MIN_INTERVAL = 0.55
from t1r_util import *
import subprocess
def sig(s): return subprocess.check_output(['cast','sig',s]).decode().strip()
WWS='0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA'; WS='0xb773ec2C326B7f98a5a83fc098825492F020a4c7'
NET='0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf'; STK='0xB078cc304A0B264C5F3680DC0488954ACcd02E87'
USDG='0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168'; PAIR='0x59F95461E68e0c77605299791E1449f175165B54'
FACT='0x8bcEaA40B9AcdfAedF85AdF4FF01F5Ad6517937f'
