"""Fake child captures every actual stdin write; no vendor calls."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import codex_thread_probe as probe

CHILD = r'''
import json,sys
from pathlib import Path
mode=Path("mode").read_text()
with Path("writes").open("w",encoding="utf8") as log:
 def receive():
    raw=sys.stdin.readline()
    if not raw:return None
    log.write(raw);log.flush();return json.loads(raw)
 def emit(msg):print(json.dumps(msg),flush=True)
 request=receive()
 if mode=="stderr":
    print("private diagnostic",file=sys.stderr,flush=True)
 if mode=="bad_init": emit({"id":9,"result":{}})
 else:emit({"id":0,"result":{"secret":"PRIVATE"}})
 note=receive()
 if note:
    request=receive()
    if request:
        params=request["params"]
        result={"model":params["model"],"cwd":params["cwd"],"approvalPolicy":"never",
                "approvalsReviewer":"user","modelProvider":"private-provider",
                "sandbox":{"type":"readOnly","networkAccess":False},
                "serviceTier":None,"thread":{"ephemeral":True,"id":"PRIVATE_THREAD"}}
        if mode=="bad_model":result["model"]="PRIVATE_MODEL"
        if mode=="bad_sandbox":result["sandbox"]={"type":"workspaceWrite"}
        if mode=="bad_network":result["sandbox"]["networkAccess"]=True
        if mode=="tier_missing":del result["serviceTier"]
        if mode=="network_missing":del result["sandbox"]["networkAccess"]
        if mode=="bad_tier":result["serviceTier"]=True
        if mode=="unknown":emit({"method":"turn/start","params":{"input":["PRIVATE"]}})
        if mode=="bad_rpc":emit({"id":1,"error":{"message":"PRIVATE_ERROR","code":-32603}})
        elif mode=="malformed":print('not json',flush=True)
        elif mode=="request":emit({"id":7,"method":"item/commandExecution/requestApproval","params":{}})
        elif mode=="timeout":
            import time;time.sleep(3)
        else:emit({"id":1,"result":result})
        while receive():pass
'''

class ThreadProbeTests(unittest.TestCase):
    def test_capture_actual_child_writes_and_sanitized_output(self):
        exe=Path(sys.executable).resolve()
        digest=hashlib.sha256(exe.read_bytes()).hexdigest()
        for mode,category,count in (
            ("normal","thread_observed_no_turn",3),
            ("tier_missing","thread_observed_no_turn",3),
            ("network_missing","thread_observed_no_turn",3),
            ("bad_model","field_check",3),("bad_tier","field_check",3),
            ("bad_sandbox","field_check",3),("bad_network","field_check",3),
            ("bad_init","unexpected_envelope",1),("unknown","unexpected_envelope",3),
            ("request","unexpected_envelope",3),("bad_rpc","rpc_error",3),
            ("malformed","invalid_json",3),("timeout","timeout",3),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                work=Path(tmp)
                (work/"app-server").write_text(CHILD,encoding="utf8")
                (work/"mode").write_text(mode,encoding="utf8")
                with patch.object(probe.cli,"TIMEOUT",1 if mode=="timeout" else 10):
                    result=probe.start_thread_only(exe,digest,work,"synthetic-model")
                calls=[json.loads(line) for line in (work/"writes").read_text().splitlines()]
                self.assertEqual([x["method"] for x in calls],list(probe.METHODS[:count]))
                self.assertEqual(result["writes"],count)
                self.assertEqual(result["turn_start_writes"],0)
                self.assertEqual(result["provider_turns"],0)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["category"],category)
                self.assertNotIn("PRIVATE",json.dumps(result))
                self.assertNotIn(str(work),json.dumps(result))
                self.assertNotIn("synthetic-model",json.dumps(result))

    def test_stdin_boundary_rejects_before_writing(self):
        stream=io.BytesIO()
        writer=probe.Writer(stream,Path("synthetic"),"synthetic-model")
        for forbidden in ({"method":"turn/start","params":{}},
                          {"method":"mcpServerStatus/list","id":1,"params":{}},
                          writer.requests[2],writer.requests[1]):
            with self.assertRaises(probe.Blocked):writer.send(forbidden)
        self.assertEqual(stream.getvalue(),b"")
        writer.send(writer.requests[0])
        with self.assertRaises(probe.Blocked):writer.send(writer.requests[1])
        writer.confirmed_initialize=True
        writer.send(writer.requests[1])
        with self.assertRaises(probe.Blocked):writer.send(writer.requests[2]|{"params":{"sandbox":"danger-full-access"}})
        writer.send(writer.requests[2])
        with self.assertRaises(probe.Blocked):writer.send(writer.requests[2])
        self.assertEqual([json.loads(x)["method"] for x in stream.getvalue().splitlines()],list(probe.METHODS))

if __name__=="__main__":unittest.main()
