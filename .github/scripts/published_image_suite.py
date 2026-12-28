#!/usr/bin/env python3
"""Build a bounded test matrix from real published assets and verify downloads."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from release_assets import Publisher
from image_catalog import automatic_matrix
from batched_image_tests import batch_matrix, validate_batch


def published(publisher):
    releases=[]
    for page in range(1,21):
        batch=publisher.request(publisher.base+f'/releases?per_page=100&page={page}')
        releases.extend(batch)
        if len(batch)<100:break
    else:raise RuntimeError('release pagination exceeded')
    assets={}
    for release in releases:
        if release['draft'] or release['prerelease'] or release['tag_name']=='processed':continue
        for asset in publisher.assets(release['id']).values():
            name=asset['name']
            if asset.get('state')!='uploaded' or not asset.get('size') or not re.fullmatch(r'[A-Za-z0-9_.-]+\.(qcow2|zip|tar\.xz|tar\.zst)',name):continue
            old=assets.get(name)
            if old is None or asset['updated_at']>old['updated_at']:
                assets[name]=dict(asset,tag=release['tag_name'])
    return list(assets.values())


def matrix(assets, repo, scope, kind, image=''):
    # Explicit requests include retained releases. Never test only part of a list.
    requested = image.split()
    if image:
        if not 1 <= len(requested) <= 32 or len(set(requested)) != len(requested):
            raise ValueError('specify 1 to 32 distinct published filenames')
        if any(not re.fullmatch(r'[A-Za-z0-9_.-]+', name) for name in requested):
            raise ValueError('invalid published filename')
        names = set(requested)
        assets = [asset for asset in assets if asset['name'] in names]
        scope = 'full'
    rows=[]
    if scope not in ('smoke','full'):raise ValueError('invalid suite scope')
    if kind not in ('container','vm'):raise ValueError('invalid suite image type')
    for asset in sorted(assets,key=lambda a:a['name']):
        name=asset['name'];vm=name.endswith('.qcow2') or name.endswith('_kvm.zip')
        if (kind=='vm')!=vm:continue
        arch='arm64' if re.search(r'_(arm64|aarch64)_',name) else 'amd64'
        if repo=='lxc_amd64_images' and arch!='amd64':continue
        if repo=='lxc_arm_images' and arch!='arm64':continue
        if scope=='smoke':
            if name.endswith('.qcow2'):
                if not re.fullmatch(r'debian(12|13)\.qcow2',name):continue
            elif not re.search(r'^(debian_(12_bookworm|13_trixie)|alpine_3\.24_3\.24)_',name):continue
            elif re.search(r'_cloud(?:_kvm)?\.',name):continue
        rows.append({'image':name,'tag':asset['tag'],'size':asset['size'],'digest':asset.get('digest'),'arch':arch,'runner':'ubuntu-24.04-arm' if arch=='arm64' else 'ubuntu-24.04'})
    if requested:
        missing = names.difference(row['image'] for row in rows)
        if missing:
            raise ValueError('no published images selected for these names, kind or architecture: '
                             + ', '.join(sorted(missing)))
    if not rows:raise ValueError('no published images selected')
    return {'include':rows}


def automatic_published_matrix(value, policy, kind):
    # The same known-broken tuple must not keep failing its scheduled
    # published-image test after its producer has been quarantined.
    automatic_matrix({'include': []}, policy)  # Validate the full policy.
    blocked = {tuple(entry[key] for key in ('distro', 'release', 'arch', 'kind'))
               for entry in policy['entries']}
    selected = []
    for row in value['include']:
        match = re.fullmatch(r'([A-Za-z0-9]+)_[A-Za-z0-9.-]+_([A-Za-z0-9.-]+)_'
                             r'(amd64|x86_64|arm64|aarch64)_(default|cloud|openrc|systemd)'
                             r'(?:_kvm)?\.zip', row['image'])
        if match:
            arch = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(match[3], match[3])
            if (match[1], match[2], arch, kind) in blocked:
                continue
        selected.append(row)
    return {'include': selected}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['matrix','download','validate-batch'])
    parser.add_argument('--scope',choices=['smoke','full'],default='smoke');parser.add_argument('--kind',choices=['container','vm'],default='container')
    args=parser.parse_args();repo=os.environ['GITHUB_REPOSITORY']
    if args.command == 'validate-batch':
        runtime = 'lxd' if repo.endswith('/lxd_images') else 'incus'
        validate_batch(json.loads(os.environ['ASSETS']), repo, runtime, Publisher)
        return
    publisher=Publisher(repo,os.environ['GH_TOKEN'])
    if args.command=='matrix':
        assets=published(publisher)
        image = os.environ.get('IMAGE', '')
        value = matrix(assets, repo.split('/')[-1], args.scope, args.kind, image)
        if os.environ.get('CI_IMAGE_AUTOMATIC') == 'true':
            before = len(value['include'])
            policy = json.loads(Path('.github/image-build-quarantine.json').read_text())
            value = automatic_published_matrix(value, policy, args.kind)
            message = (f'Automated published suite: {len(value["include"])} selected, '
                       f'{before-len(value["include"])} known-broken tuples held; manual repair remains available')
            print(message)
            if os.environ.get('GITHUB_STEP_SUMMARY'):
                with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
                    print(message, file=stream)
        value=batch_matrix(value)
        encoded=json.dumps(value,separators=(',',':'))
        with open(os.environ['GITHUB_OUTPUT'],'a') as stream:
            print('matrix='+encoded,file=stream)
            print('count='+str(len(value['include'])),file=stream)
        print('Published image test jobs:',len(value['include']))
    else:
        name=os.environ['IMAGE'];tag=os.environ['TAG']
        release=publisher.ensure_release(tag);asset=publisher.assets(release['id']).get(name)
        if not asset or asset.get('state')!='uploaded':raise RuntimeError('expected release asset is unavailable')
        if Path(name).name!=name or not re.fullmatch(r'[A-Za-z0-9_.-]+\.(qcow2|zip|tar\.xz|tar\.zst)',name):raise ValueError('unsafe asset path')
        path=Path(name);temp=Path(name+'.partial')
        subprocess.run(['curl','--fail','--location','--connect-timeout','15','--max-time','900','--retry','3',
                        '--retry-max-time','180','-o',str(temp),asset['browser_download_url']],check=True,timeout=1200)
        if temp.stat().st_size!=asset['size']:raise ValueError('asset size mismatch')
        if asset.get('digest') and asset['digest']!='sha256:'+publisher.digest(temp):raise ValueError('asset checksum mismatch')
        temp.rename(path)

if __name__=='__main__':main()
