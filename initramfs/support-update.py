#!/usr/bin/python3
"""Early maintenance owner: prepare changed blocks or update a verified full copy.

Exit 3: no maintenance request, continue ordinary OS selection.
Exit 0/4: completed/failed work with checked retirement, continue Android.
Exit 1: uncertain child/mount/loop retirement; retain backing in rescue.
"""
import argparse,hashlib,json,os,re,signal,stat,subprocess,sys,time
from pathlib import Path
sys.path.insert(0,"/usr/lib/tb132fu")
from maintenance_splash import MaintenanceSplash

p=argparse.ArgumentParser()
p.add_argument("--image",required=True);p.add_argument("--elf",required=True);p.add_argument("--btf",required=True)
a=p.parse_args()
VERIFY="/usr/lib/tb132fu/support-verify"
phase="admission";first=None;media_mounted=False;root_mounted=False;loop=None;child=None
request=None;manifest=None;consumed=False;successful=False;report=None;no_request=False
retirement_failed=False;report_attempted=False;loop_unknown=False
area=Path("/run/tb132fu/support-update");media=area/"media";root=area/"root";control=area/"control"
stage=None;update=None;snapshot=None
display=MaintenanceSplash(area)

def require(value,message):
 if not value:raise RuntimeError(message)
def record(error):
 global first
 if first is None:first={"phase":phase,"error":repr(error)}
 line="TB132FU_ARCH_SUPPORT "+json.dumps(first,separators=(",",":"))
 print(line,file=sys.stderr,flush=True)
 for name in ["/dev/kmsg","/dev/pmsg0"]:
  try:
   fd=os.open(name,os.O_WRONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
   try:
    require(stat.S_ISCHR(os.fstat(fd).st_mode),"Diagnostic endpoint is not a character device")
    os.write(fd,(line+"\n").encode())
   finally:os.close(fd)
  except (OSError,RuntimeError):pass

def command(args,allowed=(0,),timeout=30):
 q=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout)
 require(q.returncode in allowed,"Command failed: "+args[0]+" rc="+str(q.returncode)+" "+q.stderr.decode(errors="replace")[-1200:])
 return q

def unique_pairs(values):
 result={}
 for key,value in values:
  require(key not in result,"Duplicate metadata field");result[key]=value
 return result

def document(path,maximum=1024*1024):
 s=path.lstat();require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and 0<s.st_size<=maximum,"Invalid document backing")
 return json.loads(path.read_bytes(),object_pairs_hook=unique_pairs)

def canonical(path):
 require(path.resolve()==path and not path.is_symlink(),"Indirect maintenance backing")
 return path

def digest(path,label="Checking update packages"):
 s=path.lstat();require(stat.S_ISREG(s.st_mode) and s.st_nlink==1,"Invalid digest backing")
 with path.open("rb") as f:
  before=os.fstat(f.fileno());hash_=hashlib.sha256();done=0;buffer=bytearray(1024*1024)
  while True:
   count=f.readinto(buffer)
   if not count:break
   hash_.update(memoryview(buffer)[:count]);done+=count;display.progress(label,done,before.st_size)
  require(done==before.st_size,"Maintenance backing length changed while hashing")
  value=hash_.hexdigest();after=os.fstat(f.fileno())
 require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)==(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns),"Maintenance backing changed while hashing")
 return value

def associated():
 q=command(["/usr/bin/losetup","--associated",str(stage)])
 lines=q.stdout.decode().splitlines();result=[]
 for line in lines:
  name=line.split(":",1)[0];require(re.fullmatch(r"/dev/loop[0-9]+",name) is not None,"Unexpected loop association");result.append(name)
 return result

def mounted(path):
 q=command(["/usr/bin/findmnt","-rn","-M",str(path)],allowed=(0,1))
 return q.returncode==0

def attach_loop():
 global loop,loop_unknown
 loop_unknown=True
 q=command(["/usr/bin/losetup","--find","--show",str(stage)],allowed=tuple(range(256)))
 actual=associated();require(len(actual)<=1,"Ambiguous loop attachment")
 loop=actual[0] if actual else None;loop_unknown=False
 require(q.returncode==0 and loop is not None and q.stdout.decode().strip()==loop,"Loop attachment failed or selected a different backing")

def _retire_root(complete=False):
 global child,root_mounted,loop,loop_unknown
 if child is not None:
  if child.poll() is None:
   child.terminate()
   try:child.wait(timeout=10)
   except subprocess.TimeoutExpired:child.kill();child.wait(timeout=10)
  require(child.poll() is not None,"Guest namespace still owns cloned root")
  child=None
 if root_mounted:
  q=command(["/usr/bin/umount",str(root)],allowed=tuple(range(256)))
  require(not mounted(root),"Clone unmount not proved")
  if q.returncode:print("Clone already absent after umount rc="+str(q.returncode),file=sys.stderr)
  root_mounted=False
 if snapshot is not None:
  snapshot.close(complete)
 if loop_unknown:
  actual=associated();require(len(actual)<=1,"Uncertain loop attachment retained")
  loop=actual[0] if actual else None;loop_unknown=False
 if loop is not None:
  q=command(["/usr/bin/losetup","--detach",loop],allowed=tuple(range(256)))
  require(not associated(),"Loop backing still retained after detach")
  loop=None

def retire_root(complete=False):
 global retirement_failed
 require(not retirement_failed,"A failed inverse retained the clone backing")
 try:_retire_root(complete)
 except BaseException:
  retirement_failed=True
  raise

def retire_media():
 global media_mounted
 require(not root_mounted and loop is None and not loop_unknown and child is None and (snapshot is None or (not snapshot.attempted and not snapshot.loops)),"Retained clone supplier")
 if media_mounted:
  q=command(["/usr/bin/umount",str(media)],allowed=tuple(range(256)))
  require(not mounted(media),"SD unmount not proved")
  if q.returncode:print("SD already absent after umount rc="+str(q.returncode),file=sys.stderr)
  media_mounted=False

def save_report(value):
 global report_attempted
 require(not report_attempted,"Report publication already attempted")
 report_attempted=True
 require(consumed and update is not None and media_mounted,"Report has no admitted operation")
 temporary=update/"result.tmp";target=update/"result.json"
 fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
 try:
  data=(json.dumps(value,indent=2)+"\n").encode();offset=0
  while offset<len(data):
   count=os.write(fd,data[offset:]);require(count>0,"Report short write");offset+=count
  os.fsync(fd)
 finally:os.close(fd)
 os.replace(temporary,target)
 directory=os.open(update,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
 try:os.fsync(directory)
 finally:os.close(directory)

def finish_retirement():
 uncertain=False
 try:retire_root()
 except BaseException as inverse:record(inverse);uncertain=True
 if not display.close():
  record(RuntimeError("Maintenance display owner retirement not proved"));uncertain=True
 if not uncertain:
  if consumed and not successful and not report_attempted:
   try:save_report({"version":1,"status":"FAILED_ORIGINAL_RETAINED","operation":request["operation"],"manifest_sha256":request["manifest_sha256"],"first_error":first,"all_guest_owners_retired":True,"maintenance_display":display.summary()})
   except BaseException as optional_report:record(optional_report)
  try:retire_media()
  except BaseException as inverse:record(inverse);uncertain=True
 return uncertain

try:
 require(os.geteuid()==0 and os.getppid()==1,"Only the early PID1 owner may dispatch maintenance")
 for name,size in [(a.image,64),(a.elf,40),(a.btf,64)]:require(re.fullmatch("[0-9a-f]{"+str(size)+"}",name) is not None,"Invalid current kernel identity")
 layout=document(Path("/usr/lib/tb132fu/support-layout.json"),8192)
 require(layout["version"]==1 and layout["physical_SD_host"]=="11240000.mmc","Unsupported fitted SD host")
 for key in ["image_relative","request_relative","update_relative"]:
  value=Path(layout[key]);require(not value.is_absolute() and ".." not in value.parts and str(value).startswith("arch/tb132fu/"),"Invalid sealed layout")
 area.mkdir(mode=0o700);media.mkdir();root.mkdir();control.mkdir();(control/"packages").mkdir()
 candidates=[]
 for node in Path("/sys/class/block").glob("mmcblk*p*"):
  if not (node/"partition").exists():continue
  parent=node.resolve().parent
  if not str(parent).startswith("/sys/devices/platform/11240000.mmc/mmc_host/"):continue
  if (parent/"device/type").read_text().strip()!="SD":continue
  device=Path("/dev")/node.name
  q=command(["/usr/bin/blkid","-p","-s","TYPE","-o","value",str(device)],allowed=(0,2))
  if q.returncode==0 and q.stdout.strip()==b"exfat":candidates.append(device)
 require(len(candidates)<=1,"Ambiguous removable SD partitions")
 if not candidates:no_request=True;raise FileNotFoundError("No fitted SD")
 device=candidates[0]
 q=command(["/usr/bin/blkid","-p","-s","UUID","-o","value",str(device)]);volume=q.stdout.decode().strip()
 require(re.fullmatch("[A-F0-9]{4}-[A-F0-9]{4}",volume) is not None,"Invalid SD volume identity")
 phase="mount-media-readonly"
 media_mounted=True  # A dispatched mount remains owned until observed absent.
 q=command(["/usr/bin/mount","-i","-t","exfat","-o","ro,nosuid,nodev,noexec",str(device),str(media)],allowed=tuple(range(256)))
 media_mounted=mounted(media);require(q.returncode==0 and media_mounted,"SD read-only mount failed")
 directory=media/layout["request_relative"]
 if not directory.exists() and not directory.is_symlink():
  no_request=True;raise FileNotFoundError("No support request directory")
 canonical(directory)
 phase="inspect-request"
 q=command([VERIFY,"inspect-request",str(directory),a.image],allowed=(0,1,3))
 if q.returncode==3:no_request=True;raise FileNotFoundError("No support request")
 require(q.returncode==0,"Support request could not be admitted")
 request=json.loads(q.stdout,object_pairs_hook=unique_pairs)
 require(not (directory/"request").exists(),"Both OS and maintenance requests are present")
 require(request["volume_uuid"]==volume and request["card_id"]==hashlib.sha256(("portable-sd-volume:"+volume).encode()).hexdigest()[:32],"Wrong selected SD volume")
 operation=request["operation"]
 update=canonical(media/layout["update_relative"]/operation)
 manifest_path=canonical(update/"manifest.json");signature_path=canonical(update/"manifest.json.sig")
 phase="verify-manifest"
 q=command([VERIFY,str(manifest_path),str(signature_path),a.image,a.elf,a.btf,layout["root_uuid"]])
 require(hashlib.sha256(q.stdout).hexdigest()==request["manifest_sha256"],"Request and authenticated manifest differ")
 manifest=json.loads(q.stdout,object_pairs_hook=unique_pairs)
 (control/"manifest.json").write_bytes(q.stdout);(control/"manifest.json").chmod(0o444)
 (control/"support-apply.py").write_bytes(Path("/usr/lib/tb132fu/support-apply.py").read_bytes());(control/"support-apply.py").chmod(0o444)
 context=document(canonical(update/"context.json"),8192)
 require(context["version"]==1 and context["operation"]==operation and context["installed_id"]==request["installed_id"] and context["manifest_sha256"]==request["manifest_sha256"],"Wrong update context")
 index=context["source_index"];require(type(index) is int and 0<=index<len(manifest["sources"]),"Unknown source family")
 original=canonical(media/layout["image_relative"])
 fast=request["schema_version"]==3
 if fast:
  from support_snapshot import Snapshot,source_anchor
  require(manifest["schema_version"]==3 and manifest["workflow"]=="snapshot-or-clone-v1","Unapproved preparation workflow")
  source_stat=original.lstat()
  require(type(context["image_bytes"]) is int and source_stat.st_size==context["image_bytes"] and
          source_stat.st_dev==media.stat().st_dev and
          source_anchor(original)==request["source_anchor_sha256"],"Wrong snapshot origin")
  require(not os.path.lexists(original.parent/("u"+operation[:14])),"Unexpected full copy")
  stage=original
 else:
  stage=canonical(original.parent/("u"+operation[:14]))
  source_stat=original.lstat();stage_stat=stage.lstat()
  require(stat.S_ISREG(source_stat.st_mode) and source_stat.st_nlink==1 and stat.S_ISREG(stage_stat.st_mode) and stage_stat.st_nlink==1 and (source_stat.st_dev,source_stat.st_ino)!=(stage_stat.st_dev,stage_stat.st_ino),"Invalid original/clone identity")
  require(source_stat.st_dev==stage_stat.st_dev==media.stat().st_dev and source_stat.st_size==stage_stat.st_size==context["image_bytes"] and 0<stage_stat.st_size<=256*1024**3,"Clone size or device changed")
 display.start()
 phase="verify-packages"
 packages=canonical(update/"packages")
 for package in manifest["packages"]:
  file=canonical(packages/package["filename"]);require(file.stat().st_size==package["bytes"] and digest(file)==package["sha256"],"Package download verification failed")
 phase="verify-personalized-clone"
 # For support request schema 2 this is the first full readback of the fsynced clone.
 # Keep it before the writable remount, request consumption, loop attachment and fsck.
 if not fast:
  require(digest(stage,"Checking your Arch copy")==request["original_sha256"],"Personalized clone changed before maintenance")
 require(command(["/usr/bin/blkid","-p","-s","UUID","-o","value",str(stage)]).stdout.decode().strip()==layout["root_uuid"],"Wrong clone filesystem UUID")
 require(not associated(),"Clone already has an owner")
 phase="consume-request"
 command(["/usr/bin/mount","-i","-o","remount,rw,nosuid,nodev,noexec",str(media)])
 q=command([VERIFY,"consume-request",str(directory),a.image,operation])
 require(json.loads(q.stdout,object_pairs_hook=unique_pairs)==request,"Request changed during admission");consumed=True
 if fast:
  phase="attach-snapshot"
  snapshot=Snapshot(area,original,operation,command)
  guest_device=snapshot.create()
 else:
  phase="attach-clone";attach_loop()
  guest_device=loop
 phase="clone-filesystem-check";display.stage("Checking Arch storage");command(["/usr/bin/e2fsck","-p",guest_device],allowed=(0,1),timeout=180)
 phase="mount-clone"
 root_mounted=True
 flags="rw,nosuid,nodev,noinit_itable" if fast else "rw,nosuid,nodev"
 q=command(["/usr/bin/mount","-i","-t","ext4","-o",flags,guest_device,str(root)],allowed=tuple(range(256)))
 root_mounted=mounted(root);require(q.returncode==0 and root_mounted,"Clone mount failed")
 (root/"run/tb132fu-update").mkdir(mode=0o755,exist_ok=True)
 phase="guest-package-transaction"
 display.stage("Applying Arch support packages")
 args=["/usr/bin/unshare","--mount","--pid","--fork","--kill-child=KILL","--propagation","private","/usr/bin/python3","-I","-S","/usr/lib/tb132fu/support-guest.py","--root",str(root),"--control",str(control),"--packages",str(packages),"--source-index",str(index),"--parent-id",request["installed_id"],"--operation",operation,"--manifest-sha256",request["manifest_sha256"]]
 with (update/"guest.stdout").open("xb") as out,(update/"guest.stderr").open("xb") as err:
  child=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=out,stderr=err,close_fds=True)
  code=child.wait(timeout=1200);child=None
 require(code==0,"Guest package transaction failed")
 if fast:
  phase="check-snapshot"
  command(["/usr/bin/umount",str(root)])
  require(not mounted(root),"Snapshot unmount not proved")
  root_mounted=False
  command(["/usr/bin/e2fsck","-fn",guest_device],timeout=180)
 phase="retire-clone";retire_root(True)
 if fast:
  phase="export-changes"
  proof=snapshot.export(update,display)
  proof.update(version=2,source_anchor_sha256=request["source_anchor_sha256"])
 else:
  phase="clone-readback";new_hash=digest(stage,"Verifying the updated Arch copy")
  proof=dict(version=1,original_sha256=request["original_sha256"],stage_sha256=new_hash,image_bytes=stage_stat.st_size)
 display.stage("Returning to Pure Pixel")
 require(display.close(),"Maintenance display owner retirement not proved")
 report={**proof,"status":"READY_FOR_ANDROID_VERIFICATION","operation":operation,"manifest_sha256":request["manifest_sha256"],"all_guest_owners_retired":True,"maintenance_display":display.summary()}
 save_report(report);successful=True
except BaseException as error:
 if not no_request:record(error)
finally:
 if finish_retirement():
  print("TB132FU_ARCH_SUPPORT backing retained; Android fallback refused",file=sys.stderr,flush=True)
  raise SystemExit(1)
raise SystemExit(3 if no_request else 0 if successful else 4)
