#!/usr/bin/env python3
"""Offline compatibility check for two already-reviewed WorkBuddy Skill ZIPs.

Runs their bundled CLIs on a disposable synthetic mailbox only; no provider calls.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ENTRY = 'agent-postbox/scripts/agent_relay.py'
EXPECTED = {ENTRY, 'agent-postbox/SKILL.md', 'agent-postbox/LICENSE'}


def unpack_cli(bundle, destination):
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        if len(names) != len(EXPECTED) or set(names) != EXPECTED:
            raise ValueError('unexpected Skill archive contents')
        info = archive.getinfo(ENTRY)
        if info.file_size > 1024 * 1024:
            raise ValueError('bundled CLI exceeds size limit')
        destination.write_bytes(archive.read(info))


def check(old_zip, new_zip):
    with tempfile.TemporaryDirectory(prefix='Postbox 升级验收 ') as work:
        root = Path(work)
        old_cli, new_cli = root / '旧版 CLI.py', root / '新版 CLI.py'
        unpack_cli(old_zip, old_cli)
        unpack_cli(new_zip, new_cli)
        db = root / '合成 信箱.sqlite3'

        def call(cli, *args, expected=0):
            result = subprocess.run([sys.executable, str(cli), '--db', str(db), *args],
                                    cwd=root, capture_output=True, timeout=20)
            if result.returncode != expected:
                raise ValueError(f'{cli.name}: {args[0]} exit {result.returncode}, expected {expected}')
            return json.loads(result.stdout) if expected == 0 else result.stderr

        def snapshot():
            with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
                return {table: conn.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall()
                        for table in ('groups', 'group_events', 'messages')}, conn.execute('PRAGMA user_version').fetchone()[0]

        def require(condition, detail):
            if not condition:
                raise ValueError(detail)

        require(call(old_cli, 'init')['version'] == 1, 'old ZIP must create schema v1')
        call(old_cli, 'group-create', 'review', '--moderator', 'human', '--member',
             'workbuddy=reviewer', '--member', 'codex=checker', '--topic', '合成测试', '--body', '检查升级。')
        call(old_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'before', '--body', '升级前中文。')
        for task in ('done-task', 'active-task', 'pending-task'):
            call(old_cli, 'send', '--from', 'human', '--to', task, '--id', task, '--body', '合成任务。')
        done = call(old_cli, 'claim', '--to', 'done-task', '--worker', 'worker', '--lease', '3600')
        call(old_cli, 'done', 'done-task', '--token=' + done['token'], '--result', '合成结果。')
        active = call(old_cli, 'claim', '--to', 'active-task', '--worker', 'worker', '--lease', '3600')
        before, version = snapshot()
        require(version == 1, 'expected v1 before upgrade')
        # A normal v2 open migrates a v1 mailbox. Only the disposable fixture is used.
        call(new_cli, 'group-view', 'review')
        after, version = snapshot()
        require(version == 2 and after == before, 'v1 to v2 migration changed existing rows or version is not 2')
        rejected = call(old_cli, 'group-view', 'review', expected=2)
        require(b'v1' in rejected, 'old bundle did not give a v1 compatibility error')
        require(snapshot() == (after, 2), 'old ZIP read rejection mutated data')
        call(old_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'old-write', '--body', '拒绝。', expected=2)
        require(snapshot() == (after, 2), 'old ZIP write rejection mutated data')
        first = call(new_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'after', '--body', '升级后中文。')
        replay = call(new_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'after', '--body', '升级后中文。')
        require(first['created'] and not replay['created'] and first['event'] == replay['event'], 'v2 group replay mismatch')
        view = call(new_cli, 'group-view', 'review')
        require([e['event_id'] for e in view['events']] == ['kickoff', 'before', 'after'], 'unexpected event history')
        call(new_cli, 'done', 'active-task', '--token=' + active['token'], '--result', '迁移后完成。')
        require(call(new_cli, 'show', 'active-task')['status'] == 'done', 'active v1 claim could not finish on v2')
        require(call(new_cli, 'show', 'pending-task')['status'] == 'pending', 'pending task changed')
        require(call(new_cli, 'show', 'done-task')['result'] == '合成结果。', 'legacy completed result changed')
        # Never infer compatible with every future schema from these two specific bundles.
        return {'old_on_v1': 'pass', 'new_on_v1_migration_preserves_rows': 'pass',
                'old_on_v2_read_write_rejected_without_changes': 'pass',
                'new_on_v2_write_and_replay': 'pass', 'legacy_active_claim_completion': 'pass',
                'desktop_import': 'unverified'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--old-zip', required=True, type=Path, help='reviewed schema-v1 Skill ZIP')
    parser.add_argument('--new-zip', required=True, type=Path, help='reviewed schema-v2 Skill ZIP')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(check(args.old_zip, args.new_zip), indent=2))
        return 0
    except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        # No actual paths, message contents or token values are printed.
        print('Upgrade check failed: ' + (str(exc) if type(exc) is ValueError else type(exc).__name__), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
