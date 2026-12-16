#!/usr/bin/python3
"""Apply authenticated support packages only inside the owned offline clone.

PID 1 admits the SD, request, signature, original image and clone, then runs
this in a private mount/PID namespace without physical devices or services.
This program never mounts, reboots, publishes or edits the canonical image.
"""
import argparse,hashlib,json,os,re,stat,subprocess,sys
from pathlib import Path

p=argparse.ArgumentParser()
p.add_argument("--manifest",type=Path,required=True)
p.add_argument("--packages",type=Path,required=True)
p.add_argument("--source-index",type=int,required=True)
p.add_argument("--parent-id",required=True)
p.add_argument("--operation",required=True)
p.add_argument("--manifest-sha256",required=True)
a=p.parse_args()
os.environ["PATH"]="/usr/bin:/usr/sbin:/bin:/sbin"
os.environ["LC_ALL"]="C"
phase="admission"
def require(condition,message):
 if not condition:raise RuntimeError(message)
def selected_source(manifest,index):
 # The native verifier authenticates and checks the entire document. Only
 # resolve this journal row, without modifying the authenticated bytes.
 version=manifest["schema_version"]
 require(type(version) is int and version in (1,2,3) and
         manifest["workflow"]==("snapshot-or-clone-v1" if version==3 else "clone-before-update-v1"),"Unsupported update workflow")
 rows=manifest["sources"]
 require(isinstance(rows,list) and type(index) is int and 0<=index<len(rows),"Unknown source family")
 source=rows[index]
 require(isinstance(source,dict),"Invalid source family")
 if "same_profile_as" not in source:return source
 ref=source["same_profile_as"]
 require(version in (2,3) and set(source)=={"image_build_id","same_profile_as"} and
         type(ref) is int and 0<=ref<index and isinstance(rows[ref],dict) and
         "same_profile_as" not in rows[ref],"Invalid source profile reference")
 return dict(rows[ref],image_build_id=source["image_build_id"])
def sha(path):
 with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def doc(path):
 def pairs(values):
  out={}
  for key,value in values:
   require(key not in out,"Duplicate document field");out[key]=value
  return out
 return json.loads(path.read_bytes(),object_pairs_hook=pairs)
def owned(path,source_parents=()):
 require(path.is_absolute(),"Owned path is not absolute")
 parent=Path("/")
 for name in path.parts[1:-1]:
  require(name not in (".",".."),"Invalid owned parent")
  parent=parent/name;s=parent.lstat()
  legacy=parent in source_parents and stat.S_IMODE(s.st_mode)==0o775
  require(stat.S_ISDIR(s.st_mode) and s.st_uid==s.st_gid==0 and (not s.st_mode & 0o022 or legacy),"Owned parent is mutable or indirect")
 return path.lstat()
def payload(files,links,source_parents=()):
 for name,value in files.items():
  path=Path("/")/name;s=owned(path,source_parents)
  require(stat.S_ISREG(s.st_mode) and s.st_uid==s.st_gid==0 and s.st_nlink==1,"Support file ownership mismatch: "+name)
  require(s.st_size==value["bytes"] and stat.S_IMODE(s.st_mode)==value["mode"] and sha(path)==value["sha256"],"Support file content mismatch: "+name)
 for name,target in links.items():
  path=Path("/")/name;s=owned(path,source_parents)
  require(stat.S_ISLNK(s.st_mode) and s.st_uid==s.st_gid==0 and s.st_nlink==1 and str(path.readlink())==target,"Support link mismatch: "+name)
def versions(packages):
 result={}
 for package in packages:
  text=subprocess.check_output(["/usr/bin/pacman","-Q",package["name"]],text=True).strip()
  require(text==package["name"]+" "+package["version"],"Installed package version mismatch")
  result[package["role"]]=package["version"]
 return result
def protected():
 digest=hashlib.sha256();count=0;total=0
 paths=["/etc/passwd","/etc/group","/etc/shadow","/etc/gshadow","/etc/fstab","/etc/hostname","/etc/machine-id","/etc/modprobe.d/tb132fu-native-bluetooth.conf","/home","/root","/var/lib/bluetooth","/var/lib/NetworkManager","/var/lib/AccountsService","/var/lib/tb132fu/board-calibration"]
 def visit(path):
  nonlocal count,total
  if not path.exists() and not path.is_symlink():digest.update((str(path)+"\0absent\n").encode());return
  s=path.lstat();count+=1
  require(count<=1000000,"Protected file count exceeded")
  row=[str(path),s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_mtime_ns]
  if stat.S_ISREG(s.st_mode):
   total+=s.st_size;require(total<=256*1024**3,"Protected data size exceeded");row.append(sha(path))
  elif stat.S_ISLNK(s.st_mode):row.append(str(path.readlink()))
  elif stat.S_ISDIR(s.st_mode):pass
  # Offline Unix IPC in user caches has persistent inode metadata, not a
  # content stream. Preserve it without opening a pipe or connecting a socket.
  elif stat.S_ISFIFO(s.st_mode) or stat.S_ISSOCK(s.st_mode):pass
  else:raise RuntimeError("Unsupported protected file type: "+str(path)+" mode="+oct(s.st_mode))
  digest.update((json.dumps(row,separators=(",",":"))+"\n").encode())
  if stat.S_ISDIR(s.st_mode):
   for child in sorted(path.iterdir(),key=lambda x:x.name):visit(child)
 for name in paths:visit(Path(name))
 return {"sha256":digest.hexdigest(),"entries":count,"regular_bytes":total}
def atomic(path,value):
 current=owned(path)
 require(stat.S_ISREG(current.st_mode) and current.st_uid==current.st_gid==0 and current.st_nlink==1 and stat.S_IMODE(current.st_mode)==0o644,"Clone metadata ownership changed")
 temporary=path.with_name(path.name+".support-"+a.operation)
 data=(json.dumps(value,indent=2)+"\n").encode()
 fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644)
 try:
  with os.fdopen(fd,"wb",closefd=False) as out:out.write(data);out.flush();os.fsync(fd)
 finally:os.close(fd)
 os.replace(temporary,path)
 directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
 try:os.fsync(directory)
 finally:os.close(directory)
try:
 require(os.geteuid()==0 and Path("/").is_mount(),"Offline clone root is required")
 require(Path("/etc/hostname").read_text().strip()=="tb132fu-arch","Wrong clone hostname")
 require(Path("/etc/tb132fu/install-profile").read_text().strip()=="TB132FU_CLEAN_FIRST_USER_V1","Wrong clone profile")
 require(all(re.fullmatch("[0-9a-f]{32}",v) for v in [a.parent_id,a.operation]),"Invalid installation identity")
 require(re.fullmatch("[0-9a-f]{64}",a.manifest_sha256) is not None and sha(a.manifest)==a.manifest_sha256,"Authenticated manifest bytes changed")
 manifest=doc(a.manifest)
 source=selected_source(manifest,a.source_index)
 require(re.fullmatch(r"[A-Za-z0-9._+-]{1,128}",source["module_kernel_release"]) is not None and source["module_kernel_release"] not in (".",".."),"Invalid source kernel release")
 module_parent=Path("/usr/lib/modules")/source["module_kernel_release"]
 source_parents=set()
 kernel_source=source["payloads"]["kernel"]
 for name in list(kernel_source["files"])+list(kernel_source["links"]):
  parent=(Path("/")/name).parent
  while parent.is_relative_to(module_parent):
   source_parents.add(parent)
   if parent==module_parent:break
   parent=parent.parent
 metadata=Path("/usr/share/purepixel")
 release=doc(metadata/"image-release.json");contract=doc(metadata/"kernel-contract.json");marker=doc(metadata/"installation.json")
 require(marker["id"]==a.parent_id and marker["build_id"]==release["build_id"]==source["image_build_id"],"Clone no longer belongs to selected installation")
 require(release["kernel_Image_sha256"]==source["release_kernel_image_sha256"],"Source release mismatch")
 for key,expected in [("kernel_Image_sha256",source["module_kernel_image_sha256"]),("ELF_build_id",source["kernel_elf_build_id"]),("BTF_sha256",source["kernel_btf_sha256"]),("kernel_release",source["module_kernel_release"])]:require(contract[key]==expected,"Source kernel contract mismatch")
 phase="source-payloads"
 old=[]
 names={"kernel":"purepixel-tb132fu-kernel-support","mesa":"purepixel-tb132fu-mesa-runtime","platform":"purepixel-tb132fu-platform"}
 for role in ["kernel","mesa","platform"]:
  value=source["payloads"][role];payload(value["files"],value["links"],source_parents)
  old.append({"role":role,"name":names[role],"version":source["package_versions"][role]})
 versions(old)
 require(not Path("/var/lib/pacman/db.lck").exists(),"A prior package transaction needs recovery")
 phase="package-admission";packages=[]
 for package in manifest["packages"]:
  file=a.packages/package["filename"];s=file.lstat()
  require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_size==package["bytes"] and sha(file)==package["sha256"],"Downloaded package changed")
  text=subprocess.check_output(["/usr/bin/pacman","-Qp",str(file)],text=True).strip()
  require(text==package["name"]+" "+package["version"],"Package identity mismatch")
  packages.append(str(file))
 require(len(packages)==3,"Complete support set is required")
 phase="protected-data-before";before=protected()
 phase="normalize-owned-module-directories";normalized=[]
 for parent in sorted(source_parents,key=str):
  if not parent.exists() and not parent.is_symlink():continue
  s=parent.lstat()
  require(stat.S_ISDIR(s.st_mode) and s.st_uid==s.st_gid==0,"Source module directory owner changed")
  if stat.S_IMODE(s.st_mode)==0o775:
   parent.chmod(0o755);require(stat.S_IMODE(parent.lstat().st_mode)==0o755,"Module directory mode readback failed");normalized.append(str(parent))
  else:require(not s.st_mode & 0o022,"Unexpected mutable source module directory")
 phase="pacman"
 subprocess.run(["/usr/bin/pacman","-U","--needed","--noconfirm"]+packages,check=True,timeout=600)
 phase="target-payloads"
 for package in manifest["packages"]:payload(package["files"],package["links"])
 installed=versions(manifest["packages"])
 target=manifest["target"];contract=doc(metadata/"kernel-contract.json")
 for key,expected in [("kernel_Image_sha256",target["kernel_image_sha256"]),("ELF_build_id",target["kernel_elf_build_id"]),("BTF_sha256",target["kernel_btf_sha256"]),("kernel_release",target["kernel_release"])]:require(contract[key]==expected,"Target kernel contract mismatch")
 phase="protected-data-after";after=protected();require(before==after,"Accounts, personal data or calibration changed")
 phase="publish-clone-metadata"
 platform=doc(metadata/"platform-profile.json");graphics=platform["graphics_runtime"]
 require(graphics["kernel_image_sha256"]==target["kernel_image_sha256"],"Graphics/kernel contract mismatch")
 kernel=next(value for value in manifest["packages"] if value["role"]=="kernel")
 release.update(kernel_Image_sha256=target["kernel_image_sha256"],kernel_package_sha256=kernel["sha256"],graphics_runtime=graphics,support_update={"version":1,"id":manifest["id"],"manifest_sha256":a.manifest_sha256,"parent_installation_id":a.parent_id})
 atomic(metadata/"image-release.json",release)
 marker.update(id=a.operation,parent_id=a.parent_id,kernel_image_sha256=target["kernel_image_sha256"],support_update_id=manifest["id"])
 atomic(metadata/"installation.json",marker)
 require(doc(metadata/"installation.json")["id"]==a.operation,"Clone owner marker readback failed")
 os.sync()
 print(json.dumps({"status":"SUPPORT_PACKAGES_APPLIED_TO_CLONE_AND_VERIFIED","operation":a.operation,"manifest_sha256":a.manifest_sha256,"protected_data":after,"packages":installed,"kernel_image_sha256":target["kernel_image_sha256"],"normalized_module_directories":normalized}),flush=True)
except BaseException as error:
 print("support-apply phase="+phase+" first_error="+repr(error),file=sys.stderr,flush=True)
 raise
