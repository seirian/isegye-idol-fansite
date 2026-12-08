<?php
declare(strict_types=1);
// Install this file only on an isolated HTTPS route. No reference to site feeds.
ini_set('display_errors','0');
header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: private, no-store');
header('X-Robots-Tag: noindex, nofollow');
function finish(int $status, array $data): void { http_response_code($status); echo json_encode($data,JSON_THROW_ON_ERROR),"\n"; exit; }
function check(bool $ok,string $reason): void { if(!$ok) throw new DomainException($reason); }
function parseRows(string $html,int $slot): string {
    $dom=new DOMDocument(); check($dom->loadHTML($html,LIBXML_NONET|LIBXML_NOERROR|LIBXML_NOWARNING),'html'); $x=new DOMXPath($dom);
    $cls=static fn(string $c): string => "contains(concat(' ',normalize-space(@class),' '),' $c ')";
    $calendar='//*['.$cls('calendar_prid').']';
    $text=static function(string $query) use($x): string { $n=$x->query($query); check($n!==false && $n->length===1,'source_clock_shape'); return trim($n->item(0)->textContent); };
    $clock=$text($calendar.'//*['.$cls('year').']').' '.$text($calendar.'//*['.$cls('hour').']');
    check($clock===gmdate('Y.m.d H:i',$slot+9*3600),'stale_or_wrong_source_hour');
    $nodes=$x->query('//tr[@data-song-no]'); check($nodes!==false && $nodes->length===100,'physical_row_count'); $byRank=[]; $ids=[];
    foreach($nodes as $node){$id=$node->getAttribute('data-song-no'); $r=$x->query('.//span['.$cls('rank').']',$node); check($r!==false && $r->length===1,'rank_shape'); $rank=trim($r->item(0)->textContent);
        check((bool)preg_match('/^[1-9][0-9]{0,15}$/D',$id) && (bool)preg_match('/^(?:[1-9][0-9]?|100)$/D',$rank),'identity_or_rank');
        check(!isset($ids[$id]) && !isset($byRank[(int)$rank]),'duplicate_rank_or_song'); $ids[$id]=true; $byRank[(int)$rank]=[$id,(int)$rank]; }
    ksort($byRank,SORT_NUMERIC); check(array_keys($byRank)===range(1,100),'rank_coverage'); return json_encode(array_values($byRank),JSON_THROW_ON_ERROR);
}
function fetchRaw(string $url): string {
    $h=curl_init($url); $raw=''; curl_setopt_array($h,[CURLOPT_PROTOCOLS=>CURLPROTO_HTTPS,CURLOPT_FOLLOWLOCATION=>false,CURLOPT_SSL_VERIFYPEER=>true,CURLOPT_SSL_VERIFYHOST=>2,CURLOPT_CONNECTTIMEOUT=>4,CURLOPT_TIMEOUT=>10,CURLOPT_USERAGENT=>'Mozilla/5.0 (compatible; ISEGYE-Archive-Review/1.1)',CURLOPT_WRITEFUNCTION=>static function($h,string $chunk)use(&$raw):int {if(strlen($raw)+strlen($chunk)>4000000)return 0; $raw.=$chunk;return strlen($chunk);}]);
    $ok=curl_exec($h); $code=(int)curl_getinfo($h,CURLINFO_RESPONSE_CODE); $errno=curl_errno($h); curl_close($h); check($ok!==false && $code===200 && $raw!=='','source_http_'.$code.'_curl_'.$errno); return $raw;
}
function readSaved(PDO $db,int $slot,string $chart): ?array {
    $q=$db->prepare('SELECT source_bytes,ranks_bytes,source_sha,ranks_sha FROM melon_trial_capture WHERE slot_utc=? AND chart=?'); $q->execute([$slot,$chart]); $r=$q->fetch(PDO::FETCH_ASSOC); if($r===false)return null;
    check(hash_equals($r['source_sha'],hash('sha256',$r['source_bytes'])) && hash_equals($r['ranks_sha'],hash('sha256',$r['ranks_bytes'])) && parseRows($r['source_bytes'],$slot)===$r['ranks_bytes'],'readback_mismatch');
    return ['sourceAt'=>gmdate('c',$slot),'rows'=>100,'sourceSha256'=>$r['source_sha'],'ranksSha256'=>$r['ranks_sha']];
}
try {
    if(($_SERVER['HTTPS']??'')!=='on')finish(403,['error'=>'https_required']);
    if(($_SERVER['REQUEST_METHOD']??'')!=='POST')finish(405,['error'=>'post_only']);
    $key=(string)getenv('MELON_TRIAL_TOKEN'); if(!preg_match('/^[a-f0-9]{64}$/D',$key) || !hash_equals('Bearer '.$key,$_SERVER['HTTP_AUTHORIZATION']??''))finish(403,['error'=>'denied']);
    if(($_SERVER['QUERY_STRING']??'')!=='' || (int)($_SERVER['CONTENT_LENGTH']??0)!==0 || !empty($_SERVER['HTTP_TRANSFER_ENCODING']))finish(400,['error'=>'empty_post_only']);
    $s=(string)getenv('MELON_TRIAL_SLOT'); $slot=(int)$s; $now=time(); $hour=(int)gmdate('H',$slot+9*3600);
    if(!ctype_digit($s) || $slot%3600!==0 || $now<$slot || $now>=$slot+3600 || ($hour>=1 && $hour<=6))finish(409,['error'=>'unarmed_or_outside_slot']);
    $dbname=(string)getenv('MELON_TRIAL_DB'); $sock=(string)getenv('MELON_TRIAL_SOCKET');
    check((bool)preg_match('/^[A-Za-z0-9_]*melon_trial$/D',$dbname) && (bool)preg_match('~^/[A-Za-z0-9_./-]+$~D',$sock),'trial_db_config');
    $db=new PDO('mysql:unix_socket='.$sock.';dbname='.$dbname.';charset=utf8mb4',(string)getenv('MELON_TRIAL_USER'),(string)getenv('MELON_TRIAL_PASSWORD'),[PDO::ATTR_ERRMODE=>PDO::ERRMODE_EXCEPTION,PDO::ATTR_EMULATE_PREPARES=>false,PDO::ATTR_TIMEOUT=>3]);
    $out=[]; $good=true;
    foreach(['melon_top100'=>'https://www.melon.com/chart/index.htm','melon_hot100'=>'https://www.melon.com/chart/hot100/index.htm?chartType=D100'] as $chart=>$url){
        try { $saved=readSaved($db,$slot,$chart); if($saved!==null){$out[$chart]=['state'=>'already_saved']+$saved;continue;}
            check(time()<$slot+3600,'deadline');
            // Commit intent before network. On crash/unknown delivery, never refetch blindly.
            try {$db->prepare('INSERT INTO melon_trial_attempt(slot_utc,chart) VALUES(?,?)')->execute([$slot,$chart]);}
            catch(PDOException $e){if((int)($e->errorInfo[1]??0)!==1062)throw $e; $saved=readSaved($db,$slot,$chart); check($saved!==null,'previous_attempt_without_verified_capture'); $out[$chart]=['state'=>'already_saved']+$saved;continue;}
            $raw=fetchRaw($url); $ranks=parseRows($raw,$slot); check(time()<$slot+3600,'deadline');
            $db->prepare('INSERT INTO melon_trial_capture(slot_utc,chart,source_sha,ranks_sha,source_bytes,ranks_bytes) VALUES(?,?,?,?,?,?)')->execute([$slot,$chart,hash('sha256',$raw),hash('sha256',$ranks),$raw,$ranks]);
            $saved=readSaved($db,$slot,$chart);check($saved!==null,'readback_missing');$out[$chart]=['state'=>'saved']+$saved;
        }catch(Throwable $e){$good=false;$out[$chart]=['state'=>'unverified','reason'=>$e instanceof DomainException?$e->getMessage():'database_or_runtime_error'];}
    }
    finish($good?200:503,['slotUtc'=>gmdate('c',$slot),'charts'=>$out,'productionPublished'=>false]);
}catch(Throwable $e){finish(503,['error'=>$e instanceof DomainException?$e->getMessage():'trial_unavailable']);}
