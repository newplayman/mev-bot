import pathlib,os,hashlib,json
p=pathlib.Path('/proc/2463797');assert p.exists();assert os.readlink(p/'exe')=='/home/ubuntu/ohio_research/g31d-20261016T095343Z/bin/g2-live-shadow';assert (p/'stat').read_text().split(') ',1)[1].split()[19]=='40567736';assert pathlib.Path('/proc/3696337').exists();print('EXPECTED_OLD_PID_IDENTITY_PASS; this script does not stop anything')
