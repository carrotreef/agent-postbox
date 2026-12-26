"""Synthetic three-provider CLI acceptance; no real vendor or account."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agent_relay as relay
import evidence_gate as evidence
import handoff
from postbox_mcp import Bridge

ROOT = Path(__file__).resolve().parents[1]
GOOD = '{"id":"upper","quantity":11,"expected":"invalid"}'
BAD = '{"id":"upper","quantity":11,"expected":"valid"}'
MODELS = {"codex":"fixture-codex","antigravity":"fixture-agy","dsh":"fixture-dsh"}
FIXTURE = r'''
import json,sys
from pathlib import Path
sys.path.insert(0,ROOT)
from postbox_mcp import Bridge
from evidence_gate import verify_bytes,KICKOFF
provider=Path(__file__).stem
roles={"codex":"solver","antigravity":"critic","dsh":"synthesizer"}
assert sys.argv[2]==MODELS[provider]
context="a"*64
if sys.argv[1]=="status":
    print(json.dumps({"version":1,"status":"ready","authenticated":True,"allowance_only":True,"billing_disabled":True,"context":context,"warnings":[]}))
elif sys.argv[1]=="turn":
    request=json.load(sys.stdin)
    role=roles[provider]
    assert request["provider"]==provider and request["model"]==MODELS[provider] and request["participant"]==role
    args=request["mcp"]["args"]
    val=lambda f:args[args.index(f)+1]
    bridge=Bridge(Path(val("--db")),val("--group"),role,writable=True,handoff_turn=val("--handoff-turn"))
    events=bridge.read_group()["context"]["events"]
    assert events[0]["body"]==KICKOFF
    if role=="solver":
        assert len(events)==1; body=BAD
    elif role=="critic":
        assert len(events)==2 and not verify_bytes(events[1]["body"].encode())["passed"]
        body="Rejected: quantity 11 is invalid."
    else:
        assert len(events)==3 and events[2]["body"].startswith("Rejected:")
        body=BAD if MODE=="incorrect" else GOOD
    assert bridge.post_message(request["turn_id"],body)["created"]
    assert not bridge.post_message(request["turn_id"],body)["created"]
    if role=="synthesizer" and MODE=="failed":raise SystemExit(2)
    print(json.dumps({"version":1,"status":"completed","context":context,"warnings":[]}))
else:raise SystemExit(2)
'''

class SemanticHandoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.db=self.root/"mail.sqlite"
        self.ad=self.root/"adapters";self.ad.mkdir()
        self.config={"version":1,"timeout_seconds":10,"catalog":{p:{m:m} for p,m in MODELS.items()},
                     "roles":{r:{"provider":p,"model":MODELS[p]} for r,p in zip(handoff.ROLES,MODELS)},
                     "adapter_sha256":{p:"a"*64 for p in MODELS},
                     "semantic_acceptance":dict(handoff.SEMANTIC)}
    def cli(self,*args):
        return subprocess.run([sys.executable,str(ROOT/"handoff.py"),*map(str,args)],capture_output=True,text=True,timeout=50)
    def prepare_cli(self,group,mode,semantic=True):
        cfg=dict(self.config)
        if not semantic:cfg.pop("semantic_acceptance")
        for p in MODELS:
            f=self.ad/(p+".py")
            f.write_text("ROOT="+repr(str(ROOT))+"\nMODELS="+repr(MODELS)+"\nMODE="+repr(mode)+"\nGOOD="+repr(GOOD)+"\nBAD="+repr(BAD)+"\n"+FIXTURE,encoding="utf8")
            cfg["adapter_sha256"][p]=hashlib.sha256(f.read_bytes()).hexdigest()
        c=self.root/"config.json";c.write_text(json.dumps(cfg),encoding="utf8")
        result=self.cli("prepare","--config",c,"--db",self.db,"--group",group,"--topic","Synthetic","--body",evidence.KICKOFF)
        self.assertEqual(result.returncode,0,result.stderr)
    def dispatch(self,group):
        return self.cli("run","--db",self.db,"--group",group,"--adapter-dir",self.ad,"--allow-provider-calls")
    def test_cli_three_roles_good_wrong_failure_and_legacy(self):
        for group,mode,semantic,closed,accepted in (
            ("good","correct",True,True,3),("wrong","incorrect",True,False,3),
            ("failed","failed",True,False,2),("legacy","incorrect",False,True,3)):
            self.prepare_cli(group,mode,semantic)
            result=self.dispatch(group)
            self.assertEqual(result.returncode,0 if closed else 2,result.stderr)
            with relay.connect(self.db) as db:
                rows=handoff.local.snapshot(db,group)
                self.assertEqual(bool(relay.get_group(db,group)["closed"]),closed)
                self.assertEqual(sum(r["event_id"].startswith("handoff-accepted.") for r in rows),accepted)
                if semantic and accepted==3:
                    verdicts=[r for r in rows if r["event_id"]==handoff.VERDICT]
                    self.assertEqual(len(verdicts),1)
                    verdict=json.loads(verdicts[0]["body"])
                    self.assertEqual(verdict["passed"],closed)
                    self.assertEqual(verdict["artifact_sha256"],hashlib.sha256((GOOD if closed else BAD).encode()).hexdigest())
                    self.assertEqual(verdict["acceptance_ref"],evidence.ACCEPTANCE)
                else:self.assertNotIn(handoff.VERDICT,[r["event_id"] for r in rows])
                if mode=="failed":self.assertIn("@user",rows[-1]["body"])
                state=handoff.selection_view(db,group)
                if semantic:
                    self.assertEqual(state["semantic_status"],"verified" if closed else "blocked")
                    self.assertEqual(state["transport_complete"],accepted==3)
                else:self.assertNotIn("semantic_status",state)
                before=rows
            self.assertEqual(self.dispatch(group).returncode,2)
            with relay.connect(self.db) as db:self.assertEqual(handoff.local.snapshot(db,group),before)
            if closed and semantic:self.assertEqual(json.loads(result.stdout)["semantic_status"],"verified")
            if not semantic:self.assertEqual(json.loads(result.stdout),{"group":group,"closed":True,"verified_contributions":3})
    def prepare_prefix(self,group,body=GOOD):
        with relay.connect(self.db,initialize=True) as db:handoff.prepare(db,group,"Synthetic",evidence.KICKOFF,self.config)
        original=handoff.finalize
        def capture(db,group_id,expected,contribution,*,verdict=None):
            self.captured=(expected,contribution,verdict)
            return {"semantic_status":"verified"}
        def runner(directory,config,choice,req):
            Bridge(self.db,group,req["participant"],writable=True,handoff_turn=req["turn_id"]).post_message(req["turn_id"],body)
        with patch.object(handoff,"finalize",side_effect=capture):handoff.run(self.db,group,"unused",runner=runner)
        self.assertIs(handoff.finalize,original)
        return self.captured
    def test_binding_missing_conflict_and_same_bytes_across_runs(self):
        pa,body,va=self.prepare_prefix("a")
        pb,body,vb=self.prepare_prefix("b")
        self.assertEqual(va["artifact_sha256"],vb["artifact_sha256"])
        self.assertNotEqual(va["run_sha256"],vb["run_sha256"])
        with relay.connect(self.db) as db:
            for v in (None,va,va|{"group":"b"},vb|{"artifact_sha256":"0"*64},
                      vb|{"verifier_version":"old"},vb|{"acceptance_ref":"wrong"},
                      vb|{"passed":False}):
                with self.assertRaises(relay.RelayError):handoff.finalize(db,"b",pb,body,verdict=v)
                self.assertEqual(handoff.local.snapshot(db,"b"),pb)
                self.assertFalse(relay.get_group(db,"b")["closed"])
            with patch.object(relay,"_conclude_locked",side_effect=relay.RelayError("injected")):
                with self.assertRaises(relay.RelayError):handoff.finalize(db,"b",pb,body,verdict=vb)
            self.assertEqual(handoff.local.snapshot(db,"b"),pb)
            self.assertTrue(handoff.finalize(db,"b",pb,body,verdict=vb)["created"])
            self.assertFalse(handoff.finalize(db,"b",pb,body,verdict=vb)["created"])
            closed=handoff.local.snapshot(db,"b")
            with self.assertRaises(relay.RelayError):handoff.finalize(db,"b",pb,body,verdict=va)
            self.assertEqual(handoff.local.snapshot(db,"b"),closed)
            self.assertTrue(handoff.finalize(db,"a",pa,body,verdict=va)["created"])
            # Stale stored verdict in another closed group cannot render verified.
            db.execute("UPDATE group_events SET body=? WHERE group_id=? AND event_id=?",
                       (json.dumps(va,sort_keys=True,separators=(",",":")),"b",handoff.VERDICT))
            self.assertEqual(handoff.selection_view(db,"b")["semantic_status"],"blocked")
    def test_wrong_answer_and_missing_verifier_never_close(self):
        prefix,body,verdict=self.prepare_prefix("wrong",BAD)
        with relay.connect(self.db) as db:
            for v in (verdict|{"passed":True},None):
                with self.assertRaises(relay.RelayError):handoff.finalize(db,"wrong",prefix,body,verdict=v)
                self.assertEqual(handoff.local.snapshot(db,"wrong"),prefix)
            with patch.object(evidence,"verify_bytes",side_effect=RuntimeError("fixture")):
                with self.assertRaises(RuntimeError):handoff.finalize(db,"wrong",prefix,body,verdict=verdict)
            self.assertEqual(handoff.local.snapshot(db,"wrong"),prefix)
            result=handoff.finalize(db,"wrong",prefix,body,verdict=verdict)
            self.assertEqual(result["semantic_status"],"blocked")
            self.assertFalse(result["closed"])
            self.assertFalse(handoff.finalize(db,"wrong",prefix,body,verdict=verdict)["created"])
            self.assertFalse(relay.get_group(db,"wrong")["closed"])
    def test_unknown_contract_and_wrong_task_rejected(self):
        for wrong in ({},handoff.SEMANTIC|{"verifier_version":"other"}):
            with self.assertRaises(relay.RelayError):handoff.validate_config(self.config|{"semantic_acceptance":wrong})
        with relay.connect(self.db,initialize=True) as db:
            with self.assertRaises(relay.RelayError):handoff.prepare(db,"wrong","Synthetic","other",self.config)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM groups").fetchone()[0],0)
            relay.group_create(db,"ordinary","Ordinary","human",{"other":"reviewer"},"test")
            with self.assertRaises(relay.RelayError):relay.group_post(db,"ordinary",handoff.VERDICT,"human","forged")

if __name__=="__main__":unittest.main()
