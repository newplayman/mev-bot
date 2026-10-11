# T112: prior completed UTC day; explicit main worktree notify context.
#!/usr/bin/env python3
"""Foreground finite UTC scheduler; it never installs a background service."""
import datetime as dt, json, pathlib, subprocess, time
UTC=dt.timezone.utc; FIRST=dt.datetime(2026,10,12,7,0,tzinfo=UTC); LAST=dt.datetime(2026,11,10,7,0,tzinfo=UTC)
NOTIFY='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'

def load_completed(path):
    return set(json.loads(path.read_text()).get('completed_days',[])) if path.exists() else set()
def save_completed(path, days):
    path.write_text(json.dumps({'completed_days':sorted(days)},indent=2)+'\n')
def next_slot(slot): return slot+dt.timedelta(days=1)

def classify_message(result, thresholds):
    lines=[]
    for name,row in result.get('protocols',{}).items():
        count=row.get('event_count'); bonus=row.get('estimated_executor_bonus_usd'); coverage=row.get('coverage')
        triggers=[]
        if count is not None and count>thresholds['event_count_gt']: triggers.append('event_count='+str(count)+' > '+str(thresholds['event_count_gt']))
        if bonus is not None and bonus>thresholds['estimated_executor_bonus_usd']: triggers.append('estimated_executor_bonus_usd='+str(bonus)+' > '+str(thresholds['estimated_executor_bonus_usd']))
        if triggers: lines.append('[DONE] [TRIGGER] '+name+'; '+'; '.join(triggers)+'; coverage='+str(coverage))
        elif count is None or coverage!='COMPLETE': lines.append('[BLOCKED] '+name+'; count='+str(count)+'; coverage='+str(coverage))
        elif bonus is None: lines.append('[BLOCKED] '+name+' PRICE_BLOCKED; event_count='+str(count)+'; unique_tx='+str(row.get('unique_tx')))
        else: lines.append('[DONE] '+name+' event_count='+str(count)+' unique_tx='+str(row.get('unique_tx'))+' estimated_executor_bonus_usd='+str(bonus))
    return '\n'.join(lines) if lines else '[BLOCKED] result has no protocol rows'

def main():
    import argparse
    p=argparse.ArgumentParser(); p.add_argument('--config',required=True); p.add_argument('--out-root',required=True); p.add_argument('--collector',required=True); a=p.parse_args()
    c=json.loads(pathlib.Path(a.config).read_text()); remote=c['remote']; root=pathlib.Path(a.out_root); root.mkdir(parents=True,exist_ok=True); state=root/'scheduler_state.json'; done=load_completed(state); slot=FIRST
    while slot<=LAST:
        now=dt.datetime.now(UTC)
        if now<slot: time.sleep(min(60,max(1,(slot-now).total_seconds()))); continue
        day=slot.date().isoformat(); observation_day=(slot.date()-dt.timedelta(days=1)).isoformat()
        if day in done: slot+=dt.timedelta(days=1); continue
        dest=root/day
        try:
            if now>slot+dt.timedelta(minutes=5):
                dest.mkdir(exist_ok=False); (dest/'MISSED.json').write_text(json.dumps({'status':'MISSED','slot_utc':slot.isoformat(),'observed_utc':now.isoformat()})+'\n'); done.add(day)
            else:
                dest.mkdir(exist_ok=False)
                remote_out=f'runs/{day}-{dt.datetime.now(UTC).strftime("%H%M%S")}'
                cmd=['ssh',remote['host'],f'ulimit -v 524288 && cd {remote["task_dir"]} && nice -n 10 timeout 30m python3 collector.py --config CONFIG.json --out {remote_out} --date {observation_day}']
                try: proc=subprocess.run(cmd,timeout=31*60,capture_output=True,text=True); rc=proc.returncode
                except subprocess.TimeoutExpired: rc=124
                try: subprocess.run(['rsync','-a',f'{remote["host"]}:{remote["task_dir"]}/{remote_out}/',str(dest)+'/'],check=True,timeout=120)
                except Exception as e: (dest/'SYNC_BLOCKED.txt').write_text(type(e).__name__+': '+str(e)+'\n'); raise
                result_path=dest/'RESULT.json'
                if result_path.exists(): message='UTC day='+observation_day+'; count-only monitor; bonus UNKNOWN\n'+classify_message(json.loads(result_path.read_text()),c['thresholds'])
                else: message='[BLOCKED] result unavailable; ssh_exit_code='+str(rc)
                (dest/'notification.txt').write_text(message+'\n')
                notify_env={'T2_ART':c['notify']['t2_art'],'PATH':'/usr/local/bin:/usr/bin:/bin','T2_NAME':'nevm'}
                subprocess.run([NOTIFY,message],env=notify_env,check=True,timeout=30)
                (dest/'scheduler_exit.json').write_text(json.dumps({'exit_code':rc,'slot_utc':slot.isoformat(),'notify_command':NOTIFY})+'\n'); done.add(day)
        except Exception as e:
            # Persist failure without marking this date complete; advancing to the next slot prevents a catch-up burst.
            dest.mkdir(parents=True,exist_ok=True); message='[BLOCKED] Sui daily monitor '+day+': '+type(e).__name__+': '+str(e); (dest/'BLOCKED.txt').write_text(message+'\n'); subprocess.run([NOTIFY,message],env={'T2_ART':c['notify']['t2_art'],'PATH':'/usr/local/bin:/usr/bin:/bin','T2_NAME':'nevm'},check=False,timeout=30); done.add(day)
        save_completed(state,done); slot=next_slot(slot)
    return 0
if __name__=='__main__': raise SystemExit(main())
