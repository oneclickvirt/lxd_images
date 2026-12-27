import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import dufs_release_sync as sync


class DufsSyncTests(unittest.TestCase):
    @patch.object(sync.time, 'sleep')
    def test_retry_transient_timeout(self, sleep):
        with patch.object(sync, 'urlopen', side_effect=[TimeoutError(), io.BytesIO(b'{"entries":{}, "sources":{}}')]) as get:
            self.assertEqual(sync.mirror_catalog('https://example.org/__mirror/publish')['sources'], {})
            get.assert_called_with('https://example.org/catalog.json', timeout=5)
            sleep.assert_called_once_with(1)

    @patch.object(sync.time, 'sleep')
    def test_unreachable_never_downloads_or_claims_a_sync(self, sleep):
        env = dict(DUFS_PUBLISH_URL='https://example.org', DUFS_PUBLISH_USER='user', DUFS_PUBLISH_PASSWORD='fixture')
        with patch.dict(os.environ, env), patch.object(sync, 'urlopen', side_effect=TimeoutError) as get, \
                patch.object(sync, 'release_list') as releases, patch.object(sys, 'argv', ['sync','--repository','owner/name']):
            with self.assertRaises(TimeoutError):
                sync.main()
            self.assertEqual(get.call_count, 3)
            releases.assert_not_called()

    def test_invalid_catalog_and_missing_exact_image_fail(self):
        with patch.object(sync, 'urlopen', return_value=io.BytesIO(b'{}')):
            with self.assertRaises(ValueError):
                sync.mirror_catalog('https://example.org')
        with patch.object(sync, 'release_list', return_value=[]), \
                patch.object(sys, 'argv', ['sync','--dry-run','--repository','owner/name','--asset','missing.zip']):
            with self.assertRaises(ValueError):
                sync.main()
