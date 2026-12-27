from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from repair_published_selection import select
from repair_vm_archive import enable_keys, repair, validate_disk


class RetainedVMTests(unittest.TestCase):
    name = 'debian_11_bullseye_arm64_cloud_kvm.zip'

    def test_vm_and_container_use_separate_release_tags_and_locks(self):
        vm = dict(name=self.name, size=99, state='uploaded', tag='kvm_images')
        ct = dict(vm, name=self.name.replace('_kvm.', '.'), tag='debian')
        rows = select([vm, ct], vm['name'] + ' ' + ct['name'])['include']
        self.assertEqual([r['kind'] for r in rows], ['vm', 'container'])
        self.assertEqual(rows[0]['runner'], 'ubuntu-24.04-arm')
        self.assertEqual(rows[0]['release'], 'bullseye')
        for bad in (dict(vm, tag='debian'), dict(vm, name=self.name.replace('11', '13')),
                    dict(ct, tag='kvm_images')):
            with self.assertRaises(ValueError):
                select([bad], bad['name'])

    def test_only_correct_global_directive(self):
        config = '#PubkeyAuthentication no\nPubkeyAuthentication no\nPasswordAuthentication no\nMatch User a\n PubkeyAuthentication no\n'
        expected = config.replace('\nPubkeyAuthentication no', '\nPubkeyAuthentication yes')
        self.assertEqual(enable_keys(config), expected)
        self.assertEqual(enable_keys(expected), expected)

    def test_rejected_disk_is_never_opened_by_qemu(self):
        with tempfile.TemporaryDirectory() as tmp, patch('repair_vm_archive.subprocess.run') as run:
            disk = Path(tmp) / 'disk'
            for field in (8, 16, 79):
                data = bytearray(104)
                data[:8] = b'QFI\xfb\0\0\0\3'
                data[28] = 16
                data[field] = 4
                disk.write_bytes(data)
                with self.assertRaises(ValueError):
                    validate_disk(disk)
            run.assert_not_called()

    def test_preserve_metadata_and_original_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / self.name
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('lxd.tar.xz', b'metadata')
                z.writestr('disk.qcow2', b'original')
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                repair(path, 'incus')
            with patch('repair_vm_archive.repair_disk', side_effect=RuntimeError):
                with self.assertRaises(RuntimeError):
                    repair(path, 'lxd')
            self.assertEqual(path.read_bytes(), before)
            with patch('repair_vm_archive.repair_disk', side_effect=lambda d, m: d.write_bytes(b'fixed')):
                repair(path, 'lxd')
            with zipfile.ZipFile(path) as z:
                self.assertEqual(z.read('lxd.tar.xz'), b'metadata')
                self.assertEqual(z.read('disk.qcow2'), b'fixed')
