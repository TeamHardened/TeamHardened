<?php
/*
 * Completes WordPress's installer for the WordPress sample
 * (samples/wordpress). Run by the playbook (projects role) inside the
 * wordpress container, never from the web: it is mounted outside the web
 * root.
 *
 * Why: a new WordPress site lets whoever opens it first create its admin
 * account, and bots scan for fresh installs to take them over within
 * minutes. Completed before anyone can reach it, the site is never
 * unclaimed.
 *
 * Usage: php install.php <host name> <admin user> <admin email>
 * The admin's password is the project's generated secret admin_password
 * (/run/secrets/admin_password). Prints "installed" or "already installed";
 * exits 3 while WordPress's files or its database are not ready yet.
 */

if (PHP_SAPI !== 'cli' || $argc !== 4) {
    fwrite(STDERR, "usage: php install.php HOST USER EMAIL\n");
    exit(2);
}
[, $host, $user, $email] = $argv;

// The entrypoint copies WordPress into the volume on first start.
if (!is_file('/var/www/html/wp-load.php') || !is_file('/var/www/html/wp-config.php')) {
    fwrite(STDERR, "WordPress's files are not in place yet\n");
    exit(3);
}

// What the installer would see in a browser: the site's own name, over
// HTTPS (the WAF ends TLS), so its address is stored as https://<host>.
$_SERVER['HTTP_HOST'] = $host;
$_SERVER['HTTPS'] = 'on';
$_SERVER['REQUEST_URI'] = '/';
$_SERVER['SERVER_PORT'] = '443';
define('WP_INSTALLING', true);

try {
    require '/var/www/html/wp-load.php';
} catch (Throwable $e) {
    fwrite(STDERR, "WordPress cannot load yet: " . $e->getMessage() . "\n");
    exit(3);
}
require_once ABSPATH . 'wp-admin/includes/upgrade.php';

if (is_blog_installed()) {
    echo "already installed\n";
    exit(0);
}

$password = trim((string) @file_get_contents('/run/secrets/admin_password'));
if (strlen($password) < 20) {
    fwrite(STDERR, "no admin_password secret: the projects entry needs secrets: [db_password, admin_password]\n");
    exit(1);
}

$result = wp_install($host, $user, $email, true, '', wp_slash($password));
if (empty($result['user_id'])) {
    fwrite(STDERR, "the installer did not create the admin account\n");
    exit(1);
}
echo "installed\n";
