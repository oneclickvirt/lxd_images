"""Offline repairs for explicitly selected, retained VM releases only."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

from image_ssh_identity import KEY_PATH, runtime_files
from vm_root_growth import GROW_ROOT, GROW_UNIT

# Current releases use the normal producer. Legacy VM assets live under
# kvm_images (not the distribution release used by container archives).
SUPPORTED = re.compile(r'(debian_11_bullseye|ubuntu_18\.04_bionic|ubuntu_20\.04_focal|fedora_41_41)_'
                       r'(amd64|x86_64|arm64|aarch64)_(default|cloud)_kvm\.zip')


def enable_keys(config):
    """Only correct the old builder's global setting. Preserve Match blocks."""
    lines = config.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if re.match(r'(?i)^\s*Match\s+', line):
            break
        lines[index] = re.sub(r'(?i)^(\s*PubkeyAuthentication\s+)no(?=\s*(?:#|$))', r'\1yes', line)
    return ''.join(lines)


def validate_disk(disk):
    # Reject backing chains and external data files before opening with QEMU.
    with disk.open('rb') as stream:
        header = stream.read(104)
    if (len(header) != 104 or header[:4] != b'QFI\xfb' or int.from_bytes(header[4:8], 'big') not in (2, 3)
            or any(header[8:20]) or not 0 < int.from_bytes(header[24:32], 'big') <= 32 * 1024**3
            or (header[7] == 3 and int.from_bytes(header[72:80], 'big') & 4)):
        raise ValueError('Expected a standalone QCOW2 guest disk')
    subprocess.run(['qemu-img', 'check', '-q', '-f', 'qcow2', str(disk)], check=True, timeout=180)


def write_config(guest, path, data):
    if guest.is_symlink(path):
        raise ValueError('Unexpected symlink at guest configuration path')
    guest.mkdir_p(str(Path(path).parent))
    guest.write(path, data.encode())
    guest.chmod(0o644, path)


def repair_guest(guest):
    names = {prefix + '/' + service + '.service'
             for prefix in ('usr/lib/systemd/system', 'lib/systemd/system')
             for service in ('ssh', 'sshd')
             if guest.is_file('/' + prefix + '/' + service + '.service', followsymlinks=True)}
    if guest.is_file('/usr/bin/ssh-keygen', followsymlinks=True):
        names.add('usr/bin/ssh-keygen')
    files = runtime_files(names)
    if not files or not guest.is_file('/usr/sbin/sshd'):
        raise ValueError('Missing packaged SSH server or systemd service')
    # Retained Debian and Ubuntu guests assumed SCSI even on virtio-blk.
    # Replace only that specific hook, leaving cloud-init-only images alone.
    for service in ('incus-growpart', 'lxd-growpart'):
        path = '/etc/systemd/system/' + service + '.service'
        if guest.is_file(path) and b'growpart /dev/sda 2' in guest.read_file(path):
            if not guest.is_file('/usr/bin/growpart') or not guest.is_file('/sbin/resize2fs', followsymlinks=True):
                raise ValueError('Missing guest partition growth tools')
            write_config(guest, '/usr/local/sbin/image-grow-root', GROW_ROOT)
            guest.chmod(0o755, '/usr/local/sbin/image-grow-root')
            write_config(guest, path, GROW_UNIT)
    for directory in ('/etc/ssh', '/etc/dropbear'):
        if guest.is_dir(directory):
            for name in guest.ls(directory):
                path = directory + '/' + name
                if KEY_PATH.fullmatch(path[1:]):
                    guest.rm(path)
    for path, data in files.items():
        # Some cloud-init releases delete keys on first boot. Order generation
        # after that stage without pulling cloud-init into non-cloud boots.
        data = data.replace('After=local-fs.target\n',
                            'After=local-fs.target cloud-init.service cloud-init-network.service\n')
        write_config(guest, '/' + path, data)
    for path in ('/etc/ssh/sshd_config', '/etc/ssh/sshd_config.d/50-cloud-init.conf'):
        if guest.is_file(path):
            config = guest.read_file(path).decode()
            updated = enable_keys(config)
            if updated != config:
                guest.write(path, updated.encode())


def fix_fedora_boot(guest, root):
    """Resolve the builder's temporary BLS paths against the guest /boot."""
    root_uuid = guest.vfs_uuid(root)
    if not re.fullmatch(r'[a-fA-F0-9-]{36}', root_uuid):
        raise ValueError('Unexpected Fedora root filesystem UUID')
    entries = guest.glob_expand('/boot/loader/entries/*.conf')
    if not entries:
        raise ValueError('Missing Fedora boot entries')
    for path in entries:
        lines = guest.read_lines(path)
        seen = set()
        for i, line in enumerate(lines):
            parts = line.split()
            if not parts or parts[0] not in ('linux', 'initrd', 'options'):
                continue
            field = parts[0]
            seen.add(field)
            if field == 'options':
                # The old EFI menu uses $kernelopts without a grubenv on disk.
                options = [v for v in parts[1:] if v != '$kernelopts' and not v.startswith('root=')]
                options += ['root=UUID=' + root_uuid, 'ro', 'console=tty1', 'console=ttyS0', 'console=ttyAMA0']
                lines[i] = 'options ' + ' '.join(dict.fromkeys(options))
                continue
            paths = []
            for original in parts[1:]:
                name = Path(original).name
                image = '/boot/' + name
                if (not re.fullmatch(r'(vmlinuz|initramfs)-[\w.+-]+', name)
                        or not guest.is_file(image) or not guest.filesize(image)):
                    raise ValueError('Missing Fedora kernel or initramfs')
                paths.append(image)
            if not paths:
                raise ValueError('Empty Fedora boot path')
            lines[i] = ' '.join([field] + paths)
        if seen != {'linux', 'initrd', 'options'}:
            raise ValueError('Incomplete Fedora boot entry')
        write_config(guest, path, '\n'.join(lines) + '\n')


def enable_bionic_networkd(guest):
    """Start networkd even when cloud-init creates the first Netplan file after generators run."""
    unit = 'systemd-networkd.service'
    base = '/etc/systemd/system/'
    link = base + 'multi-user.target.wants/' + unit
    # Preserve masks, local overrides and an explicit NetworkManager renderer.
    if any(guest.is_symlink(p) or guest.exists(p) for p in (link, base + unit)):
        return
    configs = [p for prefix in ('/etc', '/lib', '/usr/lib')
               for p in guest.glob_expand(prefix + '/netplan/*.yaml')]
    for path in configs:
        if guest.is_file(path, followsymlinks=True):
            content = guest.read_file(path).decode(errors='replace')
            if re.search(r'^\s*renderer:\s*NetworkManager\b', content, re.M):
                return
    vendor = '/lib/systemd/system/' + unit
    if not all(guest.is_file(p, followsymlinks=True) for p in
               (vendor, '/lib/systemd/system-generators/netplan', '/lib/systemd/systemd-networkd')):
        raise ValueError('Missing Bionic Netplan or networkd files')
    guest.mkdir_p(str(Path(link).parent))
    guest.ln_s(vendor, link)


def repair_disk(disk, match):
    import guestfs
    validate_disk(disk)
    guest = guestfs.GuestFS(python_return_dict=True)
    try:
        guest.add_drive_opts(str(disk), format='qcow2', readonly=False)
        guest.launch()
        roots = guest.inspect_os()
        if len(roots) != 1:
            raise ValueError('Expected a single Linux installation')
        root = roots[0]
        arch = 'aarch64' if match[2] in ('arm64', 'aarch64') else 'x86_64'
        if guest.inspect_get_arch(root) != arch or guest.inspect_get_distro(root) != match[1].split('_')[0]:
            raise ValueError('VM identity mismatch')
        guest.mount(root, '/')
        if match[1] == 'fedora_41_41':
            fix_fedora_boot(guest, root)
        if match[1] == 'ubuntu_18.04_bionic' and arch == 'aarch64' and match[3] == 'cloud':
            enable_bionic_networkd(guest)
        repair_guest(guest)
        guest.umount_all()
        guest.shutdown()
    finally:
        guest.close()
    validate_disk(disk)


def repair(path, runtime):
    match = SUPPORTED.fullmatch(path.name)
    if not match or path.is_symlink() or not path.is_file():
        raise ValueError('Expected a supported retained VM archive')
    metadata = runtime + '.tar.xz'
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        disk = Path(tmp) / 'disk.qcow2'
        target = Path(tmp) / 'repaired.zip'
        with zipfile.ZipFile(path) as source:
            members = source.infolist()
            if (len(members) != 2 or set(source.namelist()) != {metadata, disk.name}
                    or not 0 < source.getinfo(metadata).file_size <= 16 * 1024**2
                    or not 0 < source.getinfo(disk.name).file_size <= 2 * 1024**3):
                raise ValueError('Expected one bounded native VM metadata/disk pair')
            original = source.read(metadata)
            with source.open(disk.name) as src, disk.open('wb') as dst:
                shutil.copyfileobj(src, dst, 1024**2)
        repair_disk(disk, match)
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED, compresslevel=2) as output:
            output.writestr(metadata, original)
            output.write(disk, disk.name)
        os.replace(target, path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', choices=['incus', 'lxd'], required=True)
    parser.add_argument('files', type=Path, nargs='+')
    args = parser.parse_args()
    for filename in args.files:
        if str(filename) != filename.name:
            raise ValueError('Expected a local filename')
        repair(filename, args.runtime)
        print('Repaired guest SSH configuration:', filename, flush=True)
