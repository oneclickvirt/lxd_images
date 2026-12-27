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

    def test_bionic_cloud_and_default_start_networkd_without_overriding_explicit_manager(self):
        from repair_vm_archive import enable_bionic_networkd
        from unittest.mock import Mock
        unit = 'systemd-networkd.service'
        target = '/lib/systemd/system/' + unit
        link = '/etc/systemd/system/multi-user.target.wants/' + unit
        guest = Mock()
        guest.is_file.return_value = True
        guest.is_symlink.return_value = guest.exists.return_value = False
        guest.glob_expand.return_value = []
        enable_bionic_networkd(guest)
        guest.ln_s.assert_called_once_with(target, link)
        guest.ln_s.reset_mock()
        for path in (link, '/etc/systemd/system/' + unit):
            guest.is_symlink.side_effect = lambda p: p == path
            enable_bionic_networkd(guest)
        guest.is_symlink.side_effect = None
        guest.is_symlink.side_effect = None
        guest.exists.side_effect = None
        guest.glob_expand.return_value = ['/etc/netplan/10-lxc.yaml']
        guest.is_file.return_value = True
        guest.read_file.return_value = b'network:\n  version: 2\n  ethernets:\n    enp5s0:\n      dhcp4: true\n'
        enable_bionic_networkd(guest)
        guest.ln_s.assert_called_once_with(target, link)
        guest.ln_s.reset_mock()
        guest.read_file.return_value = b'network:\n  version: 2\n  renderer: NetworkManager\n'
        enable_bionic_networkd(guest)
        guest.read_file.return_value = b'network:\n  version: 2\n'
        guest.is_file.return_value = False
        with self.assertRaises(ValueError):
            enable_bionic_networkd(guest)
        guest.ln_s.assert_not_called()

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

    def test_fedora_validates_guest_paths_and_rejects_missing_kernel(self):
        from repair_vm_archive import fix_fedora_boot
        from unittest.mock import Mock
        guest = Mock()
        guest.vfs_uuid.return_value = 'c4134828-377a-4b9d-ab90-b72e97430919'
        guest.glob_expand.return_value = ['/boot/loader/entries/example.conf']
        guest.read_lines.side_effect = lambda p: ['title Example', 'linux /var/cache/lxd-imagebuilder.123/rootfs/boot/vmlinuz-6.17.10-100.fc41.aarch64',
                                                  'initrd /var/cache/lxd-imagebuilder.123/rootfs/boot/initramfs-6.17.10-100.fc41.aarch64.img',
                                                  'options $kernelopts root=/dev/loop0 quiet']
        guest.is_symlink.return_value = False
        fix_fedora_boot(guest, '/dev/sda2')
        content = guest.write.call_args.args[1].decode()
        self.assertIn('linux /boot/vmlinuz-', content)
        self.assertIn('initrd /boot/initramfs-', content)
        self.assertIn('options quiet root=UUID=' + guest.vfs_uuid.return_value, content)
        self.assertNotIn('loop0', content)
        guest.is_file.return_value = False
        with self.assertRaises(ValueError):
            fix_fedora_boot(guest, '/dev/sda2')

    def test_debian_growth_hook_matches_both_builders_and_survives_refresh(self):
        from image_source_compat import vm_root_growth
        for prefix in ('incus', 'lxd'):
            service = prefix + '-growpart.service'
            action = 'cat >/etc/systemd/system/' + service + '\nExecStartPre=-/usr/bin/growpart /dev/sda 2'
            entry = {'types': ['vm'], 'action': action}
            doc = {'actions': [entry]}
            vm_root_growth(doc)
            self.assertIn('/etc/systemd/system/' + service, entry['action'])
            self.assertIn('systemctl enable ' + service, entry['action'])
            self.assertNotIn('/dev/sda', entry['action'])
            self.assertNotIn('SERVICE_NAME', entry['action'])
            first = entry['action']
            vm_root_growth(doc)
            self.assertEqual(first, entry['action'])
