"""Source failures must not overwrite validated definitions or release indexes."""
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import append_image_actions as hooks
import refresh_image_sources as refresh
from verify_image_definitions import verify


DEFINITION = "image:\n  distribution: fixture\nsource:\n  downloader: fixture\nactions: []\nmappings:\n  architecture_map: {}\n"


class ImageSourceRefreshTests(unittest.TestCase):
    def test_published_recipes_keep_oracle_container_labels_and_suse_storage_fixes(self):
        recipes = SCRIPTS.parents[1] / 'images_yaml'
        oracle = verify((recipes / 'oracle.yaml').read_text())
        hook, = [a for a in oracle['actions'] if 'setfattr -h -x security.selinux' in a['action']]
        self.assertEqual(hook['types'], ['container'])
        suse = verify((recipes / 'opensuse.yaml').read_text())
        drivers, = [f for f in suse['files'] if f.get('path') == '/etc/dracut.conf.d/50-hosted-storage.conf']
        self.assertEqual(drivers['types'], ['vm'])
        self.assertTrue({'virtio_scsi', 'virtio_blk', 'sd_mod'}.issubset(drivers['content'].split()))

    def test_lxd_el10_vm_boot_follows_the_maintained_hook_without_replacing_other_releases(self):
        for distro in ('almalinux', 'rockylinux'):
            with self.subTest(distro=distro):
                path = self.root / 'images_yaml' / (distro + '.yaml')
                legacy = verify(DEFINITION)
                legacy['actions'] = [
                    {'trigger': 'post-files', 'types': ['vm'], 'releases': [9], 'action': 'existing EL9 boot'},
                    {'trigger': 'post-files', 'types': ['container'], 'releases': [10], 'action': 'existing EL10 container'},
                ]
                path.write_text(hooks.serialize(legacy))
                maintained = verify(DEFINITION)
                maintained['actions'] = [{'trigger': 'post-files', 'types': ['vm'], 'releases': [10],
                                          'action': 'dracut --kver "$kver"\nmenuentry root=${DISTROBUILDER_ROOT_UUID}\n'}]
                payload = hooks.serialize(maintained)
                refresh.current_el10_boot_for_lxd(self.root, distro, payload)
                first = path.read_bytes()
                refresh.current_el10_boot_for_lxd(self.root, distro, payload)
                self.assertEqual(first, path.read_bytes())
                actual = verify(path.read_text())
                self.assertEqual(actual['actions'][:2], legacy['actions'])
                self.assertEqual(actual['actions'][2]['types'], ['vm'])
                self.assertEqual(actual['actions'][2]['releases'], [10])
                self.assertIn('${LXD_IMAGEBUILDER_ROOT_UUID}', actual['actions'][2]['action'])
                maintained['actions'][0]['action'] += '# latest vendor boot change\n'
                refresh.current_el10_boot_for_lxd(self.root, distro, hooks.serialize(maintained))
                self.assertEqual(len(verify(path.read_text())['actions']), 3)
                self.assertIn('latest vendor boot change', path.read_text())

    def test_shared_el9_el10_bls_hook_only_replaces_el10_and_keeps_kernel_recovery(self):
        for distro in ('almalinux', 'rockylinux'):
            with self.subTest(distro=distro):
                path = self.root / 'images_yaml' / (distro + '.yaml')
                source = verify(DEFINITION)
                source['actions'] = [
                    {'trigger': 'post-files', 'types': ['vm'], 'releases': [9, '10'],
                     'action': 'grub2-mkconfig -o old'},
                    {'trigger': 'post-files', 'types': ['vm'], 'action': '# hosted-rpm-efi-forwarder'},
                ]
                path.write_text(hooks.serialize(source))
                source['actions'][0]['action'] = """GRUB_ENABLE_BLSCFG=true
grub2-mkconfig -o "${target}"
grubby --update-kernel=/boot/vmlinuz-${kver} --args="root=${DISTROBUILDER_ROOT_UUID} ro"
dracut --kver "${kver}" -f
"""
                payload = hooks.serialize(source)
                for _ in range(2):
                    refresh.current_el10_boot_for_lxd(self.root, distro, payload)
                    hooks.normalize_el_boot(path)
                    old, current, forwarder = verify(path.read_text())['actions']
                    self.assertEqual(old['releases'], [9])
                    self.assertEqual(old['action'], 'grub2-mkconfig -o old')
                    self.assertEqual(current['releases'], [10])
                    self.assertIn('LXD_IMAGEBUILDER_ROOT_UUID', current['action'])
                    self.assertNotIn('DISTROBUILDER_', current['action'])
                    self.assertIn('hosted-compatible-bls', current['action'])
                    self.assertIn('/usr/lib/modules/', current['action'])
                    self.assertIn('hosted-rpm-efi-forwarder', forwarder['action'])
                before = path.read_bytes()
                source['actions'].append(source['actions'][0].copy())
                with self.assertRaisesRegex(ValueError, 'boot hook contract changed'):
                    refresh.current_el10_boot_for_lxd(self.root, distro, hooks.serialize(source))
                self.assertEqual(path.read_bytes(), before)

    def test_changed_el10_boot_contract_retains_the_existing_recipe(self):
        for distro in ('almalinux', 'rockylinux'):
            with self.subTest(distro=distro):
                path = self.root / 'images_yaml' / (distro + '.yaml')
                before = path.read_bytes()
                with self.assertRaisesRegex(ValueError, 'boot hook contract changed'):
                    refresh.current_el10_boot_for_lxd(self.root, distro, DEFINITION)
                self.assertEqual(path.read_bytes(), before)

    def test_el10_boot_precedes_an_already_installed_efi_forwarder(self):
        for distro in ('almalinux', 'rockylinux'):
            with self.subTest(distro=distro):
                path = self.root / 'images_yaml' / (distro + '.yaml')
                document = verify(DEFINITION)
                document['actions'] = [{'trigger': 'post-files', 'types': ['vm'],
                                        'action': '# hosted-rpm-efi-forwarder\ntest -s /boot/grub2/grub.cfg\n'}]
                path.write_text(hooks.serialize(document))
                maintained = verify(DEFINITION)
                maintained['actions'] = [{'trigger': 'post-files', 'types': ['vm'], 'releases': [10],
                                          'action': 'dracut --kver "$kver"\nmenuentry boot\n'}]
                for _ in range(2):
                    refresh.current_el10_boot_for_lxd(self.root, distro, hooks.serialize(maintained))
                actions = verify(path.read_text())['actions']
                self.assertEqual(len(actions), 2)
                self.assertIn('menuentry', actions[0]['action'])
                self.assertIn('hosted-rpm-efi-forwarder', actions[1]['action'])

    def test_file_permissions_survive_yaml_refresh_without_decimal_conversion(self):
        for mode in ['0600', '0440', '0755', '644']:
            document = verify(DEFINITION + 'files:\n- path: /fixture\n  mode: ' + mode + '\n')
            self.assertEqual(document['files'][0]['mode'], mode)
            refreshed = hooks.serialize(document)
            self.assertEqual(verify(refreshed)['files'][0]['mode'], mode)
            self.assertEqual(hooks.serialize(verify(refreshed)), refreshed)

    def test_invalid_decimal_permissions_fail_before_build(self):
        for mode in ['384', '288', '493', 'not-a-mode']:
            with self.assertRaisesRegex(ValueError, 'octal permission'):
                verify(DEFINITION + 'files:\n- path: /fixture\n  mode: ' + mode + '\n')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        definitions = self.root / "images_yaml"
        definitions.mkdir()
        for distro in refresh.DISTROS:
            (definitions / (distro + ".yaml")).write_text(DEFINITION)
        # VM normalization expects the two boot hooks in the real upstream recipe.
        openwrt = verify(DEFINITION)
        openwrt['actions'] = [
            {'trigger': 'post-files', 'types': ['vm'], 'architectures': [arch],
             'action': '#!/bin/sh\ntarget=/boot/efi/' + target + '/grub.cfg\nsed -i "s#root=[^ ]*#root=${DISTROBUILDER_ROOT_PARTUUID}#g" "${target}"\n'}
            for arch, target in [('x86-64', 'boot/grub'), ('armsr-armv8', 'efi/openwrt')]]
        (definitions / 'openwrt.yaml').write_text(hooks.serialize(openwrt))
        (self.root / "all_images.txt").write_text("previous-valid-index\n")

    def tearDown(self):
        self.directory.cleanup()

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_hooks_follow_actions_even_when_mappings_is_last(self):
        path = self.root / "images_yaml/openwrt.yaml"
        path.write_text(DEFINITION)
        hook = self.root / "hook.text"
        hook.write_text('- trigger: post-packages\n  action: |\n    #!/bin/sh\n    echo fixture\n')
        hooks.append(path, hook)
        hooks.append(path, hook)
        document = verify(path.read_text())
        self.assertEqual(len(document["actions"]), 1)
        self.assertEqual(document["mappings"], {"architecture_map": {}})

    def test_oracle_normalization_retains_gpg_and_all_variants(self):
        path = self.root / "images_yaml/oracle.yaml"
        path.write_text(DEFINITION + 'packages:\n  repositories:\n  - name: AppStream\n    variants: [cloud]\n    url: |\n      baseurl=http://yum.oracle.com/repo/OracleLinux/OL{{ image.release }}/appstream/$basearch/\n      enabled=1\n      gpgcheck=1\n')
        hooks.normalize_oracle(path)
        document = verify(path.read_text())
        repository = document["packages"]["repositories"][0]
        self.assertNotIn("variants", repository)
        self.assertIn("https://yum.oracle.com/", repository["url"])
        self.assertIn("gpgcheck=1", repository["url"])
        self.assertEqual(document["source"]["url"], "https://yum.oracle.com/ISOS/OracleLinux")
        original = path.read_bytes()
        path.write_bytes(original.replace(b"gpgcheck=1", b"gpgcheck=0"))
        rejected = path.read_bytes()
        with self.assertRaises(ValueError):
            hooks.normalize_oracle(path)
        self.assertEqual(path.read_bytes(), rejected)

    def test_el10_network_normalization_is_stable_and_preserves_el8_el9(self):
        path = self.root / 'images_yaml/almalinux.yaml'
        path.write_text(DEFINITION.replace('actions: []', 'actions:\n- trigger: post-files\n  types: [container]\n  releases: [9]\n  action: printf "dhcp=dhclient"') + 'packages:\n  sets:\n  - action: install\n    packages: [curl, dhclient]\n  - action: install\n    packages: [NetworkManager]\n    types: [container]\n    releases: [9]\n')
        hooks.normalize_el10(path)
        document = verify(path.read_text())
        for entry in document['packages']['sets']:
            if 'dhclient' in entry['packages']:
                self.assertEqual(set(map(str, entry['releases'])), {'8', '9'})
            if 'NetworkManager' in entry['packages']:
                self.assertIn('10', list(map(str, entry['releases'])))
        self.assertTrue(any('dhcp=internal' in e['action'] and e['releases'] == ['10'] for e in document['actions']))
        normalized = path.read_bytes()
        hooks.normalize_el10(path)
        self.assertEqual(path.read_bytes(), normalized)

    def test_el10_veth_needs_udev_before_networkmanager_can_start_dhcp(self):
        for distro in ('almalinux', 'rockylinux'):
            with self.subTest(distro=distro):
                path = self.root / 'images_yaml' / (distro + '.yaml')
                path.write_text(DEFINITION + 'packages:\n  sets:\n  - action: install\n    packages: [systemd-udev]\n    types: [vm]\n')
                hooks.normalize_el10(path)
                snapshot = path.read_bytes()
                hooks.normalize_el10(path)
                self.assertEqual(path.read_bytes(), snapshot)
                for recipe in (path, SCRIPTS.parents[1] / 'images_yaml' / path.name):
                    sets = verify(recipe.read_text())['packages']['sets']
                    matches = [s for s in sets if 'systemd-udev' in s['packages'] and s.get('types') == ['container']]
                    expected = {'action': 'install', 'packages': ['systemd-udev'],
                                'types': ['container'], 'releases': ['10']}
                    # The final Rocky recipe also runs rocky_download_budget.
                    if distro == 'rockylinux' and recipe != path:
                        expected['flags'] = ['--setopt=minrate=262144', '--setopt=timeout=30', '--setopt=retries=3']
                    self.assertEqual(matches, [expected])
                path.write_text(DEFINITION + 'packages:\n  sets:\n  - action: install\n    packages: [systemd-udev]\n')
                hooks.normalize_el10(path)
                self.assertEqual(len(verify(path.read_text())['packages']['sets']), 1)

    def test_default_el10_container_gets_a_private_networkmanager_keyfile(self):
        import configparser
        for distro in ('almalinux', 'rockylinux', 'oracle'):
            with self.subTest(distro=distro):
                path = self.root / 'images_yaml' / (distro + '.yaml')
                path.write_text(DEFINITION)
                hooks.normalize_el10(path)
                snapshot = path.read_bytes()
                hooks.normalize_el10(path)
                self.assertEqual(path.read_bytes(), snapshot)
                profiles = [entry for entry in verify(path.read_text()).get('files', [])
                            if entry.get('path', '').endswith('ocv-eth0.nmconnection')]
                if distro == 'oracle':
                    self.assertFalse(profiles)
                    continue
                self.assertEqual(len(profiles), 1)
                entry = profiles[0]
                self.assertEqual((entry['types'], entry['variants'], entry['releases'], entry['mode']),
                                 (['container'], ['default'], ['10'], '0600'))
                config = configparser.ConfigParser()
                config.read_string(entry['content'])
                self.assertEqual(config['connection']['interface-name'], 'eth0')
                self.assertTrue(config.getboolean('connection', 'autoconnect'))
                self.assertEqual(config['ipv4']['method'], 'auto')
                self.assertEqual(config['ipv6']['method'], 'auto')

    def test_el10_dhclient_normalization_covers_rocky_and_oracle_defaults(self):
        rocky = self.root / 'images_yaml/rockylinux.yaml'
        rocky_actions = chr(10).join([
            'actions:', '- trigger: post-files', '  types: [container]',
            "  action: 'printf dhcp=dhclient'",
        ])
        rocky_packages = chr(10).join([
            'packages:', '  sets:', '  - action: install', '    packages: [curl, dhclient]',
        ])
        rocky.write_text(DEFINITION.replace('actions: []', rocky_actions) + rocky_packages + chr(10))
        hooks.normalize_el10(rocky)
        rocky_doc = verify(rocky.read_text())
        self.assertNotIn('dhclient', next(s for s in rocky_doc['packages']['sets'] if 'curl' in s['packages'])['packages'])
        self.assertTrue(any(s['packages'] == ['dhclient'] and set(map(str, s['releases'])) == {'8', '9'}
                            for s in rocky_doc['packages']['sets']))
        actions = [a for a in rocky_doc['actions'] if 'dhcp=' in a['action']]
        self.assertEqual({tuple(map(str, a['releases'])) for a in actions}, {('8', '9'), ('10',)})
        self.assertTrue(any('dhcp=internal' in a['action'] and list(map(str, a['releases'])) == ['10'] for a in actions))

        oracle = self.root / 'images_yaml/oracle.yaml'
        oracle_packages = chr(10).join([
            'packages:', '  sets:', '  - action: install', '    packages: [curl, dhclient]',
        ])
        oracle.write_text(DEFINITION + oracle_packages + chr(10))
        hooks.normalize_el10(oracle)
        oracle_doc = verify(oracle.read_text())
        self.assertNotIn('dhclient', next(s for s in oracle_doc['packages']['sets'] if 'curl' in s['packages'])['packages'])
        self.assertTrue(any(s['packages'] == ['dhclient'] and set(map(str, s['releases'])) == {'8', '9'}
                            for s in oracle_doc['packages']['sets']))

    def test_arm_bootloader_selector_and_mirror_recovery_survive_refresh(self):
        import image_source_compat
        alma = self.root / 'images_yaml/almalinux.yaml'
        alma.write_text(DEFINITION + 'packages:\n  sets:\n  - action: install\n    packages: [grub2-efi-aarch64]\n    architectures: [aaarch64]\n    types: [vm]\n')
        arch = self.root / 'images_yaml/archlinux.yaml'
        arch.write_text(DEFINITION.replace('actions: []', 'actions:\n- trigger: post-unpack\n  action: pacman -Sy --needed --noconfirm archlinux-keyring'))
        image_source_compat.normalize(self.root)
        self.assertEqual(verify(alma.read_text())['packages']['sets'][0]['architectures'], ['aarch64'])
        self.assertEqual(verify(alma.read_text())['packages']['sets'][0]['packages'], ['grub2-efi-aa64'])
        actions = verify(arch.read_text())['actions']
        self.assertEqual(actions[0]['architectures'], ['aarch64'])
        self.assertIn('https://ca.us.mirror.archlinuxarm.org/$arch/$repo', actions[0]['action'])
        self.assertIn('https://de3.mirror.archlinuxarm.org/$arch/$repo', actions[0]['action'])
        self.assertNotIn('SigLevel', actions[0]['action'])
        self.assertTrue(actions[1]['action'].startswith('pacman'))
        before = self.snapshot()
        image_source_compat.normalize(self.root)
        self.assertEqual(before, self.snapshot())

    def test_oracle_installer_default_target_is_replaced_after_every_refresh(self):
        import image_source_compat
        image_source_compat.normalize(self.root)
        actions = verify((self.root / 'images_yaml/oracle.yaml').read_text())['actions']
        hook = next(a for a in actions if 'hosted-oracle-runtime-target' in a['action'])
        self.assertEqual(hook['trigger'], 'post-packages')
        self.assertIn('systemctl set-default multi-user.target', hook['action'])
        self.assertNotIn('variants', hook)
        before = self.snapshot()
        image_source_compat.normalize(self.root)
        self.assertEqual(before, self.snapshot())


    def test_suse_leap_161_and_tumbleweed_network_refresh(self):
        from image_source_compat import opensuse_network
        original = verify((SCRIPTS.parents[1] / 'images_yaml/opensuse.yaml').read_text())
        original['actions'] = [entry for entry in original['actions'] if 'enable wicked.service' not in entry['action']]
        entries = original['files'] + original['packages']['sets'] + original['actions']
        for entry in entries:
            if '16.0' in map(str, entry.get('releases', [])):
                entry['releases'] = [r for r in entry['releases'] if str(r) != '16.1']
        opensuse_network(original)
        dhcp = next(e for e in entries if e.get('name') == 'eth0.network')
        resolver = next(e for e in entries if 'stub-resolv.conf' in e.get('action', ''))
        dracut = next(e for e in entries if 'dracut' in e.get('packages', []))
        for entry in (dhcp, resolver, dracut):
            self.assertIn('16.1', map(str, entry['releases']))
        self.assertNotIn('cloud', dhcp['variants'])
        self.assertEqual([a['releases'] for a in original['actions'] if 'enable wicked.service' in a['action']], [['tumbleweed', '15.6']])
        before = hooks.serialize(original)
        opensuse_network(original)
        self.assertEqual(before, hooks.serialize(original))

    def test_retained_leap_network_when_upstream_drops_legacy_templates(self):
        from image_source_compat import opensuse_network
        document = verify(DEFINITION)
        opensuse_network(document)
        first = hooks.serialize(document)
        opensuse_network(document)
        self.assertEqual(hooks.serialize(document), first)
        self.assertEqual([(f['name'], f['types']) for f in document['files']],
                         [('ifcfg-eth0', ['container']), ('ifcfg-eth0', ['vm']), ('ifcfg-enp5s0', ['vm'])])
        for rule in document['files']:
            self.assertEqual(rule['releases'], ['15.6'])
            self.assertIn("BOOTPROTO='dhcp'", rule['content'])
        self.assertTrue(any('/var/run/netconfig/resolv.conf' in a['action'] and a['releases'] == ['15.6']
                            for a in document['actions']))

    def test_suse_dns_template_target_and_vendor_ssh_defaults_survive_refresh(self):
        import image_source_compat
        path = self.root / 'images_yaml/opensuse.yaml'
        document = verify(path.read_text())
        document['actions'] = [
            {'trigger': 'post-packages', 'variants': ['cloud'],
             'action': 'systemctl enable cloud-init.service cloud-config.service cloud-final.service'},
            {'trigger': 'post-packages', 'releases': ['16.0'],
             'action': 'ln -sf ../run/systemd/resolve/stub-resolv.conf /etc/resolv.conf'},
            {'trigger': 'post-files', 'types': ['container'],
             'action': '# hosted-consumer-dns-file\nrm /etc/resolv.conf; touch /etc/resolv.conf'},
        ]
        path.write_text(hooks.serialize(document))
        image_source_compat.normalize(self.root)
        actions = verify((self.root / 'images_yaml/opensuse.yaml').read_text())['actions']
        cloud = next(a for a in actions if 'systemctl enable cloud-init' in a['action'])
        self.assertIn('cloud-init-local.service', cloud['action'])
        self.assertEqual(cloud['variants'], ['cloud'])
        self.assertTrue(any('ln -sf ../run/systemd/resolve/stub-resolv.conf' in a['action'] for a in actions))
        ssh = next(a for a in actions if 'hosted-suse-ssh-defaults' in a['action'])
        dns = [a for a in actions if 'hosted-consumer-dns-file' in a['action']]
        self.assertEqual(ssh['trigger'], 'post-packages')
        self.assertIn('cp /usr/etc/ssh/sshd_config /etc/ssh/sshd_config', ssh['action'])
        self.assertIn('ExecStartPre=/usr/bin/ssh-keygen -A', ssh['action'])
        self.assertIn('systemctl enable sshd', ssh['action'])
        sets = verify((self.root / 'images_yaml/opensuse.yaml').read_text())['packages']['sets']
        self.assertTrue(any(set(entry['packages']) >= {'openssh-server', 'curl', 'ca-certificates'}
                            and not entry.get('variants') for entry in sets))
        if image_source_compat.NATIVE_IMAGE_ARCHIVES:
            self.assertEqual(dns, [])
        else:
            self.assertEqual(len(dns), 1)
            self.assertEqual(dns[0]['types'], ['container'])
            self.assertIn('touch /etc/resolv.conf', dns[0]['action'])
            self.assertNotIn('NETCONFIG_DNS_POLICY', dns[0]['action'])
        previous = self.snapshot()
        image_source_compat.normalize(self.root)
        self.assertEqual(previous, self.snapshot())

    def test_native_resolver_links_survive_compatibility_refresh(self):
        import image_source_compat
        for distro in ('debian', 'ubuntu', 'gentoo'):
            path = self.root / ('images_yaml/' + distro + '.yaml')
            document = verify(path.read_text())
            original = {'trigger': 'post-files', 'types': ['container'],
                        'action': 'ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf'}
            destructive = {'trigger': 'post-files', 'types': ['container'],
                           'action': '# hosted-consumer-dns-file\nrm /etc/resolv.conf; touch /etc/resolv.conf'}
            document['actions'] = [original, destructive]
            path.write_text(hooks.serialize(document))
        with mock.patch.object(image_source_compat, 'NATIVE_IMAGE_ARCHIVES', True):
            image_source_compat.normalize(self.root)
            for distro in ('debian', 'ubuntu', 'gentoo'):
                actions = verify((self.root / ('images_yaml/' + distro + '.yaml')).read_text())['actions']
                self.assertFalse(any('hosted-consumer-dns-file' in entry['action'] for entry in actions))
                self.assertTrue(any('ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf' in entry['action']
                                    for entry in actions))
            previous = self.snapshot()
            image_source_compat.normalize(self.root)
            self.assertEqual(previous, self.snapshot())

    def test_dangling_run_resolver_becomes_a_writable_consumer_target(self):
        import image_source_compat
        import subprocess
        with mock.patch.object(image_source_compat, 'NATIVE_IMAGE_ARCHIVES', False):
            image_source_compat.normalize(self.root)
        actions = verify((self.root / 'images_yaml/ubuntu.yaml').read_text())['actions']
        hook = next(a['action'] for a in actions if 'hosted-consumer-dns-file' in a['action'])
        directory = self.root / 'resolver-fixture'
        directory.mkdir()
        resolver = directory / 'resolv.conf'
        for target in ['/run/netconfig/resolv.conf', '../run/systemd/resolve/stub-resolv.conf',
                       '/var/run/netconfig/resolv.conf', '../var/run/netconfig/resolv.conf']:
            resolver.unlink(missing_ok=True)
            resolver.symlink_to(target)
            subprocess.run(['sh', '-c', hook.replace('/etc/resolv.conf', str(resolver))], check=True, timeout=5)
            self.assertFalse(resolver.is_symlink())
            resolver.write_text('nameserver 10.0.0.1\n')
            subprocess.run(['sh', '-c', hook.replace('/etc/resolv.conf', str(resolver))], check=True, timeout=5)
            self.assertEqual(resolver.read_text(), 'nameserver 10.0.0.1\n')

    def test_vm_kernel_core_layout_recovers_missing_boot_image_and_preserves_existing(self):
        import image_source_compat
        import subprocess
        import re
        image_source_compat.normalize(self.root)
        actions = verify((self.root / 'images_yaml/centos.yaml').read_text())['actions']
        hook = next(a for a in actions if 'hosted-rpm-kernel-image' in a['action'])
        self.assertEqual(hook['types'], ['vm'])
        folder = self.root / 'kernel-fixture'
        (folder / 'usr/lib/modules/test-kernel').mkdir(parents=True)
        (folder / 'lib/modules').mkdir(parents=True)
        kernel = folder / 'usr/lib/modules/test-kernel/vmlinuz'
        kernel.write_bytes(b'vendor kernel fixture')
        command = re.sub(r'/usr/lib/modules/|/lib/modules/|/boot', lambda match: str(folder) + match.group(), hook['action'])
        subprocess.run(['sh', '-c', command], check=True, timeout=5)
        output = folder / 'boot/vmlinuz-test-kernel'
        self.assertEqual(output.read_bytes(), kernel.read_bytes())
        output.write_bytes(b'existing boot image')
        subprocess.run(['sh', '-c', command], check=True, timeout=5)
        self.assertEqual(output.read_bytes(), b'existing boot image')


    def test_upstream_compatibility_retains_signatures_and_is_idempotent(self):
        import image_source_compat
        fedora=self.root/'images_yaml/fedora.yaml'
        fedora.write_text(DEFINITION.replace('downloader: fixture','downloader: fedora-http\n  url: https://dl.fedoraproject.org/pub/fedora/linux/releases'))
        alma=self.root/'images_yaml/almalinux.yaml'
        alma.write_text(DEFINITION.replace('actions: []', 'actions:\n- trigger: post-files\n  releases: [10]\n  types: [vm]\n  action: |\n    # Track down the kernel\n    kernel_path=$(find /boot -name "vmlinuz-${kver}" || true)'))
        gentoo=self.root/'images_yaml/gentoo.yaml'
        gentoo.write_text(DEFINITION.replace('actions: []', 'actions: []')+'packages:\n  sets:\n  - action: install\n    packages: [app-admin/sudo]\n')
        centos_lines = [
            'actions:', '- trigger: post-unpack', '  action: |', '    cat <<EOF',
            '    baseurl=https://mirror1.hs-esslingen.de/pub/Mirrors/centos-stream/$stream/BaseOS/$basearch/os/',
            '    baseurl=https://mirror1.hs-esslingen.de/pub/Mirrors/centos-stream/$stream/AppStream/$basearch/os/',
            '    baseurl=https://mirror1.hs-esslingen.de/pub/Mirrors/centos-stream/SIGs/$stream/extras/$basearch/extras-common',
            '    gpgcheck=1', '    EOF',
        ]
        centos=self.root/'images_yaml/centos.yaml'
        centos.write_text(DEFINITION.replace('actions: []', chr(10).join(centos_lines)))
        image_source_compat.normalize(self.root)
        normalized=self.snapshot()
        image_source_compat.normalize(self.root)
        self.assertEqual(self.snapshot(),normalized)
        self.assertEqual(verify(fedora.read_text())['source']['url'],'https://kojipkgs.fedoraproject.org')
        self.assertIn('/usr/lib/modules/',verify(alma.read_text())['actions'][0]['action'])
        openssh=[s for s in verify(gentoo.read_text())['packages']['sets'] if 'net-misc/openssh' in s['packages']]
        self.assertEqual(len(openssh),1)
        self.assertTrue(any('rc-update add sshd default' in a['action'] for a in verify(gentoo.read_text())['actions']))
        centos_action=verify(centos.read_text())['actions'][0]['action']
        self.assertNotIn('mirror1.hs-esslingen.de',centos_action)
        self.assertEqual(centos_action.count('https://mirror.stream.centos.org/'),3)
        self.assertIn('gpgcheck=1',centos_action)

    def test_almalinux_bls_normalization_preserves_efi_wrapper_and_is_idempotent(self):
        path = self.root / 'images_yaml/almalinux.yaml'
        source = '''image:
  distribution: almalinux
source:
  downloader: fixture
actions:
- trigger: post-files
  types: [vm]
  releases: [9]
  action: |
    #!/bin/sh
    set -eu
    target=/boot/efi/EFI/almalinux/grub.cfg
    grub2-mkconfig -o "${target}"
    grubby --update-kernel=/boot/vmlinuz-${kver} --args="root=${DISTROBUILDER_ROOT_UUID} ro"
mappings:
  architecture_map: {}
'''
        path.write_text(source)
        hooks.normalize_el_boot(path)
        normalized_action = verify(path.read_text())['actions'][0]['action']
        self.assertIn('target=/boot/grub2/grub.cfg', normalized_action)
        self.assertNotIn('target=/boot/efi/EFI/almalinux/grub.cfg', normalized_action)
        self.assertIn('hosted-compatible-bls', normalized_action)
        self.assertIn('kernel="/boot/vmlinuz-${kver}"', normalized_action)
        normalized = path.read_bytes()
        hooks.normalize_el_boot(path)
        self.assertEqual(path.read_bytes(), normalized)

    def test_failed_partial_source_refresh_preserves_every_original(self):
        before = self.snapshot()

        def failure(root, stage, repo, deadline):
            (stage / "oracle.yaml").write_text("incomplete download")
            raise RuntimeError("fixture transport failure")

        result = refresh.refresh(self.root, "lxc_amd64_images", prepare_stage=failure)
        self.assertEqual(result["status"], "deferred")
        self.assertTrue(result["used_validated_fallback"])
        self.assertEqual(self.snapshot(), before)

    def test_invalid_baseline_cannot_be_reported_as_fallback_success(self):
        (self.root / "images_yaml/openwrt.yaml").write_text("actions: [broken\n")
        with self.assertRaises(Exception):
            refresh.refresh(self.root, "lxc_amd64_images", prepare_stage=lambda *args: [])

    def test_generator_timeout_uses_validated_fallback_without_file_changes(self):
        scripts = self.root / ".github/scripts"
        scripts.mkdir(parents=True)
        for name in ["append_image_actions.py", "verify_image_definitions.py", "ci_network.sh", "image_catalog.py", "image_source_compat.py", "image_ssh_identity.py", "vm_root_growth.py"]:
            shutil.copy2(SCRIPTS / name, scripts / name)
        (scripts / "refresh_image_definitions.sh").write_text("#!/bin/bash\nsleep 30\n")
        for name in ["bash_insert_content.text", "sh_insert_content.text"]:
            (self.root / name).write_text("[]\n")
        before = self.snapshot()

        def short_budget(root, stage, repo, deadline):
            return refresh.prepare(root, stage, repo, time.monotonic() + 0.1)

        start = time.monotonic()
        with mock.patch.object(refresh, "api_json", return_value={"sha": "a" * 40}):
            result = refresh.refresh(self.root, "lxc_amd64_images", prepare_stage=short_budget)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(result["status"], "deferred")
        self.assertEqual(self.snapshot(), before)

    def test_promotion_failure_rolls_back_previously_installed_files(self):
        before = self.snapshot()
        stage = self.root / "stage"
        stage.mkdir()
        (stage / "all_images.txt").write_text("new-valid-index\n")
        names = ["all_images.txt", "missing.txt"]
        with self.assertRaises(OSError):
            refresh.promote(self.root, stage, names)
        stage.rmdir()
        self.assertEqual(self.snapshot(), before)

    def test_release_indexes_use_uploaded_assets_and_ignore_staging_names(self):
        assets = [
            {"name": "debian_13_trixie_x86_64_cloud.zip", "state": "uploaded", "size": 100},
            {"name": "debian_13_trixie_arm64_cloud.zip", "state": "uploaded", "size": 100},
            {"name": "debian_13_trixie_arm64_default.zip", "state": "new", "size": 100},
            {"name": ".pending-1-debian_13_trixie_arm64_cloud.zip", "state": "uploaded", "size": 100},
            {"name": "oracle_9_9_arm64_cloud.zip", "state": "uploaded", "size": 100},
        ]
        releases = [{"draft": False, "prerelease": False, "tag_name": "debian", "assets": assets, "id": 1}]
        with mock.patch.object(refresh, "api_json", return_value=releases):
            indexes = refresh.release_indexes("incus_images", time.monotonic() + 10)
        self.assertEqual(indexes["x86_64_all_images.txt"], "debian_13_trixie_x86_64_cloud.zip\n")
        self.assertEqual(indexes["arm64_all_images.txt"], "debian_13_trixie_arm64_cloud.zip\n")

    def test_empty_release_catalog_does_not_replace_previous_index(self):
        before = self.snapshot()
        with mock.patch.object(refresh, "api_json", return_value=[]), self.assertRaises(ValueError):
            refresh.release_indexes("lxc_amd64_images", time.monotonic() + 10)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
