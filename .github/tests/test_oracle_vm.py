from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github/scripts'))
from image_catalog import matrix
from image_source_compat import oracle_vm_compat, instance_identity, serialize, verify


class OracleVMTests(unittest.TestCase):
    def test_boot_files_survive_refresh_without_changing_container(self):
        original = (ROOT / 'images_yaml/oracle.yaml').read_text()
        doc = verify(original)
        for _ in range(2):
            oracle_vm_compat(doc)
            instance_identity(doc)
            self.assertEqual(serialize(doc), original)
        for f in doc['files']:
            if f.get('path') in ('/etc/fstab', '/etc/sysconfig/network-scripts/ifcfg-eth0'):
                self.assertEqual(f['types'], ['container'])
        for marker in ('generator: fstab', 'hosted-oracle-efi', 'virtio_scsi', 'BOOT$(echo', 'kernel-uek'):
            self.assertIn(marker, original)

    def test_manual_cloud_only(self):
        catalog = json.loads((ROOT / '.github/image-catalog.json').read_text())
        for release in ('8', '9'):
            rows = matrix(catalog, ROOT.name, 'oracle', kind='vm', exact_release=release, variant='cloud')['include']
            self.assertEqual({r['arch'] for r in rows}, {'amd64', 'arm64'})
        self.assertFalse(any(r['distro'] == 'oracle' for r in matrix(catalog, ROOT.name, kind='vm')['include']))
        for version, variant in [('10','cloud'), ('8','default')]:
            with self.assertRaises(ValueError):
                matrix(catalog, ROOT.name, 'oracle', kind='vm', exact_release=version, variant=variant)
