# Adding a WordPress site to firth

The `firth_wordpress_site` role hosts each WordPress site separately: its own system user, PHP-FPM container and nginx vhost. nginx serves static files itself and passes PHP to the site's container over a unix socket.

PHP only runs on demand, so an idle site is a single small process.

What a site's PHP can do is deliberately limited:

- WordPress, plugins and themes are mounted read-only. PHP can only write to `wp-content/uploads` and any `writable_paths` you add.
- nginx never runs PHP from a writable path.
- It can't see other sites' files or sockets, or start shell commands.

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
6. Repeat step 4 to pick up recent uploads, then run the playbook with `--tags nginx,firth_wordpress_site`.
7. Check the site, including logging in and uploading an image.
8. Move the old directory out of `miscweb/hosts`, so there's only one copy for update scripts to find.

To go back, revert the commit and run the playbook. The old files are still in place until step 8, but uploads made since the move only exist in the new copy.

## Removing a site

Set `state: absent` and run the role. That removes the vhost and container but keeps the files, database and system user. Delete those by hand, then remove the entry.
