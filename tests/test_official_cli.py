import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agent_relay as relay
import handoff
import local_offline as local
import official_cli as cli
import roundtable as rt

ROOT=Path(__file__).resolve().parents[1]
RPC=r"""
import json,sys,os
assert os.environ.get("RUST_LOG")=="warn"
expected=["initialize","initialized","account/read","account/rateLimits/read","model/list"]
for method in expected:
    request=json.loads(sys.stdin.readline())
    assert request["method"]==method
    if method=="initialized":
        continue
    if method=="initialize": result={"serverInfo":"fixture"}
    elif method=="account/read":
        assert request["params"]=={"refreshToken":False}
        result={"account":{"type":"chatgpt","email":"fixture@example.invalid","planType":"plus"},"requiresOpenaiAuth":True}
    elif method=="account/rateLimits/read":
        result={"rateLimits":{"planType":"plus","primary":{"usedPercent":15},"secondary":{"usedPercent":35},"credits":{"hasCredits":False,"balance":"0"},"rateLimitReachedType":None}}
    else:
        assert request["params"]["includeHidden"] is False
        result={"data":[{"id":"fixture-model","hidden":False}],"nextCursor":None}
    print(json.dumps({"id":request["id"],"result":result}),flush=True)
"""
USAGE={"status":"SUCCESS","conversation_id":"fixture","response":"Gemini Models\tWeekly Limit Remaining\t70%\t\nGemini Models\tFive Hour Limit Remaining\t80%\t",
       "command":{"name":"usage","data":{}}}

class OfficialProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.directory=Path(self.temp.name)
        self.exe=Path(sys.executable).resolve()
        self.config={"version":1,"executable":str(self.exe),"workspace":str(self.directory),
                     "sha256":hashlib.sha256(self.exe.read_bytes()).hexdigest(),"approved_models":["fixture-model","gemini-fixture"]}

    def test_agy_actual_fixed_commands(self):
        # The Python interpreter is a synthetic executable: these exact
        # filenames supply fixed fake CLI responses in a temporary cwd.
        (self.directory/"login").write_text('import sys; assert sys.argv[1:]==["--status"]; print("fixture@example.invalid")',encoding="utf8")
        (self.directory/"usage").write_text('import sys; assert sys.argv[1:]==["--json"]; print('+repr(json.dumps(USAGE))+')',encoding="utf8")
        (self.directory/"models").write_text('print("gemini-fixture\\tFixture")',encoding="utf8")
        result=cli.agy_probe(self.exe,self.config["sha256"],self.directory,"gemini-fixture")
        self.assertTrue(result["model_listed"])
        self.assertTrue(result["selected_family_positive_windows"])
        self.assertFalse(result["session_credit_fallback_applied"])
        self.assertNotIn("fixture@example.invalid",json.dumps(result))
        with self.assertRaises(relay.RelayError):
            cli.agy_probe(self.exe,"0"*64,self.directory,"gemini-fixture")

    def test_codex_actual_rpc_fixed_methods_and_privacy(self):
        (self.directory/"app-server").write_text(RPC,encoding="utf8")
        result=cli.parse_codex(*cli.rpc_exchange(self.exe,self.config["sha256"],self.directory),"fixture-model")
        self.assertTrue(all(result.values()))
        self.assertNotIn("fixture@example.invalid",json.dumps(result))
        account,limits,models=cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)
        limits["rateLimits"]["credits"]["hasCredits"]=True
        self.assertFalse(cli.parse_codex(account,limits,models,"fixture-model")["no_credit_balance_observed"])
        self.assertFalse(cli.parse_codex(account,limits,models,"other-model")["model_listed"])
        account["account"]["type"]="apiKey"
        self.assertFalse(cli.parse_codex(account,limits,models,"fixture-model")["chatgpt_account_observed"])

    def test_agy_models_only_exact_progress_note(self):
        for note in (b"Fetching available models...\n",b"Fetching available models...\r\n",b""):
            (self.directory/"models").write_text(
                "import sys,time; sys.stderr.buffer.write("+repr(note)+"); sys.stderr.flush(); time.sleep(.06); print('gemini-fixture\\tFixture')",
                encoding="utf8")
            raw=cli.bounded_command(self.exe,self.config["sha256"],["models"],self.directory)
            self.assertTrue(cli.parse_agy_models(raw,"gemini-fixture"))
        for note in (b"Fetching available models...\nWARNING",b"Fetching available models...\n\n",
                     b"Fetching available modelz...\n",b"Fetching available models...",b"Warning"):
            (self.directory/"models").write_text(
                "import sys;sys.stderr.buffer.write("+repr(note)+"); print('gemini-fixture\\tFixture')",
                encoding="utf8")
            with self.assertRaises(relay.RelayError):
                cli.bounded_command(self.exe,self.config["sha256"],["models"],self.directory)
        (self.directory/"usage").write_text(
            "import sys;sys.stderr.buffer.write(b'Fetching available models...\\n');print('{}')",encoding="utf8")
        with self.assertRaises(relay.RelayError):
            cli.bounded_command(self.exe,self.config["sha256"],["usage","--json"],self.directory)

    def test_codex_warning_level_is_child_only_and_warning_still_blocks(self):
        (self.directory/"app-server").write_text(RPC,encoding="utf8")
        with patch.dict(os.environ,{"RUST_LOG":"debug"}):
            result=cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)
            self.assertEqual(len(result),3)
            self.assertEqual(os.environ["RUST_LOG"],"debug")
        (self.directory/"app-server").write_text(
            "import os,sys,json;assert os.environ['RUST_LOG']=='warn';"
            "r=json.loads(sys.stdin.readline());sys.stderr.write('WARN fixture\\n');sys.stderr.flush();"
            "print(json.dumps({'id':r['id'],'result':{}}),flush=True)",encoding="utf8")
        with self.assertRaises(relay.RelayError):
            cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)

    def test_remote_control_startup_disabled_snapshot_only(self):
        # This notification is sent by the official v0.180.0 startup path.
        # Use synthetic identity strings and never export them in evidence.
        note={"method":"remoteControl/status/changed","params":{
            "status":"disabled","serverName":"fixture-host","installationId":"fixture-install",
            "environmentId":None}}
        def fixture(notes, before="account/read"):
            insert=chr(10)+"    if method=="+repr(before)+":"+chr(10)
            for value in notes:
                insert+="        print("+repr(json.dumps(value))+",flush=True)"+chr(10)
            return RPC.replace('    if method=="initialized":',insert+'    if method=="initialized":',1)
        (self.directory/"app-server").write_text(fixture([note]),encoding="utf8")
        response=cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)
        result=cli.parse_codex(*response,"fixture-model")
        self.assertTrue(result["model_listed"])
        self.assertNotIn("fixture-host",json.dumps(result))
        self.assertNotIn("fixture-install",json.dumps(result))
        for status in ("connecting","connected","errored","unknown"):
            bad=note|{"params":note["params"]|{"status":status}}
            (self.directory/"app-server").write_text(fixture([bad]),encoding="utf8")
            with self.assertRaises(relay.RelayError):
                cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)
        for notes,before in (([note,note],"account/read"),([note],"initialize"),([note],"account/rateLimits/read"),
                             ([note|{"id":7}],"account/read"),
                             ([note|{"params":note["params"]|{"environmentId":"fixture-env"}}],"account/read"),
                             ([note|{"params":note["params"]|{"unexpected":True}}],"account/read"),
                             ([note|{"params":note["params"]|{"installationId":None}}],"account/read"),
                             ([{"method":"remoteControl/enable","params":{}}],"account/read"),
                             ([{"method":"account/login/start","params":{}}],"account/read"),
                             ([{"method":"item/commandExecution/requestApproval","params":{},"id":7}],"account/read")):
            (self.directory/"app-server").write_text(fixture(notes,before),encoding="utf8")
            with self.assertRaises(relay.RelayError):
                cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)

    def test_codex_optional_timestamp_only_on_known_notifications(self):
        remote={"method":"remoteControl/status/changed","params":{
            "status":"disabled","serverName":"fixture-host","installationId":"fixture-install","environmentId":None}}
        auth={"method":"account/updated","params":{"authMode":"chatgpt","planType":"plus"}}
        limits={"method":"account/rateLimits/updated","params":{"rateLimits":{}}}
        def fixture(notes):
            insert=chr(10)+'    if method=="account/read":'+chr(10)
            for value in notes:
                insert+="        print("+repr(json.dumps(value))+",flush=True)"+chr(10)
            return RPC.replace('    if method=="initialized":',insert+'    if method=="initialized":',1)
        for timestamp in (0,123456789):
            notes=[r|{"emittedAtMs":timestamp} for r in (remote,auth,limits)]
            (self.directory/"app-server").write_text(fixture(notes),encoding="utf8")
            result=cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)
            self.assertEqual(len(result),3)
        for bad in (-1,True,1.5,"1",None):
            for note in (remote,auth):
                (self.directory/"app-server").write_text(fixture([note|{"emittedAtMs":bad}]),encoding="utf8")
                with self.assertRaises(relay.RelayError):
                    cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)
        for note in (remote|{"emittedAtMs":1,"extra":True},
                     remote|{"emittedAtMs":1,"id":7},
                     remote|{"emittedAtMs":1,"params":remote["params"]|{"status":"connected"}},
                     {"method":"unknown/status","params":{},"emittedAtMs":1},
                     {"method":"warning","params":{},"emittedAtMs":1},
                     {"method":"account/login/start","params":{},"emittedAtMs":1},
                     {"id":1,"result":{},"emittedAtMs":1},
                     auth|{"emittedAtMs":1,"params":None}):
            (self.directory/"app-server").write_text(fixture([note]),encoding="utf8")
            with self.assertRaises(relay.RelayError):
                cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)

    def test_invalid_status_and_malformed_quota(self):
        for raw in (b'{"status":"SUCCESS","status":"ERROR"}',b'{"status":"ERROR"}',
                    json.dumps(USAGE|{"response":"Gemini Models\tWeekly Limit Remaining\t101%\t"}).encode(),
                    json.dumps(USAGE|{"response":USAGE["response"]+"\n"+USAGE["response"]}).encode()):
            with self.assertRaises(relay.RelayError):
                cli.parse_agy_usage(raw)
        with self.assertRaises(relay.RelayError):
            cli.parse_agy_models(b"bad\n","fixture-model")
        with self.assertRaises(relay.RelayError):
            cli.validate_config(self.config,"codex","--unknown")
        with self.assertRaises(relay.RelayError):
            cli.validate_config(self.config|{"argv":["something"]},"codex","fixture-model")

    def test_blocked_status_turn_and_dsh(self):
        for provider in ("dsh","antigravity","codex"):
            with patch("official_cli.bounded_command",side_effect=AssertionError("no probe")),patch("official_cli.rpc_exchange",side_effect=AssertionError("no probe")),patch("agent_relay.output") as output:
                self.assertEqual(cli.adapter_main(provider,None,["status","fixture-model"]),0)
                self.assertFalse(rt._ready(output.call_args.args[0]))
                self.assertEqual(cli.adapter_main(provider,None,["turn","fixture-model"]),2)
                self.assertEqual(output.call_args.args[0]["status"],"blocked")
        with patch("official_cli.probe",side_effect=AssertionError("DSH disabled")),patch("agent_relay.output") as out:
            self.assertEqual(cli.main(["dsh","--model","fixture-model"]),2)
            self.assertEqual(out.call_args.args[0]["provider_turns"],0)
        with patch("official_cli.rpc_exchange",return_value=(
             {"account":{"type":"chatgpt","email":"fixture@example.invalid","planType":"plus"},"requiresOpenaiAuth":True},
             {"rateLimits":{"planType":"plus","primary":{"usedPercent":10},"secondary":{"usedPercent":20},"credits":{"hasCredits":False,"balance":"0"},"rateLimitReachedType":None}},
             {"data":[{"id":"fixture-model","hidden":False}],"nextCursor":None})):
            out=cli.probe(self.config,"codex","fixture-model")
            self.assertTrue(all(out["evidence"].values()))
            self.assertEqual(out["status"],"blocked")
            self.assertEqual(out["provider_turns"],0)
        self.assertFalse(any(p.name.startswith("postbox-probe-") for p in self.directory.iterdir()))

    def test_cli_entries_block_without_inference(self):
        config_path=self.directory/"probe.json"
        config_path.write_text(json.dumps(self.config|{"sha256":"0"*64}),encoding="utf8")
        cmd=[sys.executable,str(ROOT/"official_cli.py")]
        blocked=subprocess.run(cmd+["antigravity","--model","gemini-fixture","--config",str(config_path)],
                               capture_output=True,timeout=10)
        self.assertEqual(blocked.returncode,2)
        self.assertNotIn(str(self.directory).encode(),blocked.stderr)
        dsh=subprocess.run(cmd+["dsh","--model","fixture-model"],capture_output=True,timeout=10)
        self.assertEqual(dsh.returncode,2)
        self.assertEqual(json.loads(dsh.stdout)["provider_turns"],0)
        env=os.environ.copy();env["PYTHONPATH"]=str(ROOT)
        for provider in ("antigravity","codex","dsh"):
            adapter=[sys.executable,str(ROOT/"providers"/(provider+".py"))]
            state=subprocess.run(adapter+["status","fixture-model"],env=env,capture_output=True,timeout=10)
            self.assertEqual(state.returncode,0,state.stderr)
            self.assertFalse(rt._ready(json.loads(state.stdout)))
            turn=subprocess.run(adapter+["turn","fixture-model"],input=b"untrusted prompt",env=env,capture_output=True,timeout=10)
            self.assertEqual(turn.returncode,2)
            self.assertNotIn(b"untrusted prompt",turn.stdout+turn.stderr)
            self.assertEqual(json.loads(turn.stdout)["status"],"blocked")

    def test_actual_timeout_and_unknown_rpc_message(self):
        (self.directory/"usage").write_text("import time; time.sleep(10)",encoding="utf8")
        with patch("official_cli.TIMEOUT",.15):
            with self.assertRaises(relay.RelayError):
                cli.bounded_command(self.exe,self.config["sha256"],["usage","--json"],self.directory)
        (self.directory/"app-server").write_text('import json,sys; json.loads(sys.stdin.readline()); print(json.dumps({"method":"account/login/start","params":{}}),flush=True)',encoding="utf8")
        with self.assertRaises(relay.RelayError):
            cli.rpc_exchange(self.exe,self.config["sha256"],self.directory)

    def test_scoped_pure_preview(self):
        db=self.directory/"mail.sqlite3"
        config={"version":1,"timeout_seconds":20,"catalog":{"antigravity":{"gemini-fixture":"Fixture"}},
                "roles":{r:{"provider":"antigravity","model":"gemini-fixture"} for r in handoff.ROLES},
                "adapter_sha256":{"antigravity":"a"*64}}
        turn="handoff-turn.solver."+"a"*32
        with relay.connect(db,initialize=True) as conn:
            handoff.prepare(conn,"group","Synthetic","Synthetic task",config)
            rows=local.snapshot(conn,"group")
            local.append_checked(conn,"group",rows,"handoff-reserve.solver","controller","message",
              local.canonical({"role":"solver","provider":"antigravity","model":"gemini-fixture","turn_id":turn}))
        with patch("subprocess.Popen",side_effect=AssertionError("pure preview must not launch")):
            preview=cli.scoped_preview("antigravity",self.config,"gemini-fixture",db,"group","solver",turn)
        self.assertTrue(preview["blocked"])
        self.assertFalse(preview["settings"]["useG1Credits"])
        self.assertFalse(preview["settings"]["allowNonWorkspaceAccess"])
        self.assertEqual(preview["settings"]["permissions"]["allow"],["mcp(postbox/read_group)","mcp(postbox/post_message)"])
        self.assertEqual(preview["argv"][-2],"--print")
        mcp=preview["workspace_mcp"]["mcpServers"]["postbox"]
        self.assertIn(turn,mcp["args"])
        self.assertIn("--handoff-turn",mcp["args"])
        for role,id in (("critic",turn),("solver","handoff-turn.solver."+"b"*32)):
            with self.assertRaises(relay.RelayError):
                cli.scoped_preview("antigravity",self.config,"gemini-fixture",db,"group",role,id)
        self.assertFalse((self.directory/"postbox-session.json").exists())

    def test_terminal_event_is_not_verified_contribution(self):
        rows=[{"event":"init","conversation_id":"fixture"},
              {"event":"step_update","step_update":{"conversation_id":"fixture","state":"DONE"}},
              {"event":"result","result":{"conversation_id":"fixture","status":"SUCCESS","num_turns":1,"response":"private fixture"}}]
        raw=b"\n".join(json.dumps(r).encode() for r in rows)
        result=cli.parse_agy_completion(raw)
        self.assertFalse(result["verified_contribution"])
        self.assertNotIn("private fixture",json.dumps(result))
        with self.assertRaises(relay.RelayError):
            cli.parse_agy_completion(raw+b"\n"+raw)
        rows[-1]["result"]["status"]="ERROR"
        with self.assertRaises(relay.RelayError):
            cli.parse_agy_completion(b"\n".join(json.dumps(r).encode() for r in rows))
        result=cli.parse_codex_completion(b'{"method":"turn/completed","params":{"turn":{"status":"completed","error":null}}}')
        self.assertFalse(result["verified_contribution"])
        for raw in (b'{"method":"turn/completed","params":{"turn":{"status":"failed"}}}',b'{"method":"turn/completed","params":null}',b'{}'):
            with self.assertRaises(relay.RelayError):
                cli.parse_codex_completion(raw)

if __name__=="__main__": unittest.main()
