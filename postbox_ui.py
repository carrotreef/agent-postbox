#!/usr/bin/env python3
"""Agent Postbox's explicitly controlled, loopback-only local browser interface."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

import agent_relay as relay
import local_offline as local
import handoff

HOST = "127.0.0.1"
MAX_FORM = 128 * 1024
REJECT_DRAIN_SECONDS = 1.0
PAGE_SIZE = 30
# Derived display state only; expired claims are eligible for ordinary claim().
DISPLAY_STATUS = "CASE WHEN status='claimed' AND lease_until<=? THEN 'expired' ELSE status END"
CSS = """
:root{color-scheme:light;font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;color:#243749;background:#eaf0f4;--ink:#163048;--muted:#607587;--accent:#0d8388;--line:#d6e3e9;--nav:#12334b;--soft:#f4f8fa}
*{box-sizing:border-box}body{margin:0}a{color:#06767d;text-decoration:none}a:hover{text-decoration:underline}code{overflow-wrap:anywhere;font-size:.86em}button,input,textarea,select{font:inherit}
.header{display:flex;justify-content:space-between;align-items:center;gap:18px;background:linear-gradient(112deg,#102b43,#19455d);color:#fff;padding:17px max(22px,calc((100vw - 1530px)/2));border-bottom:1px solid #397581;box-shadow:0 2px 10px #0a2a3f22}
.brand{display:flex;align-items:center;gap:11px;font-weight:760;font-size:20px;letter-spacing:.015em}.brandmark{display:grid;place-items:center;background:#b4ded9;color:#123b4b;width:40px;height:40px;border-radius:12px;font-size:21px;font-weight:850;box-shadow:inset 0 -3px 0 #76b5b3}
.header small{display:block;color:#a9c4d2;font-weight:450;font-size:11px;letter-spacing:.09em}.header a{color:#daf1ee}
.tags{display:flex;gap:7px;flex-wrap:wrap;justify-content:flex-end}.tag{display:inline-flex;align-items:center;gap:5px;border:1px solid #d0e1e8;color:#466277;background:#f3f8fa;border-radius:999px;padding:5px 10px;white-space:nowrap;font-size:11px;font-weight:680}
.header .tag{background:#284a60;border-color:#537584;color:#e0f3f1}.tag.open{background:#e4f4ef;color:#16715a;border-color:#c0e2d5}.tag.closed{background:#eef2f6;color:#536779}.tag.alert{background:#fcf1da;border-color:#edd7aa;color:#805c19}
.wrapper{max-width:1530px;margin:auto;padding:24px;display:grid;grid-template-columns:minmax(218px,264px) minmax(0,1fr);gap:22px;align-items:start}
.sidebar,.panel{border:1px solid var(--line);border-radius:15px;box-shadow:0 3px 12px #173a4d09}.panel{background:#fff}
.sidebar{background:linear-gradient(160deg,#14364e,#103047);color:#e8f2f4;padding:17px;position:sticky;top:18px;max-height:calc(100vh - 36px);overflow:auto;border-color:#254b61}
.sidehead{font-size:11px;text-transform:uppercase;letter-spacing:.12em;color:#a7becb;font-weight:760;margin:15px 0 11px;display:flex;justify-content:space-between}
.groupnav{list-style:none;margin:0;padding:0;max-height:38vh;overflow:auto;scrollbar-color:#537789 transparent}.groupnav li+li{margin-top:6px}.groupnav a{display:block;border:1px solid transparent;padding:11px 12px;border-radius:9px;color:#e2edf2;overflow-wrap:anywhere;background:#1c4057}.groupnav .active{background:#215565;border-color:#579096;box-shadow:inset 3px 0 0 #8cd4cb}.groupnav a:hover{background:#285167;text-decoration:none}.groupnav strong{display:block;font-size:13px;line-height:1.35}.groupnav small{color:#b0c3cd;display:block;font-size:11px;margin:5px 0 0}
.nav-state{display:inline-block;height:7px;width:7px;background:#86c9b9;border-radius:50%;margin-right:5px}.nav-state.closed{background:#9faeb9}
.sidebar details{border-color:#36586b;margin:8px 0;padding:11px 0 3px}.sidebar summary{color:#d1e8e8;font-size:13px}.sidebar #new-group{border-top:0;padding:0;margin:0 0 8px}.sidebar #new-group>summary{background:#b8ddd8;color:#133a49;padding:11px;border-radius:9px;font-weight:760}.sidebar label{color:#d2e6ec}.sidebar .muted{color:#b8ccd4}.sidefoot{padding-top:12px;border-top:1px solid #36586b;margin-top:13px;font-size:11px;color:#abc0cc}.sidefoot a{display:block;margin:8px 0;color:#c3e9e4;font-weight:650}.sidefoot p{margin-bottom:2px}
main{min-width:0}.notice{display:flex;align-items:center;gap:9px;flex-wrap:wrap;padding:10px 14px;background:#e4f3f1;border:1px solid #c6e3df;border-radius:10px;color:#285e61;margin-bottom:15px;font-size:12px}.notice strong{color:#206266}.notice:before{content:"";width:8px;height:8px;border-radius:50%;background:#539f94;flex:none}
.panel{padding:19px;margin-bottom:17px}.panel-title{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}.eyebrow{font-size:10px;font-weight:760;letter-spacing:.12em;text-transform:uppercase;color:#66808d}
h1,h2,h3{line-height:1.25;color:var(--ink);margin:7px 0 11px;overflow-wrap:anywhere}h1{font-size:clamp(23px,2.2vw,31px);letter-spacing:-.035em}h2{font-size:19px;letter-spacing:-.015em}h3{font-size:16px}p{margin:8px 0 12px}.muted{color:var(--muted);font-size:12px;line-height:1.55}
.hero{border-top:3px solid #65b6b0;padding:21px 22px 18px}.hero .tag{margin-top:5px}.brief{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0 4px}.roles{display:flex;gap:8px;flex-wrap:wrap;list-style:none;margin:11px 0 0;padding:0}.roles li{display:flex;align-items:center;gap:8px;padding:6px 10px 6px 6px;border-radius:10px;background:#f1f6f8;border:1px solid #dce8ec;font-size:12px;overflow-wrap:anywhere}.roles small{display:block;color:var(--muted);font-size:10px}
.avatar{display:grid;place-items:center;flex:0 0 35px;width:35px;height:35px;border-radius:11px;color:#245564;background:#dceaf0;font-weight:800;letter-spacing:.02em;border:1px solid #c6dbe3;font-size:13px}
.avatar.moderator{background:#d7e9f5;color:#265f8c;border-color:#bad4eb}.avatar.solver{background:#d8eeea;color:#176e63;border-color:#bedfd8}.avatar.critic{background:#e8e4f1;color:#625485;border-color:#d9d3e5}.roles .avatar{width:29px;height:29px;flex-basis:29px;border-radius:8px;font-size:11px}
.flow-panel{padding:15px 16px 16px}.flow-title{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}.flow-title h2{font-size:16px;margin:3px 0 8px}.flow{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:9px;margin:0;padding:0;list-style:none}.flow li{border:1px solid #d5e3e8;background:#f6f9fa;border-radius:10px;padding:10px;min-width:0;overflow-wrap:anywhere}.flow li.complete{background:#e9f5f1;border-color:#bbded4}.flow li.active{background:#e8f2f7;border-color:#bfdae7}.flow li.waiting{background:#f4f7f9}.flow li.queue{background:#f0f5f6;border-color:#d1e5e8}
.flow-top{display:flex;align-items:center;gap:6px;margin-bottom:4px;font-size:10px;font-weight:720;text-transform:uppercase;color:#587283}.step-num{width:22px;height:22px;display:grid;place-items:center;flex:none;border-radius:7px;background:#d8e5e9;color:#3f6478;font-weight:800}.complete .step-num{background:#b9e0d5;color:#1f6f61}.active .step-num{background:#bfdae9;color:#265e83}.flow strong{font-size:12px;display:block;line-height:1.35;color:#234258}.flow small{display:block;font-size:10px;color:#58717e;margin-top:3px}.flow-note{margin:9px 0 0;color:#657b89;font-size:11px}
.contentgrid{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(270px,1fr);gap:16px;align-items:start}.events{display:flex;flex-direction:column;gap:16px;margin-top:14px}.event{display:flex;align-items:flex-start;gap:10px;overflow-wrap:anywhere}.event-card{flex:1;min-width:0}.eventhead{display:flex;gap:10px;justify-content:space-between;align-items:flex-start;margin-bottom:5px}.eventwho{font-weight:750;font-size:13px;color:#223e52}.eventwho small,.eventtime{color:#758995;font-size:10px;font-weight:470}.eventbody{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;border:1px solid #dce7eb;border-radius:4px 12px 12px 12px;background:#f3f7f9;padding:12px 13px;color:#294354;line-height:1.6;font-size:14px}
.event.kickoff .eventbody{border-left:3px solid #5f9fcb;background:#edf5fa}.event.conclusion .eventbody{border-left:3px solid #4ba694;background:#ebf7f2}.event.feedback-failed .eventbody,.event.feedback-blocked .eventbody{border-left:3px solid #c58c52;background:#fff5e7}.event.feedback-done .eventbody{border-left:3px solid #62aa91;background:#eef8f4}.feedback-tag{display:inline-block;font-size:10px;font-weight:750;margin:0 0 5px;color:#5a6e73}.feedback-failed .feedback-tag,.feedback-blocked .feedback-tag{color:#986121}.feedback-done .feedback-tag{color:#237861}.eventid{font-size:10px;color:#788b98;overflow-wrap:anywhere;margin-top:4px}.summary-card{background:#edf6f3;border:1px solid #c6e1d6;border-radius:10px;padding:12px}.summary-card .eventbody{border:none;background:transparent;padding:7px 0 0}.summary-card .eventwho{color:#26735d}.empty-note{padding:12px;border:1px dashed #d4e2e8;border-radius:9px;color:#69808a;font-size:12px;background:#f9fbfc}
details{border-top:1px solid var(--line);padding-top:13px;margin-top:14px}summary{cursor:pointer;font-weight:680;color:#2e5363;overflow-wrap:anywhere;font-size:13px}
form{margin:11px 0 3px}label{display:block;font-weight:640;font-size:12px;color:#4a6373;margin:9px 0 4px}input,textarea,select{display:block;width:100%;border:1px solid #cbdde3;background:#fbfdfe;border-radius:8px;padding:9px;color:var(--ink);font-weight:450}textarea{min-height:82px;resize:vertical}input:focus,textarea:focus,select:focus{outline:2px solid #76c4bc;outline-offset:1px;background:#fff}.row{display:grid;grid-template-columns:1fr 1fr;gap:10px}.check{display:flex;align-items:flex-start;gap:8px;font-weight:500}.check input{width:auto;margin-top:4px;accent-color:#087f8c}
button,.button{display:inline-block;font:680 12px/1.4 system-ui;background:#107e84;border:1px solid #107e84;color:white;padding:10px 13px;border-radius:8px;cursor:pointer}.button.secondary{background:#fff;color:#147780;border-color:#d0e4e7}button:hover,.button:hover{filter:brightness(.95);text-decoration:none}.danger{background:#fff;color:#8c4141;border-color:#d5b5b5}.button:focus-visible,button:focus-visible,a:focus-visible,summary:focus-visible{outline:2px solid #4dafaa;outline-offset:2px}
.task-strip{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:9px;margin:12px 0 15px}.task-stat{border-radius:9px;padding:10px;background:#f3f7f8;border:1px solid #dce8ec}.task-stat strong{display:block;font-size:20px;line-height:1.25;color:#23485c}.task-stat small{font-size:11px;color:var(--muted)}.task-stat.pending{border-bottom:3px solid #d0ac69}.task-stat.claimed{border-bottom:3px solid #83aebb}.task-stat.expired{border-bottom:3px solid #dc8958}.task-stat.done{border-bottom:3px solid #65ad92}.task-stat.failed{border-bottom:3px solid #cfa29a}
.task{padding:12px;margin:8px 0;border:1px solid var(--line);border-radius:10px;overflow-wrap:anywhere;background:#fbfdfe}.task strong{overflow-wrap:anywhere;color:#23485c}.task p{white-space:pre-wrap;margin:7px 0 3px;font-size:13px}.taskmeta{display:flex;justify-content:space-between;align-items:center;gap:8px}.task-route{display:flex;align-items:center;gap:7px;font-size:11px;color:#55717d;flex-wrap:wrap;margin:5px 0}.task-route strong{font-weight:660}.task-result{padding:7px 9px;background:#edf5f3;border-radius:6px}
.pager{display:flex;gap:12px;flex-wrap:wrap;margin-top:15px;font-weight:650;font-size:12px}.spacer{height:10px}footer{color:#718591;font-size:11px;margin:10px 0 20px}
@media(max-width:1080px){.contentgrid{grid-template-columns:1fr;gap:0}.wrapper{grid-template-columns:minmax(190px,230px) minmax(0,1fr);padding:15px;gap:14px}.sidebar{position:static;max-height:none}.flow{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:690px){.header{align-items:flex-start;flex-direction:column;padding:15px;gap:10px}.tags{justify-content:flex-start}.wrapper{grid-template-columns:1fr;padding:10px;gap:12px}.panel{padding:15px}.sidebar{padding:14px}.groupnav{max-height:180px}.row{grid-template-columns:1fr;gap:0}.eventhead{flex-direction:column;gap:2px}.avatar{width:30px;height:30px;flex-basis:30px;border-radius:9px;font-size:11px}.event{gap:8px}.eventbody{font-size:13px;padding:10px}.task-strip{grid-template-columns:repeat(2,minmax(0,1fr))}.flow{gap:7px}.flow li{padding:8px}}
/* Human-facing chat and private collaboration mailbox */
.header-nav{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.header-nav a{color:#deefef;border:1px solid #607e8a;border-radius:9px;padding:7px 10px;font-weight:650;font-size:12px;white-space:nowrap}.header-nav a.selected{background:#bce1d9;border-color:#bce1d9;color:#173b48;text-decoration:none}.header-nav .mail-link{background:#274d63}
.header-right{display:flex;align-items:center;justify-content:flex-end;gap:12px;flex-wrap:wrap}.header-right .tags{gap:5px}.header-right .tag{font-size:10px;padding:4px 7px}
.chat-shell{padding:0;overflow:hidden;margin-bottom:14px}.chat-top{background:#fff;padding:16px 20px;border-bottom:1px solid #d9e5e9;display:flex;justify-content:space-between;gap:12px;align-items:flex-start}
.chat-top h1{font-size:22px;margin:2px 0 5px}.chat-top .roles{margin-top:8px}.chat-top .roles li{padding:4px 8px 4px 4px}.chat-top .roles .avatar{width:24px;height:24px;flex-basis:24px;font-size:10px}
.chatstream{background:#e8eef0;padding:22px 24px;min-height:340px}.chatstream .events{margin:6px 0;gap:21px}.chatstream .event{max-width:90%;align-items:flex-start}.chatstream .event-card{flex:0 1 auto;max-width:100%;min-width:0}.chatstream .event.human{margin-left:auto;flex-direction:row-reverse}.chatstream .event.human .eventhead{flex-direction:row-reverse}.chatstream .event.human .eventid{text-align:right}
.chatstream .eventbody{background:#fff;border:1px solid #dae7e9;border-radius:4px 12px 12px 12px;box-shadow:0 2px 6px #1b3c4d09;padding:10px 13px;font-size:14px;line-height:1.62;max-width:650px}
.chatstream .event.human .eventbody{border-radius:12px 4px 12px 12px;background:#d6ede4;border-color:#c2dfd5}.chatstream .event.feedback-failed .eventbody,.chatstream .event.feedback-blocked .eventbody{background:#fff3df;border-color:#e5c89d;border-left:3px solid #c38d53}.chatstream .event.feedback-done .eventbody{background:#edf8f1;border-color:#b9e0cd;border-left:3px solid #64a88b}.chatstream .event.conclusion .eventbody{background:#e1f0eb;border-color:#badbcf;border-left:3px solid #459b85}
.chatstream .eventwho{font-size:13px}.chatstream .eventtime{font-size:11px}.chatstream .eventid{font-size:10px}.chatstream .feedback-tag{margin:2px 0 5px}
.original{border:0;padding:4px 0;margin:4px 0 0;max-width:min(640px,100%)}.original summary{font-size:11px;color:#547786;font-weight:650}.raw-text{white-space:pre-wrap;overflow-wrap:anywhere;overflow:auto;max-height:420px;margin:7px 0 0;padding:10px;background:#f8fbfc;border:1px solid #d9e5e9;border-radius:8px;font:12px/1.55 ui-monospace,Consolas,monospace;color:#293e4d;text-align:left}
.chat-controls{padding:16px 20px;background:#fff;border-top:1px solid #d9e5e9}.chat-controls h2{font-size:15px}.chat-controls form{margin:7px 0}.chat-controls textarea{min-height:76px}.chat-controls .row{grid-template-columns:minmax(110px,170px) 1fr}.chat-controls .check{font-size:11px}.chat-controls .button,.chat-controls button{margin-top:4px}
.chat-progress{margin:9px 0}.chat-progress .flow-panel{padding:12px 14px}.chat-progress .flow-title h2{font-size:13px}.chat-progress .flow li{padding:9px}.chat-progress .flow-note{font-size:10px}.chat-progress .flow-top{text-transform:none}.chat-progress .flow strong{font-size:12px}.chat-progress .flow small{font-size:10px}
.mail-header{border-top:3px solid #65b6b0}.mail-header .tag{margin-top:4px}.mail-grid{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:15px;align-items:start}
.mail-grid .raw-text{max-height:520px}.mail-grid .task{margin-bottom:9px}.mail-grid .task small{color:#647a87}.task-detail{margin:9px 0}.task-detail dt{font-size:11px;color:#5c7582;font-weight:700}.task-detail dd{margin:2px 0 8px;white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}.mail-warning{background:#fff7e6;border:1px solid #ebd8b3;color:#765d36;border-radius:9px;padding:10px 12px;font-size:12px;margin-bottom:13px}.mail-grid .event{max-width:100%}.mail-grid .event-card{flex:1}.mail-grid .eventbody{background:#f3f7f9}.box-subtitle{font-size:11px;color:#6b818d;margin:5px 0 14px}
@media(max-width:1050px){.mail-grid{grid-template-columns:1fr;gap:0}.chatstream{padding:18px}.chatstream .event{max-width:94%}}
@media(max-width:690px){.header-right{justify-content:flex-start;gap:7px}.header-nav{gap:5px}.header-nav a{font-size:11px;padding:6px 8px}.header-right .tags{display:none}.chat-top{padding:12px;flex-wrap:wrap}.chat-top h1{font-size:18px}.chatstream{padding:16px 10px}.chatstream .event{max-width:97%;gap:7px}.chatstream .eventbody{font-size:13px;padding:9px 11px}.chatstream .eventhead{flex-direction:row;align-items:flex-start;gap:7px}.chatstream .event.human .eventhead{flex-direction:row-reverse}.chat-controls{padding:12px}.chat-controls .row{grid-template-columns:1fr;gap:0}.chat-progress .flow li{padding:7px}.chat-progress .flow strong{font-size:11px}.chat-progress .flow small{font-size:10px}.chat-progress .flow-top{font-size:9px}.chat-progress .step-num{width:19px;height:19px}.mail-grid{gap:0}}

"""

class RequestError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def esc(value):
    return html.escape(str(value), quote=True)


def url(**params):
    return "/" + ("?" + urlencode(params) if params else "")


def href(**params):
    return esc(url(**params))


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%m-%d %H:%M UTC")


def badge(status):
    css = {"open": "open", "done": "open", "closed": "closed",
           "pending": "alert", "claimed": "alert", "failed": "alert"}.get(status, "")
    return f'<span class="tag {css}">{esc(status.title())}</span>'


def field(name, label, value="", *, maxlen=128):
    return (f'<label>{esc(label)}'
            f'<input name="{name}" value="{esc(value)}" maxlength="{maxlen}" required></label>')


def area(name, label, placeholder=""):
    return (f'<label>{esc(label)}'
            f'<textarea name="{name}" maxlength="{relay.MAX_TEXT}" '
            f'placeholder="{esc(placeholder)}" required></textarea></label>')


def hidden(name, value):
    return f'<input type="hidden" name="{name}" value="{esc(value)}">'


def choose(name, label, options):
    return (f'<label>{esc(label)}<select name="{name}">'
            + "".join(f'<option value="{esc(option)}">{esc(option)}</option>' for option in options)
            + "</select></label>")


def form_start(action, token, group=None, *, lang="zh", view="chat"):
    return (f'<form method="post" action="/{action}">' + hidden("csrf", token)
            + hidden("lang", lang) + hidden("view", view)
            + (hidden("group", group) if group is not None else ""))


def event_id():
    return "ui-" + uuid.uuid4().hex[:16]


@contextmanager
def readonly(path):
    """Open a known, initialized existing mailbox without SQL write capability."""
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise relay.RelayError("mailbox does not exist; initialize it explicitly first")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if (db.execute("PRAGMA user_version").fetchone()[0] not in (1, 2, relay.SCHEMA_VERSION)
                or db.execute("PRAGMA application_id").fetchone()[0] != 1095912537):
            raise relay.RelayError("not an initialized Agent Postbox mailbox")
        if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
            raise relay.RelayError("mailbox must use WAL")
        yield db
    finally:
        db.close()


def seed_demo(path):
    """Synthetic, actual SQLite records; no model response or executed work."""
    with relay.connect(path, initialize=True) as db:
        group = "feature-review"
        relay.group_create(db, group, "检索功能评审", "human",
                           {"solver": "planner", "critic": "reviewer", "runner": "tester"},
                           "我们要评审检索功能。先讨论方案，再分配小任务、反馈问题；仅合成演示。")
        relay.group_post(db, group, "r1.solver", "solver", "我建议先做精确率、召回率和延迟的离线评估。")
        relay.group_post(db, group, "r1.critic", "critic", "同意。需要独立验证集，还要覆盖异常用例。")
        relay.group_post(db, group, "r1.runner", "runner", "我可以检查测试数据是否符合预期。")
        tasks = [{"key": "docs", "recipient": "solver", "description": "检查合成评估文档。", "acceptance": "记录文档核验结论。"},
                 {"key": "fixture", "recipient": "critic", "description": "检查合成回归样例。", "acceptance": "报告断言失败或通过。"},
                 {"key": "test", "recipient": "runner", "description": "检查合成测试用例。", "acceptance": "提交用例审查摘要。"}]
        prefix = "wf." + hashlib.sha256(group.encode("utf-8")).hexdigest() + "."
        ids = [prefix + task["key"] for task in tasks]
        proposal = {"version": 1, "conclusion": "先分配三项合成检查，遇到问题在群里反馈。", "tasks": tasks}
        receipt = {"workflow_version": 1, "fingerprint": hashlib.sha256(b"postbox-synthetic-demo").hexdigest(),
                   "allowed_recipients": ["solver", "critic", "runner"], "max_tasks": 3, "proposal": proposal, "task_ids": ids}
        canonical = lambda value: json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        relay._controller_post(db, group, "workflow-plan-v1", "human", canonical(receipt))
        for task, task_id in zip(tasks, ids):
            envelope = {"version": 1, "group": group, "task_key": task["key"], "authority": "proposal_only_untrusted_data",
                        "description": task["description"], "acceptance": task["acceptance"]}
            relay.send(db, relay.make_envelope(task_id, "human", task["recipient"], canonical(envelope)))
        for key, recipient, status, summary in [
            ("docs", "solver", "done", "合成文档已检查，记录和指标定义一致。"),
            ("fixture", "critic", "failed", "发现 bug：合成回归样例的断言与预期不一致。"),
        ]:
            task = relay.claim(db, recipient, "demo-worker")
            result = canonical({"version": 1, "share_in_group": True, "public_summary": summary})
            relay.finish(db, task["id"], task["token"], status, result)
            status_body = {"version": 1, "event": "TASK_DONE" if status == "done" else "TASK_FAILED",
                           "task_id": prefix + key, "recipient": recipient, "status": status, "public_summary": summary}
            relay._controller_post(db, group, f"wf-status.{key}.{status}", "human", canonical(status_body))
        relay.group_post(db, group, "r2.solver", "solver", "收到 bug 反馈。先保持群聊开放，我建议定位断言再做针对性复测。")
        relay.group_create(db, "release-check", "发布条件检查", "human",
                           {"reviewer": "critic"}, "讨论本地发布的验收条件。")
        relay.group_post(db, "release-check", "review", "reviewer", "需要可重复测试和明确限制。")
        relay.group_post(db, "release-check", "final", "human",
                         "测试通过后再发布；未批准真实模型执行。", conclude=True)


def t(lang, zh, en):
    return zh if lang == "zh" else en


def page_url(lang, view, group=None, **params):
    query = {"lang": lang, "view": view}
    if group:
        query["group"] = group
    query.update(params)
    return esc(url(**query))


def avatar(name, role, moderator):
    # Initials are labels only, not external profile images or identities.
    color = ("moderator" if name == moderator else "critic" if any(word in role.lower() for word in ("critic", "review", "audit"))
             else "solver" if any(word in role.lower() for word in ("planner", "solver", "runner")) else "")
    return f'<span class="avatar {color}" aria-hidden="true">{esc(name[:2].upper())}</span>'


def mask_display(value):
    """Obvious key/secret-field masking only; never alter stored records."""
    value = re.sub(r"-----BEGIN [^\r\n-]*PRIVATE KEY-----[\s\S]*?(?:-----END [^\r\n-]*PRIVATE KEY-----|$)",
                   "[REDACTED PRIVATE KEY]", value, flags=re.IGNORECASE)
    value = re.sub(r'("(?:private_key|claim_token|api_key|session_token|access_token)"\s*:\s*)"(?:\\.|[^"\\])*"',
                   r'\1"[REDACTED]"', value, flags=re.IGNORECASE)
    return re.sub(r"(?im)^(\s*(?:PRIVATE_KEY|CLAIM_TOKEN|API_KEY|SESSION_TOKEN|ACCESS_TOKEN)\s*=\s*).+$",
                  r"\1[REDACTED]", value)


def excerpt(value, lang, limit=150):
    shown = mask_display(value)
    if len(shown) <= limit:
        return esc(shown)
    return esc(shown[:limit]) + t(lang, "…（原文节选）", "… (excerpt)")


def raw_details(value, lang, *, opened=False, label=None):
    shown = mask_display(value)
    title = label or t(lang, "查看完整原文", "View full original")
    if shown != value:
        title += t(lang, "（明显敏感字段已隐藏）", " (obvious sensitive fields masked)")
    return (f'<details class="original"{" open" if opened else ""}><summary>{esc(title)}</summary>'
            f'<pre class="raw-text">{esc(shown)}</pre></details>')


def parse_object(value):
    try:
        return json.loads(value, object_pairs_hook=relay.unique_pairs)
    except (ValueError, TypeError, UnicodeError, RecursionError, relay.RelayError):
        return None


def text_ok(value, max_bytes):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        return len(value.encode("utf-8")) <= max_bytes
    except UnicodeError:
        return False


def task_prefix(group_id):
    return "wf." + hashlib.sha256(group_id.encode("utf-8")).hexdigest() + "."


KEY_PATTERN = r"[a-z][a-z0-9-]{0,31}"
DIGEST_PATTERN = r"[0-9a-f]{64}"


def structured_card(event, group, lang):
    """Render only recognized workflow event IDs plus validated body shape.

    Presentation is not authorization validation. Unknown/malformed JSON is
    concealed in expandable original text, not interpreted as a state.
    """
    eid, kind, author = event["event_id"], event["kind"], event["author"]
    raw = event["body"]
    if eid == "workflow-react-start-v1" and kind == "message" and author == group["moderator"]:
        return (t(lang, "已记录反馈轮开启事件。", "Reaction-round start recorded."), "reaction")
    if re.fullmatch(r"wf-react\.[A-Za-z0-9_.:-]+", eid) and kind == "message" and eid == "wf-react." + author and author in group["members"]:
        return (excerpt(raw, lang), "reaction") if not isinstance(parse_object(raw), (dict, list)) else (t(lang, "结构化反馈，展开查看原文。", "Structured reaction; expand for original."), "reaction")
    if author != group["moderator"]:
        return None
    obj = parse_object(raw)
    if not isinstance(obj, dict):
        return None
    prefix = task_prefix(group["id"])
    if eid == "workflow-plan-v1" and kind == "message":
        required = {"workflow_version", "fingerprint", "allowed_recipients", "max_tasks", "proposal", "task_ids"}
        if set(obj) not in (required, required | {"source"}) or type(obj.get("workflow_version")) is not int or obj["workflow_version"] != 1:
            return None
        proposal, allowed, limit = obj.get("proposal"), obj.get("allowed_recipients"), obj.get("max_tasks")
        if (not isinstance(obj.get("fingerprint"), str) or not re.fullmatch(DIGEST_PATTERN, obj["fingerprint"])
                or not isinstance(allowed, list) or not 2 <= len(allowed) <= 6
                or any(not isinstance(name, str) or name not in group["members"] or name == group["moderator"] for name in allowed)
                or len(set(allowed)) != len(allowed) or type(limit) is not int or not 2 <= limit <= 6
                or not isinstance(proposal, dict) or set(proposal) != {"version", "conclusion", "tasks"}
                or type(proposal["version"]) is not int or proposal["version"] != 1
                or not text_ok(proposal["conclusion"], 4096)):
            return None
        tasks = proposal.get("tasks")
        if not isinstance(tasks, list) or not 2 <= len(tasks) <= min(limit, len(allowed)):
            return None
        keys, recipients, ids = set(), set(), []
        for task in tasks:
            if not isinstance(task, dict) or set(task) != {"key", "recipient", "description", "acceptance"}:
                return None
            key, recipient = task["key"], task["recipient"]
            if (not isinstance(key, str) or not re.fullmatch(KEY_PATTERN, key)
                    or not isinstance(recipient, str) or recipient not in allowed
                    or key in keys or recipient in recipients
                    or not text_ok(task["description"], 2048) or not text_ok(task["acceptance"], 1024)):
                return None
            keys.add(key)
            recipients.add(recipient)
            ids.append(prefix + key)
        if obj.get("task_ids") != ids:
            return None
        actual_tasks = group.get("_task_statuses", {})
        if any(task_id not in actual_tasks or actual_tasks[task_id]["recipient"] != task["recipient"] for task_id, task in zip(ids, tasks)):
            return (t(lang, "分工方案与当前信箱任务未完全匹配，请人工复核。", "Assignment plan does not match the current mailbox; review manually."), "blocked")
        manual = False
        if "source" in obj:
            source = obj["source"]
            if (not isinstance(source, dict) or set(source) != {"mode", "transcript_sha256", "proposal_sha256"}
                    or source.get("mode") != "human_reviewed_manual_bridge"
                    or any(not isinstance(source[x], str) or not re.fullmatch(DIGEST_PATTERN, source[x])
                           for x in ("transcript_sha256", "proposal_sha256"))):
                return None
            manual = True
        labels = " · ".join(f"{esc(task['recipient'])} → {esc(task['key'])}" for task in tasks)
        title = t(lang, f"已记录分工方案：{len(tasks)} 项任务。", f"Assignment plan recorded: {len(tasks)} tasks.")
        source_note = t(lang, "（人工审核桥接）", " (reviewed manual bridge)") if manual else ""
        return (esc(title + source_note) + '<br><span class="muted">' + labels + '</span><br>'
                + excerpt(proposal["conclusion"], lang, 115), "plan")
    match = re.fullmatch(r"wf-status\.(" + KEY_PATTERN + r")\.(done|failed|blocked)", eid)
    if match and kind == "message":
        key, status = match.groups()
        expected = {"done": "TASK_DONE", "failed": "TASK_FAILED", "blocked": "BLOCKED"}[status]
        if (set(obj) != {"version", "event", "task_id", "recipient", "status", "public_summary"}
                or type(obj["version"]) is not int or obj["version"] != 1 or obj["event"] != expected
                or obj["task_id"] != prefix + key or not isinstance(obj["recipient"], str)
                or obj["recipient"] not in group["members"] or obj["status"] not in ("done", "failed")
                or (status != "blocked" and obj["status"] != status)
                or not text_ok(obj["public_summary"], 1024)):
            return None
        actual = group.get("_task_statuses", {}).get(obj["task_id"])
        if actual is None or actual["status"] != obj["status"] or actual["recipient"] != obj["recipient"]:
            return (t(lang, "状态记录与当前信箱不一致，需人工复核。", "Status record does not match the current mailbox; review manually."), "blocked")
        marker = {"done": t(lang, "任务完成", "Task done"), "failed": t(lang, "任务失败", "Task failed"),
                  "blocked": t(lang, "结果待私下复核", "Result blocked for private review")}[status]
        return (f"{esc(marker)} · {esc(obj['recipient'])} / {esc(key)}<br>"
                + excerpt(obj["public_summary"], lang, 130), status)
    if eid == "workflow-final-v1" and kind == "conclusion":
        if (set(obj) != {"workflow_version", "conclusion", "terminal_statuses", "unresolved"}
                or type(obj["workflow_version"]) is not int or obj["workflow_version"] != 1
                or not text_ok(obj["conclusion"], 4096)
                or not isinstance(obj["terminal_statuses"], list) or not 2 <= len(obj["terminal_statuses"]) <= 6
                or not isinstance(obj["unresolved"], list)):
            return None
        ids, unresolved = set(), set()
        for status in obj["terminal_statuses"]:
            if (not isinstance(status, dict) or set(status) != {"id", "recipient", "status", "event"}
                    or not isinstance(status["id"], str) or not status["id"].startswith(prefix)
                    or not re.fullmatch(KEY_PATTERN, status["id"][len(prefix):])
                    or status["id"] in ids or not isinstance(status["recipient"], str)
                    or status["recipient"] not in group["members"] or status["status"] not in ("done", "failed")
                    or status["event"] not in ("TASK_DONE", "TASK_FAILED", "BLOCKED")
                    or (status["event"] == "TASK_DONE" and status["status"] != "done")
                    or (status["event"] == "TASK_FAILED" and status["status"] != "failed")):
                return None
            actual = group.get("_task_statuses", {}).get(status["id"])
            if actual is None or actual["status"] != status["status"] or actual["recipient"] != status["recipient"]:
                return (t(lang, "结论记录与当前信箱状态不一致，需人工复核。", "Conclusion record does not match the current mailbox; review manually."), "blocked")
            ids.add(status["id"])
            if status["status"] == "failed" or status["event"] == "BLOCKED":
                unresolved.add(status["id"])
        if any(not isinstance(x, str) for x in obj["unresolved"]) or set(obj["unresolved"]) != unresolved:
            return None
        return (esc(t(lang, f"主持人结论 · 未解决 {len(unresolved)} 项", f"Moderator conclusion · {len(unresolved)} unresolved"))
                + "<br>" + excerpt(obj["conclusion"], lang, 150), "final")
    return None


def bubble(event, group, lang, detailed=False):
    raw, kind, author = event["body"], event["kind"], event["author"]
    role = group["members"].get(author, "participant")
    card = structured_card(event, group, lang)
    feedback = re.fullmatch(r"task\.[A-Za-z0-9_.:-]+\.(done|failed|blocked)", event["event_id"])
    status = card[1] if card else feedback.group(1) if feedback else ""
    status_class = " feedback-" + status if status in ("done", "failed", "blocked") else ""
    human_class = " human" if author == group["moderator"] else ""
    match = re.fullmatch(r"r([1-9][0-9]{0,2})\.[A-Za-z0-9_.:-]+", event["event_id"])
    round_label = t(lang, f" · 第 {match.group(1)} 轮（ID）", f" · round {match.group(1)} (ID)") if match else ""
    role_label = t(lang, "主持人", "moderator") if author == group["moderator"] else role
    if detailed:
        body = '<pre class="raw-text">' + esc(mask_display(raw)) + '</pre>'
        more = '<p class="muted">' + t(lang, "明显敏感字段已在显示时隐藏；数据库原文未改变。", "Obvious sensitive fields are masked; stored original is unchanged.") + '</p>' if mask_display(raw) != raw else ""
    elif card:
        body, more = '<p class="eventbody">' + card[0] + '</p>', raw_details(raw, lang)
    else:
        obj = parse_object(raw)
        if isinstance(obj, (dict, list)) or raw.lstrip().startswith(("{", "[")):
            body = '<p class="eventbody">' + t(lang, "结构化消息 · 点击下方查看原文", "Structured message · expand original below") + '</p>'
            more = raw_details(raw, lang)
        else:
            body = '<p class="eventbody">' + excerpt(raw, lang) + '</p>'
            more = raw_details(raw, lang) if len(mask_display(raw)) > 150 or mask_display(raw) != raw else ""
    badge_text = (t(lang, "任务反馈（事件 ID）", "Task feedback (event ID)") if feedback else
                  t(lang, "协作记录", "Workflow record") if card else "")
    tag = f'<span class="feedback-tag">{esc(badge_text)}</span>' if badge_text else ""
    return (f'<article class="event {esc(kind)}{human_class}{status_class}">{avatar(author, role, group["moderator"])}<div class="event-card">'
            f'<div class="eventhead"><div class="eventwho">{esc(author)} <small>· {esc(role_label)}</small></div>'
            f'<div class="eventtime">{esc(stamp(event["created_at"]))}</div></div>'
            f'{tag}{body}<div class="eventid">#{event["seq"]}{round_label}'
            + (f' · {esc(event["event_id"])}' if detailed else "")
            + '</div>' + more + '</div></article>')


def render_progress(group, stats, task_counts, linked_counts, lang):
    contributions = stats.get("message", 0)
    closed = bool(group["closed"])
    counts = linked_counts if linked_counts else task_counts
    expired = counts.get("expired", 0)
    waiting = counts.get("pending", 0) + counts.get("claimed", 0) + expired
    steps = [
        ("complete", "01", t(lang, "发起", "Kickoff"), t(lang, "已记录任务", "Kickoff recorded")),
        ("complete" if closed and contributions else "active" if contributions else "waiting",
         "02", t(lang, "讨论", "Discuss"), t(lang, f"{contributions} 条发言", f"{contributions} contribution(s)")),
        ("complete" if closed else "waiting", "03", t(lang, "结论", "Review"), t(lang, "已记录结论", "Conclusion recorded") if closed else t(lang, "等待人工复核", "Awaiting human review")),
        ("queue", "04", t(lang, "分工", "Task mailbox"), t(lang, f"{waiting} 项待领/已领", f"{waiting} queued/claimed task(s)")),
    ]
    cards = "".join(f'<li class="{kind}"><div class="flow-top"><span class="step-num">{num}</span>{esc(label)}</div><strong>{esc(value)}</strong></li>'
                    for kind, num, label, value in steps)
    note = (t(lang, f"按稳定任务 ID 匹配：{counts.get('done', 0)} 完成，{counts.get('failed', 0)} 失败；不代表在线状态。",
              f"Stable workflow-ID match: {counts.get('done', 0)} done, {counts.get('failed', 0)} failed; not online activity.")
            if linked_counts else t(lang, "独立信箱（所有群组）；不是实时在线状态。", "The task mailbox is independent of this group; not online activity."))
    if expired:
        note += " " + t(lang, f"租约过期 {expired} 项，可由对应角色重新领取。",
                       f"Lease expired: {expired} task(s), reclaimable by the assigned recipient.")
    return ('<div class="chat-progress"><section class="panel flow-panel"><div class="flow-title"><h2>'
            + t(lang, "发起 → 讨论 → 结论 → 分工", "Kickoff → Discuss → Review → Dispatch")
            + f'</h2></div><ol class="flow">{cards}</ol><p class="flow-note">{esc(note)}</p></section></div>')


def group_roles(g, lang):
    return "".join(f'<li>{avatar(name, role, g["moderator"])}<div><strong>{esc(name)}</strong><small>'
                   + esc(t(lang, "主持人", "moderator") if name == g["moderator"] else role)
                   + '</small></div></li>' for name, role in g["members"].items())


def local_question_view(db, group):
    if not db.execute("SELECT 1 FROM group_events WHERE group_id=? AND event_id=? AND author=? AND kind='message'",
                      (group["id"], local.PLAN_ID, group["moderator"])).fetchone():
        return None
    try:
        rows = local.snapshot(db, group["id"])
        enabled = local.read_plan(group, rows)
        step = local.next_turn(rows, human_questions=enabled)
        if isinstance(step, dict) and not group["closed"]:
            return {"state": "waiting", "question": step["question"]}
        if not group["closed"] and rows[-1]["event_id"].startswith("local-reply."):
            return {"state": "answered"}
        if step is None and group["closed"]:
            return {"state": "closed"}
    except relay.RelayError:
        # A live in-flight turn or conflicting record needs controller review.
        pass
    return {"state": "managed"}


def render_local_controls(group, state, token, writable, lang, live):
    section = '<section class="chat-controls">'
    if state["state"] == "waiting":
        q = state["question"]
        section += ('<h2><span class="tag alert">@user</span> ' + t(lang, "等待人工回复", "Awaiting human reply") + '</h2>'
                    + '<p><strong>' + esc(q["author"]) + '</strong></p><pre class="raw-text">'
                    + esc(mask_display(q["body"])) + '</pre><p class="muted">'
                    + t(lang, "问题 ID：", "Question ID: ") + esc(q["id"]) + '</p>')
        if writable and not live:
            section += (form_start("human-reply", token, group["id"], lang=lang, view="chat")
                        + hidden("question_id", q["id"]) + hidden("question_hash", q["hash"])
                        + '<label>' + t(lang, "已审核的任务信息（最多 1024 字节）", "Reviewed task information (1024 bytes max)")
                        + '<textarea name="body" maxlength="1024" required placeholder="'
                        + t(lang, "回复此问题，不填写账号、密钥等敏感信息", "Reply to this question; omit credentials and other secrets")
                        + '"></textarea></label>'
                        + '<label class="check"><input type="checkbox" required name="confirm" value="reply-reviewed">'
                        + t(lang, "我已核对问题，并确认仅将此回复写入本地群聊。", "I reviewed this question and confirm saving this reply locally.")
                        + '</label><button type="submit">' + t(lang, "确认回复", "Confirm reply") + '</button></form>')
        elif live:
            section += '<p>' + t(lang, "请暂停实时浏览后回复。", "Pause live view to reply.") + '</p>'
        else:
            section += '<p class="muted">' + t(lang, "当前只读，请用 --write 启动后回复。", "Read only; start with --write to reply.") + '</p>'
    elif state.get("resume_state") == "running":
        section += '<h2>' + t(lang, "本地模型正在继续", "Local model is resuming") + '</h2><p>' + t(lang, "请刷新或开启实时浏览查看进展。", "Refresh or enable live view to follow progress.") + '</p>'
    elif state["state"] == "answered":
        section += '<h2>' + t(lang, "已回复，待继续", "Reply recorded; awaiting resume") + '</h2>'
        if state.get("resume_hash") and writable and not live:
            section += (form_start("local-resume", token, group["id"], lang=lang, view="chat")
                        + hidden("resume_hash", state["resume_hash"])
                        + '<label class="check"><input type="checkbox" required name="confirm" value="resume-local">'
                        + t(lang, "确认使用启动时固定的本地模型继续此群讨论。", "Confirm resuming this group with the configured local checkpoint.")
                        + '</label><button type="submit">' + t(lang, "继续本地讨论", "Resume local discussion") + '</button></form>')
        else:
            section += '<p>' + t(lang, "使用原来的本地讨论命令加 --resume 继续；或由操作者启用本地继续功能。", "Resume using the original command with --resume or start the UI with explicit local resume configuration.") + '</p>'
    elif state["state"] == "closed":
        section += '<p class="muted">' + t(lang, "本地讨论已结束，可查看结论。", "Local discussion finished; review the conclusion.") + '</p>'
    else:
        section += '<p class="muted">' + t(lang, "此群由本地讨论控制器管理，请查看其运行状态。", "Local controller manages this group; inspect its run state.") + '</p>'
    if state.get("resume_state") == "review":
        section += '<p class="tag alert">@user ' + t(lang, "继续操作未完成，请检查本地群聊记录。", "Resume did not complete; inspect the local transcript.") + '</p>'
    if live:
        section += ('<p class="muted">' + t(lang, "每 5 秒更新群聊状态。", "Chat status refreshes every 5 seconds.")
                    + '</p><a class="button secondary" href="' + page_url(lang, "chat", group["id"]) + '">'
                    + t(lang, "暂停实时浏览", "Pause live view") + '</a>')
    return section + '</section>'


def render_handoff_controls(group, state, token, writable, lang, live):
    section = '<section class="chat-controls"><h2>' + t(lang,"选择各角色模型","Choose models for each role") + '</h2>'
    if state is None:
        return section + '<p>' + t(lang,"群计划异常，请检查记录。","Invalid handoff plan; inspect the transcript.") + '</p></section>'
    edit=state["editable"] and writable and not live
    if edit:
        section += form_start("handoff-select",token,group["id"],lang=lang,view="chat") + hidden("proof",state["proof"])
    for role,choice in state["choices"].items():
        selection=choice["provider"]+":"+choice["model"]
        if edit:
            section += f'<label>{esc(role)}<select name="{esc(role)}">'
            for provider,models in state["catalog"].items():
                for model in models:
                    value=provider+":"+model["id"]
                    section += f'<option value="{esc(value)}"'+(' selected' if value==selection else '')+f'>{esc(model["label"])}</option>'
            section += '</select></label>'
        else:
            section += f'<p>{esc(role)}: {esc(selection)}</p>'
    if edit:
        section += ('<label class="check"><input type="checkbox" required name="confirm" value="select-reviewed">'
                    + t(lang,"确认保存选择（不启动模型）","Confirm saving choices (no model calls)")
                    + '</label><button type="submit">'+t(lang,"保存模型选择","Save model choices")+'</button></form>')
    section += '<p class="muted">'+t(lang,"仅显示操作者已许可的模型；不代表当前在线额度。运行仍需从 CLI 显式确认。","Shows operator-approved models, not current provider availability. Dispatch still requires explicit CLI authorization.")+'</p>'
    if live:
        section += '<a class="button secondary" href="'+page_url(lang,"chat",group["id"])+'">'+t(lang,"暂停实时浏览","Pause live view")+'</a>'
    return section+'</section>'


def render_chat(g, snapshot, token, writable, after, task_counts, lang, *, live=False):
    roles = group_roles(g, lang)
    state = t(lang, "已关闭", "Closed") if g["closed"] else t(lang, "讨论中", "Open")
    transcript = "".join(bubble(event, g, lang) for event in snapshot["events"]) or '<p class="muted">' + t(lang, "暂无更多发言", "No further events.") + '</p>'
    pager = []
    if after or snapshot.get("has_older"):
        pager.append(f'<a href="{page_url(lang, "chat", g["id"], after=0)}">{t(lang, "前往开头", "First events")}</a>')
    if snapshot["has_more"]:
        pager.append(f'<a href="{page_url(lang, "chat", g["id"], after=snapshot["next_after"])}">{t(lang, "下一页 →", "Next events →")}</a>')
    if after is not None:
        pager.append(f'<a href="{page_url(lang, "chat", g["id"])}#latest-message">{t(lang, "最新消息", "Latest events")}</a>')
    synthesis = snapshot.get("conclusion")
    top_summary = ""
    if synthesis and all(event["seq"] != synthesis["seq"] for event in snapshot["events"]):
        summary = structured_card(synthesis, g, lang)
        top_summary = '<div class="summary-card">' + (summary[0] if summary else excerpt(synthesis["body"], lang)) + raw_details(synthesis["body"], lang) + '</div>'
    local_state = snapshot.get("local_discussion")
    if snapshot.get("handoff_managed"):
        controls = render_handoff_controls(g,snapshot.get("handoff_state"),token,writable,lang,live)
    elif local_state is not None:
        controls = render_local_controls(g, local_state, token, writable, lang, live)
    elif writable and not g["closed"] and not live:
        controls = ('<section class="chat-controls"><h2>' + t(lang, "录入已审核发言 / 本地群聊", "Record a reviewed contribution") + '</h2>'
                    + form_start("post", token, g["id"], lang=lang, view="chat")
                    + '<div class="row">' + choose("author", t(lang, "发言角色", "Participant"), sorted(g["members"]))
                    + field("event_id", t(lang, "消息 ID（用于去重）", "Stable event ID"), event_id()) + '</div>'
                    + area("body", t(lang, "已审核消息", "Reviewed contribution"), t(lang, "输入或粘贴审核后的发言…", "Paste reviewed text"))
                    + '<label class="check"><input type="checkbox" required name="confirm" value="reviewed">'
                    + t(lang, "我已复核，仅记录到本地群聊。", "I reviewed this text and approve a local post.") + '</label>'
                    + '<button type="submit">' + t(lang, "记录发言", "Record contribution") + '</button></form>')
        if snapshot["workflow_managed"]:
            controls += '<p class="empty-note">' + t(lang, "工作流群组需使用已验证的工作流 finalize 命令。群聊不能绕过任务和反馈检查。", "Workflow-managed group: use the validated workflow finalize command. Generic UI closure is disabled.") + '</p>'
        else:
            controls += ('<details><summary>' + t(lang, "记录最终结论并关闭群聊", "Record conclusion &amp; close") + '</summary>'
                         + form_start("conclude", token, g["id"], lang=lang, view="chat")
                         + field("event_id", t(lang, "结论 ID", "Stable conclusion ID"), event_id())
                         + area("body", t(lang, "主持人结论", "Moderator synthesis"))
                         + '<label class="check"><input type="checkbox" required name="confirm" value="close">'
                         + t(lang, "我已审核结论，确认关闭群聊。", "I reviewed the conclusion and understand this closes the group.") + '</label>'
                         + '<button class="danger" type="submit">' + t(lang, "确认结论并关闭", "Record final conclusion") + '</button></form></details>')
        controls += '</section>'
    else:
        controls = '<section class="chat-controls"><p class="muted">' + (t(lang, "群聊已关闭；如需继续请新建群聊。", "The discussion is closed. Start a new group to continue.") if g["closed"] else t(lang, "当前只读；发言和关闭已禁用。", "Read-only mode: posting and closing are disabled.")) + '</p></section>'
    if live and local_state is None and not snapshot.get("handoff_managed"):
        controls = ('<section class="chat-controls"><p class="muted">'
                    + t(lang, "每 5 秒更新群聊和任务状态。", "Chat and task status refresh every 5 seconds.")
                    + '</p><a class="button secondary" href="' + page_url(lang, "chat", g["id"]) + '">'
                    + t(lang, "暂停实时浏览", "Pause live view") + '</a></section>')
    live_url = page_url(lang, "chat", g["id"], live=1)
    refresh_url = live_url if live else page_url(lang, "chat", g["id"], **({"after": after} if after is not None else {}))
    latest_url = page_url(lang, "chat", g["id"])
    live_badge = '<span class="tag open">LIVE · 5s</span>' if live else ""
    header = f"""<div class="chat-top"><div><div class="eyebrow">{t(lang, "团队群聊", "Team discussion")}</div>
<h1>{esc(mask_display(g["topic"]))}</h1><p class="muted">{esc(g["id"])} · {t(lang, f"{len(g['members'])} 位角色", f"{len(g['members'])} assigned roles")}</p>
<ul class="roles">{roles}</ul></div><div><span class="tag {"closed" if g["closed"] else "open"}">{state}</span>{live_badge}
<br><a class="button secondary" href="{refresh_url}">{t(lang, "刷新", "Refresh")}</a>
<br><a class="button secondary" href="{latest_url if live else live_url + '#latest-message'}">{t(lang, "暂停实时浏览", "Pause live view") if live else t(lang, "实时浏览", "Live view")}</a>
</div></div>"""
    progress = render_progress(g, snapshot["stats"], task_counts, snapshot["linked_counts"], lang)
    return progress + '<section class="panel chat-shell">' + header + '<div class="chatstream">' + top_summary + '<div class="events">' + transcript + '</div><div class="pager" id="latest-message">' + "".join(pager) + '</div></div>' + controls + '</section>'


def render_create(token, lang, view):
    return ('<details id="new-group"><summary>' + t(lang, "+ 创建群聊", "+ Create a group") + '</summary>'
            + form_start("create", token, lang=lang, view=view)
            + field("group", t(lang, "群组 ID", "Group ID"), "review-" + uuid.uuid4().hex[:8])
            + field("topic", t(lang, "群聊主题", "Topic"), maxlen=512)
            + field("moderator", t(lang, "主持人", "Moderator"), "human")
            + area("members", t(lang, "成员（每行 名称=角色）", "Participants (one NAME=ROLE per line)"), "solver=planner\ncritic=reviewer")
            + area("body", t(lang, "任务描述", "Kickoff"))
            + '<button type="submit">' + t(lang, "创建", "Create group") + '</button></form></details>')


def task_detail(task):
    obj = parse_object(task["body"])
    fields = {"version", "group", "task_key", "authority", "description", "acceptance"}
    if (not isinstance(obj, dict) or set(obj) != fields or type(obj["version"]) is not int or obj["version"] != 1
            or not isinstance(obj["group"], str) or not relay.IDENTIFIER.fullmatch(obj["group"])
            or not isinstance(obj["task_key"], str) or not re.fullmatch(KEY_PATTERN, obj["task_key"])
            or task["id"] != task_prefix(obj["group"]) + obj["task_key"]
            or obj["authority"] != "proposal_only_untrusted_data"
            or not text_ok(obj["description"], 2048) or not text_ok(obj["acceptance"], 1024)):
        return None
    return obj


def render_task(task, lang):
    info = task_detail(task)
    if info:
        body = ('<dl class="task-detail"><dt>' + t(lang, "任务正文", "Task description") + '</dt><dd>'
                + esc(mask_display(info["description"])) + '</dd><dt>' + t(lang, "验收标准", "Acceptance criteria")
                + '</dt><dd>' + esc(mask_display(info["acceptance"])) + '</dd></dl>'
                + raw_details(task["body"], lang, label=t(lang, "原任务信封 JSON", "Original task envelope JSON")))
    else:
        body = '<pre class="raw-text">' + esc(mask_display(task["body"])) + '</pre>'
    if task["result"] is not None:
        body += '<div class="task-result"><strong>' + t(lang, "实际结果（本地）", "Actual result (local)") + '</strong><pre class="raw-text">' + esc(mask_display(task["result"])) + '</pre></div>'
    status_text = {"pending": t(lang, "待领取", "Pending"), "claimed": t(lang, "已领取", "Claimed"),
                   "expired": t(lang, "租约过期 · 可重领", "Lease expired · reclaimable"),
                   "done": t(lang, "已完成", "Done"), "failed": t(lang, "失败", "Failed")}.get(task["status"], task["status"])
    css = {"pending": "alert", "claimed": "alert", "expired": "alert", "done": "open", "failed": "alert"}.get(task["status"], "")
    return (f'<article class="task"><div class="taskmeta"><strong>{esc(task["id"])}</strong><span class="tag {css}">{esc(status_text)}</span></div>'
            f'<div class="task-route"><strong>{esc(task["sender"])}</strong> → <strong>{esc(task["recipient"])}</strong><span>· '
            + t(lang, f"{task['attempts']} 次领取", f"{task['attempts']} attempt(s)") + f' · {esc(stamp(task["created_at"]))}</span></div>' + body + '</article>')


def render_mailbox(g, snapshot, rows, counts, page, token, writable, lang, after, prompt=None):
    group_id = g["id"] if g else None
    selected = f' · {esc(mask_display(g["topic"]))}' if g else ""
    intro = ('<section class="panel mail-header"><div class="eyebrow">' + t(lang, "私有本地详情", "Private local detail") + '</div><h1>'
             + t(lang, "协作信箱", "Collaboration mailbox") + selected + '</h1><p class="muted">'
             + t(lang, "这里保存真实任务、验收标准、结果及原始发言。仅供受信任本机用户查看。", "Actual tasks, acceptance criteria, results and original turns for the trusted local user.") + '</p></section>')
    task_summary = "".join(f'<div class="task-stat {status}"><strong>{counts.get(status, 0)}</strong><small>{esc(label)}</small></div>' for status,label in
                           (("pending", t(lang, "待领", "Pending")), ("claimed", t(lang, "已领", "Claimed")),
                            ("expired", t(lang, "租约过期", "Lease expired")), ("done", t(lang, "完成", "Done")), ("failed", t(lang, "失败", "Failed"))))
    tasks = ('<section class="panel"><div class="eyebrow">' + t(lang, "本地任务状态", "Local task state") + '</div><h2>'
             + t(lang, "任务详情与验收", "Task details & acceptance") + '</h2><div class="task-strip">' + task_summary + '</div>')
    if snapshot and snapshot["linked_tasks"]:
        tasks += '<details open><summary>' + t(lang, "当前群组匹配的工作流任务", "Workflow-linked tasks") + '</summary>' + "".join(render_task(x, lang) for x in snapshot["linked_tasks"][:12]) + '</details>'
    tasks += '<h3>' + t(lang, "全部本地信箱记录", "All local mailbox records") + '</h3>' + ("".join(render_task(row, lang) for row in rows[:PAGE_SIZE]) or '<p class="muted">' + t(lang, "该页暂无任务", "No tasks on this page.") + '</p>')
    if page:
        tasks += f'<a class="button secondary" href="{page_url(lang, "mailbox", group_id, tasks=page-1)}">{t(lang, "← 上一页", "← Previous tasks")}</a>'
    if len(rows) > PAGE_SIZE:
        tasks += f'<a class="button secondary" href="{page_url(lang, "mailbox", group_id, tasks=page+1)}">{t(lang, "下一页 →", "Next tasks →")}</a>'
    if writable:
        tasks += ('<details><summary>' + t(lang, "+ 人工派发任务（只入队）", "+ Dispatch a reviewed task") + '</summary>'
                  + form_start("task", token, lang=lang, view="mailbox")
                  + field("id", t(lang, "稳定任务 ID", "Stable task ID"), event_id())
                  + '<div class="row">' + field("sender", t(lang, "发送者", "Sender"), g["moderator"] if g else "human") + field("recipient", t(lang, "接收角色", "Recipient")) + '</div>'
                  + area("body", t(lang, "任务正文（不执行）", "Task text (no execution)"))
                  + '<button type="submit">' + t(lang, "加入本地队列", "Enqueue task (no execution)") + '</button></form></details>')
    tasks += '</section>'
    originals = '<section class="panel"><div class="eyebrow">' + t(lang, "真实上下文", "Actual context") + '</div><h2>' + t(lang, "协作提示词与原始发言", "Role prompt & original turns") + '</h2>'
    if g and not g["closed"]:
        originals += ('<details' + (' open' if prompt else '') + '><summary>' + t(lang, "根据当前群聊生成角色提示词", "Prepare a role prompt") + '</summary>'
                      '<form method="get" action="/">' + hidden("group", group_id) + hidden("lang", lang) + hidden("view", "mailbox")
                      + choose("participant", t(lang, "角色", "Assigned participant"), sorted(g["members"]))
                      + '<button class="button secondary" type="submit">' + t(lang, "生成当前提示词（不发送）", "Prepare copy-ready text") + '</button></form><p class="muted">'
                      + t(lang, "这是按当前实际 transcript 重新生成的提示词，不是历史发送记录。请人工检查后再转发。", "Generated from the current saved transcript, not a saved historical prompt. Review before manually sharing.") + '</p>')
        if prompt:
            originals += f'<label>{t(lang, "当前提示词（敏感字段显示时隐藏）", "Current prompt (obvious sensitive fields masked)")}</label><textarea readonly rows="12">{esc(mask_display(prompt["prompt"]))}</textarea>'
        originals += '</details>'
    elif g:
        originals += '<p class="muted">' + t(lang, "群聊已关闭，不再生成新角色提示词。", "Discussion closed; no new role prompt.") + '</p>'
    if g:
        originals += "".join(bubble(event, g, lang, detailed=True) for event in snapshot["events"])
        if after:
            originals += f'<a href="{page_url(lang, "mailbox", group_id)}">{t(lang, "回到开头", "First events")}</a> '
        if snapshot["has_more"]:
            originals += f'<a href="{page_url(lang, "mailbox", group_id, after=snapshot["next_after"])}">{t(lang, "下一页原文 →", "Next original events →")}</a>'
    originals += '</section>'
    return intro + '<div class="mail-warning">' + t(lang, "仅限本机可信用户；不要将信箱、结果或提示词直接分享给外部。没有模型调用、历史提示词存储或自动发送。", "Trusted local user only. Do not share mailbox contents or prompts without review. No provider call, historical prompt storage or automatic send.") + '</div><div class="mail-grid">' + tasks + originals + '</div>'


def render_page(server, query):
    lang = query.get("lang", "zh")
    view = query.get("view", "chat")
    if lang not in ("zh", "en") or view not in ("chat", "mailbox"):
        raise RequestError(400, "Invalid language or view.")
    group_id = query.get("group")
    live = query.get("live") == "1"
    if "live" in query and (not live or not group_id or view != "chat" or any(k in query for k in ("after", "tasks", "participant"))):
        raise RequestError(400, "Live view requires the latest chat page.")
    after = number(query.get("after", "0"), "after", 2**63 - 1)
    latest = view == "chat" and "after" not in query
    writable = server.writable and not live
    page = number(query.get("tasks", "0"), "tasks", 10000)
    if group_id is not None:
        relay.check_id(group_id, "group ID")
    participant = query.get("participant")
    if participant is not None and (group_id is None or view != "mailbox"):
        raise RequestError(400, "Open the mailbox for a selected group to prepare a prompt.")
    with readonly(server.path) as db:
        db.execute("BEGIN")
        now = time.time()
        groups = [dict(r) for r in db.execute("SELECT id,topic,closed FROM groups ORDER BY created_at DESC,id LIMIT 101")]
        total = len(groups) > 100
        groups = groups[:100]
        first = group_id or (next((g["id"] for g in groups if not g["closed"]), groups[0]["id"]) if groups else None)
        selected, snapshot = None, None
        if first:
            selected = relay.get_group(db, first)
            if latest:
                newest = [dict(r) for r in db.execute("""SELECT seq,group_id,event_id,author,kind,body,created_at
                           FROM group_events WHERE group_id=? ORDER BY seq DESC LIMIT ?""",
                           (first, PAGE_SIZE + 1))]
                events = list(reversed(newest[:PAGE_SIZE]))
                snapshot = {"has_older": len(newest) > PAGE_SIZE, "has_more": False, "events": events,
                            "next_after": events[-1]["seq"] if events else 0}
            else:
                events = [dict(r) for r in db.execute("""SELECT seq,group_id,event_id,author,kind,body,created_at
                           FROM group_events WHERE group_id=? AND seq>? ORDER BY seq LIMIT ?""",
                           (first, after, PAGE_SIZE + 1))]
                snapshot = {"has_more": len(events) > PAGE_SIZE, "events": events[:PAGE_SIZE],
                            "next_after": events[min(PAGE_SIZE, len(events))-1]["seq"] if events else after}
            row = db.execute("""SELECT seq,group_id,event_id,author,kind,body,created_at FROM group_events
                              WHERE group_id=? AND kind='conclusion' ORDER BY seq DESC LIMIT 1""", (first,)).fetchone()
            snapshot["conclusion"] = dict(row) if row else None
            snapshot["stats"] = {r["kind"]: r["count"] for r in db.execute(
                "SELECT kind, COUNT(*) AS count FROM group_events WHERE group_id=? GROUP BY kind", (first,))}
            snapshot["workflow_managed"] = db.execute(
                "SELECT 1 FROM group_events e JOIN groups g ON g.id=e.group_id WHERE e.group_id=? AND e.author=g.moderator AND e.kind='message' AND e.event_id='workflow-plan-v1'", (first,)).fetchone() is not None
            snapshot["handoff_managed"] = db.execute("SELECT 1 FROM group_events e JOIN groups g ON g.id=e.group_id WHERE e.group_id=? AND e.author=g.moderator AND e.kind='message' AND e.event_id=?",(first,handoff.PLAN)).fetchone() is not None
            if snapshot["handoff_managed"]:
                try:
                    snapshot["handoff_state"]=handoff.selection_view(db,first)
                except relay.RelayError:
                    snapshot["handoff_state"]=None
            snapshot["local_discussion"] = local_question_view(db, selected)
            if snapshot["local_discussion"] is not None:
                server.decorate_resume(db, selected, snapshot["local_discussion"])
            prefix = task_prefix(first)
            selected["_task_statuses"] = {r["id"]: dict(r) for r in db.execute(
                "SELECT id,recipient,status FROM messages WHERE substr(id,1,?)=? ORDER BY id LIMIT 100",
                (len(prefix), prefix))}
            snapshot["linked_counts"] = {r["status"]: r["count"] for r in db.execute(
                f"SELECT {DISPLAY_STATUS} AS status, COUNT(*) AS count FROM messages WHERE substr(id,1,?)=? GROUP BY {DISPLAY_STATUS}",
                (now, len(prefix), prefix, now))}
            # Chat only queries status counts, not raw task bodies or results.
            if view == "mailbox":
                snapshot["linked_tasks"] = [dict(r) for r in db.execute(
                    f"""SELECT id,sender,recipient,body,{DISPLAY_STATUS} AS status,result,attempts,created_at FROM messages
                       WHERE substr(id,1,?)=? ORDER BY created_at,id LIMIT 13""", (now, len(prefix), prefix))]
        task_counts = {r["status"]: r["count"] for r in db.execute(
            f"SELECT {DISPLAY_STATUS} AS status, COUNT(*) AS count FROM messages GROUP BY {DISPLAY_STATUS}", (now, now))}
        rows = []
        if view == "mailbox":
            # Never SELECT lease tokens.
            rows = [dict(r) for r in db.execute(
                f"""SELECT id,sender,recipient,body,{DISPLAY_STATUS} AS status,result,attempts,created_at FROM messages
                   ORDER BY created_at DESC,id LIMIT ? OFFSET ?""", (now, PAGE_SIZE + 1, page * PAGE_SIZE))]
    prompt = None
    if participant is not None:
        with readonly(server.path) as db:
            prompt = relay.group_prompt(db, group_id, participant)
    items = []
    for g in groups:
        state = t(lang, "已关闭", "Closed") if g["closed"] else t(lang, "讨论中", "Open")
        items.append(f'<li><a class="{"active" if first == g["id"] else ""}" href="{page_url(lang, view, g["id"])}"'
                     + (' aria-current="page"' if first == g["id"] else "")
                     + f'><strong>{esc(mask_display(g["topic"]))}</strong><small><span class="nav-state {"closed" if g["closed"] else ""}"></span>{state} · {esc(g["id"])}</small></a></li>')
    nav = "".join(items)
    trunc = '<p class="muted">' + t(lang, "仅显示最近 100 个群聊；旧群可按 ID 查找。", "Latest 100 groups; older groups can be opened by ID.") + '</p>' if total else ""
    sidebar = (f'<aside class="sidebar">{render_create(server.csrf, lang, view) if writable else ""}'
               + '<div class="sidehead">' + t(lang, "群聊", "Discussions") + f'<span>{len(groups)}{"+" if total else ""}</span></div><ul class="groupnav">'
               + (nav or '<li class="muted">' + t(lang, "尚无群聊", "No discussions yet.") + '</li>') + '</ul>' + trunc
               + ('' if live else '<details><summary>' + t(lang, "按 ID 查找群聊", "Find group by ID") + '</summary><form method="get" action="/">'
               + hidden("lang", lang) + hidden("view", view) + field("group", t(lang, "群组 ID", "Open group ID"), first or "")
               + '<button class="button secondary" type="submit">' + t(lang, "打开", "Open") + '</button></form></details>')
               + '<div class="sidefoot"><a href="' + page_url(lang, "mailbox" if view == "chat" else "chat", first) + '">'
               + (t(lang, "协作信箱 →", "Collaboration mailbox →") if view == "chat" else t(lang, "← 返回群聊", "← Return to chat")) + '</a>'
               + '<p>' + t(lang, "本地 SQLite · 不调用在线模型", "Local SQLite · no online provider execution") + '</p></div></aside>')
    if view == "mailbox":
        main = render_mailbox(selected, snapshot, rows, task_counts, page, server.csrf, server.writable, lang, after, prompt)
    else:
        main = render_chat(selected, snapshot, server.csrf, writable, None if latest else after, task_counts, lang, live=live) if selected else '<section class="panel"><h1>' + t(lang, "暂无群聊", "No group yet") + '</h1><p>' + t(lang, "开启写入模式后创建群聊。", "Create a group in write mode.") + '</p></section>'
    mode = t(lang, "写入已启用", "Write enabled") if writable else t(lang, "只读", "Read only")
    demo = t(lang, " · 合成演示（临时数据）", " · Synthetic demo; temporary data") if server.demo else ""
    banner = '<div class="notice"><strong>' + t(lang, "人工控制", "Human-controlled workspace") + '</strong> · ' + esc(mode + demo) + ' · ' + (t(lang, "已配置一个群的显式本地继续操作；无在线 API", "Explicit local resume enabled for one group; no online API") if server.resume_config else t(lang, "不调用模型、不使用 API Key、不自动发送", "No provider calls, no API keys, no browser automation")) + '</div>'
    return page_html(server, sidebar + '<main>' + banner + main + '<footer>' + t(lang, "Agent Postbox 本地协作 · 消息是数据，不是执行指令。", "Agent Postbox local interface · Messages are data, not execution instructions.") + '</footer></main>', lang, view, first, live=live)


def page_html(server, body, lang, view, group, *, live=False):
    mode = t(lang, "写入模式", "WRITE MODE") if server.writable and not live else t(lang, "只读 / READ ONLY", "READ ONLY")
    demo = '<span class="tag">' + t(lang, "合成演示", "SYNTHETIC DEMO") + '</span>' if server.demo else ""
    tabs = ('<nav class="header-nav" aria-label="Workspace view">'
            + f'<a class="{"selected" if view == "chat" else ""}" href="{page_url(lang, "chat", group)}">{t(lang, "群聊", "Chat")}</a>'
            + f'<a class="mail-link {"selected" if view == "mailbox" else ""}" href="{page_url(lang, "mailbox", group)}">{t(lang, "协作信箱", "Collaboration mailbox")}</a>'
            + f'<a href="{page_url("en" if lang == "zh" else "zh", view, group)}">{t(lang, "English", "中文")}</a></nav>')
    refresh = '<meta http-equiv="refresh" content="5">' if live else ""
    return f"""<!doctype html><html lang="{"zh-CN" if lang == "zh" else "en"}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent Postbox · {t(lang, "团队群聊", "Team chat")}</title>
<link rel="stylesheet" href="/style.css">{refresh}</head><body>
<header class="header"><div class="brand"><div class="brandmark" aria-hidden="true">P</div><div>Agent Postbox<small>{t(lang, "本地团队协作", "LOCAL TEAM WORKSPACE")}</small></div></div>
<div class="header-right">{tabs}<div class="tags"><span class="tag">127.0.0.1 ONLY</span><span class="tag">{mode}</span>{demo}<span class="tag">{t(lang, "模型调用关闭", "PROVIDER CALLS OFF")}</span></div></div></header>
<div class="wrapper">{body}</div></body></html>"""


def parse_params(raw, allowed, max_fields=12):
    # Python 3.10 strict parse_qsl rejects an empty query, unlike newer versions.
    # An empty GET query is valid; POST separately requires the complete field set.
    if raw == "":
        return {}
    if re.search(r"%(?![0-9a-fA-F]{2})", raw):
        raise RequestError(400, "Invalid percent encoding.")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=max_fields)
    except (ValueError, UnicodeError) as exc:
        raise RequestError(400, "Invalid input encoding or field count.") from exc
    result = {}
    for key, value in pairs:
        if key in result or key not in allowed:
            raise RequestError(400, "Duplicate or unexpected field.")
        result[key] = value
    return result


def number(value, label, maximum):
    if not re.fullmatch(r"[0-9]{1,19}", value) or not 0 <= int(value) <= maximum:
        raise RequestError(400, f"Invalid {label}.")
    return int(value)


POST_FIELDS = {
    "/create": {"csrf", "group", "topic", "moderator", "members", "body"},
    "/post": {"csrf", "group", "author", "event_id", "body", "confirm"},
    "/conclude": {"csrf", "group", "event_id", "body", "confirm"},
    "/task": {"csrf", "id", "sender", "recipient", "body"},
    "/human-reply": {"csrf", "group", "question_id", "question_hash", "body", "confirm"},
    "/local-resume": {"csrf", "group", "resume_hash", "confirm"},
    "/handoff-select": {"csrf","group","proof","confirm",*handoff.ROLES},
}


def reserved_group_event(event_id):
    return relay.reserved_group_event(event_id)


def require_manual_ui_group(db, group_id):
    if db.execute("SELECT 1 FROM group_events e JOIN groups g ON g.id=e.group_id WHERE e.group_id=? AND e.author=g.moderator AND e.kind='message' AND e.event_id IN (?,?)",
                  (group_id, local.PLAN_ID, handoff.PLAN)).fetchone():
        raise RequestError(409, "Local-controller group: use the reviewed human-reply form or controller.")
    # An ordinary Web post must not race a controller claiming the group.
    # The trigger runs inside group_post's own transaction; it is connection-only.
    db.execute("""CREATE TEMP TRIGGER prevent_local_managed_post BEFORE INSERT ON main.group_events
        WHEN EXISTS(
            SELECT 1 FROM main.group_events e JOIN main.groups g ON g.id=e.group_id WHERE e.group_id=NEW.group_id AND e.author=g.moderator AND e.kind='message' AND e.event_id IN ('local-plan-v1','handoff-plan-v1')
        ) BEGIN SELECT RAISE(ABORT, 'local-controller managed post denied'); END""")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, path, *, port=8765, writable=False, demo=False, local_resume=None):
        self.path = Path(path).expanduser().resolve()
        self.writable, self.demo = bool(writable), bool(demo)
        self.csrf = secrets.token_urlsafe(32)
        self.slots = threading.BoundedSemaphore(8)
        self.resume_lock = threading.Lock()
        self.resume_config = None
        self.resume_worker = None
        self.resume_state = "idle"
        with readonly(self.path) as db:
            if local_resume is not None:
                if not self.writable or self.demo:
                    raise relay.RelayError("local resume requires an existing writable mailbox")
                group_id, model_dir, fingerprint = local_resume
                model_dir = Path(model_dir).resolve()
                group = relay.get_group(db, group_id)
                rows = local.snapshot(db, group_id)
                enabled = local.read_plan(group, rows)
                step = local.next_turn(rows, human_questions=enabled)
                if (not enabled or group["closed"] or
                        not (isinstance(step, dict) or rows[-1]["event_id"].startswith("local-reply."))):
                    raise relay.RelayError("local resume requires a pending or just answered question")
                settings = local.settings_ok(json.loads(rows[1]["body"])["settings"])
                if settings["model_sha256"] != fingerprint or local.model_fingerprint(model_dir) != fingerprint:
                    raise relay.RelayError("local checkpoint fingerprint does not match the plan")
                question = local.question_reference(rows[-1] if isinstance(step, dict) else rows[-2])
                prefix = rows if isinstance(step, dict) else rows[:-1]
                self.resume_config = (group_id, model_dir, settings, group["topic"], prefix, question)
        super().__init__((HOST, port), Handler)
        self.host_header = f"{HOST}:{self.server_address[1]}"
        self.origin = f"http://{self.host_header}"

    def resume_candidate(self, db, group_id):
        config = self.resume_config
        if config is None or config[0] != group_id or self.resume_state != "idle":
            raise relay.RelayError("local resume is not configured or was already requested")
        _, _, _, topic, prefix, question = config
        group = relay.get_group(db, group_id)
        rows = local.snapshot(db, group_id)
        if (group["closed"] or group["topic"] != topic or len(rows) != len(prefix)+1
                or rows[:-1] != prefix or not local.read_plan(group, rows)):
            raise relay.RelayError("local question or reply changed")
        local.read_reply(rows[-1], question)
        step = local.next_turn(rows, human_questions=True)
        if step is None or isinstance(step, dict):
            raise relay.RelayError("no local turn eligible to resume")
        proof = hashlib.sha256(local.canonical(rows).encode("utf-8")).hexdigest()
        return rows, proof

    def decorate_resume(self, db, group, state):
        if self.resume_config is None or group["id"] != self.resume_config[0]:
            return
        with self.resume_lock:
            state["resume_state"] = self.resume_state
            if state["state"] == "answered" and self.resume_state == "idle":
                try:
                    _, state["resume_hash"] = self.resume_candidate(db, group["id"])
                except relay.RelayError:
                    pass

    def start_resume(self, group_id, proof):
        # No subprocess or model work on the HTTP thread. The single-flight
        # state is held before the worker starts and never resets automatically.
        with self.resume_lock:
            with readonly(self.path) as db:
                rows, expected = self.resume_candidate(db, group_id)
            if not secrets.compare_digest(proof, expected):
                raise relay.RelayError("confirmed local reply changed; reload the page")
            self.resume_state = "running"
            worker = threading.Thread(target=self.run_resume, args=(rows,), daemon=False)
            self.resume_worker = worker
            try:
                worker.start()
            except Exception:
                self.resume_state = "review"
                raise relay.RelayError("local worker could not start; inspect the group") from None

    def run_resume(self, rows):
        state = "review"
        group_id, model_dir, settings, topic, _, _ = self.resume_config
        try:
            if local.model_fingerprint(model_dir) != settings["model_sha256"]:
                raise relay.RelayError("checkpoint changed")
            with relay.connect(self.path) as db:
                result = local.run_discussion(db, group_id, topic, rows[0]["body"], settings,
                    lambda prompt, author: local.call_model(model_dir, settings, prompt),
                    resume=True, human_questions=True, expected_rows=rows)
            if result["closed"]:
                state = "done"
        except Exception:
            # The durable transcript contains any reserved turn/error. Never log
            # model paths, prompt/answer text, or exception details.
            pass
        finally:
            with self.resume_lock:
                self.resume_state = state

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # No raw paths, transcript or request data in logs.
        print("Agent Postbox: local request failed.", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "AgentPostbox"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def respond(self, status, body="", *, content_type="text/html; charset=utf-8", location=None):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        # A no-referrer policy can serialize the Origin of native form POSTs
        # as null (Fetch §3.2); keep same-origin while suppressing foreign referrers.
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; connect-src 'none'")
        if location is not None:
            self.send_header("Location", location)
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(payload)
        self.close_connection = True

    def error_page(self, status, message, *, context=None, reply_bytes=None):
        # The default path is also used before authentication. Never echo
        # form-derived context until the strict POST gates have passed.
        if context is None:
            self.respond(status, f"<!doctype html><meta charset='utf-8'><title>Request rejected</title><h1>Request rejected</h1><p>{esc(message)}</p><p><a href='/'>Return to workspace</a></p>")
            return
        lang, view, group = context
        params = {"lang": lang, "view": view}
        if group is not None:
            try:
                with readonly(self.server.path) as db:
                    exists = db.execute("SELECT 1 FROM groups WHERE id=?", (group,)).fetchone()
            except (relay.RelayError, OSError, sqlite3.Error, ValueError):
                exists = None
            if exists is not None:
                params["group"] = group
        title = t(lang, "请求被拒绝", "Request rejected")
        if reply_bytes is not None:
            notice = t(lang,
                       f"回复实际为 {reply_bytes} 字节，最多 {local.ANSWER_BYTES} UTF-8 字节。请缩短回复后重试。",
                       f"Your reply is {reply_bytes} bytes; the limit is {local.ANSWER_BYTES} UTF-8 bytes. Shorten it and retry.")
        elif status == 409 and message == "event ID already exists with different content":
            notice = t(lang, "此消息 ID 已用于不同内容。请返回群聊、核对已有消息后再提交。",
                       "This message ID already has different content. Return to the group, check the existing message, then submit again.")
        elif status == 503:
            notice = t(lang, "无法确认信箱变更。重试之前请检查当前状态。",
                       "Mailbox change could not be confirmed. Inspect the current state before retrying.")
        else:
            # Do not reflect request fields or arbitrary backend exception text.
            notice = t(lang, "操作未完成。请返回并核对当前状态和表单，再重试。",
                       "The action was not completed. Return and check the current state and form before retrying.")
        link = t(lang, "返回原群聊或信箱", "Return to your group or mailbox")
        self.respond(status, f"<!doctype html><html lang='{lang}'><meta charset='utf-8'><title>{esc(title)}</title><h1>{esc(title)}</h1><p>{esc(notice)}</p><p><a href='{href(**params)}'>{esc(link)}</a></p></html>")

    def send_error(self, code, message=None, explain=None):
        self.error_page(code, "Unsupported or malformed request.")

    def one_header(self, name, required=False):
        values = self.headers.get_all(name) or []
        if len(values) > 1 or (required and len(values) != 1):
            raise RequestError(400, "Missing or duplicate request header.")
        return values[0] if values else None

    def guard(self, post=False):
        if self.client_address[0] != HOST or self.one_header("Host", required=True) != self.server.host_header:
            raise RequestError(403, "Only the exact loopback address is accepted.")
        origin = self.one_header("Origin", required=post)
        if origin is not None and origin != self.server.origin:
            raise RequestError(403, "Cross-origin requests are rejected.")
        site = self.one_header("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):
            raise RequestError(403, "Cross-site browser requests are rejected.")
        if self.headers.get_all("Transfer-Encoding"):
            raise RequestError(400, "Transfer encoding is not accepted.")
        raw_target = self.requestline.split()[1]
        if raw_target != self.path or not re.fullmatch(r"[!-~]+", raw_target) or not self.path.startswith("/") or self.path.startswith("//") or "\\" in self.path:
            raise RequestError(400, "Invalid request target.")
        try:
            parsed = urlsplit(self.path)
        except ValueError as exc:
            raise RequestError(400, "Invalid request target.") from exc
        if parsed.scheme or parsed.netloc or parsed.fragment:
            raise RequestError(400, "Invalid request target.")
        return parsed

    def do_GET(self):
        try:
            parsed = self.guard()
            if self.headers.get_all("Content-Length") not in (None, ["0"]):
                raise RequestError(400, "GET body not accepted.")
            if parsed.path == "/style.css" and not parsed.query:
                self.respond(200, CSS, content_type="text/css; charset=utf-8")
            elif parsed.path == "/":
                query = parse_params(parsed.query, {"group", "after", "tasks", "participant", "lang", "view", "live"})
                self.respond(200, render_page(self.server, query))
            else:
                raise RequestError(404, "Unknown page.")
        except RequestError as exc:
            self.error_page(exc.status, exc.message)
        except relay.RelayError as exc:
            self.error_page(400, str(exc))
        except (OSError, sqlite3.Error, ValueError, UnicodeError):
            self.error_page(503, "Mailbox cannot be read safely right now.")

    def discard_rejected_post(self):
        """Consume only known bounded framing, never parse or authorize it.

        Some TCP stacks reset a connection closed with unread request bytes.
        Preserve the rejection status, but give already-sent bounded form bytes
        a short, absolute deadline to arrive. Invalid framing is never drained.
        """
        if self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Expect"):
            return
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,9}", lengths[0]):
            return
        remaining = int(lengths[0])
        if not 1 <= remaining <= MAX_FORM:
            return
        deadline = time.monotonic() + REJECT_DRAIN_SECONDS
        previous_timeout = self.connection.gettimeout()
        try:
            while remaining:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    break
                self.connection.settimeout(timeout)
                chunk = self.rfile.read1(min(remaining, 8192))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            # Incomplete/aborted rejected input stays rejected. This is not
            # a success path and does not swallow HTTP response errors.
            pass
        finally:
            self.connection.settimeout(previous_timeout)

    def do_POST(self):
        body_started = False
        context = None
        reply_bytes = None
        try:
            parsed = self.guard(post=True)
            if parsed.path not in POST_FIELDS or parsed.query:
                raise RequestError(404, "Unknown action.")
            if self.one_header("Content-Type", required=True) not in (
                "application/x-www-form-urlencoded", "application/x-www-form-urlencoded; charset=UTF-8"):
                raise RequestError(415, "Only UTF-8 URL-encoded forms are accepted.")
            length = self.one_header("Content-Length", required=True)
            if not re.fullmatch(r"[0-9]{1,9}", length):
                raise RequestError(400, "Invalid content length.")
            count = int(length)
            if not 1 <= count <= MAX_FORM:
                raise RequestError(413, "Form exceeds the byte limit.")
            body_started = True
            body = self.rfile.read(count)
            if len(body) != count:
                raise RequestError(400, "Incomplete request body.")
            # Consume a validated, bounded POST before closing. Windows can reset
            # the socket if unread request bytes remain when returning 405.
            if not self.server.writable:
                raise RequestError(405, "Read-only mode: writes are disabled.")
            form = parse_params(body.decode("ascii"), POST_FIELDS[parsed.path] | {"lang", "view"})
            if not POST_FIELDS[parsed.path] <= set(form):
                raise RequestError(400, "Missing required form field.")
            csrf = form.pop("csrf")
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf) or not secrets.compare_digest(self.server.csrf, csrf):
                raise RequestError(403, "Invalid form token; reload the local page.")
            lang, view = form.pop("lang", None), form.pop("view", None)
            if (lang is not None and lang not in ("zh", "en")) or (view is not None and view not in ("chat", "mailbox")):
                raise RequestError(400, "Invalid language or view.")
            # Only record syntactically validated context after CSRF and all
            # request framing/field checks. Use a newly generated relative URL,
            # never a supplied redirect, Referer, or request-body fragment.
            group = form.get("group")
            required_confirmation = {
                "/post": "reviewed", "/conclude": "close", "/human-reply": "reply-reviewed",
                "/local-resume": "resume-local", "/handoff-select": "select-reviewed",
            }.get(parsed.path)
            confirmed = required_confirmation is None or form.get("confirm") == required_confirmation
            if confirmed and (group is None or relay.IDENTIFIER.fullmatch(group)):
                context = (lang or "zh", view or "chat", group)
            location = self.mutate(parsed.path, form)
            if lang is not None or view is not None or parsed.path == "/task":
                target = urlsplit(location)
                params = dict(parse_qsl(target.query)) if target.query else {}
                if lang is not None:
                    params["lang"] = lang
                params["view"] = "mailbox" if parsed.path == "/task" else (view or "chat")
                location = url(**params)
            self.respond(303, "", location=location)
        except RequestError as exc:
            if not body_started:
                self.discard_rejected_post()
            self.error_page(exc.status, exc.message, context=context)
        except relay.RelayError as exc:
            if context is not None and parsed.path == "/human-reply" and str(exc) == "human reply exceeds local byte limit":
                # The controller already validated the question and rejected
                # the content by its authoritative UTF-8 byte limit.
                reply_bytes = len(form["body"].encode("utf-8"))
            self.error_page(409, str(exc) if context is not None else "Invalid request or state.", context=context,
                            reply_bytes=reply_bytes)
        except UnicodeError:
            self.error_page(400, "Malformed UTF-8 form.", context=context)
        except (OSError, sqlite3.Error, ValueError):
            self.error_page(503, "Mailbox change could not be confirmed. Inspect the current state before retrying.", context=context)

    def mutate(self, action, form):
        if action == "/local-resume":
            if form["confirm"] != "resume-local" or not re.fullmatch(r"[0-9a-f]{64}", form["resume_hash"]):
                raise RequestError(400, "Explicit local resume confirmation is required.")
            self.server.start_resume(form["group"], form["resume_hash"])
            return url(group=form["group"], live="1")
        with relay.connect(self.server.path) as db:
            if action == "/create":
                roles = relay.parse_members(form["members"].splitlines())
                relay.group_create(db, form["group"], form["topic"], form["moderator"], roles, form["body"])
                return url(group=form["group"])
            if action == "/handoff-select":
                if form["confirm"]!="select-reviewed" or not re.fullmatch(r"[0-9a-f]{64}",form["proof"]):
                    raise RequestError(400,"Explicit model selection confirmation is required.")
                choices={}
                for role in handoff.ROLES:
                    pair=form[role].split(":")
                    if len(pair)!=2:
                        raise RequestError(400,"Invalid provider/model selection.")
                    choices[role]={"provider":pair[0],"model":pair[1]}
                handoff.select(db,form["group"],choices,form["proof"])
                return url(group=form["group"])
            if action == "/human-reply":
                if form["confirm"] != "reply-reviewed":
                    raise RequestError(400, "Explicit human reply confirmation is required.")
                local.reply_to_question(db, form["group"], form["question_id"], form["question_hash"],
                                        form["body"], confirm=True)
                return url(group=form["group"])
            if action == "/post":
                if reserved_group_event(form["event_id"]):
                    raise RequestError(400, "Controller event IDs are reserved.")
                if form["confirm"] != "reviewed":
                    raise RequestError(400, "Explicit review confirmation is required.")
                require_manual_ui_group(db, form["group"])
                relay.group_post(db, form["group"], form["event_id"], form["author"], form["body"])
                return url(group=form["group"])
            if action == "/conclude":
                if form["confirm"] != "close":
                    raise RequestError(400, "Explicit close confirmation is required.")
                group = relay.get_group(db, form["group"])
                if reserved_group_event(form["event_id"]):
                    raise RequestError(400, "Controller event IDs are reserved.")
                # Core group_post checks the managed plan under its write
                # transaction; no separate UI read/trigger can race closure.
                relay.group_post(db, form["group"], form["event_id"], group["moderator"], form["body"], conclude=True)
                return url(group=form["group"])
            if action == "/task":
                if form["id"].startswith("wf."):
                    raise RequestError(400, "Workflow task IDs are reserved for the workflow controller.")
                relay.send(db, relay.make_envelope(form["id"], form["sender"], form["recipient"], form["body"]))
                return "/?view=mailbox"
        raise RequestError(404, "Unknown action.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path, help="absolute or local path to an existing mailbox")
    source.add_argument("--demo", action="store_true", help="temporary synthetic mailbox; no existing files touched")
    parser.add_argument("--port", type=int, default=8765, help="loopback port (0 chooses an available port)")
    parser.add_argument("--write", action="store_true", help="explicitly enable human-reviewed local writes")
    parser.add_argument("--local-resume-group", help="one existing pending/answered local discussion")
    parser.add_argument("--local-model-dir", type=Path, help="operator-selected local Qwen checkpoint")
    parser.add_argument("--local-model-sha256", help="exact model fingerprint in the group's plan")
    args = parser.parse_args(argv)
    resume_fields = (args.local_resume_group, args.local_model_dir, args.local_model_sha256)
    if any(x is not None for x in resume_fields) and (not all(x is not None for x in resume_fields) or not args.write or args.demo):
        parser.error("local resume requires all three local options, --db and --write")
    if not 0 <= args.port <= 65535:
        parser.error("port must be 0-65535")
    try:
        with tempfile.TemporaryDirectory(prefix="postbox-ui-") if args.demo else no_demo_dir() as directory:
            path = Path(directory) / "demo.sqlite3" if args.demo else args.db
            if args.demo:
                seed_demo(path)
            with LocalServer(path, port=args.port, writable=args.write, demo=args.demo,
                             local_resume=resume_fields if all(x is not None for x in resume_fields) else None) as server:
                print(f"Open {server.origin}/  [{'write enabled' if args.write else 'read only'}; no online provider calls]", flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (OSError, relay.RelayError, sqlite3.Error) as exc:
        print(f"Agent Postbox UI could not start: {type(exc).__name__}", file=sys.stderr)
        return 2
    return 0


@contextmanager
def no_demo_dir():
    yield None


if __name__ == "__main__":
    raise SystemExit(main())
