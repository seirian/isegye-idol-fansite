"""Compose a review candidate only: no server connections, secrets, or pointer changes.
The release integrator must promote a reviewed candidate through the existing deployment.
"""
from pathlib import Path
import hashlib
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from build_batch_monitor_host import patched as current_gateway

PATH = '/ops/melon-trial/runtime_check.php'
ANCHOR = "        if ($path === '/auth/google') {"
MARKER = '// ISEGYE-ONE-SLOT-WEB-PREFLIGHT'
PROBE_BLOB = '69b6941cc9a54075e8b456c095b02354f541c6cf'


def compose(source, probe):
    """Only a fixed, reviewed capability check, in local scope. No dynamic include, cookie, DB or URL target."""
    raw = probe.encode('utf8')
    blob = hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw).hexdigest()
    if blob != PROBE_BLOB:
        raise ValueError('Unreviewed probe source')
    prefix = '<?php\ndeclare(strict_types=1);\n'
    if not probe.startswith(prefix):
        raise ValueError('Unexpected PHP prologue')
    gateway = current_gateway(source)
    if gateway.count(ANCHOR) != 1 or MARKER in gateway or PATH in gateway:
        raise ValueError('Unexpected gateway anchor')
    insertion = gateway.index(ANCHOR)
    for guard in ('self::path(', '$this->store->access(', 'Visibility::administratorOnly('):
        if guard not in gateway[:insertion]:
            raise ValueError('Missing existing path or access guard')
    # A closure isolates variables such as $key from the gateway. Original handler is not altered.
    # Existing file and URL access control remains unchanged on every other path.
    section = (f'        {MARKER}\n'
               f"        if ($path === '{PATH}' && ($_SERVER['REQUEST_URI'] ?? '') === '{PATH}') {{\n"
               '            (static function (): void {\n' + probe[len(prefix):] +
               '            })();\n            return;\n        }\n')
    return gateway[:insertion] + section + gateway[insertion:]


def candidate():
    return compose((ROOT/'auth/Gateway.php').read_text(), (Path(__file__).parent/'runtime_check.php').read_text())


if __name__ == '__main__':
    # Do not overwrite a build or create a manifest for deployment.
    if len(sys.argv) != 2:
        raise SystemExit('usage: gateway_preflight.py <new-local-candidate-file>')
    with open(sys.argv[1], 'x', encoding='utf8') as out:
        out.write(candidate())
