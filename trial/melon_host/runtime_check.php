<?php
declare(strict_types=1);
// Mount only in the approved isolated HTTPS route. No DB, filesystem or external requests.
ini_set('display_errors', '0');
header('Cache-Control: private, no-store');
header('X-Content-Type-Options: nosniff');
header('X-Robots-Tag: noindex, nofollow');
$key = (string) getenv('MELON_PREFLIGHT_TOKEN');
$exp = (string) getenv('MELON_PREFLIGHT_EXPIRES');
$now = time();
if (($_SERVER['HTTPS'] ?? '') !== 'on' || ($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST'
    || ($_SERVER['QUERY_STRING'] ?? '') !== '' || (string) ($_SERVER['CONTENT_LENGTH'] ?? '0') !== '0'
    || !empty($_SERVER['HTTP_TRANSFER_ENCODING']) || !preg_match('/^[a-f0-9]{64}$/D', $key)
    || preg_match('/^[1-9][0-9]{0,10}$/D', $exp) !== 1 || (int)$exp <= $now || (int)$exp > $now + 600
    || !hash_equals('Bearer ' . $key, $_SERVER['HTTP_AUTHORIZATION'] ?? '')) {
    http_response_code(404); exit;
}
$checks = [
    'curl' => extension_loaded('curl') && function_exists('curl_init') && function_exists('curl_exec'),
    'dom' => false,
    'pdo_mysql' => class_exists('PDO', false) && in_array('mysql', PDO::getAvailableDrivers(), true),
];
try {
    if (class_exists('DOMDocument', false) && class_exists('DOMXPath', false)) {
        $doc = new DOMDocument();
        if ($doc->loadHTML('<html><body><table><tr data-song-no="1"><td>test</td></tr></table></body></html>', LIBXML_NONET | LIBXML_NOERROR | LIBXML_NOWARNING)) {
            $found = (new DOMXPath($doc))->query('//tr[@data-song-no="1"]');
            $checks['dom'] = $found !== false && $found->length === 1;
        }
    }
} catch (Throwable $ignored) { $checks['dom'] = false; }
http_response_code(in_array(false, $checks, true) ? 503 : 200);
header('Content-Type: application/json; charset=utf-8');
echo json_encode($checks), "\n";
