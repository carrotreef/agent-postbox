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
import json,sys,os,time
from pathlib import Path
mode=Path("mode").read_text()
with Path("writes").open("w",encoding="utf8") as log:
 def receive():
    raw=sys.stdin.readline()
    if not raw:return None
    log.write(raw);log.flush();return json.loads(raw)
 def emit(msg):print(json.dumps(msg),flush=True)
 routing={"method":"account/updated","params":{"reason":"workspaceRoutingReady","authMode":"chatgpt","planType":"plus"}}
 remote={"method":"remoteControl/status/changed","params":{"status":"disabled","serverName":"PRIVATE","installationId":"PRIVATE","environmentId":None}}
 skills={"method":"skills/changed","params":{}}
 request=receive()
 if mode=="routing_early":emit(routing)
 if mode=="skills_early":emit(skills)
 if mode=="stderr":
    print("PRIVATE startup diagnostic",file=sys.stderr,flush=True)
    time.sleep(2)
 if mode=="stderr_timeout":
    time.sleep(3)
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
        if mode.startswith("stderr_") and mode!="stderr_timeout":
            assert os.environ["LOG_FORMAT"]=="json" and os.environ["RUST_LOG"]=="warn"
            def logline(level="WARN", target="codex_app_server::log_dir", message="diagnostic database unavailable", event="diagnostic_database_unavailable"):
                fields={"message":message,"error":"PRIVATE_CREDENTIAL /private/path",
                        "account":"PRIVATE_ACCOUNT"}
                if event is not None:fields["event.name"]=event
                return json.dumps({"timestamp":"PRIVATE_TIMESTAMP","level":level,"target":target,
                    "fields":fields,"spans":[{"id":"PRIVATE_ID"}]}).encode()+b"\n"
            known=logline()
            payload={"stderr_known":known,"stderr_crlf":known.replace(b"\n",b"\r\n"),
                     "stderr_mixed":known+logline("ERROR","PRIVATE_TARGET","PRIVATE_MESSAGE","PRIVATE_EVENT"),
                     "stderr_dup":known*2,"stderr_unknown":logline("WARN","PRIVATE_TARGET","PRIVATE_MESSAGE","PRIVATE_EVENT"),
                     "stderr_wrong_level":logline("TRACE"),"stderr_wrong_target":logline(target="PRIVATE"),
                     "stderr_wrong_event":logline(event="PRIVATE"),"stderr_plain":b"PRIVATE plain\n",
                     "stderr_binary":b"\xffPRIVATE\n","stderr_partial":known[:-1],
                     "stderr_long":b"P"*3000+b"\n","stderr_bound":b"PRIVATE"*10000,
                     "stderr_many":known*24,"stderr_then_response":known}.get(mode)
            if mode=="stderr_observed_shape":
                emit(remote);emit(routing);emit(skills)
                # Give the receiver time to consume the notices; no thread result.
                time.sleep(.5)
                payload=logline("WARN","PRIVATE_TARGET","PRIVATE_MESSAGE",None)
            if mode=="stderr_cleanup_race":
                emit({"id":1,"result":result})
                while not Path("release_cleanup").exists():time.sleep(.01)
                sys.stderr.buffer.write(logline("WARN","PRIVATE_TARGET","PRIVATE_MESSAGE",None))
                sys.stderr.buffer.flush()
                sys.exit(0)
            if payload is not None:
                sys.stderr.buffer.write(payload);sys.stderr.buffer.flush()
                if mode=="stderr_then_response":emit({"id":1,"result":result})
                time.sleep(3)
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
        elif mode.startswith("routing_"):
            n={"method":"account/updated","params":dict(routing["params"])}
            if mode=="routing_remote_first":emit(remote)
            if mode=="routing_remote_last":
                emit(n);emit(remote);emit({"id":1,"result":result})
            else:
                if mode=="routing_null_fields":n["params"]={"reason":"workspaceRoutingReady","authMode":None,"planType":None}
                if mode=="routing_omitted_fields":n["params"]={"reason":"workspaceRoutingReady"}
                if mode=="routing_timestamp":n["emittedAtMs"]=0
                if mode=="routing_missing_reason":del n["params"]["reason"]
                if mode=="routing_null_reason":n["params"]["reason"]=None
                if mode=="routing_unknown_reason":n["params"]["reason"]="unknown"
                if mode=="routing_canary_reason":n["params"]["reason"]="PRIVATE"
                if mode=="routing_bad_auth":n["params"]["authMode"]="PRIVATE"
                if mode=="routing_bad_plan":n["params"]["planType"]={"PRIVATE":"PRIVATE"}
                if mode=="routing_extra_params":n["params"]["accountId"]="PRIVATE"
                if mode=="routing_bad_params":n["params"]=["PRIVATE"]
                if mode=="routing_extra_envelope":n["PRIVATE"]=True
                if mode=="routing_bad_timestamp":n["emittedAtMs"]=True
                if mode=="routing_negative_timestamp":n["emittedAtMs"]=-1
                if mode=="routing_request":n["id"]=1
                if mode=="routing_duplicate":emit(n)
                emit(n)
                if mode=="routing_later_unknown":emit({"method":"PRIVATE","params":{}})
                if mode=="routing_later_bad_response":emit({"id":2,"result":result})
                else:emit({"id":1,"result":result})
        elif mode.startswith("order_"):
            for name in mode[6:]:emit({"r":remote,"a":routing,"s":skills}[name])
            emit({"id":1,"result":result})
        elif mode.startswith("skills_"):
            n={"method":"skills/changed","params":{}}
            if mode=="skills_timestamp":n["emittedAtMs"]=1
            if mode=="skills_missing":del n["params"]
            if mode=="skills_null":n["params"]=None
            if mode=="skills_nonempty":n["params"]={"PRIVATE":"PRIVATE"}
            if mode=="skills_extra":n["PRIVATE"]=True
            if mode=="skills_bad_timestamp":n["emittedAtMs"]=-1
            if mode=="skills_request":n["id"]=1
            if mode=="skills_duplicate":emit(n)
            if mode=="skills_budget":emit(remote);emit(routing);emit(n)
            emit(n)
            if mode=="skills_later_warning":emit({"method":"configWarning","params":{"PRIVATE":"PRIVATE"}})
            if mode=="skills_later_request":emit({"method":"item/permissions/requestApproval","id":7,"params":{"PRIVATE":"PRIVATE"}})
            if mode=="skills_later_unknown":emit({"method":"PRIVATE","params":{}})
            if mode=="skills_later_wrong_id":emit({"id":7,"result":result})
            elif mode=="skills_no_result":
                import time;time.sleep(3)
            else:emit({"id":1,"result":result})
        elif mode=="remote_duplicate":
            emit(remote);emit(remote);emit({"id":1,"result":result})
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
            ("skills_notification","skills_notice_rejected",3),("permissions_request","server_request",3),
            ("routing_early","routing_notice_rejected",1),
            ("routing_normal","thread_observed_no_turn",3),("routing_remote_first","thread_observed_no_turn",3),
            ("routing_remote_last","thread_observed_no_turn",3),("routing_timestamp","thread_observed_no_turn",3),
            ("routing_null_fields","thread_observed_no_turn",3),("routing_omitted_fields","thread_observed_no_turn",3),
            ("routing_missing_reason","routing_notice_rejected",3),("routing_null_reason","routing_notice_rejected",3),
            ("routing_unknown_reason","routing_notice_rejected",3),("routing_canary_reason","routing_notice_rejected",3),
            ("routing_bad_auth","routing_notice_rejected",3),("routing_bad_plan","routing_notice_rejected",3),
            ("routing_extra_params","routing_notice_rejected",3),("routing_bad_params","routing_notice_rejected",3),
            ("routing_extra_envelope","routing_notice_rejected",3),("routing_bad_timestamp","routing_notice_rejected",3),
            ("routing_negative_timestamp","routing_notice_rejected",3),("routing_duplicate","routing_notice_rejected",3),
            ("routing_request","server_request",3),("routing_later_unknown","unexpected_notification",3),
            ("routing_later_bad_response","response_id_mismatch",3),
            ("skills_early","skills_notice_rejected",1),("skills_normal","thread_observed_no_turn",3),
            ("skills_timestamp","thread_observed_no_turn",3),
            ("skills_missing","skills_notice_rejected",3),("skills_null","skills_notice_rejected",3),
            ("skills_nonempty","skills_notice_rejected",3),("skills_extra","skills_notice_rejected",3),
            ("skills_bad_timestamp","skills_notice_rejected",3),("skills_request","server_request",3),
            ("skills_duplicate","skills_notice_rejected",3),("skills_budget","skills_notice_rejected",3),
            ("skills_later_warning","unexpected_notification",3),("skills_later_request","server_request",3),
            ("skills_later_unknown","unexpected_notification",3),("skills_later_wrong_id","response_id_mismatch",3),
            ("skills_no_result","timeout",3),("remote_duplicate","remote_snapshot_rejected",3),
            ("order_ras","thread_observed_no_turn",3),("order_rsa","thread_observed_no_turn",3),
            ("order_ars","thread_observed_no_turn",3),("order_asr","thread_observed_no_turn",3),
            ("order_sra","thread_observed_no_turn",3),("order_sar","thread_observed_no_turn",3),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                work=Path(tmp)
                (work/"app-server").write_text(CHILD,encoding="utf8")
                (work/"mode").write_text(mode,encoding="utf8")
                with patch.object(probe.cli,"TIMEOUT",1 if mode in {"timeout","skills_no_result"} else 10):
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
                    ("initialize" if mode in {"bad_init","routing_early","skills_early"} else "thread_start"))
                labels={"unknown":"unknown","request":"item/commandExecution/requestApproval",
                        "known_notification":"thread/started","unknown_private":"unknown",
                        "invalid_method":"unknown","remote_bad":"remoteControl/status/changed",
                        "startup_notification":"mcpServer/startupStatus/updated","config_notification":"configWarning",
                        "skills_notification":"skills/changed","permissions_request":"item/permissions/requestApproval"}
                if category=="routing_notice_rejected" or mode=="routing_request":
                    labels[mode]="account/updated"
                if mode=="routing_later_unknown":labels[mode]="unknown"
                if category=="skills_notice_rejected" or mode=="skills_request":labels[mode]="skills/changed"
                if mode=="skills_later_warning":labels[mode]="configWarning"
                if mode=="skills_later_request":labels[mode]="item/permissions/requestApproval"
                if mode=="skills_later_unknown":labels[mode]="unknown"
                if mode=="remote_duplicate":labels[mode]="remoteControl/status/changed"
                self.assertEqual(result.get("method"),labels.get(mode))
                observed=(mode.startswith("routing_") and
                          (category=="thread_observed_no_turn" or mode in {
                              "routing_duplicate","routing_later_unknown","routing_later_bad_response"}))
                observed=observed or mode.startswith("order_") or mode=="skills_budget"
                self.assertEqual(result.get("routing_ready_notice_observed",False),observed)
                skill_observed=(mode.startswith("order_") or mode in {
                    "skills_normal","skills_timestamp","skills_duplicate","skills_budget",
                    "skills_later_warning","skills_later_request","skills_later_unknown",
                    "skills_later_wrong_id","skills_no_result"})
                self.assertEqual(result.get("skills_notice_observed",False),skill_observed)
                self.assertNotIn("workspaceRoutingReady",json.dumps(result))
                self.assertNotIn('"chatgpt"',json.dumps(result))
                self.assertNotIn('"plus"',json.dumps(result))
                self.assertNotIn("PRIVATE",json.dumps(result))
                self.assertNotIn(str(work),json.dumps(result))
                self.assertNotIn("synthetic-model",json.dumps(result))

    def test_stderr_is_bounded_classified_never_accepted(self):
        exe=Path(sys.executable).resolve()
        digest=hashlib.sha256(exe.read_bytes()).hexdigest()
        for mode, expected, count in (
            ("stderr","malformed",1), ("stderr_known","diagnostic_database_unavailable",3),
            ("stderr_crlf","diagnostic_database_unavailable",3),
            ("stderr_mixed","unknown",3), ("stderr_dup","diagnostic_database_unavailable",3),
            ("stderr_unknown","unknown",3), ("stderr_wrong_level","unknown",3),
            ("stderr_wrong_target","unknown",3),("stderr_wrong_event","unknown",3),
            ("stderr_plain","malformed",3), ("stderr_binary","malformed",3),
            ("stderr_partial",None,3), ("stderr_long","oversize",3),
            ("stderr_bound",None,3), ("stderr_many","diagnostic_database_unavailable",3),
            ("stderr_then_response","diagnostic_database_unavailable",3),
            ("stderr_observed_shape","unknown",3), ("stderr_timeout",None,1),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                work=Path(tmp)
                (work/"app-server").write_text(CHILD,encoding="utf8")
                (work/"mode").write_text(mode,encoding="utf8")
                with patch.object(probe.cli,"TIMEOUT",1 if mode=="stderr_timeout" else 10):
                    result=probe.start_thread_only(exe,digest,work,"synthetic-model")
                calls=[json.loads(line) for line in (work/"writes").read_text().splitlines()]
                self.assertEqual([x["method"] for x in calls],list(probe.METHODS[:count]))
                self.assertEqual(result["writes"],count)
                self.assertEqual(result["status"],"blocked")
                self.assertEqual(result["turn_start_writes"],0)
                self.assertEqual(result["provider_turns"],0)
                self.assertNotIn("PRIVATE",json.dumps(result))
                self.assertNotIn(str(work),json.dumps(result))
                if mode=="stderr_timeout":
                    self.assertEqual(result["category"],"timeout")
                    self.assertNotIn("stderr_summary",result)
                    continue
                self.assertEqual(result["category"],"stderr")
                summary=result["stderr_summary"]
                self.assertLessEqual(summary["records"],probe.STDERR_MAX_RECORDS)
                if expected:self.assertGreater(summary["category_counts"][expected],0)
                if mode=="stderr_observed_shape":
                    self.assertEqual(summary["records"],1)
                    self.assertEqual(summary["severity_counts"],{"warn":1,"error":0,"unknown":0})
                    self.assertEqual(summary["category_counts"]["unknown"],1)
                    self.assertFalse(summary["partial_record"])
                    self.assertFalse(summary["truncated"])
                    self.assertEqual(result["phase"],"thread_start")
                    for flag in ("disabled_remote_snapshot_observed","routing_ready_notice_observed","skills_notice_observed"):
                        self.assertTrue(result[flag])
                if mode=="stderr_dup":self.assertEqual(summary["duplicate_known_records"],1)
                if mode=="stderr_mixed":
                    self.assertEqual(summary["severity_counts"],{"warn":1,"error":1,"unknown":0})
                if mode=="stderr_partial":self.assertTrue(summary["partial_record"])
                if mode in {"stderr_long","stderr_bound","stderr_many"}:self.assertTrue(summary["truncated"])

    def test_fixed_stderr_categories_and_exact_event_absence(self):
        expected_labels = {"diagnostic_database_unavailable",
            "legacy_permission_read_only_fallback","approval_policy_required_default",
            "approvals_reviewer_required_default","guardian_policy_startup_failed",
            "analytics_selectors_failed"}
        self.assertEqual(set(probe.STDERR_FIXED_PRODUCERS.values()),expected_labels)
        for (target,message,event), label in probe.STDERR_FIXED_PRODUCERS.items():
            with self.subTest(label=label):
                item={"timestamp":"PRIVATE","target":target,"level":"WARN",
                    "fields":{"message":message,"error":"PRIVATE"}}
                if event is not None:item["fields"]["event.name"]=event
                def summarize(value):
                    raw=(json.dumps(value)+"\n").encode()
                    return probe.summarize_stderr(raw*2)
                report=summarize(item)
                self.assertEqual(report["category_counts"][label],2)
                self.assertEqual(report["duplicate_known_records"],1)
                self.assertNotIn("PRIVATE",json.dumps(report))
                item["fields"]["event.name"]=None
                self.assertEqual(summarize(item)["category_counts"]["unknown"],2)
                item["fields"]["event.name"]="PRIVATE"
                self.assertEqual(summarize(item)["category_counts"]["unknown"],2)
                item["fields"].pop("event.name")
                item["fields"]["message"]=message+" PRIVATE"
                self.assertEqual(summarize(item)["category_counts"]["unknown"],2)

    def test_stderr_after_response_during_cleanup_blocks(self):
        exe=Path(sys.executable).resolve()
        digest=hashlib.sha256(exe.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            (work/"app-server").write_text(CHILD,encoding="utf8")
            (work/"mode").write_text("stderr_cleanup_race",encoding="utf8")
            real_stop=probe.rt.stop_child
            def release_at_cleanup(proc):
                (work/"release_cleanup").touch()
                try:proc.wait(timeout=5)
                finally:real_stop(proc)
            with patch.object(probe.rt,"stop_child",side_effect=release_at_cleanup):
                result=probe.start_thread_only(exe,digest,work,"synthetic-model")
            self.assertEqual(result["phase"],"thread_response")
            self.assertEqual(result["category"],"stderr")
            self.assertEqual(result["status"],"blocked")
            self.assertEqual(result["writes"],3)
            self.assertEqual(result["turn_start_writes"],0)
            self.assertEqual(result["provider_turns"],0)
            self.assertEqual(result["stderr_summary"]["category_counts"]["unknown"],1)
            self.assertNotIn("PRIVATE",json.dumps(result))
            self.assertNotIn(str(work),json.dumps(result))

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
