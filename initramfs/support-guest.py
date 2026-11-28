#!/usr/bin/python3
"""Enter only the staged clone with minimal devices and reduced capabilities."""
import argparse,ctypes,os,stat
from pathlib import Path

p=argparse.ArgumentParser()
p.add_argument("--root",type=Path,required=True)
p.add_argument("--control",type=Path,required=True)
p.add_argument("--packages",type=Path,required=True)
p.add_argument("--source-index",type=int,required=True)
p.add_argument("--parent-id",required=True)
p.add_argument("--operation",required=True)
p.add_argument("--manifest-sha256",required=True)
a=p.parse_args()
assert os.geteuid()==0 and os.getpid()==1,"Use the dedicated guest PID namespace"
for path in [a.root,a.control,a.packages]:
 assert path.is_absolute() and path.resolve()==path and path.is_dir() and not path.is_symlink()
libc=ctypes.CDLL(None,use_errno=True)
def mount(source,target,kind=None,flags=0,data=None):
 args=[v.encode() if v is not None else None for v in [source,str(target),kind]]
 if libc.mount(*args,ctypes.c_ulong(flags),data.encode() if data else None):raise OSError(ctypes.get_errno(),str(target))
# All changes are confined to the child's private mount namespace. Its proc
# sees this job only; no host or Android block devices are made available.
mount(None,"/",flags=16384|(1<<18))
for name in ["dev","proc","sys","run/tb132fu-update"]:
 target=a.root/name;assert target.is_dir() and not target.is_symlink()
mount("tmpfs",a.root/"dev","tmpfs",flags=2|8,data="mode=0755,size=1m")
for name,major,minor in [("null",1,3),("zero",1,5),("random",1,8),("urandom",1,9)]:
 os.mknod(a.root/"dev"/name,stat.S_IFCHR|0o666,os.makedev(major,minor))
mount("proc",a.root/"proc","proc",flags=1|2|4|8)
mount("tmpfs",a.root/"sys","tmpfs",flags=1|2|4|8,data="mode=0555,size=4k")
control=a.root/"run/tb132fu-update"
mount(str(a.control),control,flags=4096)
mount(None,control,flags=4096|32|1|2|4)
assert (control/"packages").is_dir()
mount(str(a.packages),control/"packages",flags=4096)
mount(None,control/"packages",flags=4096|32|1|2|4)
os.chroot(a.root);os.chdir("/")
# Keep only the file ownership/identity capabilities required by this offline
# package operation. In particular, no mounts, modules, raw IO or reboot.
allowed={0,1,3,4,6,7}
for cap in range(64):
 if cap in allowed:continue
 result=libc.prctl(24,cap,0,0,0)  # PR_CAPBSET_DROP
 if result and ctypes.get_errno()!=22:raise OSError(ctypes.get_errno(),"capability bound")
class Header(ctypes.Structure):_fields_=[("version",ctypes.c_uint32),("pid",ctypes.c_int)]
class Data(ctypes.Structure):_fields_=[("effective",ctypes.c_uint32),("permitted",ctypes.c_uint32),("inheritable",ctypes.c_uint32)]
values=(Data*2)();bits=sum(1<<cap for cap in allowed)
values[0].effective=values[0].permitted=bits
header=Header(0x20080522,0)
if libc.capset(ctypes.byref(header),ctypes.byref(values)):raise OSError(ctypes.get_errno(),"capset")
if libc.prctl(38,1,0,0,0):raise OSError(ctypes.get_errno(),"no-new-privileges")
for name in os.listdir("/proc/self/fd"):
 if name.isdecimal() and int(name)>2:
  try:os.close(int(name))
  except OSError as error:
   if error.errno!=9:raise
os.execv("/usr/bin/python3",["/usr/bin/python3","/run/tb132fu-update/support-apply.py","--manifest","/run/tb132fu-update/manifest.json","--packages","/run/tb132fu-update/packages","--source-index",str(a.source_index),"--parent-id",a.parent_id,"--operation",a.operation,"--manifest-sha256",a.manifest_sha256])
