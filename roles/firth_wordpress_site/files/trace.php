<?php
/**
 * Sends one OpenTelemetry trace per request: the request itself, plus any HTTP
 * calls WordPress made while handling it.
 *
 * Loaded before WordPress by auto_prepend_file. It deliberately uses no
 * libraries: the OpenTelemetry SDK shares packages with some plugins, and
 * loading two versions of one breaks the site. Nothing here may throw or print.
 */

(static function (): void {
    $endpoint = getenv('WP_TRACE_ENDPOINT');
    if (!$endpoint || PHP_SAPI !== 'fpm-fcgi' || !function_exists('curl_init')) {
        return;
    }

    $start = $_SERVER['REQUEST_TIME_FLOAT'];
    $method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
    $script = $_SERVER['SCRIPT_NAME'] ?? '';
    $path = explode('?', $_SERVER['REQUEST_URI'] ?? '/', 2)[0];
    // nginx logs the same ID, which ties its log lines to this trace.
    $traceId = $_SERVER['REQUEST_ID'] ?? '';
    if (!preg_match('/^[0-9a-f]{32}$/', $traceId)) {
        $traceId = bin2hex(random_bytes(16));
    }
    $rootId = bin2hex(random_bytes(8));
    $calls = [];
    $open = [];

    $span = static function (string $id, string $name, int $kind, float $from, float $to, array $attributes, bool $failed) use ($traceId): array {
        $list = [];
        foreach ($attributes as $key => $value) {
            if ($value === null || $value === '') {
                continue;
            }
            $list[] = ['key' => $key, 'value' => is_int($value)
                ? ['intValue' => (string) $value]
                : ['stringValue' => mb_scrub(substr((string) $value, 0, 1000), 'UTF-8')]];
        }
        return [
            'traceId' => $traceId,
            'spanId' => $id,
            'name' => mb_scrub($name, 'UTF-8'),
            'kind' => $kind,
            'startTimeUnixNano' => sprintf('%d', $from * 1e6) . '000',
            'endTimeUnixNano' => sprintf('%d', $to * 1e6) . '000',
            'attributes' => $list,
            'status' => $failed ? ['code' => 2] : new stdClass(),
        ];
    };

    // WordPress picks up hooks that were registered before it loaded.
    $GLOBALS['wp_filter']['pre_http_request'][PHP_INT_MAX][] = [
        'accepted_args' => 1,
        'function' => static function ($response) use (&$open) {
            // Anything but false means another plugin answered, so no call is made.
            if ($response === false) {
                $open[] = microtime(true);
            }
            return $response;
        },
    ];
    $GLOBALS['wp_filter']['http_api_debug'][10][] = [
        'accepted_args' => 5,
        'function' => static function ($response, $context, $class, $args, $url) use (&$open, &$calls, $span, $rootId): void {
            $now = microtime(true);
            $from = array_pop($open) ?? $now;
            if (count($calls) >= 50) {
                return;
            }
            $code = is_array($response) ? (int) ($response['response']['code'] ?? 0) : 0;
            $verb = is_array($args) ? (string) ($args['method'] ?? 'GET') : 'GET';
            $host = (string) parse_url((string) $url, PHP_URL_HOST);
            // The path is left out because webhook and API URLs can contain keys.
            $calls[] = ['parentSpanId' => $rootId] + $span(bin2hex(random_bytes(8)), "$verb $host", 3, $from, $now, [
                'http.request.method' => $verb,
                'server.address' => $host,
                'http.response.status_code' => $code ?: null,
                'error.type' => $code ? null : 'request_failed',
            ], $code === 0 || $code >= 400);
        },
    ];

    $send = static function () use ($endpoint, $start, $method, $script, $path, $rootId, $span, &$calls): void {
        $error = error_get_last();
        $fatal = $error && ($error['type'] & (E_ERROR | E_PARSE | E_CORE_ERROR | E_COMPILE_ERROR | E_USER_ERROR | E_RECOVERABLE_ERROR));
        $status = http_response_code() ?: 200;
        $end = microtime(true);

        // Group by kind of page, not URL, so SigNoz can compare like with like.
        $route = $script;
        if ($script === '/index.php') {
            $route = 'other';
            if (defined('REST_REQUEST')) {
                $route = 'rest';
            } elseif (isset($GLOBALS['wp_query']) && $GLOBALS['wp_query'] instanceof WP_Query) {
                $query = $GLOBALS['wp_query'];
                foreach (['404', 'feed', 'search', 'front_page', 'home', 'attachment', 'page', 'single', 'archive'] as $kind) {
                    if ($query->{"is_$kind"}()) {
                        $route = $kind;
                        break;
                    }
                }
            }
        }

        $root = $span($rootId, "$method $route", 2, $start, $end, [
            'http.request.method' => $method,
            'http.route' => $route,
            'http.response.status_code' => $status,
            'url.path' => $path,
            'url.scheme' => 'https',
            'server.address' => $_SERVER['SERVER_NAME'] ?? null,
            'client.address' => $_SERVER['REMOTE_ADDR'] ?? null,
            'user_agent.original' => $_SERVER['HTTP_USER_AGENT'] ?? null,
            'wordpress.ajax_action' => str_ends_with($script, '/admin-ajax.php') && is_string($_REQUEST['action'] ?? null) ? $_REQUEST['action'] : null,
            'wordpress.db_queries' => isset($GLOBALS['wpdb']->num_queries) ? (int) $GLOBALS['wpdb']->num_queries : null,
            'php.memory_peak_bytes' => memory_get_peak_usage(true),
            'error.type' => $fatal ? 'php_fatal' : ($status >= 500 ? (string) $status : null),
            'exception.message' => $fatal ? $error['message'] : null,
            'code.file.path' => $fatal ? $error['file'] : null,
            'code.line.number' => $fatal ? $error['line'] : null,
        ], $fatal || $status >= 500);

        $body = json_encode(['resourceSpans' => [[
            'resource' => ['attributes' => [
                ['key' => 'service.name', 'value' => ['stringValue' => (string) getenv('WP_TRACE_SERVICE')]],
            ]],
            'scopeSpans' => [['scope' => ['name' => 'firth_wordpress_site'], 'spans' => [$root, ...$calls]]],
        ]]]);
        if ($body === false) {
            return;
        }

        // The visitor has their page from here on, so sending can't delay it.
        fastcgi_finish_request();
        $curl = curl_init($endpoint);
        curl_setopt_array($curl, [
            CURLOPT_POSTFIELDS => $body,
            CURLOPT_HTTPHEADER => ['Content-Type: application/json', 'Expect:'],
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_PROXY => '',
            CURLOPT_CONNECTTIMEOUT_MS => 200,
            CURLOPT_TIMEOUT_MS => 500,
            CURLOPT_NOSIGNAL => true,
        ]);
        curl_exec($curl);
    };

    // Registered from inside a shutdown function so that it runs after
    // WordPress's own, which can still be producing output.
    register_shutdown_function(static function () use ($send): void {
        register_shutdown_function(static function () use ($send): void {
            try {
                $send();
            } catch (Throwable) {
                // Losing a trace is better than breaking a page.
            }
        });
    });
})();
