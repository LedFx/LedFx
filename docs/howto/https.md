# LedFx over HTTPS

LedFx works over plain `http`, and at home most people need nothing else. You need HTTPS
when:

- **another page shows LedFx**, such as a dashboard that you open over `https`. Browsers
  block an `http` page inside an `https` one, and an `https` page can only connect to
  LedFx's websocket over `wss`;
- **a page wants the microphone of the device it is open on**, or its MIDI controllers.
  Browsers allow that only over `https`, or on the computer that LedFx runs on, at
  `http://localhost:8888`. LedFx's own page doesn't use them. It is for other clients of
  LedFx's API;
- **others on your network shouldn't read along.**

:::{warning}
LedFx has no login. HTTPS encrypts the connection, but whoever can open LedFx can change
everything in it. Don't open LedFx to the internet, with a port forwarded in your router
for example, unless something in front of it asks for a login. A VPN to your home is the
safer way in.
:::

There are two ways. Give LedFx a certificate, as below, or put a
[web server in front of it](#behind-a-web-server) that has one.

## Give LedFx a certificate

LedFx serves HTTPS on port 8443, beside `http` on port 8888, once it finds these two
files in the folder `ssl` inside its config folder:

| File | What it is |
|---|---|
| `fullchain.pem` | The certificate, and after it those of the authorities between it and the root, if there are any |
| `privkey.pem` | The key of the certificate, without a password |

| System | Folder |
|---|---|
| Windows | `%APPDATA%\.ledfx\ssl` |
| Linux and macOS | `~/.ledfx/ssl` |
| Docker | `/home/ledfx/ledfx-config/ssl` in the container |

Make the folder `ssl` if it isn't there, put the files in it, and restart LedFx. Then open
`https://`, one of the names in the certificate, and `:8443`, such as
`https://raspberrypi.local:8443`.

A new certificate needs no restart: put its two files in the place of the old ones. LedFx
looks once a minute. New connections get the new certificate, and those that are open go
on.

To use another port, change **HTTPS port** under **Settings**, **Advanced**, or start LedFx
with [`--port_secure`](../launch.md). Programs find the websockets at
`wss://raspberrypi.local:8443/api/websocket` and
`wss://raspberrypi.local:8443/api/v2/websocket`.

### At home: mkcert

[mkcert](https://github.com/FiloSottile/mkcert#installation) makes a certificate that your
own devices trust. It needs no domain and no internet.

1. Install mkcert on your computer, and run this once. It makes an authority of your own,
   which this computer trusts from then on:

   ```bash
   mkcert -install
   ```

2. Make the two files. Write every name and address that you open LedFx with, in place of
   these:

   ```bash
   mkcert -cert-file fullchain.pem -key-file privkey.pem raspberrypi.local 192.0.2.20
   ```

3. Put both files in LedFx's folder `ssl`, and restart LedFx.
4. Each other device that opens LedFx, such as a phone, has to trust your authority too.
   `mkcert -CAROOT` shows the folder with `rootCA.pem`. Install that file on the device, as
   [mkcert explains](https://github.com/FiloSottile/mkcert#mobile-devices). Never give
   away `rootCA-key.pem`, which is beside it: whoever has it can pose as any website to
   your devices.

mkcert's certificates last two years and three months. Then do step 2 again, and put the
new files in the place of the old ones.

### With a domain of your own: Let's Encrypt

Every device trusts these without any set-up. You need a public domain name, such as
`ledfx.example.com`. LedFx needn't be reachable from the internet: with the
[DNS challenge](https://letsencrypt.org/docs/challenge-types/#dns-01-challenge) you show
that the domain is yours by an entry in its DNS.

- **Copy** `fullchain.pem` and `privkey.pem` to LedFx's folder `ssl`. Certbot keeps them in
  `/etc/letsencrypt/live/ledfx.example.com/`, where only root can read them, and they are
  links there.
- **After each renewal** copy them again. Certbot runs what is in
  `/etc/letsencrypt/renewal-hooks/deploy/` then. Such a script, with your domain, user and
  folder:

  ```bash
  #!/bin/sh
  from=/etc/letsencrypt/live/ledfx.example.com
  to=/home/pi/.ledfx/ssl
  install -o pi -m 644 "$from/fullchain.pem" "$to/fullchain.pem"
  install -o pi -m 600 "$from/privkey.pem" "$to/privkey.pem"
  ```

- **Tell LedFx its name:** add `ledfx.example.com` to
  [`allowed_hosts`](../security.md#user-impact-what-users-may-notice). Otherwise it
  answers `Host not allowed`.

A web server that gets and renews the certificate by itself, such as Caddy below, saves
you the copying.

### Docker

- Put the files in the folder `ssl` of the volume with
  [LedFx's settings](../installing.md#the-folder-with-your-settings).
- The user 1000:1000 has to be able to read them:

  ```bash
  sudo chown -R 1000:1000 ~/ledfx/config/ssl
  ```

- Without `network_mode: host`, publish the port too: `-p 8443:8443`, or in a compose file
  `ports: ["8888:8888", "8443:8443"]`.
- Don't mount Certbot's folder `live`. Its files are links to another folder, which the
  container doesn't have. Copy them as above.

## Behind a web server

A web server that has a certificate can pass everything on to LedFx, which then needs
none. It has to do two things:

- **pass the websocket on.** Without it the page opens but finds no LedFx;
- **keep the `Host` that the browser sent, with its port.** Otherwise LedFx takes the page
  for one of another site, and refuses to change anything: `Origin not allowed`.

If the server's name is a public one, such as `ledfx.example.com`, add it to
[`allowed_hosts`](../security.md#user-impact-what-users-may-notice) in LedFx. A name such
as `ledfx.home.arpa` or `ledfx.lan` works without.

If the web server is on the same computer, start LedFx with `--host 127.0.0.1`. Then
nobody gets past the web server, and past its login if it has one.

### Caddy

Caddy does both by itself, and gets a certificate for a public name on its own:

```text
ledfx.example.com {
    reverse_proxy 127.0.0.1:8888
}
```

In a folder of a site that you have already:

```text
home.example.com {
    redir /ledfx /ledfx/
    handle_path /ledfx/* {
        reverse_proxy 127.0.0.1:8888
    }
}
```

### nginx

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 443 ssl;
    server_name ledfx.example.com;
    ssl_certificate     /etc/letsencrypt/live/ledfx.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/ledfx.example.com/privkey.pem;

    client_max_body_size 20m;  # for the pictures that you upload

    location / {
        proxy_pass http://127.0.0.1:8888;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_read_timeout 1h;
    }
}
```

In a folder of a site, both addresses end with a `/`. The other lines stay as they are:

```nginx
    location /ledfx/ {
        proxy_pass http://127.0.0.1:8888/;
        # ... the five lines from above
    }
```

## When it doesn't work

LedFx goes on over `http` when it can't use the certificate, and its
[log](report.md) says why, in a line that starts with `HTTPS is off:`. Mend it, and restart
LedFx.

When it can't use a new certificate, it goes on with the one it has.
The log says why, after `LedFx can't use the new certificate`. Mend it, and LedFx uses it
without a restart.

| What you see | What to do |
|---|---|
| `privkey.pem has a password` | Save the key without one: `openssl pkey -in privkey.pem -out new.pem` asks for the password. Then give `new.pem` the name `privkey.pem` |
| `privkey.pem is not the key of the first certificate in fullchain.pem` | The files are of two different certificates, or an authority's certificate comes first in `fullchain.pem`. Your own has to be the first |
| `OpenSSL refuses ...` | Often the key is too weak: make a certificate with a new key |
| `LedFx can't read ...` | Give the files to the user that LedFx runs as. If they are links, that user has to be able to enter the folder they lead to as well |
| `LedFx finds no ...` | A file has another name, or is a link to one that isn't there |
| `port 8443 can't be used` | Another program uses it, or there is no such port. Choose another with `--port_secure` |
| `may not work in browsers` | The certificate has an unusual kind of key, or isn't one for a website. Make a new one |
| The browser warns that the connection isn't private | The certificate has run out, is for another name than the one you opened, or the device doesn't trust the authority that signed it |
| The page opens, but finds no LedFx | The web server in front doesn't pass the websocket on |
| `Origin not allowed` | The web server in front changes the `Host` |
| `Host not allowed` | Add the name to [`allowed_hosts`](../security.md#user-impact-what-users-may-notice) |
