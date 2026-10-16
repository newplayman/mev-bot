import pathlib,tarfile,sys,os
b=pathlib.Path('/home/ubuntu/ohio_research/g31e-20261016T200108Z');b.mkdir(mode=0o700)
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as t:
 for m in t:
  pth=pathlib.PurePosixPath(m.name);assert not pth.is_absolute() and '..' not in pth.parts and (m.isfile() or m.isdir())
  p=b/m.name
  if m.isdir():p.mkdir(mode=0o700)
  else:
   assert p.parent.is_dir()
   with p.open('xb') as f:f.write(t.extractfile(m).read())
   p.chmod(0o700 if m.name.startswith('bin/') else 0o600)
print('STAGED_NEW_UNIQUE_BASE_ONLY',b)
