"""Keep retired images available only through exact manual selections."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
import tempfile
import time
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github/scripts'))
import refresh_image_sources as refresh
import image_catalog
from image_catalog import matrix, preserve_manual_releases, selection, validate


class ManualImageCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = validate(json.loads((ROOT / '.github/image-catalog.json').read_text()))

    def test_retired_leap_versions_are_only_selected_explicitly(self):
        scheduled = matrix(self.catalog, 'lxd_images', distro='opensuse', kind='vm', architecture='arm64')
        self.assertEqual({row['release'] for row in scheduled['include']}, {'16.0', '16.1', 'tumbleweed'})

        for release in ('15.6',):
            with self.subTest(release=release):
                selected = matrix(self.catalog, 'lxd_images', distro='opensuse', kind='vm',
                                  architecture='arm64', exact_release=release)
                self.assertEqual(selected['include'], [{
                    'distro': 'opensuse', 'release': release, 'arch': 'arm64',
                    'runner': 'ubuntu-24.04-arm', 'kind': 'vm',
                }])
                configured = selection(self.catalog, 'opensuse', release)
                self.assertEqual(configured['releases'], [{'release': release, 'version': release}])

    def test_unknown_manual_release_and_duplicate_entries_are_rejected(self):
        with self.assertRaises(ValueError):
            selection(self.catalog, 'opensuse', '15.4')
        duplicate = deepcopy(self.catalog)
        duplicate['distros']['opensuse']['manual_releases'].append({'release': '15.6', 'version': '15.6'})
        with self.assertRaises(ValueError):
            validate(duplicate)
        with self.assertRaises(ValueError):
            matrix(self.catalog, 'lxd_images', distro='opensuse', kind='vm',
                   architecture='arm64', exact_release='15.6', include_manual_releases=False)

    def test_staged_refresh_reads_the_checked_in_manual_catalog(self):
        def upstream(_payload, name):
            entry = deepcopy(self.catalog['distros'][name])
            entry.pop('manual_releases', None)
            return entry

        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(refresh, 'api_json', return_value={'sha': 'a' * 40}), \
             mock.patch.object(refresh, 'release_indexes', return_value={}), \
             mock.patch.object(refresh.subprocess, 'Popen') as popen, \
             mock.patch.object(image_catalog.urllib.request, 'urlopen'), \
             mock.patch.object(image_catalog, 'parse_jobs', side_effect=upstream):
            popen.return_value.wait.return_value = 0
            stage = Path(tmp)
            with mock.patch.object(refresh, 'current_openwrt_for_lxd'), \
                 mock.patch.object(refresh, 'current_el10_boot_for_lxd'):
                refresh.api_json.return_value['content'] = ''
                refresh.prepare(ROOT, stage, 'lxd_images', time.monotonic() + 60)
            catalog = validate(json.loads((stage / '.github/image-catalog.json').read_text()))
            self.assertEqual(catalog['distros']['opensuse']['manual_releases'],
                             self.catalog['distros']['opensuse']['manual_releases'])
            self.assertEqual(catalog['source_commit'], 'a' * 40)

    def test_source_refresh_preserves_retired_releases_and_drops_reintroduced_ones(self):
        fresh = deepcopy(self.catalog)
        previous = deepcopy(self.catalog)
        fresh['distros']['opensuse']['releases'].append({'release': '15.6', 'version': '15.6'})
        fresh['distros']['opensuse']['manual_releases'] = []
        updated = validate(preserve_manual_releases(fresh, previous))
        self.assertEqual(updated['distros']['opensuse'].get('manual_releases', []), [])


if __name__ == '__main__':
    unittest.main()
