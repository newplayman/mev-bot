from pathlib import Path
import json,hashlib
p=Path("/data2/liq-g2-stagec-live-20261015T220500Z");q=p/"w/t9-permstop/base";z={"t9_flag":(q/"PERMANENT_STOP.flag").read_text(),"t9_log":{str(x.relative_to(q)):x.read_text()[-1500:] for x in (q/"logs").iterdir() if x.is_file()},"t9_summary":json.loads(next((q/"runs").glob("*/summary.json")).read_text()),"t9_script_sha":hashlib.sha256((q/"bin/start-live-shadow.sh").read_bytes()).hexdigest()};print(json.dumps(z))
