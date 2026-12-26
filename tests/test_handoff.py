import asyncio
import importlib.util
import hashlib
import http.client
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlencode

import agent_relay as relay
import handoff
import postbox_ui as ui
from postbox_mcp import Bridge

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=r"""
import json,sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / "source"))
context="a"*64
if sys.argv[1]=="status":
    print(json.dumps({"version":1,"status":"ready","authenticated":True,"allowance_only":True,"billing_disabled":True,"context":context,"warnings":[]}))
elif sys.argv[1]=="turn":
    from postbox_mcp import Bridge
    request=json.load(sys.stdin)
    args=request["mcp"]["args"]
    get=lambda name:args[args.index(name)+1]
    bridge=Bridge(Path(get("--db")),get("--group"),get("--participant"),writable=True,handoff_turn=get("--handoff-turn"))
    data=bridge.read_group()["context"]
    assert "Hidden private group" not in json.dumps(data)
    role=request["participant"]
    expected={"solver":0,"critic":1,"synthesizer":2}[role]
    assert len(data["events"])==expected+1
    assert data["events"][0]["body"]=="Synthetic task"
    if role=="critic": assert data["events"][1]["body"]=="Solver: evidence."
    if role=="synthesizer": assert data["events"][2]["body"]=="Critic: correction."
    text={"solver":"Solver: evidence.","critic":"Critic: correction.","synthesizer":"Final: corrected evidence."}[role]
    assert bridge.post_message(request["turn_id"],text)["created"]
    assert not bridge.post_message(request["turn_id"],text)["created"]
    print(json.dumps({"version":1,"status":"completed","context":context,"warnings":[]}))
"""

class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"mail.sqlite3"
        self.config={"version":1,"timeout_seconds":10,
         "catalog":{"dsh":{"fixture-flash":"Fixture Flash"},"antigravity":{"fixture-helium":"Fixture Helium"},"codex":{"fixture-low":"Fixture Low","fixture-high":"Fixture High"}},
         "roles":{"solver":{"provider":"dsh","model":"fixture-flash"},"critic":{"provider":"antigravity","model":"fixture-helium"},"synthesizer":{"provider":"codex","model":"fixture-low"}},
         "adapter_sha256":{provider:"a"*64 for provider in ("dsh","antigravity","codex")}}
        with relay.connect(self.path,initialize=True) as db:
            relay.group_create(db,"hidden","Hidden private group","human",{"critic":"reviewer"},"Private")

    def prepare(self, group="task"):
        with relay.connect(self.path) as db:
            handoff.prepare(db,group,"Synthetic", "Synthetic task", self.config)

    def cli(self,*args):
        return subprocess.run([sys.executable,str(ROOT/"handoff.py"),*map(str,args)],capture_output=True,timeout=80)

    def test_real_cli_subprocess_chain(self):
        # The fixture never contacts a provider. It uses the actual scoped Bridge
        # and verifies each role receives the previous contributions.
        import shutil
        adapter=Path(self.temp.name)/"adapters"; adapter.mkdir()
        source=adapter/"source"; source.mkdir()
        for file in ("postbox_mcp.py","handoff.py","agent_relay.py","postbox_ui.py","local_offline.py","roundtable.py","evidence_gate.py"):
            shutil.copy(ROOT/file,source/file)
        for provider in self.config["catalog"]:
            p=adapter/(provider+".py"); p.write_text(FIXTURE,encoding="utf8")
            self.config["adapter_sha256"][provider]=hashlib.sha256(p.read_bytes()).hexdigest()
        config=Path(self.temp.name)/"config.json"; config.write_text(json.dumps(self.config),encoding="utf8")
        preview=self.cli("preview","--config",config)
        self.assertEqual(preview.returncode,0,preview.stderr)
        self.assertEqual(json.loads(preview.stdout)["max_turns"],3)
        prepared=self.cli("prepare","--config",config,"--db",self.path,"--group","task","--topic","Synthetic","--body","Synthetic task")
        self.assertEqual(prepared.returncode,0,prepared.stderr)
        self.assertEqual(self.cli("run","--db",self.path,"--group","task","--adapter-dir",adapter).returncode,2)
        run=self.cli("run","--db",self.path,"--group","task","--adapter-dir",adapter,"--allow-provider-calls")
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout)["verified_contributions"],3)
        self.assertEqual(self.cli("run","--db",self.path,"--group","task","--adapter-dir",adapter,"--allow-provider-calls").returncode,2)
        with relay.connect(self.path) as db:
            rows=handoff.local.snapshot(db,"task")
            self.assertEqual([r["author"] for r in rows if r["event_id"].startswith("handoff-post.")],list(handoff.ROLES))
            self.assertEqual(rows[-1]["body"],"Final: corrected evidence.")
            self.assertEqual(len([r for r in rows if r["event_id"].startswith("handoff-accepted.")]),3)

    def test_missing_duplicate_wrong_or_failed_post_stops(self):
        for mode in ("none","duplicate","wrong","failed"):
            with self.subTest(mode=mode):
                self.prepare("task-"+mode); calls=[]
                def runner(directory,config,choice,request):
                    calls.append(request["participant"])
                    if mode=="none": return
                    if mode in ("duplicate","wrong"):
                        # Simulate unauthorized direct DB writer: supervisor rejects
                        # wrong event or extra contribution, even if adapter succeeds.
                        with relay.connect(self.path) as db:
                            if mode=="wrong":
                                relay.group_post(db,request["group"],"wrong","critic","Unexpected")
                            else:
                                Bridge(self.path,request["group"],"solver",writable=True,handoff_turn=request["turn_id"]).post_message(request["turn_id"],"First")
                                relay.group_post(db,request["group"],"extra","solver","Extra")
                    if mode=="failed":
                        Bridge(self.path,request["group"],"solver",writable=True,handoff_turn=request["turn_id"]).post_message(request["turn_id"],"Unconfirmed")
                        raise relay.RelayError("fake timeout; raw private diagnostic")
                with self.assertRaises(relay.RelayError):
                    handoff.run(self.path,"task-"+mode,"ignored",runner=runner)
                self.assertEqual(calls,["solver"])
                with self.assertRaises(relay.RelayError):
                    handoff.run(self.path,"task-"+mode,"ignored",runner=runner)
                self.assertEqual(calls,["solver"])
                with relay.connect(self.path) as db:
                    rows=handoff.local.snapshot(db,"task-"+mode)
                    self.assertEqual(rows[-1]["event_id"],"handoff-error.solver")
                    self.assertNotIn("raw private",rows[-1]["body"])
                    self.assertFalse(relay.get_group(db,"task-"+mode)["closed"])

    def test_missing_adapter_and_real_status_failure_timeout(self):
        ad=Path(self.temp.name)/"adapters"; ad.mkdir()
        self.prepare("missing")
        result=self.cli("run","--db",self.path,"--group","missing","--adapter-dir",ad,"--allow-provider-calls")
        self.assertEqual(result.returncode,2)
        self.assertIn(b"blocked",result.stderr)
        with relay.connect(self.path) as db:
            self.assertEqual(len(handoff.local.snapshot(db,"missing")),2)
        for name,source in (("blocked-status",'print("{}")'),("timeout","import time;time.sleep(10)")):
            for provider in self.config["catalog"]:
                file=ad/(provider+".py");file.write_text(source,encoding="utf8")
                self.config["adapter_sha256"][provider]=hashlib.sha256(file.read_bytes()).hexdigest()
            self.config["timeout_seconds"]=1
            self.prepare(name)
            result=self.cli("run","--db",self.path,"--group",name,"--adapter-dir",ad,"--allow-provider-calls")
            self.assertEqual(result.returncode,2)
            with relay.connect(self.path) as db:
                rows=handoff.local.snapshot(db,name)
                self.assertEqual(rows[-1]["event_id"],"handoff-error.solver")
                self.assertIn("timed out" if name=="timeout" else "status not confirmed",rows[-1]["body"])
                self.assertEqual(sum(r["event_id"].startswith("handoff-reserve.") for r in rows),1)

    def test_scope_wrong_id_and_stale_role(self):
        self.prepare()
        with self.assertRaises(relay.RelayError):
            Bridge(self.path,"task","solver",writable=True)
        calls=[]
        def runner(directory,config,choice,request):
            role=request["participant"]; turn=request["turn_id"]
            bridge=Bridge(self.path,"task",role,writable=True,handoff_turn=turn)
            if calls:
                with self.assertRaises(relay.RelayError):
                    calls[-1].read_group()
            with self.assertRaises(relay.RelayError):
                bridge.post_message("another-turn","Wrong")
            with self.assertRaises(relay.RelayError):
                Bridge(self.path,"task","critic" if role=="solver" else "solver",writable=True,handoff_turn=turn)
            bridge.post_message(turn,"Scoped contribution")
            calls.append(bridge)
        self.assertTrue(handoff.run(self.path,"task","ignored",runner=runner)["closed"])

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Install optional MCP extra")
    def test_actual_scoped_mcp_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        self.prepare()
        def runner(directory,config,choice,request):
            async def turn():
                spec=request["mcp"]
                async with stdio_client(StdioServerParameters(command=spec["command"],args=spec["args"])) as (r,w):
                    async with ClientSession(r,w) as session:
                        await session.initialize()
                        group=await session.call_tool("read_group",{})
                        self.assertFalse(group.isError)
                        self.assertIn("Synthetic task",str(group.content))
                        self.assertNotIn("adapter_sha256",str(group.content))
                        self.assertNotIn("Hidden private group",str(group.content))
                        wrong=await session.call_tool("post_message",{"turn_id":"wrong","message":"Wrong"})
                        self.assertTrue(wrong.isError)
                        good=await session.call_tool("post_message",{"turn_id":request["turn_id"],"message":"Scoped via MCP"})
                        self.assertFalse(good.isError)
            asyncio.run(turn())
        self.assertTrue(handoff.run(self.path,"task","ignored",runner=runner)["closed"])

    def test_web_select_and_reload_no_execution(self):
        self.prepare()
        server=ui.LocalServer(self.path,port=0,writable=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        def req(path,form=None,origin=None):
            c=http.client.HTTPConnection(*server.server_address,timeout=5)
            try:
                headers={} if form is None else {"Content-Type":"application/x-www-form-urlencoded","Origin":origin or server.origin}
                c.request("GET" if form is None else "POST",path,None if form is None else urlencode(form),headers)
                r=c.getresponse(); return r.status,r.read().decode("utf8")
            finally: c.close()
        try:
            status,page=req("/?group=task&lang=en")
            self.assertEqual(status,200); self.assertIn('action="/handoff-select"',page)
            self.assertIn("Fixture High",page)
            token=re.search(r'name="csrf" value="([^"]+)"',page).group(1)
            proof=re.search(r'name="proof" value="([^"]+)"',page).group(1)
            form={"csrf":token,"group":"task","proof":proof,"confirm":"select-reviewed","solver":"dsh:fixture-flash","critic":"antigravity:fixture-helium","synthesizer":"codex:fixture-high"}
            self.assertEqual(req("/handoff-select",form|{"synthesizer":"codex:unknown"})[0],409)
            self.assertEqual(req("/handoff-select",form|{"solver":"unknown:fixture-flash"})[0],409)
            self.assertEqual(req("/handoff-select",form|{"command":"bad"})[0],400)
            self.assertEqual(req("/handoff-select",form,origin="https://evil.example")[0],403)
            self.assertEqual(req("/handoff-select",form|{"csrf":"x"*43})[0],403)
            self.assertEqual(req("/handoff-select",form|{"confirm":"no"})[0],400)
            self.assertEqual(req("/handoff-select",form)[0],303)
            self.assertEqual(req("/handoff-select",form)[0],409)
            self.assertIn('value="codex:fixture-high" selected',req("/?group=task&lang=en")[1])
            self.assertNotIn('action="/handoff-select"',req("/?group=task&live=1")[1])
            with relay.connect(self.path) as db:
                data=handoff.selection_view(db,"task")
                self.assertEqual(data["choices"]["synthesizer"]["model"],"fixture-high")
                self.assertEqual(len(handoff.local.snapshot(db,"task")),3)
                self.assertTrue(data["editable"])
        finally:
            server.shutdown(); server.server_close(); thread.join(5)

if __name__=="__main__": unittest.main()
