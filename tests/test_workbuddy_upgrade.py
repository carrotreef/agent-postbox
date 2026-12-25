import tempfile
import unittest
import zipfile
from pathlib import Path

from tools import build_workbuddy_skill, check_workbuddy_upgrade


class WorkBuddyUpgradeTests(unittest.TestCase):
    def test_rejects_unexpected_archive_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / 'bad.zip'
            with zipfile.ZipFile(bundle, 'w') as archive:
                archive.writestr('../outside.py', 'not allowed')
            destination = root / 'cli.py'
            with self.assertRaisesRegex(ValueError, 'unexpected Skill archive'):
                check_workbuddy_upgrade.unpack_cli(bundle, destination)
            self.assertFalse(destination.exists())

    def test_rejects_same_v1_bundle_as_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / 'v1.zip'
            bundle.write_bytes(build_workbuddy_skill.build_zip())
            # Main is currently v1; after schema v2 lands, the old fixture is supplied
            # by the documented pinned two-checkout acceptance command instead.
            import agent_relay
            if getattr(agent_relay, 'SCHEMA_VERSION', 1) != 1:
                self.skipTest('v1-specific negative case; use pinned two-ZIP acceptance')
            with self.assertRaisesRegex(ValueError, 'version is not 2'):
                check_workbuddy_upgrade.check(bundle, bundle)
