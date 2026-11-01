<?php
/*
 * Plugin Name: Sample hardening
 * Description: Settings of the WordPress sample (samples/wordpress) that
 *   only WordPress itself can apply. A "must-use" plugin, mounted
 *   read-only: it always runs and cannot be switched off in the dashboard.
 */

// The version number in every page's <meta name="generator"> and feed
// tells a scanner which known vulnerabilities to try.
remove_action('wp_head', 'wp_generator');
add_filter('the_generator', '__return_empty_string');

// XML-RPC is refused by Apache already (apache/hardening.conf); this also
// turns it off for anything that reaches it some other way.
add_filter('xmlrpc_enabled', '__return_false');

// Account names are half a login. Without this, anyone can list them:
// from the REST API (/wp-json/wp/v2/users) and by trying /?author=1, 2, ...
// Logged-in users keep the API; visitors get neither.
add_filter('rest_endpoints', function ($endpoints) {
    if (!is_user_logged_in()) {
        unset($endpoints['/wp/v2/users'], $endpoints['/wp/v2/users/(?P<id>[\d]+)']);
    }
    return $endpoints;
});
// Priority 1: before WordPress's own canonical redirect, which would send
// ?author=1 to /author/<the account's name>/ and so give the name away.
add_action('template_redirect', function () {
    if (!is_user_logged_in() && (isset($_GET['author']) || is_author())) {
        wp_safe_redirect(home_url('/'), 301);
        exit;
    }
}, 1);

// A failed login says only that it failed, not whether the account
// exists.
add_filter('login_errors', function () {
    return 'The login failed.';
});
