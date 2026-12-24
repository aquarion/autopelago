# Adding a new Laravel app to firth

Laravel apps run as Docker containers managed by the `firth_laravel_app` Ansible role. Each app gets a system user, MySQL database, optional Redis user, an nginx vhost, and a GitHub Actions deploy key automatically provisioned.

Docket is the most complete reference implementation for this pattern.

---

## 1. Prerequisites

- The app's Docker image must be published to GHCR (`ghcr.io/<org>/<name>`)
- The image should set `OTEL_RESOURCE_ATTRIBUTES` itself, from build args, e.g.
  `service.version=$APP_VERSION,deployment.environment=$APP_ENV,service.revision=$APP_PR_NUMBER,service.branch=$APP_BRANCH`.
  The role sets `OTEL_SERVICE_NAME` and the exporter settings, but not the resource attributes: deploys
  pull `latest`, so only the image knows which release it is. An image that doesn't set them reports no version or environment.
- A GitHub token with `repo` and `secrets:write` scope for the repository (to upload the deploy key)
- A GitHub token with `read:packages` scope for GHCR (shared `ghcr_token` in vault usually suffices)
- An nginx SSL snippet in `roles/firth_nginx/templates/snippets/` matching the domain's certificate

---

## 2. Generate secrets

Generate secrets for the new app and add them to a vault file at `host_vars/firth.water.gkhs.net/laravel/<appname>.vault.yml`:

```yaml
vault_<appname>_app_key: "base64:..."   # php artisan key:generate --show
vault_<appname>_db_password: "..."
vault_<appname>_redis_password: "..."   # if using Redis
vault_<appname>_es_user: "..."          # if using Elasticsearch
vault_<appname>_es_pass: "..."          # if using Elasticsearch
```

For staging add corresponding `vault_<appname>_staging_*` variants.

To generate a Laravel app key without a running container:
```bash
docker run --rm php:8.3-cli php -r "echo 'base64:'.base64_encode(random_bytes(32)).PHP_EOL;"
```

Encrypt the vault file before committing:
```bash
ansible-vault encrypt host_vars/firth.water.gkhs.net/laravel/<appname>.vault.yml
```

---

## 3. Add the app to laravel_apps.yml

In `host_vars/firth.water.gkhs.net/laravel_apps.yml`, add an entry to `firth_laravel_app_apps`:

```yaml
- name: myapp                              # unique; becomes system user, container name, working dir
  image: ghcr.io/myorg/myapp
  image_tag: latest
  backend: fpm                             # fpm (PHP-FPM on port 9000) or octane (HTTP on port 8000)
  port: 9005                               # host-side port; must be unique across all apps
  server_name: myapp.example.com
  app_url: https://myapp.example.com
  app_key: "{{ vault_myapp_app_key }}"
  app_name: My App
  ssl_snippet: example                     # matches roles/firth_nginx/templates/snippets/<name>
  github_repo: myorg/myapp
  github_deploy_token: "{{ laravel_apps_deploy_token_myorg }}"
  ghcr_username: "{{ ghcr_username }}"
  ghcr_token: "{{ ghcr_token }}"
  worker: false                              # optional; spin up a second container running the queue worker
  worker_command: queue:work                 # optional; artisan command for the worker (default: queue:work, use 'horizon' for Laravel Horizon; options are allowed)
  client_max_body_size: 64m                  # optional; nginx request size limit (default: nginx's own)
  mysql:
    db_name: myapp
    db_user: myapp
    db_password: "{{ vault_myapp_db_password }}"
  redis:                                   # optional
    username: myapp
    password: "{{ vault_myapp_redis_password }}"
  mail:                                    # optional; uses shared SMTP credentials
    host: "{{ laravel_apps_mail_host }}"
    port: "{{ laravel_apps_mail_port }}"
    username: "{{ laravel_apps_mail_username }}"
    password: "{{ laravel_apps_mail_password }}"
    from_address: "{{ laravel_apps_mail_from_address }}"
    from_name: "My App Support"
  elasticsearch:                           # optional; provisions a scoped ES role/user and injects env vars
    username: myapp
    password: "{{ vault_myapp_es_pass }}"
    index_pattern: "myapp-*"             # optional; defaults to "<name>-*"
    host: "{{ firth_elasticsearch_host }}"          # optional; defaults to host.docker.internal
  s3:                                      # optional; private bucket plus an IAM user for it
    bucket: myapp-files
    region: eu-west-1
  additional_env:                          # optional; arbitrary env vars passed to the container
    MY_API_KEY: "{{ vault_myapp_api_key }}"
  additional_files:                        # optional; files copied into container at storage/app/<dest>
    - src: files/laravel/myapp/secret.vault.json
      dest: secret.json
```

### Choosing a port

Ports currently in use:

| App            | Port (prod) | Port (staging) |
|----------------|-------------|----------------|
| alchemistic    | 9000        | —              |
| novelathon     | 9001        | 9002           |
| bloom          | 8000        | 8001           |
| docket         | 9003        | 9004           |
| wereabouts     | 9005        | 9006           |
| thalium        | 8002        | 8003           |
| lifestream-web | 9007        | 9008           |
| materialistic  | 9009        | 9010           |
| optimistic     | 9011        | 9012           |

Pick the next available port. FPM apps use 9xxx; octane apps use 8xxx by convention.

### Optional: staging environment

Add a `staging:` block to the app entry to get a second deployment at a separate domain:

```yaml
  staging:
    image_tag: staging
    port: 9006                             # must also be unique
    server_name: myapp.istic.dev
    app_url: https://myapp.istic.dev
    app_key: "{{ vault_myapp_staging_app_key }}"
    ssl_snippet: istic_dev
    mysql:
      db_name: myapp_staging
      db_user: myapp_staging
      db_password: "{{ vault_myapp_staging_db_password }}"
    redis:                                 # if prod has redis, staging needs it too
      username: myapp_staging
      password: "{{ vault_myapp_staging_redis_password }}"
    additional_env:                        # replaces prod additional_env entirely — repeat any keys you need
      MY_API_KEY: "{{ vault_myapp_staging_api_key }}"
```

Staging inherits `mail`, `worker`, `worker_command`, `client_max_body_size`, `workdir`, `ssl_snippet`, `www_redirect`, `nginx_snippet`, `additional_files`, and `additional_env` from the prod entry unless overridden. Note that `additional_env` is replaced entirely if provided — it is not merged with the prod value.

### Optional: Elasticsearch

If the app needs Elasticsearch, add an `elasticsearch:` block to the app entry. The role will:

1. Create an Elasticsearch role named `<appname>` scoped to `<index_pattern>` indices with `all` privileges and `monitor` cluster access
2. Create or update an Elasticsearch user with the given credentials and assign them to that role (password is always synced from the vault value)
3. Inject the following env vars into the container:

| Env var | Value |
|---|---|
| `ELASTICSEARCH_HOST` | `host.docker.internal` (or `host:`) |
| `ELASTICSEARCH_PORT` | `9200` (or `port:`) |
| `ELASTICSEARCH_SCHEME` | `https` |
| `ELASTICSEARCH_USER` | `username:` |
| `ELASTICSEARCH_PASS` | `password:` |

Staging inherits the prod `elasticsearch:` block unless overridden. If you need separate staging credentials, add an `elasticsearch:` key under `staging:` — note the staging username should differ from prod to ensure a separate ES user is created.

### Optional: S3

Add an `s3:` block with a `bucket` and `region`. The role will, using the `istic` AWS profile on the machine running the playbook:

1. Create a private, versioned bucket that keeps deleted or overwritten files for 30 days
2. Create an IAM user, `<appname>-s3`, that can only read, write and delete files in that bucket
3. Create its access key and write it to `host_vars/firth.water.gkhs.net/laravel/<appname>_aws.vault.yml`, encrypted
4. Tag the bucket, user and policy with `Application` (the app's name) and `Environment` (`production` or `staging`)
5. Inject `AWS_BUCKET`, `AWS_DEFAULT_REGION`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` into the container. Set `s3.env` if the app reads other names

**Commit the vault file it writes.** Runs without it stop, because AWS never shows the secret again. If the file is lost, add `-e firth_laravel_app_s3_replace_key=<appname>` (or `<appname>-staging`) to replace the key. A running app can't reach its files until it is redeployed, so don't skip `laravel_apps_deploy` on that run.

Staging doesn't inherit the block, so that it never shares production's bucket: give it its own under `staging:`.

### Optional: custom nginx locations

If the app needs extra nginx location blocks (e.g. auth-gated file serving, internal subrequests), create a snippet template and reference it by name:

```yaml
  nginx_snippet: myapp                     # -> roles/firth_laravel_app/templates/vhosts/snippets/myapp.conf.j2
```

The snippet is deployed to `/etc/nginx/snippets/apps/myapp.conf` on the server and included inside the vhost's server block before `location /`. The template has access to all `fla_ctx` variables, so you can use `{{ fla_ctx.name }}`, `{{ fla_ctx.server_name }}`, `{{ docker_root }}`, etc.

Staging inherits `nginx_snippet` from prod unless overridden with `staging.nginx_snippet`. Since the snippet template is parameterised, a single snippet usually works for both — staging gets its own `fla_ctx.name` and `fla_ctx.server_name` automatically.

### Optional: additional files

For files that need to be present inside the container (e.g. service account credentials):

1. Place the file under `files/laravel/<appname>/` in the repo
2. If it contains secrets, encrypt it: `ansible-vault encrypt files/laravel/<appname>/secret.vault.json`
3. Add it to `.pre-commit-config.yaml` exclusions (see docket as an example for `.vault.json`)
4. Reference it in `additional_files:` — it will be copied to `<docker_root>/<appname>/secrets/<dest>` and bind-mounted into the container at `<workdir>/storage/app/<dest>` (read-only)

---

## 4. Bootstrap the infrastructure

The first deploy of a new app is a two-step process because the image may not exist yet when Ansible first runs.

### Step 1: provision without deploying the container

```bash
ansible-playbook playbook.yml -l firth --tags firth_laravel_app --skip-tags laravel_apps_deploy
```

This creates:
- System user `myapp` in the `docker` group
- SSH deploy keypair, uploaded as `FIRTH_SSH_KEY` to the GitHub repo's Actions secrets
- MySQL database and user
- Redis ACL user (if configured)
- Elasticsearch role and user (if configured)
- nginx vhost at `/etc/nginx/sites-enabled/myapp.example.com.conf` (plus snippet at `/etc/nginx/snippets/apps/` if configured)
- Working directory at `{{ docker_root }}/myapp/`

### Step 2: build and push the initial image

Trigger your CI pipeline, or build and push manually:

```bash
docker build -t ghcr.io/myorg/myapp:latest .
docker push ghcr.io/myorg/myapp:latest
```

For staging, push a `staging` tag too if you have a staging block.

### Step 3: deploy the container

```bash
ansible-playbook playbook.yml -l firth --tags firth_laravel_app
```

This pulls the image, starts the container, waits for it to be running, copies Vite build assets from the container, then runs database migrations.

---

## 5. Subsequent deploys

After the initial bootstrap, deployments happen automatically via GitHub Actions using the `FIRTH_SSH_KEY` secret that was uploaded in step 1. The deploy workflow SSHes into firth as the app's system user and runs `docker compose pull && docker compose up -d`.

Running the playbook again is idempotent — it will only restart the container if the compose file changed.

---

## 6. Verify

```bash
# Check the container is running
ssh firth.water.gkhs.net 'docker ps | grep myapp'

# Check the nginx vhost is active
ssh firth.water.gkhs.net 'nginx -T 2>/dev/null | grep myapp.example.com'

# Hit the app through nginx
curl -sk https://myapp.example.com -o /dev/null -w '%{http_code}'
```
