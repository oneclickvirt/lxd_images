import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from patch_lxd_vm_filesystem_options import patch_definition, patch_main, patch_vm


class LXDVMFilesystemPatchTests(unittest.TestCase):
    def test_patches_legacy_definition_main_and_vm(self):
        definition = '''// DefinitionTargetLXDVM represents LXD VM specific options.
type DefinitionTargetLXDVM struct {
	Size       uint64 `yaml:"size,omitempty"`
	Filesystem string `yaml:"filesystem,omitempty"`
}

// GetEarlyPackages returns'''
        main = 'newVM(c.global.ctx, imgFile, vmDir, c.global.definition.Targets.LXD.VM.Filesystem, c.global.definition.Targets.LXD.VM.Size)'
        vm = '''type vm struct {
	rootFS     string
}

func newVM(ctx context.Context, imageFile, rootfsDir, fs string, size uint64) (*vm, error) {
	return &vm{ctx: ctx, imageFile: imageFile, rootfsDir: rootfsDir, rootFS: fs, size: size}, nil
}

return shared.RunCommand(v.ctx, nil, nil, "mkfs.ext4", "-F", "-b", "4096", "-i 8192", "-m", "0", "-L", "rootfs", "-E", "resize=536870912", v.getRootfsDevFile())'''
        new_definition = patch_definition(definition)
        new_main = patch_main(main)
        new_vm = patch_vm(vm)
        self.assertIn("FilesystemOptions []DefinitionTargetLXDVMFilesystemOption", new_definition)
        self.assertIn("GetVMFilesystemOptions(imageTargets)", new_main)
        self.assertIn("rootFSOpts: fsOptions", new_vm)
        self.assertIn("args...", new_vm)

    def test_already_supported_upstream_definition_is_accepted(self):
        source = '''type DefinitionTargetLXDVM struct {
	FilesystemOptions []DefinitionTargetLXDVMFilesystemOption `yaml:"filesystem_options,omitempty"`
}

func (d *Definition) GetVMFilesystemOptions(imageTarget ImageTarget) []string { return nil }
'''
        self.assertEqual(patch_definition(source), source)


if __name__ == "__main__":
    unittest.main()
