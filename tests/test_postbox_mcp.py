import asyncio
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

import agent_relay as relay
import postbox_ui as ui
from postbox_mcp import Bridge
from tools.dsh_patch import make_patch

ROOT = Path(__file__).resolve().parents[1]


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "group.sqlite3"
        with relay.connect(self.db, initialize=True) as db:
            relay.group_create(db, "review", "Review", "human",
                               {"solver": "planner", "critic": "tester"}, "Compare approaches.")
            relay.group_create(db, "private", "Other", "human", {"critic": "tester"}, "Hidden group.")

    def test_scoped_read_post_and_idempotency(self):
        bridge = Bridge(self.db, "review", "critic", writable=True)
        initial = bridge.read_group()
        self.assertEqual(initial["context"]["role"], "tester")
        self.assertNotIn("Hidden group", json.dumps(initial))
        first = bridge.post_message("turn-1", "Check the invariants.")
        retry = bridge.post_message("turn-1", "Check the invariants.")
        self.assertTrue(first["created"])
        self.assertFalse(retry["created"])
        self.assertEqual(first["seq"], retry["seq"])
        with self.assertRaises(relay.RelayError):
            bridge.post_message("turn-1", "Different message.")
        with relay.connect(self.db) as conn:
            events = relay.group_view(conn, "review")["events"]
            self.assertEqual(events[-1]["author"], "critic")
            self.assertEqual(events[-1]["body"], "Check the invariants.")
            self.assertEqual(len(events), 2)
        server = ui.LocalServer(self.db, port=0)
        self.addCleanup(server.server_close)
        self.assertIn("Check the invariants.", ui.render_page(server, {"group": "review"}))

    def test_readonly_invalid_role_and_size(self):
        bridge = Bridge(self.db, "review", "critic")
        with self.assertRaises(relay.RelayError):
            bridge.post_message("turn-1", "No.")
        for role in ("human", "stranger"):
            with self.assertRaises(relay.RelayError):
                Bridge(self.db, "review", role, writable=True)
        with self.assertRaises(relay.RelayError):
            Bridge(self.db, "review", "critic", writable=True).post_message("turn-2", "x"*4097)

    def test_closed_group_and_reserved_ids(self):
        bridge = Bridge(self.db, "review", "critic", writable=True)
        result = bridge.post_message("workflow-plan-v1", "Normal contribution")
        self.assertTrue(result["event_id"].startswith("dsh."))
        with relay.connect(self.db) as conn:
            relay.group_post(conn, "review", "close", "human", "Done", conclude=True)
        with self.assertRaises(relay.RelayError):
            bridge.read_group()
        with self.assertRaises(relay.RelayError):
            bridge.post_message("other", "Late.")

    def test_actual_patch_args(self):
        patch = make_patch(sys.executable, self.db, "review", "critic", writable=True)
        row = patch[0]["insert"][0]
        self.assertEqual(row["name"], "@deepseek-ai/dsh-mcp-client")
        self.assertEqual(row["config"]["args"][-1], "--write")
        self.assertEqual(row["config"]["args"][2], str(self.db.resolve()))
        self.assertEqual(make_patch(sys.executable, self.db, "review", "critic",
                                    installed=True)[0]["id"], "agent-postbox-mcp")

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Install the optional MCP extra")
    def test_real_mcp_stdio_roundtrip(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        async def run(writable):
            args = [str(ROOT / "postbox_mcp.py"), "--db", str(self.db),
                    "--group", "review", "--participant", "critic"]
            if writable:
                args.append("--write")
            async with stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (r, w):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    tools = {tool.name for tool in (await session.list_tools()).tools}
                    self.assertEqual(tools, {"read_group", "post_message"} if writable else {"read_group"})
                    read = await session.call_tool("read_group", {})
                    self.assertFalse(read.isError)
                    self.assertIn("Compare approaches.", str(read.content))
                    if writable:
                        result = await session.call_tool("post_message", {"turn_id": "mcp-demo", "message": "MCP reviewer reply"})
                        self.assertFalse(result.isError)
                        invalid = await session.call_tool("post_message", {"turn_id": "mcp-demo", "message": "Conflict"})
                        self.assertTrue(invalid.isError)
        asyncio.run(run(False))
        asyncio.run(run(True))
        with relay.connect(self.db) as conn:
            self.assertEqual(relay.group_view(conn, "review")["events"][-1]["body"], "MCP reviewer reply")
