from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.parse


def batch_matrix(value):
    rows = value['include']
    if any(row['arch'] not in ('amd64', 'arm64') for row in rows):
        raise ValueError('unknown runner architecture')
    # Amortize runtime setup on large catalogs without obscuring small runs.
    width = 6 if len(rows) > 256 else 2 if len(rows) > 64 else 1
    jobs = []
    for arch, runner in [('arm64', 'ubuntu-24.04-arm'), ('amd64', 'ubuntu-24.04')]:
        selected = [row for row in rows if row['arch'] == arch]
        for start in range(0, len(selected), width):
            chunk = selected[start:start + width]
            jobs.append({'runner': runner, 'arch': arch, 'first': chunk[0]['image'], 'assets': chunk})
    if len(jobs) > 256:
        raise ValueError('too many bounded image batches')
    return {'include': jobs}


def validate_batch(items, repository, runtime, publisher_type):
    failures = []
    for item in items:
        image = item['image']
        if not re.fullmatch(r'[A-Za-z0-9_.-]+\.(?:zip|qcow2)', image):
            raise ValueError('unsafe image name')
        print('::group::' + image, flush=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / image
                url = 'https://github.com/' + repository + '/releases/download/' + urllib.parse.quote(item['tag'], safe='') + '/' + image
                subprocess.run(['curl', '-fsSL', '--connect-timeout', '15', '--max-time', '900',
                                '--retry', '3', '--retry-max-time', '180', '-o', str(path), url],
                               check=True, timeout=1200)
                if path.stat().st_size != item['size']:
                    raise ValueError('asset size mismatch')
                if item.get('digest') and item['digest'] != 'sha256:' + publisher_type.digest(path):
                    raise ValueError('asset digest mismatch')
                subprocess.run([sys.executable, str(Path(__file__).with_name('hosted_image_test.py')),
                                '--file', str(path), '--runtime', runtime], check=True)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            print(f'::error::{image}: {error}', flush=True)
            failures.append(image)
        finally:
            print('::endgroup::', flush=True)
    if failures:
        raise SystemExit('Failed image tests: ' + ', '.join(failures))
