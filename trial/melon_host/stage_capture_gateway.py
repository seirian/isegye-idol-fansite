"""Build a LOCAL review pair. No production reads/writes, secret or schedule."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from shared_profile import build, single

# The reviewed, deployed base. Refuse any other bytes rather than guessing layout.
GATEWAY_SHA = 'e49a2be5e8fcb2b66474a01598c0fac38af1ddd8d171bcc287e7b74e58241677'
ANCHOR = '        // ISEGYE-MELON-WEB-PREFLIGHT:'
HOOK = '''        if ($path === '/ops/melon-trial/index.php' && ($_SERVER['REQUEST_URI'] ?? '') === $path) {
            if (getenv('MELON_CAPTURE_ENABLED') !== 'one-slot') { http_response_code(404); return; }
            require $this->runtime.'/MelonCapture.php'; return;
        }
'''
# Use a direct localhost login. No roles, wildcard grants, grant options or owner.
# SHOW GRANTS can contain password hashes: never return, serialize or log its rows.
SCOPE = r'''    $principal=$db->query('SELECT CURRENT_USER()')->fetchColumn();
    check(is_string($principal) && (bool)preg_match('/\A([A-Za-z0-9_]{1,64})@localhost\z/D',$principal,$p) && !in_array(strtolower($p[1]),['seirian','root'],true),'trial_login_scope');
    $user=preg_quote($p[1],'~'); $to="(?:`$user`@`localhost`|'$user'@'localhost')";
    $scope=[]; $usage=false;
    foreach($db->query('SHOW GRANTS FOR CURRENT_USER')->fetchAll(PDO::FETCH_COLUMN) as $stmt){
        if(preg_match("~\\AGRANT USAGE ON \\*\\.\\* TO $to(?: IDENTIFIED BY PASSWORD '\\*[A-Fa-f0-9]{40}')?\\z~D",$stmt)) { $usage=true; continue; }
        check((bool)preg_match("~\\AGRANT (?:SELECT, INSERT|INSERT, SELECT) ON `seirian`\\.`(isegye_melon_trial_attempt|isegye_melon_trial_capture)` TO $to\\z~D",$stmt,$m),'trial_grants_not_narrow');
        $scope[$m[1]]=true;
    }
    check($usage && count($scope)===2,'trial_grants_incomplete');
'''

def stage(gateway: Path, out: Path) -> None:
    raw=gateway.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=GATEWAY_SHA: raise ValueError('Unreviewed gateway')
    code=raw.decode('utf8'); assert code.index('Visibility::administratorOnly(')<code.index(ANCHOR)
    with TemporaryDirectory() as tmp:
        private=Path(tmp)/'profile'; build('seirian',private)
        worker=(private/'index.php').read_text()
    anchor='    // Only the explicitly installed trial tables'
    worker=single(worker,anchor,SCOPE+anchor)
    connect='    $db=new PDO('; check_user="    check((bool)preg_match('/^[A-Za-z0-9_]{1,64}\\z/D',(string)getenv('MELON_TRIAL_USER')) && !in_array(strtolower((string)getenv('MELON_TRIAL_USER')),['root','seirian'],true),'trial_login_scope');\n"
    worker=single(worker,connect,check_user+connect)
    out.mkdir(parents=True,exist_ok=False)
    (out/'Gateway.php').write_text(single(code,ANCHOR,HOOK+ANCHOR))
    (out/'MelonCapture.php').write_text(worker)

if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('gateway',type=Path); ap.add_argument('output',type=Path); a=ap.parse_args(); stage(a.gateway,a.output)
