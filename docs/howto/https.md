# LedFx over HTTPS

LedFx works over plain `http`, and at home most people need nothing else. You need HTTPS
when:

- **another page shows LedFx**, such as a dashboard that you open over `https`. Browsers
  block an `http` page inside an `https` one, and an `https` page can only connect to
  LedFx's websocket over `wss`;
- **a page needs the microphone of the device it's open on**, or its MIDI controllers.
  Browsers only allow that over `https`, or on the computer that LedFx runs on, at
  `http://localhost:8888`. LedFx's own page doesn't use them; this is for other clients of
  LedFx's API;
- **others on your network shouldn't be able to listen in.**

:::{warning}
LedFx has no login. HTTPS encrypts the connection, but anyone who can open LedFx can change
everything in it. Don't expose LedFx to the internet, for example with a port forwarded in your
router, unless something in front of it asks for a login. A VPN to your home is a
safer way in.
:::

There are two ways. Give LedFx a certificate, as below, or put a
[web server in front of it](#behind-a-web-server) that has one.

## Give LedFx a certificate

LedFx serves HTTPS on port 8443, alongside `http` on port 8888, once it finds these two
files in the `ssl` folder inside its config folder:

| File | What it is |
|---|---|
| `fullchain.pem` | The certificate, followed by those of any authorities between it and the root |
| `privkey.pem` | The certificate's key, without a password |

| System | Folder |
|---|---|
| Windows | `%APPDATA%\.ledfx\ssl` |
| Linux and macOS | `~/.ledfx/ssl` |
| Docker | `/home/ledfx/ledfx-config/ssl` in the container |

Create the `ssl` folder if it doesn't exist, put the files in it, and restart LedFx. Then open
`https://` followed by one of the names in the certificate and `:8443`, such as
`https://raspberrypi.local:8443`.

A new certificate doesn't need a restart: replace the two old files with the new ones. LedFx
checks once a minute. New connections get the new certificate, and open ones carry
on.

To use another port, change **HTTPS port** under **Settings**, **Advanced**, or start LedFx
with [`--port_secure`](../launch.md). Programs find the websockets at
`wss://raspberrypi.local:8443/api/websocket` and
`wss://raspberrypi.local:8443/api/v2/websocket`.

### At home: mkcert

[mkcert](https://github.com/FiloSottile/mkcert#installation) makes a certificate that your
own devices trust. It doesn't need a domain or the internet.

1. Install mkcert on your computer, and run this once. It creates your own certificate authority,
   which this computer then trusts:

   ```bash
   mkcert -install
   ```

2. Create the two files. Instead of these names, list every name and address that you
   use to open LedFx:

   ```bash
   mkcert -cert-file fullchain.pem -key-file privkey.pem raspberrypi.local 192.0.2.20
   ```

3. Put both files in LedFx's `ssl` folder, and restart LedFx.
4. Every other device that opens LedFx, such as a phone, has to trust your authority too.
   `mkcert -CAROOT` shows the folder that holds `rootCA.pem`. Install that file on the device, as
   [mkcert explains](https://github.com/FiloSottile/mkcert#mobile-devices). Never share
   `rootCA-key.pem`, which is next to it: anyone who has it can pretend to be any website to
   your devices.

mkcert's certificates last two years and three months. After that, repeat step 2 and replace the
old files with the new ones.

### With a domain of your own: Let's Encrypt

Every device trusts these without any setup. You need a public domain name, such as
`ledfx.example.com`. LedFx doesn't have to be reachable from the internet: with the
[DNS challenge](https://letsencrypt.org/docs/challenge-types/#dns-01-challenge), you prove
that the domain is yours with an entry in its DNS.

- **Copy** `fullchain.pem` and `privkey.pem` to LedFx's `ssl` folder. Certbot keeps them in
  `/etc/letsencrypt/live/ledfx.example.com/`, where only root can read them, and there they
  are links.
- **After each renewal**, copy them again. Certbot then runs whatever is in
  `/etc/letsencrypt/renewal-hooks/deploy/`. Here is such a script; use your own domain, user and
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
  responds with `Host not allowed`.

A web server that gets and renews the certificate automatically, such as Caddy below, saves
you the copying.

### Docker

- Put the files in the `ssl` folder of the volume that holds
  [LedFx's settings](../installing.md#the-folder-with-your-settings).
- The user 1000:1000 has to be able to read them:

  ```bash
  sudo chown -R 1000:1000 ~/ledfx/config/ssl
  ```

- Without `network_mode: host`, publish the port too: `-p 8443:8443`, or in a compose file
  `ports: ["8888:8888", "8443:8443"]`.
- Don't mount Certbot's `live` folder. Its files are links to another folder, which the
  container can't see. Copy them as above.

## Behind a web server

A web server that has a certificate can pass everything on to LedFx, which then doesn't need
one. The web server has to do two things:

- **pass the websocket on.** Without that, the page opens but can't find LedFx;
- **keep the `Host` that the browser sent, with its port.** Otherwise LedFx thinks the page
  belongs to another site, and refuses to change anything: `Origin not allowed`.

If the server has a public name, such as `ledfx.example.com`, add it to
[`allowed_hosts`](../security.md#user-impact-what-users-may-notice) in LedFx. A name such
as `ledfx.home.arpa` or `ledfx.lan` works without that.

If the web server is on the same computer, start LedFx with `--host 127.0.0.1`. Then
nobody can get around the web server, or its login if it has one.

### Caddy

Caddy does both automatically, and gets its own certificate for a public name:

```text
ledfx.example.com {
    reverse_proxy 127.0.0.1:8888
}
```

To serve LedFx from a folder of a site you already have:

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

In a folder of a site, both addresses end with a `/`. The other lines stay the same:

```nginx
    location /ledfx/ {
        proxy_pass http://127.0.0.1:8888/;
        # ... the five lines from above
    }
```

## When it doesn't work

If LedFx can't use the certificate, it carries on over `http`, and its
[log](report.md) says why, in a line that starts with `HTTPS is off:`. Fix the problem, and restart
LedFx.

If it can't use a new certificate, it keeps using the one it has.
The log says why, after `LedFx can't use the new certificate`. Fix the problem, and LedFx uses it
without a restart.

| What you see | What to do |
|---|---|
| `privkey.pem has a password` | Save the key without one: `openssl pkey -in privkey.pem -out new.pem` asks for the password. Then rename `new.pem` to `privkey.pem` |
| `privkey.pem is not the key of the first certificate in fullchain.pem` | The files belong to two different certificates, or an authority's certificate comes first in `fullchain.pem`. Yours has to come first |
| `OpenSSL refuses ...` | Often the key is too weak: make a certificate with a new key |
| `LedFx can't read ...` | Give the files to the user that LedFx runs as. If they're links, that user must also be able to open the folder they point to |
| `LedFx finds no ...` | A file has a different name, or is a link to a file that doesn't exist |
| `port 8443 can't be used` | Another program is using it, or there's no such port. Choose another with `--port_secure` |
| `may not work in browsers` | The certificate has an unusual kind of key, or isn't a website certificate. Make a new one |
| The browser warns that the connection isn't private | The certificate has expired, is for a different name than the one you opened, or the device doesn't trust the authority that signed it |
| The page opens, but can't find LedFx | The web server in front doesn't pass the websocket on |
| `Origin not allowed` | The web server in front changes the `Host` |
| `Host not allowed` | Add the name to [`allowed_hosts`](../security.md#user-impact-what-users-may-notice) |
