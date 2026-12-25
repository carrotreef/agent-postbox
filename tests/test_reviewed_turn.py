"""Ordinary reviewed-turn proof and durable receipt regression tests."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import agent_relay as relay


class ReviewedTurnTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"fixture.sqlite3"
        with relay.connect(self.path,initialize=True) as db:
            for group in ("alpha","beta"):
                relay.group_create(db,group,"Synthetic task","human",{"solver":"planner","critic":"reviewer"},"Kickoff")

    def read(self,group="alpha",role="solver",limit=100):
        with relay.connect(self.path) as db:
            return relay.group_read_reviewed(db,group,role,limit=limit)

    def post(self,event,body,proof,group="alpha",role="solver"):
        with relay.connect(self.path) as db:return relay.group_compare_and_post(db,group,event,role,body,proof)

    def error(self,code,fn,*args,**kwargs):
        with self.assertRaises(relay.ReviewedTurnError) as exc:fn(*args,**kwargs)
        self.assertEqual(exc.exception.code,code)
        self.assertNotIn("private-fixture",str(exc.exception))

    def counts(self,group="alpha"):
        with relay.connect(self.path) as db:
            events=db.execute("SELECT count(*) FROM group_events WHERE group_id=?",(group,)).fetchone()[0]
            table=db.execute("SELECT 1 FROM sqlite_master WHERE name='reviewed_group_receipts'").fetchone() is not None
            receipts=db.execute("SELECT count(*) FROM reviewed_group_receipts WHERE group_id=?",(group,)).fetchone()[0] if table else 0
            return events,receipts,table

    def test_contract_and_cross_group_isolation(self):
        initial=self.read()
        self.assertEqual(set(initial),{"context","read_proof","earlier_messages_omitted"})
        proof=initial["read_proof"]
        self.assertEqual(set(proof),{"version","group","participant","last_seq","digest"})
        self.assertEqual(initial["context"],{"topic":"Synthetic task","members":{"critic":"reviewer","human":"moderator","solver":"planner"},
                       "participant":"solver","role":"planner","events":[{"seq":proof["last_seq"],"author":"human","kind":"kickoff","body":"Kickoff"}],
                       "earlier_messages_omitted":False})
        self.assertEqual(initial["earlier_messages_omitted"],0)
        self.assertEqual(proof["version"],1);self.assertRegex(proof["digest"],r"^[0-9a-f]{64}$")
        self.assertNotEqual(proof["digest"],self.read(role="critic")["read_proof"]["digest"])
        self.assertNotEqual(proof["digest"],self.read(group="beta")["read_proof"]["digest"])
        with relay.connect(self.path) as db:relay.group_post(db,"beta","ordinary","critic","Other group")
        self.assertEqual(self.read()["read_proof"],proof)
        result=self.post("review","Reviewed exact text",proof)
        self.assertEqual(set(result),{"created","event","read_proof","receipt_id"})
        self.assertTrue(result["created"]);self.assertEqual(result["read_proof"],proof)
        self.assertEqual(result["event"]["event_id"],"review")
        self.assertRegex(result["receipt_id"],r"^[0-9a-f]{64}$")
        self.assertEqual(self.counts(),(2,1,True))

    def test_ack_lost_exact_retry_after_new_event_and_closure(self):
        proof=self.read()["read_proof"]
        sent=self.post("review","Reviewed exact text",proof)
        with relay.connect(self.path) as db:
            relay.group_post(db,"alpha","external","critic","New information")
            fresh=relay.group_read_reviewed(db,"alpha","solver")["read_proof"]
            relay.group_post(db,"alpha","final","human","Closed",conclude=True)
        retry=self.post("review","Reviewed exact text",proof)
        self.assertEqual(retry,{**sent,"created":False})
        self.error("CONFLICT",self.post,"review","Different private-fixture text",proof)
        self.error("CONFLICT",self.post,"review","Reviewed exact text",fresh)
        self.error("STALE",self.post,"after","Late",fresh)
        self.error("INVALID_PROOF",self.read)
        self.assertEqual(self.counts(),(4,1,True))

    def test_stale_and_ordinary_collision_create_no_receipt_table(self):
        proof=self.read()["read_proof"]
        with relay.connect(self.path) as db:relay.group_post(db,"alpha","ordinary","solver","Same text")
        self.error("STALE",self.post,"new","Late private-fixture",proof)
        fresh=self.read()["read_proof"]
        self.error("CONFLICT",self.post,"ordinary","Same text",fresh)
        self.assertEqual(self.counts(),(2,0,False))
        ok=self.post("new","New reviewed",fresh)
        self.assertTrue(ok["created"])

    def test_invalid_cross_group_role_shape_and_reserved_ids(self):
        proof=self.read()["read_proof"]
        for bad in (None,[],dict(proof,version=True),dict(proof,last_seq=True),dict(proof,last_seq=0),
                    dict(proof,digest="x"*64),dict(proof,digest=proof["digest"].upper()),
                    dict(proof,extra="private-fixture"),dict(proof,group="beta"),dict(proof,participant="critic")):
            self.error("INVALID_PROOF",self.post,"candidate","private-fixture",bad)
        self.error("INVALID_PROOF",self.post,"candidate","Body",proof,group="beta")
        self.error("INVALID_PROOF",self.post,"candidate","Body",proof,role="critic")
        for event_id,body in (("local-plan-v1","Body"),("workflow-final-v1","Body"),("handoff-post.solver.x","Body"),("space id","Body"),("blank"," ")):
            self.error("INVALID_PROOF",self.post,event_id,body,proof)
        for limit in (True,0,101):
            self.error("INVALID_PROOF",self.read,limit=limit)
        self.error("INVALID_PROOF",self.read,role="stranger")
        self.assertEqual(self.counts(),(1,0,False));self.assertEqual(self.counts("beta"),(1,0,False))

    def test_truncated_context_hashes_hidden_full_history(self):
        with relay.connect(self.path) as db:
            for i in range(5):relay.group_post(db,"alpha",f"event-{i}","critic","x"*16380+str(i))
        one=self.read(limit=1);many=self.read(limit=100)
        self.assertEqual(one["read_proof"],many["read_proof"])
        self.assertEqual(one["earlier_messages_omitted"],4)
        self.assertEqual(many["earlier_messages_omitted"],2)
        self.assertEqual(len(many["context"]["events"]),4)
        self.assertTrue(many["context"]["earlier_messages_omitted"])
        self.assertLessEqual(sum(len(e["body"].encode()) for e in many["context"]["events"]),48*1024)
        # Mutate an invisible historical fixture row without changing last_seq.
        with relay.connect(self.path) as db:
            db.execute("UPDATE group_events SET body='changed hidden text' WHERE group_id='alpha' AND event_id='event-0'")
        now=self.read(limit=1)
        self.assertEqual(one["context"],now["context"])
        self.assertEqual(one["read_proof"]["last_seq"],now["read_proof"]["last_seq"])
        self.assertNotEqual(one["read_proof"]["digest"],now["read_proof"]["digest"])
        self.error("STALE",self.post,"new","Reviewed",one["read_proof"])
        self.assertEqual(self.counts(),(6,0,False))

    def test_read_metadata_and_events_share_snapshot_during_writer(self):
        start=threading.Event();done=threading.Event()
        before=self.read()["read_proof"]
        original=relay._reviewed_snapshot
        def snapshot(db,g,participant,limit=None):
            start.set()
            self.assertTrue(done.wait(5))
            return original(db,g,participant,limit)
        def writer():
            self.assertTrue(start.wait(5))
            try:
                with relay.connect(self.path) as db:relay.group_post(db,"alpha","raced","critic","Fresh")
            finally:done.set()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(writer)
            with patch.object(relay,"_reviewed_snapshot",side_effect=snapshot):
                observed=self.read()
            future.result()
        self.assertEqual(observed["read_proof"],before)
        self.assertEqual(len(observed["context"]["events"]),1)
        self.error("STALE",self.post,"later","Reviewed",before)
        self.assertEqual(self.counts(),(2,0,False))

    def test_concurrent_distinct_ids_only_one_and_ack_duplicate_only_one(self):
        proof=self.read()["read_proof"];barrier=threading.Barrier(2)
        def attempt(event,body,proof):
            with relay.connect(self.path) as db:
                barrier.wait(5)
                try:return relay.group_compare_and_post(db,"alpha",event,"solver",body,proof)["created"]
                except relay.ReviewedTurnError as exc:return exc.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(attempt,"one","Reviewed A",proof);b=pool.submit(attempt,"two","Reviewed B",proof)
            self.assertCountEqual([a.result(),b.result()],[True,"STALE"])
        self.assertEqual(self.counts(),(2,1,True))
        proof=self.read()["read_proof"];barrier=threading.Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(attempt,"same","Identical",proof);b=pool.submit(attempt,"same","Identical",proof)
            self.assertCountEqual([a.result(),b.result()],[True,False])
        self.assertEqual(self.counts(),(3,2,True))
        proof=self.read()["read_proof"];barrier=threading.Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(attempt,"conflict","A",proof);b=pool.submit(attempt,"conflict","B",proof)
            self.assertCountEqual([a.result(),b.result()],[True,"CONFLICT"])
        self.assertEqual(self.counts(),(4,3,True))

    def test_receipt_insert_failure_rolls_back_event_and_table(self):
        proof=self.read()["read_proof"]
        original=relay._reviewed_store_receipt
        def fail_after_write(*args):
            original(*args)
            raise sqlite3.OperationalError("synthetic receipt failure")
        with patch.object(relay,"_reviewed_store_receipt",side_effect=fail_after_write):
            with self.assertRaises(sqlite3.OperationalError):self.post("candidate","Reviewed",proof)
        self.assertEqual(self.counts(),(1,0,False))
        created=self.post("candidate","Reviewed",proof)
        self.assertTrue(created["created"])
        self.assertEqual(self.counts(),(2,1,True))

    def test_managed_group_routes_do_not_mix_and_legacy_text_is_ordinary(self):
        import evidence_gate
        with relay.connect(self.path) as db:
            evidence_gate.prepare(db,"evidence")
            self.error("INVALID_PROOF",relay.group_read_reviewed,db,"evidence","builder")
            # Normal group transitions into a managed workflow marker after an
            # ordinary read; the reviewed route may not be used thereafter.
            p=relay.group_read_reviewed(db,"alpha","solver")["read_proof"]
            relay._controller_post(db,"alpha","workflow-plan-v1","human","Synthetic plan marker")
            self.error("INVALID_PROOF",relay.group_read_reviewed,db,"alpha","solver")
            self.error("INVALID_PROOF",relay.group_compare_and_post,db,"alpha","new","solver","Reviewed",p)
            # Historical participant plan-like text is not a managed marker.
            db.execute("INSERT INTO group_events(group_id,event_id,author,kind,body,created_at) VALUES(?,?,?,?,?,?)",
                       ("beta","local-plan-v1","solver","message","Historical ordinary text",1))
            p=relay.group_read_reviewed(db,"beta","solver")["read_proof"]
            self.assertTrue(relay.group_compare_and_post(db,"beta","ordinary","solver","Reviewed",p)["created"])
        self.assertEqual(self.counts(),(2,0,True))

    def test_malformed_existing_receipt_does_not_retry(self):
        p=self.read()["read_proof"]
        self.post("review","Body",p)
        with relay.connect(self.path) as db:
            db.execute("UPDATE reviewed_group_receipts SET receipt_id=? WHERE group_id='alpha' AND event_id='review'",("0"*64,))
        self.error("CONFLICT",self.post,"review","Body",p)
        self.assertEqual(self.counts(),(2,1,True))
