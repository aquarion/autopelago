<?php
/**
 * Loaded before WordPress by auto_prepend_file. Pulls in the role's optional
 * helpers, each of which decides for itself whether to do anything based on the
 * environment. Keeping one prepend file means PHP only has a single
 * auto_prepend_file, whatever combination of helpers a site has turned on.
 *
 * Nothing loaded from here may throw or print.
 */

foreach (['/opt/trace.php', '/opt/mail.php'] as $firth_wordpress_helper) {
    if (is_file($firth_wordpress_helper)) {
        require $firth_wordpress_helper;
    }
}
unset($firth_wordpress_helper);
