"""Backport filtered VM filesystem options when the pinned LXD builder lacks them."""

from pathlib import Path
import sys


MARKER = "hosted-lxd-vm-filesystem-options"


def patch_definition(source):
    if "func (d *Definition) GetVMFilesystemOptions(" in source:
        if "FilesystemOptions []DefinitionTargetLXDVMFilesystemOption" not in source:
            raise ValueError("LXD filesystem option getter has no matching definition field")
        return source

    before = """// DefinitionTargetLXDVM represents LXD VM specific options.
type DefinitionTargetLXDVM struct {
	Size       uint64 `yaml:"size,omitempty"`
	Filesystem string `yaml:"filesystem,omitempty"`
}"""
    after = """// DefinitionTargetLXDVMFilesystemOption represents filtered filesystem options for LXD VMs.
type DefinitionTargetLXDVMFilesystemOption struct {
	DefinitionFilter `yaml:",inline"`
	Options          []string `yaml:"options,omitempty"`
}

// DefinitionTargetLXDVM represents LXD VM specific options.
type DefinitionTargetLXDVM struct {
	Size              uint64                                  `yaml:"size,omitempty"`
	Filesystem        string                                  `yaml:"filesystem,omitempty"`
	FilesystemOptions []DefinitionTargetLXDVMFilesystemOption `yaml:"filesystem_options,omitempty"`
}"""
    if source.count(before) != 1:
        raise ValueError("unexpected LXD VM definition source")

    anchor = "// GetEarlyPackages returns"
    method = """// hosted-lxd-vm-filesystem-options
// GetVMFilesystemOptions returns filtered mkfs arguments for the LXD VM target.
func (d *Definition) GetVMFilesystemOptions(imageTarget ImageTarget) []string {
	var out []string
	for _, option := range d.Targets.LXD.VM.FilesystemOptions {
		if ApplyFilter(&option, d.Image.Release, d.Image.ArchitectureMapped, d.Image.Variant, d.Targets.Type, imageTarget) {
			out = append(out, option.Options...)
		}
	}

	return out
}

"""
    if source.count(anchor) != 1:
        raise ValueError("unexpected LXD VM option getter location")
    return source.replace(before, after, 1).replace(anchor, method + anchor, 1)


def patch_main(source):
    old = "newVM(c.global.ctx, imgFile, vmDir, c.global.definition.Targets.LXD.VM.Filesystem, c.global.definition.Targets.LXD.VM.Size)"
    new = "newVM(c.global.ctx, imgFile, vmDir, c.global.definition.Targets.LXD.VM.Filesystem, c.global.definition.Targets.LXD.VM.Size, c.global.definition.GetVMFilesystemOptions(imageTargets))"
    if new in source:
        return source
    if source.count(old) != 1:
        raise ValueError("unexpected LXD VM constructor call")
    return source.replace(old, new, 1)


def patch_vm(source):
    if "rootFSOpts []string" in source and "fsOptions []string" in source:
        return source

    field = "\trootFS     string\n"
    if source.count(field) != 1:
        raise ValueError("unexpected LXD VM fields")
    source = source.replace(field, field + "\trootFSOpts []string\n", 1)

    old_sig = "func newVM(ctx context.Context, imageFile, rootfsDir, fs string, size uint64) (*vm, error) {"
    new_sig = "func newVM(ctx context.Context, imageFile, rootfsDir, fs string, size uint64, fsOptions []string) (*vm, error) {"
    if source.count(old_sig) != 1:
        raise ValueError("unexpected LXD VM constructor")
    source = source.replace(old_sig, new_sig, 1)

    old_return = "return &vm{ctx: ctx, imageFile: imageFile, rootfsDir: rootfsDir, rootFS: fs, size: size}, nil"
    new_return = "return &vm{ctx: ctx, imageFile: imageFile, rootfsDir: rootfsDir, rootFS: fs, rootFSOpts: fsOptions, size: size}, nil"
    if source.count(old_return) != 1:
        raise ValueError("unexpected LXD VM constructor return")
    source = source.replace(old_return, new_return, 1)

    old_mkfs = 'return shared.RunCommand(v.ctx, nil, nil, "mkfs.ext4", "-F", "-b", "4096", "-i 8192", "-m", "0", "-L", "rootfs", "-E", "resize=536870912", v.getRootfsDevFile())'
    new_mkfs = '''args := append([]string{"-F", "-b", "4096", "-i 8192", "-m", "0", "-L", "rootfs", "-E", "resize=536870912"}, v.rootFSOpts...)
		args = append(args, v.getRootfsDevFile())
		return shared.RunCommand(v.ctx, nil, nil, "mkfs.ext4", args...)'''
    if source.count(old_mkfs) != 1:
        raise ValueError("unexpected LXD ext4 format command")
    return source.replace(old_mkfs, new_mkfs, 1)


def patch(root):
    definition = root / "shared/definition.go"
    main = root / "lxd-imagebuilder/main_lxd.go"
    vm = root / "lxd-imagebuilder/vm.go"
    original = (definition.read_text(), main.read_text(), vm.read_text())
    if MARKER in original[0]:
        if "GetVMFilesystemOptions" not in original[0] or "rootFSOpts []string" not in original[2]:
            raise ValueError("existing LXD filesystem compatibility patch changed")
        return

    updated = (patch_definition(original[0]), patch_main(original[1]), patch_vm(original[2]))
    definition.write_text(updated[0])
    main.write_text(updated[1])
    vm.write_text(updated[2])


if __name__ == "__main__":
    patch(Path(sys.argv[1]))
