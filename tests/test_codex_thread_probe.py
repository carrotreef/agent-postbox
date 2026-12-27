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
        elif mode=="not_object":emit(["PRIVATE"])
        elif mode=="wrong_id_type":emit({"id":"PRIVATE","result":result})
        elif mode=="bool_id":emit({"id":True,"result":result})
        elif mode=="missing_id":emit({"result":result})
        elif mode=="extra_field":emit({"id":1,"result":result,"PRIVATE_FIELD":True})
        elif mode=="bad_result":emit({"id":1,"result":["PRIVATE"]})
        elif mode=="bad_error":emit({"id":1,"error":"PRIVATE"})
        elif mode=="known_notification":emit({"method":"thread/started","params":{"thread":"PRIVATE"}})
        elif mode=="startup_notification":emit({"method":"mcpServer/startupStatus/updated","params":{"secret":"PRIVATE"}})
        elif mode=="config_notification":emit({"method":"configWarning","params":{"secret":"PRIVATE"}})
        elif mode=="skills_notification":emit({"method":"skills/changed","params":{"secret":"PRIVATE"}})
        elif mode=="permissions_request":emit({"id":7,"method":"item/permissions/requestApproval","params":{"secret":"PRIVATE"}})
        elif mode=="unknown_private":emit({"method":"PRIVATE_METHOD","params":{"private":"PRIVATE"}})
        elif mode=="invalid_method":emit({"method":["PRIVATE"],"params":{}})
        elif mode=="remote_bad":emit({"method":"remoteControl/status/changed","params":{"status":"PRIVATE"}})
        elif mode=="remote_good":
            emit({"method":"remoteControl/status/changed","params":{"status":"disabled","serverName":"PRIVATE","installationId":"PRIVATE","environmentId":None}})
            emit({"id":1,"result":result})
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
            ("bad_init","response_id_mismatch",1),("unknown","unexpected_notification",3),
            ("request","server_request",3),("bad_rpc","rpc_error",3),
            ("malformed","invalid_json",3),("timeout","timeout",3),
            ("not_object","envelope_not_object",3),("wrong_id_type","response_id_type",3),
            ("bool_id","response_id_type",3),("missing_id","response_id_missing",3),
            ("extra_field","response_fields",3),("bad_result","result_type",3),
            ("bad_error","error_type",3),("known_notification","unexpected_notification",3),
            ("unknown_private","unexpected_notification",3),("invalid_method","method_type",3),
            ("remote_bad","remote_snapshot_rejected",3),("remote_good","thread_observed_no_turn",3),
            ("startup_notification","unexpected_notification",3),("config_notification","unexpected_notification",3),
            ("skills_notification","unexpected_notification",3),("permissions_request","server_request",3),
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
                self.assertEqual(result["phase"], "thread_response" if category in {
                    "thread_observed_no_turn", "field_check"} else
                    ("initialize" if mode=="bad_init" else "thread_start"))
                labels={"unknown":"unknown","request":"item/commandExecution/requestApproval",
                        "known_notification":"thread/started","unknown_private":"unknown",
                        "invalid_method":"unknown","remote_bad":"remoteControl/status/changed",
                        "startup_notification":"mcpServer/startupStatus/updated","config_notification":"configWarning",
                        "skills_notification":"skills/changed","permissions_request":"item/permissions/requestApproval"}
                self.assertEqual(result.get("method"),labels.get(mode))
                self.assertNotIn("PRIVATE",json.dumps(result))
                self.assertNotIn(str(work),json.dumps(result))
                self.assertNotIn("synthetic-model",json.dumps(result))

    def test_pinned_schema_method_catalog(self):
        notifications=probe.SERVER_NOTIFICATION_METHODS_V0180
        requests=probe.SERVER_REQUEST_METHODS_V0180
        self.assertEqual((len(notifications),len(requests)),(88,10))
        self.assertFalse(notifications & requests)
        canonical="\n".join(sorted(notifications))+"\n--requests--\n"+"\n".join(sorted(requests))+"\n"
        self.assertEqual(hashlib.sha256(canonical.encode()).hexdigest(),"47a8e63aa48e486cb3ad6e2a4ab5680823e14bac01a931bdb6695d4e0d78f36a")
        for method in notifications:
            self.assertEqual(probe.rejection_shape({"method":method,"params":{"secret":"PRIVATE"}},1),
                             ("unexpected_notification",method))
        for method in requests:
            self.assertEqual(probe.rejection_shape({"method":method,"id":5,"params":{"secret":"PRIVATE"}},1),
                             ("server_request",method))
        for method in ("turn/start","PRIVATE_METHOD","mcpServer/startupStatus/updated?PRIVATE"):
            self.assertEqual(probe.rejection_shape({"method":method,"params":{}},1),
                             ("unexpected_notification","unknown"))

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
