# GeneticRX Software staff portal

`software.geneticrx.online`: our internal site about the software we make (CD Archive Station, Dead Zombie
Mining Co., LGO). Not a shop and not public sign-up. Staff join only through an admin's invite link.

- **Portal**: download CD Archive Station, make your own activation key (shown once), see and remove your PCs.
- **Admin**: invite staff (or admins), turn people or keys off, see every activated PC and the published versions.
- **Activation**: the app trades a key for a token for that one PC (`/api/v1/activate`, at most 3 PCs per key)
  and checks it once a day (`/api/v1/check`). A key or person that is turned off stops every PC at its next
  check; a PC that can't reach the portal keeps working for 7 days.
- **Updates**: `/api/v1/updates/repos/cmarvel1975/cd-archive-station/releases/latest` and `/releases/assets/<id>`
  have the same shape as GitHub's API, so the app's updater (SHA-256 + size check) is unchanged. Only an
  activated PC's token gets an answer, so a leaked copy gets no updates.
- **Publishing**: the release workflow uploads each file (`POST /api/v1/publish?product=&version=&name=`,
  `X-Sha256` header, upload token) and then makes the version live (`POST /api/v1/release`). The newest 3
  versions are kept.

Keys, activation tokens, sessions and invite codes are stored only as SHA-256 hashes; passwords as scrypt.
Pages carry a strict CSP and use no JavaScript. Python standard library + SQLite only.

## Run it

```
sudo useradd --system --home /var/lib/software-portal --shell /usr/sbin/nologin software-portal
sudo install -d -o software-portal -g software-portal -m 700 /var/lib/software-portal
sudo install -d -m 755 /opt/software-portal /opt/software-portal/static
sudo install -m 644 server.py /opt/software-portal/ && sudo install -m 644 static/* /opt/software-portal/static/
sudo install -d -m 750 -g software-portal /etc/software-portal
# the upload token is made on the build runner; only its hash comes here (never the token itself):
#   runner: umask 077; python3 -c "import secrets;print(secrets.token_urlsafe(32))" > ~/.config/software-portal-upload-token
#           printf 'sha256:%s\n' "$(tr -d '\n' < ~/.config/software-portal-upload-token | sha256sum | cut -d' ' -f1)"
echo "sha256:<hash printed on the runner>" | sudo tee /etc/software-portal/upload-token >/dev/null
sudo chgrp software-portal /etc/software-portal/upload-token && sudo chmod 640 /etc/software-portal/upload-token
sudo install -m 644 deploy/software-portal.service /etc/systemd/system/ && sudo systemctl enable --now software-portal
# first admin: prints a one-time invite link (72 hours)
sudo -u software-portal python3 /opt/software-portal/server.py invite --data /var/lib/software-portal --email <admin email> --admin
```

The nginx vhost for the reverse proxy is `deploy/software.geneticrx.online.conf` (certificate by certbot's
webroot, as for the other GeneticRX sites). Tests: `python3 -m pytest tests/test_staff_portal.py`.
