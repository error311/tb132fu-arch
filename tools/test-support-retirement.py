#!/usr/bin/env python3
"""Exercise actual maintenance-owner inverse functions without device transport."""
import ast,subprocess,sys
from pathlib import Path
source=Path(__file__).resolve().parents[1]/"initramfs/support-update.py"
tree=ast.parse(source.read_text())
names={"_retire_root","retire_root","retire_media","finish_retirement"}
code=compile(ast.Module(body=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names],type_ignores=[]),str(source),"exec")
class Result:
 def __init__(self,code):self.returncode=code
class Child:
 def __init__(self,refuses=False):self.alive=True;self.refuses=refuses
 def poll(self):return None if self.alive else 1
 def terminate(self):pass
 def kill(self):pass
 def wait(self,timeout):
  if self.refuses:raise subprocess.TimeoutExpired("owned namespace",timeout)
  self.alive=False;return 1
class Display:
 def __init__(self,retired=True):self.retired=retired
 def close(self):return self.retired
 def summary(self):return {"retired":self.retired}

def fixture(root=True,loop="/dev/loop7",media=True,child=None,root_stays=False,report_fails=False):
 calls=[];first=[]
 def require(value,message):
  if not value:raise RuntimeError(message)
 def command(args,**kw):calls.append(tuple(args));return Result(32 if "umount" in args[0] else 0)
 def mounted(path):return root_stays if str(path)=="/root" else False
 def associated():calls.append(("observe-loop",));return []
 def record(error):
  if not first:first.append(repr(error))
 def report(value):
  calls.append(("report",))
  if report_fails:raise OSError("optional report failed")
 d={"snapshot":None,"child":child,"root_mounted":root,"loop":loop,"loop_unknown":False,"media_mounted":media,"root":Path("/root"),"media":Path("/media"),"retirement_failed":False,"command":command,"mounted":mounted,"associated":associated,"require":require,"subprocess":subprocess,"sys":sys,"record":record,"save_report":report,"consumed":True,"successful":False,"report_attempted":False,"request":{"operation":"1"*32,"manifest_sha256":"2"*64},"first_error":None,"first":None,"display":Display()}
 exec(code,d);return d,calls,first
passed=[]
d,calls,first=fixture(root_stays=True)
try:d["retire_root"]()
except RuntimeError:pass
else:raise AssertionError("Retained root accepted")
assert d["retirement_failed"] and d["root_mounted"] and d["loop"]=="/dev/loop7"
before=list(calls)
try:d["retire_root"]()
except RuntimeError:pass
assert calls==before and not any("detach" in arg for call in calls for arg in call)
passed.append("failed inverse retains loop/media and is not retried")
d,calls,first=fixture()
assert not d["finish_retirement"]();assert not d["root_mounted"] and d["loop"] is None and not d["media_mounted"]
passed.append("reported umount error with proved absence retires exact owner")
d,calls,first=fixture(child=Child(refuses=True))
assert d["finish_retirement"]() and d["root_mounted"] and d["loop"] is not None
assert not any("umount" in arg for call in calls for arg in call)
passed.append("unjoined guest namespace keeps all suppliers")
d,calls,first=fixture(report_fails=True)
assert not d["finish_retirement"]() and not d["media_mounted"]
assert first and any("umount" in call[0] and call[-1]=="/media" for call in calls)
passed.append("optional report failure still completes healthy teardown")
d,calls,first=fixture(child=Child())
assert not d["finish_retirement"]() and d["child"] is None
passed.append("guest namespace joins before root/loop/media retirement")
d,calls,first=fixture(root=False,loop=None);d["loop_unknown"]=True
assert not d["finish_retirement"]() and not d["loop_unknown"]
passed.append("failed attach observed absent before media release")
d,calls,first=fixture();d["display"]=Display(False)
assert d["finish_retirement"]() and d["media_mounted"] and first
passed.append("unretired maintenance display prevents Android handoff")
print("PASS "+str(len(passed))+" actual retirement-state cases: "+"; ".join(passed))
