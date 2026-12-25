#!/usr/bin/env python3
"""Offline compatibility check for already-reviewed WorkBuddy Skill ZIPs.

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


def check_pair(old_zip, new_zip, old_version, new_version):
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

        def snapshot(path=db):
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
                version = conn.execute('PRAGMA user_version').fetchone()[0]
                tables = ('groups', 'group_events', 'messages')
                if version >= 2:
                    tables += ('completion_receipts',)
                return {table: conn.execute(f'SELECT * FROM {table} ORDER BY rowid').fetchall()
                        for table in tables}, version

        def require(condition, detail):
            if not condition:
                raise ValueError(detail)

        require(call(old_cli, 'init')['version'] == old_version, f'old ZIP must create schema v{old_version}')
        call(old_cli, 'group-create', 'review', '--moderator', 'human', '--member',
             'workbuddy=reviewer', '--member', 'codex=checker', '--topic', '合成测试', '--body', '检查升级。')
        call(old_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'before', '--body', '升级前中文。')
        for task in ('done-task', 'active-task', 'pending-task'):
            call(old_cli, 'send', '--from', 'human', '--to', task, '--id', task, '--body', '合成任务。')
        done = call(old_cli, 'claim', '--to', 'done-task', '--worker', 'worker', '--lease', '3600')
        call(old_cli, 'done', 'done-task', '--token=' + done['token'], '--result', '合成结果。')
        active = call(old_cli, 'claim', '--to', 'active-task', '--worker', 'worker', '--lease', '3600')
        before, version = snapshot()
        require(version == old_version, 'unexpected schema before upgrade')
        backup = root / 'pre-upgrade.sqlite3'
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(backup)) as saved:
                source.backup(saved)
        require(snapshot(backup) == (before, old_version), 'backup differs before migration')
        # A normal new-version open migrates the disposable legacy mailbox.
        call(new_cli, 'group-view', 'review')
        after, version = snapshot()
        require(version == new_version and all(after[k] == rows for k, rows in before.items()),
                f'migration changed existing rows or version is not {new_version}')
        if old_version == 1:
            require(after['completion_receipts'] == [], 'v1 migration fabricated completion receipts')
        rejected = call(old_cli, 'group-view', 'review', expected=2)
        if old_version == 1:
            require(b'v1' in rejected, 'old bundle did not give a v1 compatibility error')
        else:
            require(b'not a supported Agent Relay mailbox' in rejected, 'v2 bundle did not reject unsupported schema')
        require(snapshot() == (after, new_version), 'old ZIP read rejection mutated data')
        call(old_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'old-write', '--body', '拒绝。', expected=2)
        require(snapshot() == (after, new_version), 'old ZIP write rejection mutated data')
        first = call(new_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'after', '--body', '升级后中文。')
        replay = call(new_cli, 'group-post', 'review', '--from', 'workbuddy', '--id', 'after', '--body', '升级后中文。')
        require(first['created'] and not replay['created'] and first['event'] == replay['event'], 'new-version group replay mismatch')
        view = call(new_cli, 'group-view', 'review')
        require([e['event_id'] for e in view['events']] == ['kickoff', 'before', 'after'], 'unexpected event history')
        call(new_cli, 'done', 'active-task', '--token=' + active['token'], '--result', '迁移后完成。')
        require(call(new_cli, 'show', 'active-task')['status'] == 'done', 'active legacy claim could not finish after migration')
        require(call(new_cli, 'show', 'pending-task')['status'] == 'pending', 'pending task changed')
        require(call(new_cli, 'show', 'done-task')['result'] == '合成结果。', 'legacy completed result changed')
        if old_version == 2:
            retry = call(new_cli, 'done', 'done-task', '--token=' + done['token'], '--result', '合成结果。')
            require(not retry['created'], 'v2 completion receipt lost after migration')
        else:
            call(new_cli, 'done', 'done-task', '--token=' + done['token'], '--result', '合成结果。', expected=2)
        require(snapshot(backup) == (before, old_version), 'pre-upgrade backup changed')
        # Restore to a separate disposable path and verify the matching old CLI can read it.
        restored = root / 'restored.sqlite3'
        with closing(sqlite3.connect(backup.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(restored)) as dest:
                source.backup(dest)
        result = subprocess.run([sys.executable, str(old_cli), '--db', str(restored), 'group-view', 'review'],
                                cwd=root, capture_output=True, timeout=20)
        require(result.returncode == 0 and snapshot(restored) == (before, old_version), 'restored backup unreadable by old CLI')
        # Never infer compatible with every future schema from these two specific bundles.
        return {f'old_on_v{old_version}': 'pass',
                f'new_on_v{old_version}_migration_preserves_rows': 'pass',
                f'old_on_v{new_version}_read_write_rejected_without_changes': 'pass',
                f'new_on_v{new_version}_write_and_replay': 'pass',
                'legacy_active_claim_completion': 'pass',
                'completion_receipt_semantics': 'pass',
                'separate_restored_backup': 'pass',
                'desktop_import': 'unverified'}


def check(old_zip, new_zip):
    """Retain the historical two-ZIP v1→v2 check."""
    return check_pair(old_zip, new_zip, 1, 2)


def check_matrix(v1_zip, v2_zip, v3_zip):
    return {'v1_to_v2': check_pair(v1_zip, v2_zip, 1, 2),
            'v1_to_v3': check_pair(v1_zip, v3_zip, 1, 3),
            'v2_to_v3': check_pair(v2_zip, v3_zip, 2, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--old-zip', required=True, type=Path, help='reviewed schema-v1 Skill ZIP')
    parser.add_argument('--new-zip', required=True, type=Path, help='reviewed schema-v2 Skill ZIP')
    parser.add_argument('--v3-zip', type=Path, help='also check reviewed schema-v3 Skill ZIP')
    args = parser.parse_args(argv)
    try:
        report = (check_matrix(args.old_zip, args.new_zip, args.v3_zip) if args.v3_zip else check(args.old_zip, args.new_zip))
        print(json.dumps(report, indent=2))
        return 0
    except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        # No actual paths, message contents or token values are printed.
        print('Upgrade check failed: ' + (str(exc) if type(exc) is ValueError else type(exc).__name__), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
