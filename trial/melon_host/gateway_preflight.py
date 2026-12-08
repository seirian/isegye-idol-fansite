"""Compose a local Gateway review candidate. No deployment, secrets or pointer changes."""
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
    raw = probe.encode('utf8')
    if hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw).hexdigest() != PROBE_BLOB:
        raise ValueError('Unreviewed probe source')
    prefix = '<?php\ndeclare(strict_types=1);\n'
    if not probe.startswith(prefix):
        raise ValueError('Unexpected PHP prologue')
    gateway = current_gateway(source)
    if gateway.count(ANCHOR) != 1 or MARKER in gateway or PATH in gateway or '?>' in gateway or 'namespace Isegye\\MelonTrial;' in gateway:
        raise ValueError('Unexpected gateway structure')
    insertion = gateway.index(ANCHOR)
    for guard in ('self::path(', '$this->store->access(', 'Visibility::administratorOnly('):
        if guard not in gateway[:insertion]:
            raise ValueError('Missing existing path or access guard')
    section = (f'        {MARKER}\n'
               f"        if ($path === '{PATH}' && ($_SERVER['REQUEST_URI'] ?? '') === '{PATH}') {{\n"
               '            \\Isegye\\MelonTrial\\runtimeCheck(); return;\n        }\n')
    tail = ('\nnamespace Isegye\\MelonTrial;\nuse \\PDO;\nuse \\DOMDocument;\nuse \\DOMXPath;\nuse \\Throwable;\n'
            'function runtimeCheck(): void {\n' + probe[len(prefix):] + '\n}\n')
    return gateway[:insertion] + section + gateway[insertion:] + tail


def candidate():
    return compose((ROOT/'auth/Gateway.php').read_text(), (Path(__file__).parent/'runtime_check.php').read_text())


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: gateway_preflight.py <new-local-candidate-file>')
    with open(sys.argv[1], 'x', encoding='utf8') as out:
        out.write(candidate())
