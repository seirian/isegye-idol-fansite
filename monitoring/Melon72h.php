<?php
declare(strict_types=1);
namespace Isegye\Access;

/** Bounded 72-hour trial, separate from the completed one-slot trial; no DB, site feed, scheduler, or caller-controlled URL/path. */
final class Melon72h {
    const PATH='/ops/melon-trial/72h';
    const DIR='/.melon-capture-72h-dec14-v1';
    const START=1797206400;
    const END=1797465600;
    const URL=['top'=>'https://www.melon.com/chart/index.htm','hot'=>'https://www.melon.com/chart/hot100/index.htm?chartType=D100'];
    private static function need(bool $v,string $why):void {if(!$v) throw new \DomainException($why);}
    private static function read(string $p,int $max):string {
        clearstatcache(true,$p);self::need(realpath($p)===$p && !is_link($p) && is_file($p) && (fileperms($p)&0777)===0600 && filesize($p)>0 && filesize($p)<=$max,'unsafe_or_incomplete_file');
        $s=file_get_contents($p,false,null,0,$max+1);self::need(is_string($s)&&strlen($s)===filesize($p),'short_read');return $s;
    }
    private static function write(string $p,string $data):void {
        $f=@fopen($p,'xb');self::need($f!==false,'prior_or_uncertain_attempt');
        try {self::need(chmod($p,0600)&&fwrite($f,$data)===strlen($data)&&fflush($f)&&fsync($f),'short_write');}finally{fclose($f);}
        self::need(self::read($p,4000000)===$data,'readback_failed');
    }
    private static function rows(string $raw,int $slot):string {
        $d=new \DOMDocument();self::need($d->loadHTML($raw,LIBXML_NONET|LIBXML_NOERROR|LIBXML_NOWARNING),'invalid_html');$x=new \DOMXPath($d);
        $cls=static fn($c)=>"contains(concat(' ',normalize-space(@class),' '),' $c ')";
        $one=static function($q,$n=null)use($x){$v=$x->query($q,$n);self::need($v!==false&&$v->length===1,'invalid_field');return trim($v->item(0)->textContent);};
        $cal='//*['.$cls('calendar_prid').']';$stamp=$one($cal.'//*['.$cls('year').']').' '.$one($cal.'//*['.$cls('hour').']');self::need($stamp===gmdate('Y.m.d H:i',$slot+32400),'wrong_source_hour');
        $rows=[];$ids=[];$nodes=$x->query('//tr[@data-song-no]');self::need($nodes!==false&&$nodes->length===100,'row_count');
        foreach($nodes as $n){$id=$n->getAttribute('data-song-no');$rank=$one('.//span['.$cls('rank').']',$n);self::need((bool)preg_match('/\A[1-9][0-9]{0,15}\z/D',$id)&&(bool)preg_match('/\A(?:[1-9][0-9]?|100)\z/D',$rank)&&!isset($ids[$id])&&!isset($rows[(int)$rank]),'bad_rank_or_id');$ids[$id]=true;$rows[(int)$rank]=[$id,(int)$rank];}
        ksort($rows,SORT_NUMERIC);self::need(array_keys($rows)===range(1,100),'coverage');return json_encode(array_values($rows),JSON_THROW_ON_ERROR);
    }
    private static function fetch(string $url):string {
        $h=curl_init($url);$raw='';curl_setopt_array($h,[CURLOPT_PROTOCOLS=>CURLPROTO_HTTPS,CURLOPT_FOLLOWLOCATION=>false,CURLOPT_SSL_VERIFYPEER=>true,CURLOPT_SSL_VERIFYHOST=>2,CURLOPT_CONNECTTIMEOUT=>4,CURLOPT_TIMEOUT=>10,CURLOPT_USERAGENT=>'Mozilla/5.0 (compatible; ISEGYE-Archive-Review/1.1)',CURLOPT_WRITEFUNCTION=>static function($h,$s)use(&$raw){if(strlen($raw)+strlen($s)>4000000)return 0;$raw.=$s;return strlen($s);}]);$ok=curl_exec($h);$status=(int)curl_getinfo($h,CURLINFO_RESPONSE_CODE);self::need($ok!==false&&$status===200&&$raw!=='','source_http_'.$status);return $raw;
    }
    private static function capture(string $dir,int $slot,string $chart):array {
        $p=$dir.'/'.$chart;$state='already_saved';
        if(!file_exists($p.'.receipt')){
            self::need(time()<$slot+3540,'deadline');self::write($p.'.attempt',"$slot $chart\n");
            $raw=self::fetch(self::URL[$chart]);$r=self::rows($raw,$slot);self::need(time()<$slot+3600,'deadline');
            self::write($p.'.raw',$raw);self::write($p.'.ranks',$r);self::write($p.'.receipt',hash('sha256',$raw).' '.hash('sha256',$r)."\n");$state='saved';
        }
        self::need(self::read($p.'.attempt',80)==="$slot $chart\n",'attempt_mismatch');$raw=self::read($p.'.raw',4000000);$r=self::read($p.'.ranks',12000);$a=hash('sha256',$raw);$b=hash('sha256',$r);self::need(self::read($p.'.receipt',140)==="$a $b\n"&&self::rows($raw,$slot)===$r,'receipt_mismatch');return ['state'=>$state,'rows'=>100,'sourceSha256'=>$a,'ranksSha256'=>$b];
    }
    public static function serve(string $root):void {
        http_response_code(404);header('Cache-Control: private, no-store');header('X-Robots-Tag: noindex, nofollow');
        if(($_SERVER['REQUEST_URI']??'')!==self::PATH||($_SERVER['REQUEST_METHOD']??'')!=='POST'||($_SERVER['HTTPS']??'')!=='on'||($_SERVER['QUERY_STRING']??'')!==''||(string)($_SERVER['CONTENT_LENGTH']??'0')!=='0'||!empty($_SERVER['HTTP_TRANSFER_ENCODING'])||!preg_match('/\ABearer ([a-f0-9]{64})\z/D',$_SERVER['HTTP_AUTHORIZATION']??'',$k))return;
        $now=time();$current=intdiv($now,3600)*3600;if($current<self::START||$current>=self::END)return;
        $parent=$root.self::DIR;$dir=$parent.'/'.$current;$action=$_SERVER['HTTP_X_MELON_ACTION']??'';if(!in_array($action,['writable','capture'],true))return;
        try{if(realpath($parent)!==$parent||is_link($parent)||!is_dir($parent)||(fileperms($parent)&0777)!==0700||realpath($dir)!==$dir||is_link($dir)||!is_dir($dir)||(fileperms($dir)&0777)!==0700)return;
            if(self::read($parent.'/.owner',64)!=="melon-72h-dec14-v1\n"||self::read($parent.'/.htaccess',64)!=="Require all denied\n"||self::read($dir.'/.htaccess',64)!=="Require all denied\n")return;
            $grant=self::read($dir.'/grant',128);if(!preg_match('/\A([0-9]{10}) ([0-9]{10}) ([a-f0-9]{64})\n\z/D',$grant,$m)||!hash_equals($m[3],hash('sha256',$k[1])))return;
            $slot=(int)$m[1];$exp=(int)$m[2];$hour=(int)gmdate('G',$slot+32400);if($slot!==$current||$now<$slot+720||$now>=$slot+3600||$now>=$exp||$exp>$now+600)return;
        }catch(\Throwable){return;}
        $mask=umask(0077);$out=['slot'=>$slot];$status=200;
        try{if($action==='writable'){self::write($dir.'/php-proof',hash('sha256',"write-proof:".$k[1])."\n");$out['writable']=true;}
            else{self::need(self::read($dir.'/php-proof',65)===hash('sha256',"write-proof:".$k[1])."\n",'no_write_proof');foreach(($hour>=1&&$hour<=6)?['top']:array_keys(self::URL) as $chart){try{$out[$chart]=self::capture($dir,$slot,$chart);}catch(\Throwable $e){$status=503;$out[$chart]=['error'=>$e instanceof \DomainException?$e->getMessage():'runtime'];}}}
        }catch(\Throwable $e){$status=503;$out['error']=$e instanceof \DomainException?$e->getMessage():'runtime';}finally{umask($mask);}
        http_response_code($status);header('Content-Type: application/json');echo json_encode($out,JSON_THROW_ON_ERROR),"\n";
    }
}
