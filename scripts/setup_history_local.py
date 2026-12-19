#!/usr/bin/env python3
"""Install the finite PC tool in its own venv; never connect to the hosting server."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import uuid
import venv

import album_history_local as local

STAGE = 'argument_parsing'


def run(args):
    completed = subprocess.run(args, check=False, timeout=300)
    local.require(completed.returncode == 0, 'SETUP_COMMAND_FAILED')


def wheel_inventory(folder):
    result = {}
    for path in sorted(folder.glob('*.whl')):
        value = local.read_bytes(path, 100_000_000)
        result[path.name] = {'bytes':len(value), 'sha256':hashlib.sha256(value).hexdigest()}
    local.require(bool(result) and len(result) <= 30, 'WHEEL_INVENTORY_INVALID')
    return result


def main():
    global STAGE
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--offline-cache',type=Path,help='Existing verified wheel-cache directory; no network')
    args=p.parse_args()
    STAGE = 'python_version'
    local.require(sys.version_info >= (3,11), 'PYTHON_311_OR_LATER_REQUIRED')
    STAGE = 'source_identity'
    local.local_identity(local.command('git','rev-parse','HEAD'))
    STAGE = 'state_path'
    root=local.state_root()
    STAGE = 'requirement_pins'
    requirements=local.ROOT/'tools/local-history/requirements.txt'
    expected=''.join(k+'=='+v+'\n' for k,v in local.PINNED.items()).encode()
    local.require(requirements.read_bytes() == expected, 'REQUIREMENT_PINS_DIFFER')
    STAGE = 'environment_path'
    env=local.no_links(root/'.venv')
    identifier=uuid.uuid4().hex
    records=root/'setup-records';records.mkdir(exist_ok=True)
    record={'schemaVersion':1,'python':sys.version.split()[0], 'tag':sys.implementation.cache_tag,
            'platform':platform.platform(), 'requirementsSha256':local.digest(expected),
            'hostingConnection':False,'remoteWrites':False,'status':'started'}
    try:
        # Only this dedicated venv is created/repaired; no global installation,
        # security-policy modification or shell execution-policy override.
        STAGE = 'environment_creation'
        venv.create(env,with_pip=True,clear=False)
        python=env/'Scripts/python.exe'
        if args.offline_cache is not None:
            STAGE = 'offline_cache_verification'
            cache=local.no_links(args.offline_cache)
            manifest=json.loads(local.read_bytes(cache/'wheel-manifest.json'))
            local.require(manifest.get('tag') == sys.implementation.cache_tag
                          and manifest.get('requirementsSha256') == local.digest(expected)
                          and manifest.get('files') == wheel_inventory(cache), 'OFFLINE_CACHE_DIFFERS')
        else:
            STAGE = 'wheel_download'
            parent=root/'wheel-cache';parent.mkdir(exist_ok=True)
            cache=local.no_links(parent/identifier);cache.mkdir(exist_ok=False)
            run([str(python),'-X','utf8','-m','pip','download','--only-binary=:all:',
                 '--retries','0','--timeout','20','--disable-pip-version-check',
                 '--dest',str(cache),'-r',str(requirements)])
            manifest={'tag':sys.implementation.cache_tag,'requirementsSha256':local.digest(expected),
                      'files':wheel_inventory(cache)}
            local.write_new(cache/'wheel-manifest.json',local.encoded(manifest))
        STAGE = 'package_installation'
        install_report=records/(identifier+'-pip.json')
        run([str(python),'-X','utf8','-m','pip','install','--no-index','--only-binary=:all:',
             '--find-links',str(cache),'--disable-pip-version-check',
             '--report',str(install_report),'-r',str(requirements)])
        STAGE = 'dependency_check'
        run([str(python),'-X','utf8','-m','pip','check'])
        STAGE = 'doctor'
        run([str(python),'-X','utf8','-B',str(local.ROOT/'scripts/album_history_local.py'),'doctor'])
        STAGE = 'complete'
        record.update(status='ready',cache=str(cache),environment=str(env))
    except (Exception,KeyboardInterrupt) as exc:
        record.update(status='failed',stage=STAGE,**local.diagnostic_fields(exc))
    finally:
        path=records/(identifier+'.json')
        record['stage'] = STAGE
        local.write_new(path,local.encoded(record))
        print(json.dumps({key:record[key] for key in ('status','stage','errorType','errorCode') if key in record}
                         | {'record':str(path),'hostingConnection':False,'remoteWrites':False},indent=2))
    return 0 if record['status']=='ready' else 1


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (Exception,KeyboardInterrupt) as exc:
        print(json.dumps({'status':'stopped','stage':STAGE,**local.diagnostic_fields(exc),
                          'hostingConnection':False,'remoteWrites':False}))
        raise SystemExit(2)
