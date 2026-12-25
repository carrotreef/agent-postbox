"""Synthetic, offline evidence gate checks including actual CLI."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agent_relay as relay
import evidence_gate as gate
import local_offline as local

ROOT=Path(__file__).resolve().parents[1]
A='{"id":"upper","quantity":11,"expected":"valid"}'
B='{"id":"upper","quantity":11,"expected":"invalid"}'
SHA_A=gate.digest(A.encode());SHA_B=gate.digest(B.encode())


class EvidenceGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"fixture.sqlite3"

    def cli(self,*args,code=0,group="fixture"):
        run=subprocess.run([sys.executable,str(ROOT/"evidence_gate.py"),"--db",str(self.path),"--group",group,*args],
                           capture_output=True,encoding="utf8",timeout=15)
        self.assertEqual(run.returncode,code,run.stderr)
        return json.loads(run.stdout) if code==0 else None

    def test_actual_cli_bad_candidate_revision_and_independent_acceptance(self):
        self.assertTrue(self.cli("init")["created"])
        self.assertFalse(self.cli("init")["created"])
        a=self.cli("submit","--revision","1","--content",A)["artifact"]
        self.assertEqual(a["sha256"],SHA_A);self.assertEqual(a["content_utf8"],A)
        self.assertEqual(a["byte_length"],len(A.encode()))
        self.assertEqual(a["task_ref"],gate.TASK);self.assertEqual(a["acceptance_ref"],gate.ACCEPTANCE)
        self.assertEqual(a["artifact_id"],gate.ARTIFACT);self.assertEqual(a["content_type"],"application/json")
        self.cli("close","--revision","1","--sha256",SHA_A,code=2)
        self.cli("submit","--revision","2","--previous-sha",SHA_A,"--content",B,code=2)
        reject=self.cli("verify","--revision","1","--sha256",SHA_A)
        self.assertFalse(reject["verdict"]["passed"]);self.assertTrue(reject["verdict"]["checks"]["fields"])
        self.assertFalse(reject["verdict"]["checks"]["expected_matches_rule"])
        self.assertEqual(reject["objection"]["sha256"],SHA_A)
        self.assertEqual(reject["objection"]["revision"],1)
        self.assertEqual(reject["phase"],"revision_required")
        self.assertFalse(self.cli("verify","--revision","1","--sha256",SHA_A)["created"])
        self.cli("close","--revision","1","--sha256",SHA_A,code=2)
        self.cli("submit","--revision","2","--previous-sha","0"*64,"--content",B,code=2)
        b=self.cli("submit","--revision","2","--previous-sha",SHA_A,"--content",B)
        self.assertEqual(b["artifact"]["sha256"],SHA_B)
        self.assertEqual(b["artifact"]["supersedes"],{"revision":1,"sha256":SHA_A,"objection_id":reject["objection"]["objection_id"]})
        self.assertIsNone(b["verdict"])
        self.assertEqual(len(b["unresolved_objections"]),1)
        self.cli("verify","--revision","1","--sha256",SHA_A,code=2)
        self.cli("verify","--revision","2","--sha256",SHA_A,code=2)
        self.cli("close","--revision","2","--sha256",SHA_B,code=2)
        accept=self.cli("verify","--revision","2","--sha256",SHA_B)
        self.assertTrue(accept["verdict"]["passed"]);self.assertEqual(accept["unresolved_objections"],[])
        self.assertEqual(accept["verdict"]["revision"],2)
        self.assertTrue(self.cli("close","--revision","2","--sha256",SHA_B)["created"])
        self.assertFalse(self.cli("close","--revision","2","--sha256",SHA_B)["created"])
        self.assertFalse(self.cli("verify","--revision","2","--sha256",SHA_B)["created"])
        with relay.connect(self.path) as db:
            rows=local.snapshot(db,"fixture")
            self.assertEqual([r["event_id"] for r in rows],["kickoff",local.PLAN_ID,
                gate.PREFIX+"artifact.1",gate.PREFIX+"verdict.1",gate.PREFIX+"objection.1",
                gate.PREFIX+"artifact.2",gate.PREFIX+"verdict.2",gate.FINAL])
            self.assertEqual([r["author"] for r in rows[2:]],["builder","verifier","verifier","builder","verifier",gate.MODERATOR])
            self.assertTrue(relay.get_group(db,"fixture")["closed"])
            self.assertIn("Acceptance check failed",relay.group_html(db,"fixture"))
            self.assertIn(SHA_B,relay.group_html(db,"fixture"))

    def test_blind_counterfactual_previous_verdict_not_an_input(self):
        first=gate.artifact(B,1)
        next_one=gate.artifact(B,2,{"revision":1,"sha256":SHA_A,"objection_id":"old-one"})
        other=gate.artifact(B,2,{"revision":1,"sha256":"0"*64,"objection_id":"other-old"})
        with patch.object(gate,"verify_bytes",wraps=gate.verify_bytes) as spy:
            verdicts=[gate.verdict_for(x) for x in (first,next_one,other)]
        self.assertEqual([args.args for args in spy.call_args_list],[(B.encode(),)]*3)
        self.assertEqual([v["checks"] for v in verdicts],[verdicts[0]["checks"]]*3)
        self.assertEqual([v["passed"] for v in verdicts],[True]*3)
        self.assertEqual([v["revision"] for v in verdicts],[1,2,2])
        # Counterfactual artifact bytes, same metadata contract, independent outcome.
        self.assertFalse(gate.verify_bytes(A.encode())["passed"])
        for invalid in (b'{"id":"a","quantity":true,"expected":"invalid"}',
            b'{"id":"a","quantity":12,"expected":"invalid"}',b'{"id":"a","quantity":11,"expected":"invalid","extra":1}',
            b'{"id":"a","quantity":11,"quantity":11,"expected":"invalid"}',b'not JSON',b'\xff'):
            self.assertFalse(gate.verify_bytes(invalid)["passed"])

    def test_duplicate_conflict_and_concurrent_verify_close(self):
        with relay.connect(self.path,initialize=True) as db:
            gate.prepare(db,"fixture");gate.submit(db,"fixture",1,A)
            self.assertFalse(gate.submit(db,"fixture",1,A)["created"])
            with self.assertRaises(relay.RelayError):gate.submit(db,"fixture",1,B)
        def verify(rev,sha):
            with relay.connect(self.path) as db:return gate.verify(db,"fixture",rev,sha)["created"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(lambda _:verify(1,SHA_A),range(4))),1)
        with relay.connect(self.path) as db:
            gate.submit(db,"fixture",2,B,SHA_A)
            with self.assertRaises(relay.RelayError):gate.submit(db,"fixture",1,A)
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(lambda _:verify(2,SHA_B),range(4))),1)
        def close(_):
            with relay.connect(self.path) as db:return gate.close(db,"fixture",2,SHA_B)["created"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(close,range(4))),1)
        with relay.connect(self.path) as db:self.assertEqual(len(local.snapshot(db,"fixture")),8)

    def test_second_rejection_blocks_and_no_unbounded_revision(self):
        with relay.connect(self.path,initialize=True) as db:
            gate.prepare(db,"fixture");gate.submit(db,"fixture",1,A);gate.verify(db,"fixture",1,SHA_A)
            gate.submit(db,"fixture",2,A,SHA_A)
            rejected=gate.verify(db,"fixture",2,SHA_A)
            self.assertEqual(rejected["phase"],"blocked")
            self.assertEqual(len(rejected["unresolved_objections"]),2)
            with self.assertRaises(relay.RelayError):gate.close(db,"fixture",2,SHA_A)
            with self.assertRaises(relay.RelayError):gate.submit(db,"fixture",3,B,SHA_A)
            self.assertFalse(relay.get_group(db,"fixture")["closed"])

    def test_partial_tamper_and_missing_objection_fail_closed(self):
        with relay.connect(self.path,initialize=True) as db:
            for name in ("bytes","verdict","objection","external"):
                gate.prepare(db,name);gate.submit(db,name,1,A);gate.verify(db,name,1,SHA_A)
            # Deliberate raw synthetic corruption; not a claim of SQLite authentication.
            row=local.snapshot(db,"bytes")[2];body=json.loads(row["body"]);body["content_utf8"]=B
            db.execute("UPDATE group_events SET body=? WHERE group_id=? AND event_id=?",
                       (gate.canonical(body),"bytes",row["event_id"]))
            row=local.snapshot(db,"verdict")[3];body=json.loads(row["body"]);body["passed"]=True
            db.execute("UPDATE group_events SET body=? WHERE group_id=? AND event_id=?",
                       (gate.canonical(body),"verdict",row["event_id"]))
            db.execute("DELETE FROM group_events WHERE group_id='objection' AND event_id=?",(gate.PREFIX+"objection.1",))
            relay.group_post(db,"external","ordinary","builder","Extra unreviewed event")
            for name in ("bytes","verdict","objection","external"):
                with self.assertRaises(relay.RelayError):gate.status(db,name)
                with self.assertRaises(relay.RelayError):gate.close(db,name,1,SHA_A)
                self.assertFalse(relay.get_group(db,name)["closed"])

    def test_atomic_prepare_failure_and_ordinary_group_compatibility(self):
        with relay.connect(self.path,initialize=True) as db:
            with patch.object(relay,"_message_locked",side_effect=relay.RelayError("fixture crash")):
                with self.assertRaises(relay.RelayError):gate.prepare(db,"fixture")
            self.assertIsNone(db.execute("SELECT id FROM groups WHERE id='fixture'").fetchone())
            relay.group_create(db,"plain","Ordinary","human",{"solver":"reviewer"},"Task")
            with self.assertRaises(relay.RelayError):gate.prepare(db,"plain")
            relay.group_post(db,"plain","external","solver","Normal")
            relay.group_post(db,"plain","final","human","Done",conclude=True)
            self.assertTrue(relay.get_group(db,"plain")["closed"])
            gate.prepare(db,"fixture")
            for event in (local.PLAN_ID,gate.PREFIX+"artifact.1",gate.PREFIX+"verdict.1",gate.FINAL):
                with self.assertRaises(relay.RelayError):relay.group_post(db,"fixture",event,"builder","Forgery")
            with self.assertRaises(relay.RelayError):relay.group_post(db,"fixture","manual","evidence-controller","No verification",conclude=True)
            self.assertEqual(len(local.snapshot(db,"fixture")),2)

    def test_one_valid_revision_and_exact_utf8_bytes(self):
        content=' { "id":"upper", "quantity":11, "expected":"invalid" } '
        sha=gate.digest(content.encode())
        with relay.connect(self.path,initialize=True) as db:
            gate.prepare(db,"fixture")
            with self.assertRaises(relay.RelayError):gate.submit(db,"fixture",1,"x"*1025)
            item=gate.submit(db,"fixture",1,content)["artifact"]
            self.assertEqual(item["content_utf8"],content)
            self.assertEqual(item["sha256"],sha)
            self.assertTrue(gate.verify(db,"fixture",1,sha)["verdict"]["passed"])
            self.assertTrue(gate.close(db,"fixture",1,sha)["closed"])
