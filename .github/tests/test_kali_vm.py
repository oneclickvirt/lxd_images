from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github/scripts'))
from image_catalog import matrix
from image_source_compat import kali_vm_compat, instance_identity, serialize, verify


class KaliVMTests(unittest.TestCase):
    def test_efi_kernel_agent_network_and_refresh(self):
        original = (ROOT / 'images_yaml/kali.yaml').read_text()
        doc = verify(original)
        for _ in range(2):
            kali_vm_compat(doc)
            instance_identity(doc)
            self.assertEqual(serialize(doc), original)
        for arch in ('amd64', 'arm64'):
            self.assertTrue(any('linux-image-' + arch in p['packages'] and p['types'] == ['vm']
                                for p in doc['packages']['sets']))
        network = {f['types'][0]: f['content'] for f in doc['files'] if f.get('path') == '/etc/network/interfaces'}
        self.assertIn('auto eth0', network['container'])
        self.assertIn('auto enp5s0', network['vm'])
        for marker in ('lxd-agent', 'generator: fstab', 'grub-install', '--removable', 'image-grow-root'):
            self.assertIn(marker, original)

    def test_manual_build_only(self):
        catalog = json.loads((ROOT / '.github/image-catalog.json').read_text())
        rows = matrix(catalog, ROOT.name, 'kali', kind='vm', exact_release='kali-rolling')['include']
        self.assertEqual({r['arch'] for r in rows}, {'amd64', 'arm64'})
        self.assertFalse(any(r['distro'] == 'kali' for r in matrix(catalog, ROOT.name, kind='vm')['include']))
