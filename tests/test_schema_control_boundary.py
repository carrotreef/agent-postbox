"""Schema generation and historical controller-event compatibility."""
from contextlib import closing
import http.client
import threading
from urllib.parse import urlencode
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import agent_relay as relay
import postbox_ui as ui

ROOT=Path(__file__).resolve().parents[1]


class SchemaControlBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"synthetic.sqlite3"

    def seed_legacy(self,version=2,poison=False):
        with relay.connect(self.path,initialize=True) as db:
            relay.group_create(db,"plain","Plain","human",{"solver":"planner"},"Original task")
            relay.send(db,relay.make_envelope("fixture","human","solver","Original assignment"))
            claim=relay.claim(db,"solver","worker",300)
            relay.finish(db,claim["id"],claim["token"],"done","Original result")
            for name in relay.GROUP_WRITE_GUARDS:db.execute(f"DROP TRIGGER {name}")
            if version==1:db.execute("DROP TABLE completion_receipts")
            db.execute(f"PRAGMA user_version={version}")
            if poison:
                # Historical v2 generic participant events: preserve bytes, never
                # treat nonmoderator text as a trusted controller plan.
                for event in ("workflow-plan-v1","local-plan-v1","handoff-plan-v1"):
                    db.execute("INSERT INTO group_events(group_id,event_id,author,kind,body,created_at) VALUES(?,?,?,?,?,?)",
                               ("plain",event,"solver","message","Ordinary historical text",1.0))
        return claim

    def cli(self,*args):
        return subprocess.run([sys.executable,str(ROOT/"agent_relay.py"),"--db",str(self.path),*args],
                              capture_output=True,timeout=10)

    def test_reserved_controller_ids_actual_cli(self):
        with relay.connect(self.path,initialize=True) as db:
            relay.group_create(db,"plain","Plain","human",{"solver":"planner"},"Task")
        ids=("workflow-plan-v1","workflow-final-v1","workflow-react-start-v1","wf-status.x.done",
             "wf-react.solver","local-plan-v1","local-attempt.r1.solver.1","local-turn.r1.solver",
             "local-error.r1.solver.1","local-question.r1.solver.1.token","local-reply.r1.solver.1.token",
             "handoff-plan-v1","handoff-reserve.solver","handoff-post.solver.fake",
             "handoff-accepted.solver","handoff-selection.1","handoff-error.solver","handoff-conclusion")
        for event in ids:
            for cmd,author in (("group-post","solver"),("group-conclude","human")):
                self.assertEqual(self.cli(cmd,"plain","--from",author,"--id",event,"--body","Ordinary").returncode,2)
        for event in ("external","handoff-note","workflow-note","local-note","r1.solver"):
            self.assertEqual(self.cli("group-post","plain","--from","solver","--id",event,"--body","Ordinary").returncode,0)
        self.assertEqual(self.cli("group-conclude","plain","--from","human","--id","final","--body","Done").returncode,0)

    def test_legacy_poison_recovered_without_rewriting_and_ambiguous_owner_stops(self):
        self.seed_legacy(poison=True)
        with ui.readonly(self.path) as db:
            before=relay.group_view(db,"plain")["events"]
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],2)
        with relay.connect(self.path) as db:
            self.assertEqual(relay.group_view(db,"plain")["events"],before)
            # Same local UI write admission used by the HTTP handler.
            ui.require_manual_ui_group(db,"plain")
            relay.group_post(db,"plain","next","solver","Normal input")
            relay.group_post(db,"plain","final","human","Done",conclude=True)
        with relay.connect(self.path) as db:
            self.assertTrue(relay.get_group(db,"plain")["closed"])
            self.assertEqual(relay.group_view(db,"plain")["events"][:len(before)],before)
            relay.group_create(db,"ambiguous","Plain","human",{"solver":"planner"},"Task")
            relay._controller_post(db,"ambiguous","workflow-plan-v1","human","Historical ambiguous plan")
            with self.assertRaises(relay.RelayError):
                relay.group_post(db,"ambiguous","final","human","Done",conclude=True)

    def test_old_connection_write_and_snapshot_refused_and_backup_unchanged(self):
        claim=self.seed_legacy()
        backup=self.path.with_name("preupgrade.sqlite3")
        with closing(sqlite3.connect(self.path)) as old, closing(sqlite3.connect(backup)) as saved:
            old.backup(saved)
            self.assertEqual(old.execute("PRAGMA user_version").fetchone()[0],2)
            old.execute("BEGIN")
            self.assertEqual(old.execute("SELECT closed FROM groups WHERE id='plain'").fetchone()[0],0)
            with relay.connect(self.path) as new:
                self.assertEqual(new.execute("PRAGMA user_version").fetchone()[0],3)
                self.assertFalse(relay.finish(new,claim["id"],claim["token"],"done","Original result")["created"])
            with self.assertRaises(sqlite3.Error):
                old.execute("UPDATE groups SET closed=1 WHERE id='plain'")
            old.rollback()
            # After release of the old snapshot, its connection lacks the v3
            # group-write capability. Both SQL forms cannot mutate group state.
            with self.assertRaisesRegex(sqlite3.OperationalError,"postbox_group_schema_v3"):
                old.execute("UPDATE groups SET closed=1 WHERE id='plain'")
            old.rollback()
            with self.assertRaisesRegex(sqlite3.OperationalError,"postbox_group_schema_v3"):
                old.execute("INSERT INTO group_events(group_id,event_id,author,kind,body,created_at) VALUES('plain','fake','human','conclusion','No work',1)")
            old.rollback()
            self.assertEqual(saved.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertEqual(saved.execute("SELECT result FROM messages").fetchone()[0],"Original result")
            self.assertEqual(saved.execute("SELECT closed FROM groups").fetchone()[0],0)
        with relay.connect(self.path) as new:
            self.assertFalse(relay.get_group(new,"plain")["closed"])
            self.assertEqual(len(relay.group_view(new,"plain")["events"]),1)
            relay.group_post(new,"plain","final","human","Done",conclude=True)

    def test_v2_invalid_schema_rolls_back_migration(self):
        self.seed_legacy()
        with closing(sqlite3.connect(self.path)) as raw:
            raw.execute("DROP TABLE completion_receipts");raw.commit()
        with self.assertRaises(sqlite3.Error):
            with relay.connect(self.path):pass
        with closing(sqlite3.connect(self.path)) as raw:
            self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertIsNone(raw.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchone())
            self.assertEqual(raw.execute("SELECT result FROM messages").fetchone()[0],"Original result")

    def test_legacy_v2_local_final_validator_read_only(self):
        import local_offline as local
        with relay.connect(self.path,initialize=True) as db:
            settings={"model_sha256":"a"*64,"device":"cpu","output_tokens":80,"timeout_seconds":10}
            local.run_discussion(db,"review","Fixture","One task",settings,
                lambda prompt,author:'{"id":"negative","amount":-1,"expected":"invalid"}' if author=="moderator" else "Synthetic review")
            for name in relay.GROUP_WRITE_GUARDS:db.execute(f"DROP TRIGGER {name}")
            db.execute("PRAGMA user_version=2")
        result=subprocess.run([sys.executable,str(ROOT/"local_offline.py"),"validate","--db",str(self.path),
            "--group","review","--checker","synthetic-negative-amount"],capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        with ui.readonly(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],2)

    def test_legacy_local_plan_text_real_chat_forms_and_controller_boundaries(self):
        import local_offline as local
        self.seed_legacy()
        text="Historical plain message <script>not executable</script>"
        with closing(sqlite3.connect(self.path)) as raw:
            raw.execute("INSERT INTO group_events(group_id,event_id,author,kind,body,created_at) VALUES(?,?,?,?,?,?)",
                        ("plain","local-plan-v1","solver","message",text,1.0))
            raw.commit()

        def start(writable):
            server=ui.LocalServer(self.path,port=0,writable=writable)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def stop():
                server.shutdown();server.server_close();thread.join(5)
            self.addCleanup(stop)
            return server

        def request(server,endpoint,form=None):
            c=http.client.HTTPConnection(*server.server_address,timeout=5)
            try:
                if form is None:c.request("GET",endpoint)
                else:
                    body=urlencode({"csrf":server.csrf,**form})
                    c.request("POST",endpoint,body,{"Origin":server.origin,"Content-Type":"application/x-www-form-urlencoded"})
                r=c.getresponse();return r.status,r.read().decode("utf8")
            finally:c.close()

        readonly=start(False)
        route="/?view=chat&group=plain&lang=en"
        status,page=request(readonly,route)
        self.assertEqual(status,200)
        self.assertIn("Historical plain message",page)
        self.assertNotIn("<script>not executable</script>",page)
        self.assertNotIn('action="/post"',page)
        self.assertNotIn('action="/conclude"',page)
        with ui.readonly(self.path) as observer:
            self.assertEqual(observer.execute("PRAGMA user_version").fetchone()[0],2)
            before=relay.group_view(observer,"plain")["events"]
        with relay.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],3)
            self.assertEqual(relay.group_view(db,"plain")["events"],before)
            settings={"model_sha256":"a"*64,"device":"cpu","output_tokens":80,"timeout_seconds":10}
            local.run_discussion(db,"managed","Fixture","One task",settings,
                                 lambda *a:"@user: Which case?",human_questions=True)
            relay.group_create(db,"ambiguous","Fixture","human",{"solver":"planner"},"Task")
            relay._controller_post(db,"ambiguous","local-plan-v1","human","Historical ambiguous marker")

        writable=start(True)
        status,page=request(writable,route)
        self.assertEqual(status,200)
        self.assertIn("Historical plain message",page)
        self.assertNotIn("<script>not executable</script>",page)
        self.assertIn('action="/post"',page)
        self.assertIn('action="/conclude"',page)
        post={"group":"plain","author":"solver","event_id":"next","body":"Reviewed text","confirm":"reviewed"}
        close={"group":"plain","event_id":"final","body":"Reviewed conclusion","confirm":"close"}
        self.assertEqual(request(writable,"/post",post)[0],303)
        self.assertEqual(request(writable,"/conclude",close)[0],303)
        status,page=request(writable,route)
        self.assertEqual(status,200)
        self.assertIn("Reviewed conclusion",page)
        self.assertNotIn('action="/post"',page)
        self.assertNotIn('action="/conclude"',page)
        for group in ("managed","ambiguous"):
            status,page=request(writable,f"/?view=chat&group={group}&lang=en")
            self.assertEqual(status,200)
            self.assertNotIn('action="/post"',page)
            self.assertNotIn('action="/conclude"',page)
            if group=="managed":self.assertIn('action="/human-reply"',page)
            self.assertEqual(request(writable,"/post",{**post,"group":group})[0],409)
            self.assertEqual(request(writable,"/conclude",{**close,"group":group})[0],409)
        with relay.connect(self.path) as db:
            view=relay.group_view(db,"plain")
            self.assertEqual(view["events"][:len(before)],before)
            self.assertTrue(view["group"]["closed"])
            for group in ("managed","ambiguous"):
                self.assertFalse(relay.get_group(db,group)["closed"])
