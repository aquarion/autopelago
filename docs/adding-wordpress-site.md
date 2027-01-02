# Adding a WordPress site to firth

The `firth_wordpress_site` role hosts each WordPress site separately: its own system user, PHP-FPM container and nginx vhost. nginx serves static files itself and passes PHP to the site's container over a unix socket.

PHP only runs on demand, so an idle site is a single small process.

What a site's PHP can do is deliberately limited:

- WordPress, plugins and themes are mounted read-only. PHP can only write to `wp-content/uploads` and any `writable_paths` you add.
- nginx never runs PHP from a writable path.
- It can't see other sites' files or sockets. Starting shell commands is blocked too (`disable_functions`, dropped capabilities, `no-new-privileges`, and a `noexec` `/tmp`), though a determined attacker with code execution and a writable path is not fully contained — add `putenv` to `firth_wordpress_site_disable_functions` for a site whose plugins don't need it.

The trade-off is that **nothing can be installed, updated or edited from the WordPress dashboard**. Updates are run from the host with `wp`, as the site's user.

---

## 1. DNS and certificate

Follow steps 2 and 3 of [Adding an SFTP-hosted site](adding-sftp-hosted-site.md). The certificate must cover `server_name` and every alias.

## 2. Define the site

Add it to `host_vars/firth.water.gkhs.net/wordpress_sites.yml`, which lists every option:

```yaml
- name: example
  live: false
  server_name: example.com
  aliases: [www.example.com]
  ssl_snippet: example
```

- `name` sets the system user (`wp-example`) and directory (`{{ docker_root }}/wordpress_sites/example`).
- `live: false` sets everything up without enabling the vhost, so files can be put in place first.
- `aliases` are only for other names of the same site. Redirects that users manage belong in Alchemistic.
- `mysql` creates a database and user. Put the password in a `.vault.yml` file. It doesn't write `wp-config.php`.

## 3. Create the container

```bash
ansible-playbook playbook.yml --tags firth_wordpress_site --limit firth.water.gkhs.net
```

## 4. Add the WordPress files

Put them in `{{ docker_root }}/wordpress_sites/example/htdocs`, owned by `wp-example:www-data`. Set the database host in `wp-config.php` to `172.17.0.1`.

Check it before going live. This should print the site's address:

```bash
docker exec wordpress-example-php-1 php -r 'require "/var/www/html/wp-load.php"; echo home_url(), "\n";'
```

## 5. Go live

Remove `live: false` and run the playbook again.

---

## Email

The PHP container has no local mail server, and the host's exim only listens on localhost, so WordPress's default `mail()` can't send — password resets and contact-form mail would be lost. `wp_mail()` is instead routed over SMTP to Postmark by `files/mail.php`, which loads before WordPress.

This is off until a token is set. To turn it on:

1. Put a Postmark Server API Token in a `*.vault.yml` file on firth, e.g. `vault_wordpress_postmark_token`.
2. Point `firth_wordpress_site_mail_token` at it (shared across all sites), or set `mail_token` on a single site.
3. Set `from_address` (and optionally `from_name`) per site to a sender Postmark has verified for that domain. Without it, WordPress's default `wordpress@<domain>` is used, which Postmark will reject unless that sender is verified.

The token is passed to PHP as an environment variable in the FPM pool, not written into any WordPress file. A plugin's own SMTP settings, if a site has one, still take precedence.

---

## Monitoring in SigNoz

Each site appears as the service `wordpress-<name>`, with no setup in WordPress:

- **Traces:** one per PHP request, with the kind of page, status, number of database queries, peak memory, any fatal error, and the HTTP calls WordPress made. Time spent in individual database queries isn't recorded.
- **Logs:** nginx access and error logs, and PHP errors. `log.source` is `nginx_access`, `nginx_error` or `php`. Access log lines are linked to their trace.

Query strings are removed before anything reaches SigNoz, because they can hold password-reset keys and email addresses. The full URLs are only in `/var/log/nginx/wordpress_<name>.access.log`, which is JSON. PHP error messages are sent as they are.

Traces come from `files/trace.php`, which is loaded before WordPress. It uses no libraries because the OpenTelemetry SDK shares packages with some plugins, and two versions of one can break a site. To turn traces off for a site, set `tracing: false`; its logs are still sent.

Sites send traces to a collector in `{{ docker_root }}/wordpress-otel`, which passes them to SigNoz. They aren't on the `firth_services` network because the PHP-FPM ports there have no authentication: any container on it can run code in the others.

---

## Moving a site from miscweb

1. Define the site with `live: false` and run the role.
2. Look for `.htaccess` files in the old site. nginx ignores them, so anything beyond WordPress's standard rewrite rules needs an equivalent: `private_paths` for folders that are denied, or a change to the vhost template.
3. Find folders plugins write to, such as caches, and add them to `writable_paths`.
4. Copy the files across and set their owner:

   ```bash
   sudo rsync -a {{ docker_root }}/miscweb/hosts/example.com/htdocs/ {{ docker_root }}/wordpress_sites/example/htdocs/
   sudo chown -R wp-example:www-data {{ docker_root }}/wordpress_sites/example/htdocs
   ```

5. In one commit, remove `live: false` and delete the site's names and `server` blocks from `roles/firth_nginx/templates/vhosts/miscweb`. If both define the same name, nginx ignores one of them.
6. Re-sync **only the uploads** to pick up recent ones, so the `wp-config.php` edited in step 4 isn't overwritten with the old one:

   ```bash
   sudo rsync -a {{ docker_root }}/miscweb/hosts/example.com/htdocs/wp-content/uploads/ {{ docker_root }}/wordpress_sites/example/htdocs/wp-content/uploads/
   ```

   Then run the playbook with `--tags nginx,firth_wordpress_site`.
7. Check the site, including logging in and uploading an image.
8. Move the old directory out of `miscweb/hosts`, so there's only one copy for update scripts to find.

To go back, revert the commit and run the playbook. The old files are still in place until step 8, but uploads made since the move only exist in the new copy.

## Removing a site

Set `state: absent` and run the role. That removes the vhost and container but keeps the files, database and system user. Delete those by hand, then remove the entry.
