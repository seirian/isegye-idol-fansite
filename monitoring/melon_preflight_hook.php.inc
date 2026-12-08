        // ISEGYE-MELON-WEB-PREFLIGHT: disabled without an expiring hash-only grant.
        if ($path === '/ops/melon-trial/runtime_check.php' && ($_SERVER['REQUEST_URI'] ?? '') === $path) {
            header('Cache-Control: private, no-store'); header('X-Robots-Tag: noindex, nofollow');
            http_response_code(404);
            if ($method !== 'POST' || ($_SERVER['HTTPS'] ?? '') !== 'on' || ($_SERVER['QUERY_STRING'] ?? '') !== '' || (string)($_SERVER['CONTENT_LENGTH'] ?? '0') !== '0' || !empty($_SERVER['HTTP_TRANSFER_ENCODING'])) return;
            $header = $_SERVER['HTTP_AUTHORIZATION'] ?? '';
            if (!preg_match('/\ABearer ([0-9a-f]{64})\z/D', $header, $parts)) return;
            $grant = $this->root.'/.melon-preflight-grant';
            clearstatcache(true, $grant);
            if (is_link($grant) || !is_file($grant) || realpath($grant) !== $grant || (fileperms($grant) & 0777) !== 0600 || filesize($grant) > 96) return;
            $raw = @file_get_contents($grant, false, null, 0, 97);
            if (!is_string($raw) || !preg_match('/\A([1-9][0-9]{9}) ([0-9a-f]{64})\n\z/D', $raw, $m)) return;
            $now = time();
            if ((int)$m[1] <= $now || (int)$m[1] > $now + 600 || !hash_equals($m[2], hash('sha256', $parts[1]))) return;
            unset($m, $parts, $header, $raw);
            $result = ['curl'=>false,'dom'=>false,'pdo_mysql'=>false];
            try { $result['curl'] = extension_loaded('curl') && function_exists('curl_init') && function_exists('curl_exec');
                if (class_exists('DOMDocument', false) && class_exists('DOMXPath', false)) {
                    $doc = new \DOMDocument();
                    if ($doc->loadHTML('<html><body><table><tr data-song-no="1"><td>x</td></tr></table></body></html>', LIBXML_NONET|LIBXML_NOERROR|LIBXML_NOWARNING)) {
                        $found=(new \DOMXPath($doc))->query('//tr[@data-song-no="1"]'); $result['dom'] = $found !== false && $found->length === 1;
                    }
                }
                $result['pdo_mysql'] = class_exists('PDO', false) && in_array('mysql', \PDO::getAvailableDrivers(), true);
            } catch (\Throwable) { /* missing functionality is not success */ }
            header('Content-Type: application/json; charset=utf-8'); http_response_code(in_array(false,$result,true)?503:200);
            echo json_encode($result), "\n"; return;
        }
