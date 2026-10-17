import os,stat,json
fds=[]
try:
 root=os.open('/',os.O_RDONLY|os.O_DIRECTORY);fds.append(root)
 d=os.open('data2',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=root);fds.append(d);s=os.fstat(d)
 if (s.st_dev,s.st_ino,s.st_uid)!=(66304,2,1000):raise RuntimeError('data2_identity_mismatch')
 parent=os.open('liq-research-scope',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=d);fds.append(parent);s=os.fstat(parent)
 if (s.st_dev,s.st_ino,s.st_uid,stat.S_IMODE(s.st_mode))!=(66304,58458113,1000,0o700):raise RuntimeError('scope_identity_or_mode_mismatch')
 os.mkdir('approvals',0o700,dir_fd=parent)
 af=os.open('approvals',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent);fds.append(af);t=os.fstat(af)
 if t.st_uid!=1000 or stat.S_IMODE(t.st_mode)!=0o700:raise RuntimeError('new_approvals_mode_or_owner')
 os.fsync(af);os.fsync(parent)
 print(json.dumps({'status':'EXCLUSIVE_APPROVAL_PARENT_CREATED','parent_dev':s.st_dev,'parent_ino':s.st_ino,'new_dev':t.st_dev,'new_ino':t.st_ino,'uid':t.st_uid,'mode':oct(stat.S_IMODE(t.st_mode)),'RPC_called':False},sort_keys=True))
finally:
 for f in reversed(fds):os.close(f)
