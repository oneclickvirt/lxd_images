# Hosted image maintenance

## Builds and runtime checks

Image production uses disposable GitHub-hosted Ubuntu AMD64/ARM64 runners. Containers use Incus or LXD. VM tests use KVM when it can create a VM; otherwise they use bounded QEMU software emulation. No scheduled image workflow requires a private runner.

The validated upstream catalog drives both listing and building. `CI_IMAGE_RELEASES` and the manual release/architecture/variant inputs select exact outputs. Listing is read-only. Scheduled builds select the supported current catalog; development releases such as edge, snapshot and forky remain manual.

Every accepted image must pass archive/OS identity checks, guest execution, an SSH listener, certificate-verified HTTPS/DNS and a changed boot ID after restart. A job with no accepted output cannot claim image validation. Software-emulation success does not certify a separate production Proxmox host.

## Failed sources and publication

`.github/image-build-quarantine.json` identifies observed failing distribution/release/architecture/type combinations and links their evidence. Scheduled builds and automatic builds triggered by upstream refresh omit those combinations and retain previous assets. An empty automatic matrix explicitly skips its build job. Manual dispatch can retry quarantined combinations without bypassing any acceptance gate. Remove a hold only after all affected variants pass real validation and publication; a cloud-only pass does not certify default or systemd variants.

Classified transient downloads can retry once within a shared build budget. Signature, checksum and certificate failures remain errors. The publisher stages and validates a complete batch before replacing release assets and restores earlier assets if replacement fails. Failed builders and leftover intermediate files cannot satisfy publication checks.

Legacy container and KVM test entrypoints call the same published-asset validator. They select assets that actually exist, use hosted ARM software emulation when KVM is unavailable, and propagate guest failures. Scheduled smoke checks are bounded; manual full checks retain exhaustive historical asset coverage.

## Upstream refreshes

A refresh stages all 14 definitions, reapplies compatibility fixes, validates the full catalog and release indexes, then promotes the snapshot transactionally. Download, timeout, malformed YAML, duplicate keys, empty indexes and concurrent maintenance failures retain the validated previous snapshot. The quarantine policy and maintained scripts are outside generated paths.

Compatibility normalization preserves Fedora bootstrap ordering; Debian first-boot SSH host keys; Gentoo cloud boot dependencies; SUSE SSH packages, cloud-init local stage and resolver ownership; vendor ARM EFI package names; and EL kernel, BLS and EFI paths. Native SUSE archives retain vendor-managed DNS symlinks. Raw LXC cloud images remove the disable flag written by the LXC cloud-init generator and restore their cloud-init services. Consumers still provide their own NoCloud/network/DNS data.

LXD definitions follow Canonical's published image metadata; the release axes follow the validated LXC catalog. The builder tries the latest Canonical source, applies checked Oracle ISO/EL compatibility repairs, runs upstream tests and builds it. Failure uses a SHA256-pinned compatible source, with the same tests. Rocky 10 bootstrap uses its [official vendor key](https://dl.rockylinux.org/pub/rocky/RPM-GPG-KEY-Rocky-10), pinned at SHA256 `be8c4f070b696e64d8ce40e59a95a57e8b5c776f0015c2fd64e14b896622bdb4`; GPG checks stay enabled. OpenWrt supplies explicit architecture mappings supported by both builders.

Builder installation runs the upstream source and signature tests. The Arch release parser uses a local HTTP fixture covering unsorted releases, empty listings and HTTP errors; unrelated vendor archive availability cannot block Rocky or Oracle builder installation. Actual image downloads and signature checks still run against vendor sources.

Retained Leap 15.6 images can be rebuilt with an exact manual release selection. Scheduled builds and source refreshes exclude these images. Manual builds use the same boot, SSH, networking and restart checks before publication.

## Simplestreams and portal

Processing verifies both members of each image pair and their digests before a transactional replacement; unchanged source fingerprints skip unnecessary conversion. The stream builder tests the current Canonical source before use and falls back to a SHA256-pinned tested version on failure. Each site build validates its product index and reapplies the maintained search/filter/sort/download layout. Netlify deployment is atomic, bounded retries preserve the existing site on failure, and the published remote is checked with a real client.
