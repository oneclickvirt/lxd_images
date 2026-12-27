package shared

import (
	"reflect"
	"testing"
)

func TestHostedLXDVMFilesystemOptions(t *testing.T) {
	definition := Definition{
		Image: DefinitionImage{Release: "9", ArchitectureMapped: "x86_64", Variant: "default"},
		Targets: DefinitionTarget{Type: DefinitionFilterTypeVM, LXD: DefinitionTargetLXD{
			VM: DefinitionTargetLXDVM{FilesystemOptions: []DefinitionTargetLXDVMFilesystemOption{
				{DefinitionFilter: DefinitionFilter{Releases: []string{"9"}, Architectures: []string{"x86_64"}, Types: []DefinitionFilterType{DefinitionFilterTypeVM}}, Options: []string{"-O", "^metadata_csum_seed,^orphan_file"}},
				{DefinitionFilter: DefinitionFilter{Releases: []string{"8"}}, Options: []string{"-O", "ignored"}},
			}},
		}},
	}
	got := definition.GetVMFilesystemOptions(ImageTargetAll | ImageTargetVM)
	want := []string{"-O", "^metadata_csum_seed,^orphan_file"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("filesystem options = %#v, want %#v", got, want)
	}
}
