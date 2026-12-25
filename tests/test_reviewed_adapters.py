"""Actual extracted Skill and stdio MCP reviewed-turn acceptance."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile

import agent_relay as relay
from postbox_mcp import Bridge
from tools.build_workbuddy_skill import build_zip

ROOT = Path(__file__).resolve().parents[1]


class ReviewedAdapters(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Postbox 验收 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "mailbox.sqlite"
        with relay.connect(self.db, initialize=True) as db:
            for group in ("review", "other"):
                relay.group_create(db, group, "Synthetic", "human",
                                   {"solver": "planner", "critic": "reviewer"}, "quantity=9, range 1-10")

    def events(self):
        with relay.connect(self.db) as db:
            return relay.group_view(db, "review")["events"]

    def mailbox_state(self):
        """Include group metadata, events, receipts and receipt-table existence."""
        with relay.connect(self.db) as db:
            return tuple(db.iterdump())

    def correction(self):
        with relay.connect(self.db) as db:
            relay.group_post(db, "review", "correction", "human", "quantity=11, range 1-10")

    def test_extracted_skill_cli(self):
        import io
        with zipfile.ZipFile(io.BytesIO(build_zip())) as archive:
            cli = self.root / "agent_relay.py"
            cli.write_bytes(archive.read("agent-postbox/scripts/agent_relay.py"))
        proof_file = self.root / "proof.json"
        body_file = self.root / "approved.txt"
        def call(*args, code=0):
            p = subprocess.run([sys.executable, str(cli), "--db", str(self.db), *args],
                               cwd=self.root, capture_output=True, timeout=15)
            self.assertEqual(p.returncode, code, p.stderr)
            return json.loads(p.stdout) if code == 0 else p.stderr
        def read():
            proof = call("group-read-reviewed", "review", "--for", "solver")["read_proof"]
            proof_file.write_text(json.dumps(proof), encoding="utf-8")
            return proof
        def write(turn, code=0):
            return call("group-post-reviewed", "review", "--from", "solver", "--id", turn,
                        "--proof-file", str(proof_file), "--body-file", str(body_file), code=code)
        old = read()
        body_file.write_bytes("9 合法".encode())
        current_json = json.dumps(old).encode("utf-8")
        malformed = {
            "duplicate key": b'{"version":1,' + current_json[1:],
            "oversize": current_json + b" " * (2049 - len(current_json)),
            "invalid UTF-8": current_json.replace(b'"solver"', b'"solver\xff"'),
        }
        before = self.mailbox_state()
        for label, data in malformed.items():
            with self.subTest(proof_file=label):
                proof_file.write_bytes(data)
                self.assertIn(b"INVALID_PROOF", write("malformed", 2))
                self.assertEqual(self.mailbox_state(), before)
        proof_file.write_bytes(current_json)
        self.correction()
        body_file.write_bytes("9 合法".encode())
        before = self.events()
        self.assertIn(b"STALE", write("old", 2))
        self.assertEqual(self.events(), before)
        proof = read()
        body_file.write_bytes("11 不合法".encode())
        first = write("new")
        call("group-post", "review", "--from", "critic", "--id", "after", "--body", "Later")
        retry = write("new")
        self.assertFalse(retry["created"])
        self.assertEqual(first["event"], retry["event"])
        self.assertEqual(first["receipt_id"], retry["receipt_id"])
        proof_file.write_text(json.dumps(old), encoding="utf-8")
        self.assertIn(b"CONFLICT", write("new", 2))
        proof_file.write_text(json.dumps(proof), encoding="utf-8")
        body_file.write_bytes(b"Different")
        self.assertIn(b"CONFLICT", write("new", 2))

    def test_parallel_reviewed_bridges(self):
        bridge = Bridge(self.db, "review", "solver", writable=True, reviewed=True)
        proof = bridge.read_group()["read_proof"]
        barrier = threading.Barrier(2)
        def submit(turn):
            barrier.wait(5)
            try:
                return bridge.post_message(turn, "candidate", proof)["created"]
            except relay.ReviewedTurnError as e:
                return e.code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(submit, ("one", "two"))), [True, "STALE"])
        self.assertEqual(len(self.events()), 2)
        self.assertRaises(relay.ReviewedTurnError, bridge.post_message, "missing", "candidate")
        other = Bridge(self.db, "other", "solver", writable=True, reviewed=True)
        with self.assertRaises(relay.ReviewedTurnError) as cm:
            other.post_message("other", "candidate", proof)
        self.assertEqual(cm.exception.code, "INVALID_PROOF")

    def test_truncated_context_and_legacy_modes(self):
        bridge = Bridge(self.db, "review", "solver", writable=True, reviewed=True)
        with relay.connect(self.db) as db:
            for i in range(105):
                relay.group_post(db, "review", f"note-{i}", "critic", "Synthetic history")
        read = bridge.read_group()
        self.assertEqual(read["earlier_messages_omitted"], 5)
        self.assertTrue(read["context"]["earlier_messages_omitted"])
        self.assertEqual(len(read["context"]["events"]), 101)
        with self.assertRaises(relay.ReviewedTurnError):
            Bridge(self.db, "review", "solver", writable=True).post_message("x", "Text", read["read_proof"])
        with self.assertRaises(relay.RelayError):
            Bridge(self.db, "review", "solver", reviewed=True, handoff_turn="handoff-turn.solver."+"a"*32)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Install optional MCP extra")
    def test_real_stdio_stale_commit_reconnect_replay(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def session(role="solver", writable=True, reviewed=True):
            args = [str(ROOT / "postbox_mcp.py"), "--db", str(self.db), "--group", "review",
                    "--participant", role]
            if writable:
                args.append("--write")
            if reviewed:
                args.append("--reviewed")
            async with stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    yield s
        def payload(result):
            self.assertFalse(result.isError, result.content)
            return result.structuredContent if result.structuredContent is not None else json.loads(result.content[0].text)
        async def run():
            async with session(writable=False) as s:
                self.assertEqual({x.name for x in (await s.list_tools()).tools}, {"read_group"})
                self.assertIn("read_proof", payload(await s.call_tool("read_group", {})))
            async with session(reviewed=False) as s:
                tools = {x.name: x for x in (await s.list_tools()).tools}
                schema = tools["post_message"].inputSchema
                self.assertEqual(set(schema["properties"]), {"turn_id", "message"})
                self.assertEqual(set(schema["required"]), {"turn_id", "message"})
                legacy = payload(await s.call_tool("post_message", {"turn_id":"legacy","message":"Legacy text"}))
                self.assertTrue(legacy["created"])
                self.assertNotIn("receipt_id", legacy)
            async with session() as s:
                tools = {x.name: x for x in (await s.list_tools()).tools}
                self.assertIn("read_proof", tools["post_message"].inputSchema["required"])
                old = payload(await s.call_tool("read_group", {}))["read_proof"]
                before = self.mailbox_state()
                missing = dict(old)
                del missing["digest"]
                malformed = {
                    "missing key": missing,
                    "extra key": dict(old, unexpected="synthetic"),
                    "boolean sequence": dict(old, last_seq=True),
                    "bad digest": dict(old, digest="x" * 64),
                }
                for label, bad in malformed.items():
                    with self.subTest(proof=label):
                        rejected = await s.call_tool("post_message", {"turn_id":"malformed","message":"Candidate","read_proof":bad})
                        self.assertTrue(rejected.isError)
                        self.assertIn("INVALID_PROOF", str(rejected.content))
                        self.assertEqual(self.mailbox_state(), before)
                # Current proof; stale state must not hide an ordinary ID collision.
                collision = await s.call_tool("post_message", {"turn_id":"legacy","message":"Legacy text","read_proof":old})
                self.assertTrue(collision.isError)
                self.assertIn("CONFLICT", str(collision.content))
                self.assertEqual(self.mailbox_state(), before)
                self.correction()
                before = self.events()
                stale = await s.call_tool("post_message", {"turn_id":"old","message":"9 valid","read_proof":old})
                self.assertTrue(stale.isError)
                self.assertIn("STALE", str(stale.content))
                self.assertEqual(self.events(), before)
                proof = payload(await s.call_tool("read_group", {}))["read_proof"]
                args = {"turn_id":"new","message":"11 不合法","read_proof":proof}
                result = await s.call_tool("post_message", args)
                self.assertFalse(result.isError)
                original = payload(result)
            async with session(role="critic", reviewed=False) as s:
                self.assertFalse((await s.call_tool("post_message", {"turn_id":"after","message":"Later"})).isError)
            async with session() as s:
                result = await s.call_tool("post_message", args)
                self.assertFalse(result.isError)
                self.assertEqual(payload(result), {**original,"created":False})
                for changed in ({**args,"message":"Changed"}, {**args,"read_proof":old}):
                    conflict = await s.call_tool("post_message", changed)
                    self.assertTrue(conflict.isError)
                    self.assertIn("CONFLICT", str(conflict.content))
            async with session(role="critic") as s:
                rejected = await s.call_tool("post_message", {"turn_id":"cross","message":"Wrong role","read_proof":proof})
                self.assertTrue(rejected.isError)
                self.assertIn("INVALID_PROOF", str(rejected.content))
            self.assertEqual([x["body"] for x in self.events()][-2:], ["11 不合法","Later"])
            # Close through the ordinary moderator CLI, then start a new stdio process.
            closed = subprocess.run([sys.executable, str(ROOT / "agent_relay.py"), "--db", str(self.db),
                                     "group-conclude", "review", "--from", "human", "--id", "final",
                                     "--body", "Closed"], capture_output=True, timeout=15)
            self.assertEqual(closed.returncode, 0, closed.stderr)
            before = self.mailbox_state()
            async with session() as s:
                retry = payload(await s.call_tool("post_message", args))
                self.assertEqual(retry, {**original, "created": False})
                self.assertEqual(self.mailbox_state(), before)
                rejected = await s.call_tool("post_message", {**args, "turn_id":"fresh-after-close"})
                self.assertTrue(rejected.isError)
                self.assertIn("STALE", str(rejected.content))
                self.assertEqual(self.mailbox_state(), before)
        asyncio.run(asyncio.wait_for(run(), 60))
