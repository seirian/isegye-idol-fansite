#!/usr/bin/env python3
"""Run the direct-PC and existing runtime fence regressions without networking."""
import argparse
import io
import json
import sys
import unittest
import uuid

import album_history_local as local


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--expected-head')
    args=p.parse_args()
    commit=args.expected_head or local.command('git','rev-parse','HEAD')
    local.local_identity(commit)
    root=local.state_root()/'self-tests';root.mkdir(exist_ok=True)
    folder=root/uuid.uuid4().hex;folder.mkdir(exist_ok=False)
    record={'commit':commit,'status':'started','sourceIdentityVerified':True,'networkDenied':True,
            'hostingConnection':False,'remoteWrites':False}
    local.write_new(folder/'started.json',local.encoded(record))
    def deny_network(event,args):
        if event in ('socket.connect','socket.connect_ex','socket.bind','socket.getaddrinfo',
                     'socket.gethostbyname','socket.gethostbyaddr'):
            raise RuntimeError('Offline regression forbids network operations')
    sys.addaudithook(deny_network)
    stream=io.StringIO()
    try:
        suite=unittest.TestSuite()
        for pattern in ('test_album_history_local.py','test_album_history_local_fence.py','test_history_local_setup.py'):
            suite.addTests(unittest.defaultTestLoader.discover(str(local.ROOT/'tests'),pattern=pattern))
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
        record.update(testsRun=result.testsRun,failures=len(result.failures),errors=len(result.errors),
                      skipped=len(result.skipped),status='passed' if result.wasSuccessful() and not result.skipped else 'failed')
        local.local_identity(commit)
    except (Exception,KeyboardInterrupt) as exc:
        record.update(status='failed',**local.diagnostic_fields(exc))
    finally:
        local.write_new(folder/'tests.log',stream.getvalue().encode('utf-8'))
        local.write_new(folder/'result.json',local.encoded(record))
        print(json.dumps(record))
    return 0 if record['status']=='passed' else 1


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (Exception,KeyboardInterrupt) as exc:
        print(json.dumps({'status':'stopped',**local.diagnostic_fields(exc),'remoteWrites':False,'hostingConnection':False}))
        raise SystemExit(2)
