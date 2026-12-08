# Deploying Sentra to production

This guide takes Sentra from this repository to a live HTTPS address that real users, such as a
course teacher, can sign up to. It uses one Linux server with Docker and `compose.prod.yaml`.

Read it once from start to finish before you begin. Every command is run **on the server** unless
it says otherwise. Replace `sentra.example.com` with your own domain everywhere.

---

## 0. Before you start

**What gets deployed.** `compose.prod.yaml` runs everything on one server:

| Service | What it does | Reachable from the internet? |
|---|---|---|
| `caddy` | HTTPS certificate and the one public entrance | Yes, ports 80 and 443 |
| `web` | The Next.js web app | Only through Caddy |
| `api` | The FastAPI backend; runs the database migrations when it starts | Only through Caddy, at `/api` |
| `worker`, `analysis-worker`, `scheduler` | Background jobs: campaign runs, the LLM judge, schedules | No |
| `db` (PostgreSQL), `redis` | Data and the job queue | No |
| `lab-*` (4 targets) | The intentionally vulnerable Security Lab targets | No; isolated network |

**Campaign testing scope in this build.** Campaign attempts are restricted to ready Sentra
Security Lab deployments at their exact catalogue endpoints. Ordinary registered targets are
refused before a campaign attempt is sent. Do not use this build for live assessments of external
applications.

Some built-in test templates remain intentionally empty where the local lab doesn't model the
scenario or where evidence needs another component, such as browser-side rendering. Those tests
are skipped with a reason in the run summary. The LLM judge and adaptive agent need models assigned
to their tasks; without them, deterministic checks still run but those AI tasks do not.

Before deploying, commit and push everything you want on the server. The server only gets what is
in git.

Everything else in this guide works today.

**What it costs (roughly).** A server costs about US$7–25 a month, a domain about US$10 a year
(or nothing with a free subdomain), and e-mail is free for low volumes. An LLM key is optional
and charged by use.

---

## 1. Get a server

You need:

- **At least 2 vCPU and 4 GB RAM.** 8 GB is comfortable. The first build of the images needs
  the memory.
- **40 GB disk** or more.
- **Ubuntu 24.04 LTS.**
- A **public IPv4 address**.

Any provider works, for example:

| Provider | A size that fits |
|---|---|
| Hetzner Cloud | CX32 (4 vCPU, 8 GB) |
| DigitalOcean | Basic droplet, 4 GB / 2 vCPU |
| AWS Lightsail | 4 GB plan |
| Azure for Students / GitHub Student Pack | Free credit for a B2s VM |

When you create it, **add your SSH public key**: don't use password login. On your own computer,
`cat ~/.ssh/id_ed25519.pub` shows the key; make one with `ssh-keygen -t ed25519` if you have none.

Write down the server's **IP address**.

---

## 2. Point a domain at the server

1. Buy a domain (Namecheap, Cloudflare, Porkbun …), or take a free subdomain from
   [DuckDNS](https://www.duckdns.org).
2. In the domain's DNS settings, add an **A record**:

   | Type | Name | Value | TTL |
   |---|---|---|---|
   | A | `sentra` (or `@` for the bare domain) | the server's IP | 300 |

   If you use Cloudflare, set the record to **DNS only** (grey cloud) at least until Caddy has the
   certificate.
3. Wait a few minutes, then check from your own computer:

   ```bash
   dig +short sentra.example.com
   ```

   It must print the server's IP. Don't continue until it does: Caddy can't get a certificate
   for a name that doesn't point at the server.

---

## 3. Prepare the server

Log in as root the first time:

```bash
ssh root@<server-ip>
```

**3.1 Create your own user** (and stop working as root):

```bash
adduser deploy
usermod -aG sudo deploy
rsync --archive --chown=deploy:deploy ~/.ssh /home/deploy
```

Log out, then log in as `deploy`:

```bash
ssh deploy@<server-ip>
```

**3.2 Turn off password and root login over SSH.** Edit `/etc/ssh/sshd_config` and set:

```
PermitRootLogin no
PasswordAuthentication no
```

Then reload SSH. Keep your current session open and test a new login in a second terminal first:

```bash
sudo systemctl reload ssh
```

**3.3 Firewall:** allow only SSH, HTTP and HTTPS:

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
```

If your provider has its own cloud firewall (Hetzner, DigitalOcean, AWS, Azure), open the same
ports there too.

**3.4 Automatic security updates:**

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y unattended-upgrades fail2ban git
sudo dpkg-reconfigure --priority=low unattended-upgrades
```

**3.5 Swap** (protects the build on a 4 GB server from running out of memory):

```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

---

## 4. Install Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker deploy
```

Log out and in again, then check both commands answer:

```bash
docker run --rm hello-world
docker compose version
```

**Limit the size of container logs**, otherwise they fill the disk over time. Create
`/etc/docker/daemon.json`:

```json
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "5" }
}
```

Then restart Docker:

```bash
sudo systemctl restart docker
```

---

## 5. Set up e-mail

Sentra **needs working e-mail**. A new account must confirm its address before it can log in, and
invitations are sent by e-mail. **Wrong mail settings also make logging in fail** (see
Troubleshooting), so do this step carefully.

Pick one provider:

| Provider | `SMTP_HOST` | `SMTP_PORT` | `SMTP_USERNAME` | `SMTP_PASSWORD` | Free tier |
|---|---|---|---|---|---|
| Brevo | `smtp-relay.brevo.com` | 587 | your Brevo SMTP login | an SMTP key | 300 / day |
| Mailgun | `smtp.mailgun.org` | 587 | `postmaster@<your mail domain>` | the domain's SMTP password | trial |
| SendGrid | `smtp.sendgrid.net` | 587 | `apikey` (literally) | an API key | 100 / day |
| Gmail | `smtp.gmail.com` | 587 | your Gmail address | an **app password** (needs 2-step verification) | ~500 / day |

With all of them, set `SMTP_STARTTLS=true` and `SMTP_SSL=false` for port 587. For port 465, set
`SMTP_SSL=true` and `SMTP_STARTTLS=false` instead.

**So that mail doesn't land in spam**, verify your sending domain at the provider. The provider
shows the exact DNS records to add, usually:

- **SPF**: a TXT record such as `v=spf1 include:<provider> ~all`;
- **DKIM**: one or two TXT or CNAME records;
- **DMARC**: a TXT record named `_dmarc` with the value `v=DMARC1; p=none`.

`MAIL_FROM` must be an address of that verified domain, e.g. `Sentra <no-reply@sentra.example.com>`.

> **No mail provider at all?** For a short, private demo only, you can set
> `REQUIRE_EMAIL_VERIFICATION=false`. Then anyone can sign up with any address. Invitations still
> need e-mail.

---

## 6. Get the code

```bash
cd ~
git clone https://github.com/joynto7/Sentra.git
cd Sentra
```

**If the repository is private**, add a read-only deploy key. On the server:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/sentra_deploy -N ""
cat ~/.ssh/sentra_deploy.pub
```

Paste the key under GitHub → the repository → **Settings → Deploy keys** (no write access). Then
clone with it:

```bash
GIT_SSH_COMMAND="ssh -i ~/.ssh/sentra_deploy" git clone git@github.com:joynto7/Sentra.git
```

To deploy a fixed version rather than the newest commit, check out a tag:

```bash
git checkout v1.0.0
```

---

## 7. Write the settings

```bash
cp .env.production.example .env
chmod 600 .env
```

Make the secrets. Run each command and paste its output into `.env`:

```bash
openssl rand -hex 24          # POSTGRES_PASSWORD
openssl rand -hex 24          # LAB_API_KEY
openssl rand -hex 24          # LAB_ADMIN_TOKEN
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"   # CREDENTIALS_KEY
```

Then edit the file (`nano .env`) and set at least these:

```
DOMAIN=sentra.example.com
POSTGRES_PASSWORD=<generated>
CREDENTIALS_KEY=<generated>
LAB_API_KEY=<generated>
LAB_ADMIN_TOKEN=<generated>
SMTP_HOST=...
SMTP_PORT=587
SMTP_USERNAME=...
SMTP_PASSWORD=...
SMTP_STARTTLS=true
SMTP_SSL=false
MAIL_FROM=Sentra <no-reply@sentra.example.com>
```

**Optional: Sentra's AI features.** Threat model drafts, the Ask Sentra assistant, the LLM judge
and Autopilot need a model. Without one, those features say that no model is configured.

```
LLM_MODEL=anthropic/claude-sonnet-5-5
ANTHROPIC_API_KEY=<your key>
```

> **Keep a copy of `.env` somewhere safe and private**, e.g. a password manager. If
> `CREDENTIALS_KEY` is lost or changed, stored target credentials and two-step verification
> secrets can't be read any more. Never commit `.env`.

---

## 8. Build and start

```bash
docker compose -f compose.prod.yaml up -d --build
```

The first build takes about 5–10 minutes. Then:

```bash
docker compose -f compose.prod.yaml ps
```

Every service should be `Up`; `db` and `redis` should be `healthy`. If one keeps restarting, see
Troubleshooting.

---

## 9. Check that it works

1. **The API:** open `https://sentra.example.com/api/health`. It should answer
   `{"status":"ok","database":"ok",…}`.
2. **The certificate:** the browser shows a padlock, and `http://` redirects to `https://`.
3. **The web app:** `https://sentra.example.com` shows the landing page, and `/login` shows the
   login form.
4. **E-mail:** register an account with an address you can read. The confirmation e-mail should
   arrive within a minute; check the spam folder too.
5. **The logs show no errors:**

   ```bash
   docker compose -f compose.prod.yaml logs --tail 100 api worker caddy
   ```

---

## 10. Set up the first organization

Sentra separates roles. The person who creates an organization becomes its **Organization
Administrator**, and only a **Security Analyst** may use the Security Lab and run campaigns. The
only administrator of an organization can't change their own role, so the first user needs a
second address:

1. **Register** with address A, confirm it and log in.
2. **Create the organization.** Address A is now its Organization Administrator.
3. **Invite address B.** Under **Members**, invite address B as **Security Analyst**.
4. **Accept the invitation.** Open the invitation e-mail at address B, accept it and set a
   password.
5. **Deploy a lab target.** As B, open **Security Lab** and press **Deploy** on a lab target. It
   becomes a verified target of the organization within about two minutes.
6. **Launch a campaign** against the deployed lab target. Campaign attempts in this build are
   limited to ready Sentra Lab deployments; see section 0.

**For a teacher:** send them the address, this section, and two e-mail addresses to use (for
example their own address and a `+analyst` alias, e.g. `name+analyst@gmail.com`, where the
provider supports it).

The demo seeds (`python -m app.demo`, `python -m app.demo_findings`) refuse to run in production,
so no demo accounts or fake data reach the live server.

---

## 11. Back up the data

Two things hold data: the **database** and the **object storage** (large evidence files).

**11.1 A backup script.** Create `~/backup-sentra.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
cd ~/Sentra
DIR=~/backups; STAMP=$(date +%Y-%m-%d_%H%M)
mkdir -p "$DIR"
docker compose -f compose.prod.yaml exec -T db pg_dump -U sentra -Fc sentra > "$DIR/db_$STAMP.dump"
docker run --rm -v sentra-prod_objects:/data:ro -v "$DIR":/backup alpine \
  tar czf "/backup/objects_$STAMP.tar.gz" -C /data .
find "$DIR" -type f -mtime +14 -delete      # keep two weeks
```

Make it executable and run it once to test it:

```bash
chmod +x ~/backup-sentra.sh && ~/backup-sentra.sh && ls -lh ~/backups
```

**11.2 Run it every night** at 03:00: open `crontab -e` and add

```
0 3 * * * /home/deploy/backup-sentra.sh >> /home/deploy/backups/backup.log 2>&1
```

**11.3 Copy the backups off the server.** A backup that lives only on the server is lost with
the server. Use the provider's snapshot feature, or copy `~/backups` to cloud storage with
[rclone](https://rclone.org) (Google Drive, S3, Backblaze B2 …), e.g. in the same cron job:

```bash
rclone sync ~/backups remote:sentra-backups
```

**11.4 Restoring.** Do a test restore once, so you know it works:

```bash
docker compose -f compose.prod.yaml stop api worker scheduler analysis-worker
docker compose -f compose.prod.yaml exec -T db pg_restore -U sentra -d sentra --clean --if-exists < ~/backups/db_<STAMP>.dump
docker run --rm -v sentra-prod_objects:/data -v ~/backups:/backup alpine \
  sh -c "rm -rf /data/* && tar xzf /backup/objects_<STAMP>.tar.gz -C /data"
docker compose -f compose.prod.yaml up -d
```

---

## 12. Keep an eye on it

- **Uptime:** add a free monitor at [UptimeRobot](https://uptimerobot.com) or
  [Better Stack](https://betterstack.com) for `https://sentra.example.com/api/health`, with an
  e-mail alert.
- **Logs:**

  ```bash
  docker compose -f compose.prod.yaml logs -f api worker
  ```

- **Resources:** `docker stats` shows memory and CPU per service, `df -h` shows disk space.
- **Inside Sentra:** a Platform Administrator sees the system health page (queues, workers,
  storage, error rate).
- **Prometheus and Grafana** are not part of `compose.prod.yaml`. Add them later if you need
  dashboards, and don't publish Grafana without a password.

---

## 13. Update to a new version

On your computer: commit, test and push. Then on the server:

```bash
cd ~/Sentra
~/backup-sentra.sh                                  # always back up first
git pull                                            # or: git fetch --tags && git checkout v1.1.0
docker compose -f compose.prod.yaml up -d --build
docker compose -f compose.prod.yaml ps
```

The API applies new database migrations when it starts. Users stay logged in, but the site is
unavailable for a minute or so while the containers restart.

**Rolling back:** check out the previous commit or tag and run `up -d --build` again. If the new
version changed the database, also restore the backup taken just before the update (11.4).

---

## 14. Security checklist

- [ ] SSH: keys only, no root login, no password login (3.2)
- [ ] Firewall: only 22, 80 and 443 open, both in `ufw` and in the provider's firewall (3.3)
- [ ] Automatic OS security updates on (3.4)
- [ ] `.env` readable only by you (`chmod 600`), never committed, and a copy kept safe (7)
- [ ] Every secret in `.env` generated freshly for this server; none copied from development
- [ ] `ALLOW_PRIVATE_TARGETS` not set. It would let campaigns reach private network addresses.
- [ ] `REQUIRE_EMAIL_VERIFICATION` not set to `false` on a public server
- [ ] Nightly backups running, copied off the server, and a restore tested (11)
- [ ] An uptime monitor with alerts (12)
- [ ] Every user who can run campaigns uses two-step verification (each user's Security settings;
      an organization can require it)
- [ ] Docker log rotation set (4)

---

## 15. Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| The browser can't connect, or the certificate is invalid | DNS doesn't point at the server yet, or ports 80/443 are closed | Check `dig +short <domain>` and the firewalls, then read `docker compose -f compose.prod.yaml logs caddy` |
| `caddy` keeps restarting | An error in the Caddyfile, or `DOMAIN` is empty | Read the Caddy log; check `DOMAIN` in `.env` |
| `docker compose` stops with *"set … in .env"* | A REQUIRED value is missing | Fill it in `.env` (section 7) |
| **Login answers with an error (502)** | Sentra can't reach the mail server; login sends an e-mail and fails with it | Fix the `SMTP_*` settings, then run `docker compose -f compose.prod.yaml up -d` and read `logs api` |
| No confirmation e-mail arrives | Wrong SMTP login, or the mail is in spam | `logs api` shows the SMTP error; verify the sending domain (SPF/DKIM) |
| *"Only a Security Analyst uses the Security Lab"* | You are logged in as the Organization Administrator | Invite a Security Analyst (section 10) |
| The Security Lab says the Lab zone isn't running | The lab containers are stopped | `docker compose -f compose.prod.yaml up -d`, then `ps` to see that `lab-*` are `Up` |
| A campaign stops with `local_lab_only` | The target isn't a ready lab deployment at its catalogue endpoint, or its host isn't in `LAB_HOSTS` | Deploy it from **Security Lab**, restore its catalogue endpoint, and check `LAB_HOSTS` |
| A campaign skips some tests | The lab doesn't model those scenarios, a template is intentionally empty, or a required canary isn't planted | Read the skip reasons in the run summary; use a lab target with the required fixture |
| The build stops or the server freezes | Out of memory | Add swap (3.5) or use a server with more RAM |
| `api` restarts after an update | A migration failed | `logs api` shows it; roll back (13) |
| The disk is full | Old images, logs or backups | `docker system prune -a` (removes unused images), log rotation (4), backup retention (11) |

---

## 16. Known issues to fix before a long-term public launch

- **Campaigns are lab-only in this build:** registered external targets cannot be assessed (section 0).
- **A mail outage breaks login.** When the SMTP server can't be reached, login fails with an error
  instead of logging the user in. Sending mail should not be able to make login fail.
- **The backend image installs development tools.** `backend/Dockerfile` installs
  `requirements-dev.txt` (test tools). A production image should install only `requirements.txt`.

---

## Quick reference

All commands are run from `~/Sentra` on the server.

| What | Command |
|---|---|
| Start or apply changes | `docker compose -f compose.prod.yaml up -d --build` |
| State of the services | `docker compose -f compose.prod.yaml ps` |
| Logs (follow) | `docker compose -f compose.prod.yaml logs -f api worker` |
| Restart one service | `docker compose -f compose.prod.yaml restart api` |
| Backup now | `~/backup-sentra.sh` |
| A database shell | `docker compose -f compose.prod.yaml exec db psql -U sentra sentra` |
| Stop everything (keeps the data) | `docker compose -f compose.prod.yaml down` |
| Delete everything, data included | `docker compose -f compose.prod.yaml down -v` — **irreversible** |
