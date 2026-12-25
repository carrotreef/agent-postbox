"""Regression for managed-group conclusion ownership and durable finalization."""
import tempfile
import unittest
import subprocess
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor
import threading
import http.client
from urllib.parse import urlencode

import agent_relay as relay
import handoff
import local_offline as local
import postbox_ui as ui
import workflow

ROOT=Path(__file__).resolve().parents[1]

class ManagedConclusionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"fixture.sqlite3"
        self.config={"version":1,"timeout_seconds":10,"catalog":{"dsh":{"fixture-model":"Fixture"}},
            "roles":{r:{"provider":"dsh","model":"fixture-model"} for r in handoff.ROLES},"adapter_sha256":{"dsh":"a"*64}}
        with relay.connect(self.path,initialize=True) as db:
            handoff.prepare(db,"fixture","Synthetic","One synthetic task",self.config)

    def cli(self,action,group,author,event_id,body):
        return subprocess.run([sys.executable,str(ROOT/"agent_relay.py"),"--db",str(self.path),action,group,
                               "--from",author,"--id",event_id,"--body",body],capture_output=True,timeout=10)

    def test_actual_cli_and_web_cannot_close_prepared_handoff(self):
        before=self.cli("group-conclude","fixture","controller","manual-close","No role ran")
        self.assertEqual(before.returncode,2)
        server=ui.LocalServer(self.path,port=0,writable=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            c=http.client.HTTPConnection(*server.server_address,timeout=5)
            try:
                form={"csrf":server.csrf,"group":"fixture","event_id":"manual-close","body":"No role ran","confirm":"close"}
                c.request("POST","/conclude",urlencode(form),{"Origin":server.origin,"Content-Type":"application/x-www-form-urlencoded"})
                response=c.getresponse();self.assertEqual(response.status,409);response.read()
            finally: c.close()
        finally: server.shutdown();server.server_close();thread.join(5)
        with relay.connect(self.path) as db:
            self.assertFalse(relay.get_group(db,"fixture")["closed"])
            self.assertEqual(len(local.snapshot(db,"fixture")),2)

    def test_reserved_handoff_events_not_forged_via_generic_cli(self):
        for event in (handoff.PLAN,"handoff-reserve.solver","handoff-post.solver.fake","handoff-accepted.solver","handoff-conclusion"):
            self.assertEqual(self.cli("group-post","fixture","controller",event,"fabricated").returncode,2)
        with relay.connect(self.path) as db:
            self.assertEqual(len(local.snapshot(db,"fixture")),2)

    def prefix(self,group="fixture",order=None,skip_accept=False):
        with relay.connect(self.path) as db:
            rows=local.snapshot(db,group)
            for role in (order or handoff.ROLES):
                turn="handoff-turn."+role+"."+"a"*32
                rows=local.append_checked(db,group,rows,"handoff-reserve."+role,"controller","message",
                      local.canonical({"role":role,"turn_id":turn,**self.config["roles"][role]}))
                handoff.scoped_post(db,group,role,turn,role+" contribution")
                rows=local.snapshot(db,group)
                if skip_accept and role=="synthesizer": break
                rows=local.append_checked(db,group,rows,"handoff-accepted."+role,"controller","message",
                                         f"{role}: verified one scoped contribution.")
            return rows

    def test_ordered_finalization_and_concurrent_exact_replay(self):
        rows=self.prefix()
        with relay.connect(self.path) as db:
            with self.assertRaises(relay.RelayError):
                handoff.finalize(db,"fixture",rows,"unverified replacement")
            self.assertFalse(relay.get_group(db,"fixture")["closed"])
        def finish(_):
            with relay.connect(self.path) as db:
                return handoff.finalize(db,"fixture",rows,"synthesizer contribution")["created"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(finish,range(2)))
        self.assertCountEqual(outcomes,[True,False])
        with relay.connect(self.path) as db:
            actual=local.snapshot(db,"fixture")
            self.assertTrue(relay.get_group(db,"fixture")["closed"])
            self.assertEqual(len(actual),len(rows)+1)
            self.assertEqual(actual[-1]["body"],"synthesizer contribution")
            self.assertEqual(actual[-1]["event_id"],"handoff-conclusion")
            with self.assertRaises(relay.RelayError):
                handoff.finalize(db,"fixture",rows,"different conclusion")
            self.assertEqual(actual,local.snapshot(db,"fixture"))

    def test_wrong_order_missing_acceptance_stale_prefix_reject(self):
        with relay.connect(self.path) as db:
            handoff.prepare(db,"order","Order","Synthetic",self.config)
            handoff.prepare(db,"missing","Missing","Synthetic",self.config)
        bad=self.prefix("order",order=("critic","solver","synthesizer"))
        missing=self.prefix("missing",skip_accept=True)
        for group,rows in (("order",bad),("missing",missing)):
            with relay.connect(self.path) as db:
                with self.assertRaises(relay.RelayError):
                    handoff.finalize(db,group,rows,"synthesizer contribution")
                self.assertFalse(relay.get_group(db,group)["closed"])
        rows=self.prefix()
        with relay.connect(self.path) as db:
            relay.group_post(db,"fixture","external","solver","unrelated text")
            with self.assertRaises(relay.RelayError):
                handoff.finalize(db,"fixture",rows,"synthesizer contribution")
            self.assertFalse(relay.get_group(db,"fixture")["closed"])

    def test_manual_closure_race_and_unmanaged_compatibility(self):
        rows=self.prefix()
        barrier=threading.Barrier(2)
        def legitimate():
            barrier.wait(5)
            with relay.connect(self.path) as db:
                return handoff.finalize(db,"fixture",rows,"synthesizer contribution")["created"]
        def manual():
            barrier.wait(5)
            return self.cli("group-conclude","fixture","controller","manual-close","No role ran").returncode
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(legitimate); b=pool.submit(manual)
            self.assertTrue(a.result()); self.assertEqual(b.result(),2)
        with relay.connect(self.path) as db:
            self.assertEqual(local.snapshot(db,"fixture")[-1]["event_id"],"handoff-conclusion")
            relay.group_create(db,"plain","Plain","human",{"solver":"planner"},"Manual")
        # Ordinary user event IDs outside the controller's reserved patterns
        # are still usable, even if their prefix happens to describe handoff.
        self.assertEqual(self.cli("group-post","plain","solver","handoff-note","Ordinary text").returncode,0)
        for created in (True,False):
            result=self.cli("group-conclude","plain","human","summary","Done")
            self.assertEqual(result.returncode,0)
            import json
            self.assertEqual(json.loads(result.stdout)["created"],created)

    def test_other_managed_groups_require_controller_route(self):
        settings={"model_sha256":"a"*64,"device":"cpu","output_tokens":80,"timeout_seconds":10}
        with relay.connect(self.path) as db:
            local.run_discussion(db,"local","Local","Fixture",settings,lambda *a:"@user: Which case?",human_questions=True)
            relay.group_create(db,"workflow","Workflow","human",{"solver":"planner","critic":"reviewer"},"Synthetic")
            relay.group_post(db,"workflow","solver","solver","Proposal")
            relay.group_post(db,"workflow","critic","critic","Review")
            import json
            raw=json.dumps({"version":1,"conclusion":"Plan","tasks":[
                {"key":"one","recipient":"solver","description":"One","acceptance":"Done"},
                {"key":"two","recipient":"critic","description":"Two","acceptance":"Done"}]}).encode()
            planned=workflow.import_plan(db,"workflow",raw,["solver","critic"])
            workflow.import_plan(db,"workflow",raw,["solver","critic"],confirm=True,review_hash=planned["review_hash"])
        self.assertEqual(self.cli("group-conclude","local","moderator","manual","No").returncode,2)
        self.assertEqual(self.cli("group-conclude","workflow","human","manual","No").returncode,2)
        with relay.connect(self.path) as db:
            self.assertFalse(relay.get_group(db,"local")["closed"])
            self.assertFalse(relay.get_group(db,"workflow")["closed"])

if __name__=="__main__": unittest.main()
