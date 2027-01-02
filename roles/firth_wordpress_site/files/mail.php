<?php
/**
 * Routes wp_mail() through an SMTP relay instead of the container's local
 * sendmail, which doesn't exist: the PHP container has no mail server, and
 * exim on the host only listens on localhost. WordPress's default mail()
 * therefore fails silently, losing password resets and contact-form mail.
 *
 * Loaded before WordPress by wp-prepend.php. It registers its hooks by writing
 * into $wp_filter directly, the same way trace.php does, because WordPress
 * isn't loaded yet and add_filter() doesn't exist. It does nothing unless
 * WP_SMTP_HOST is set, so a site with no mail credentials is left untouched.
 *
 * Settings come from the PHP-FPM pool (env[...] in pool.conf.j2):
 *   WP_SMTP_HOST, WP_SMTP_PORT, WP_SMTP_USER, WP_SMTP_PASS
 *   WP_MAIL_FROM, WP_MAIL_FROM_NAME  (optional default sender)
 */

(static function (): void {
    if (!getenv('WP_SMTP_HOST') || PHP_SAPI !== 'fpm-fcgi') {
        return;
    }

    // Point PHPMailer at the relay. The $phpmailer object is passed by
    // reference; setting its properties takes effect whether or not the
    // callback declares the reference, because it's an object.
    $GLOBALS['wp_filter']['phpmailer_init'][10][] = [
        'accepted_args' => 1,
        'function' => static function ($phpmailer): void {
            $phpmailer->isSMTP();
            $phpmailer->Host = (string) getenv('WP_SMTP_HOST');
            $phpmailer->Port = (int) (getenv('WP_SMTP_PORT') ?: 587);
            $phpmailer->SMTPAuth = true;
            $phpmailer->Username = (string) getenv('WP_SMTP_USER');
            $phpmailer->Password = (string) getenv('WP_SMTP_PASS');
            $phpmailer->SMTPSecure = 'tls';
        },
    ];

    // A default sender, overridable by plugins: these run at priority 1, so a
    // plugin's own wp_mail_from filter at the usual priority 10 still wins. The
    // relay (e.g. Postmark) rejects senders it hasn't verified, so this should
    // be an address that belongs to the site's sending domain.
    $from = getenv('WP_MAIL_FROM');
    if ($from !== false && $from !== '') {
        $GLOBALS['wp_filter']['wp_mail_from'][1][] = [
            'accepted_args' => 1,
            'function' => static fn($address) => $from,
        ];
    }
    $fromName = getenv('WP_MAIL_FROM_NAME');
    if ($fromName !== false && $fromName !== '') {
        $GLOBALS['wp_filter']['wp_mail_from_name'][1][] = [
            'accepted_args' => 1,
            'function' => static fn($name) => $fromName,
        ];
    }
})();
