# Security

## LedFx has no login

Anyone who can open LedFx can change everything in it. Keep it on your home network, or put
something in front of it that asks for a login. [LedFx over HTTPS](howto/https.md) says how to
encrypt the connection and how to run LedFx behind a web server.

They can also read the passwords and keys that you entered, such as your MQTT broker's password or
your Music Assistant token: an export of the settings can contain them, and the older API v1 shows
them. So give LedFx its own account on your MQTT broker, with a password that you don't use anywhere
else. A page on another website can't read them, unless LedFx
[accepts that website](#which-web-pages-may-use-ledfx).

Found a security hole? [Report it privately](https://github.com/LedFx/LedFx/security/advisories/new).

(user-impact-what-users-may-notice)=
## When LedFx refuses something

| What it says | What to do |
|---|---|
| `Host not allowed` | You opened LedFx using a name that it doesn't know, such as `ledfx.example.com`. Add the name to `allowed_hosts`: see [Names that LedFx answers to](#names-that-ledfx-answers-to) |
| `Origin not allowed` | A page from another website wants to use LedFx. If you want to allow that, add its address to `allowed_origins`: see [Which web pages may use LedFx](#which-web-pages-may-use-ledfx) |
| It doesn't accept the path of a picture | LedFx doesn't read pictures from other folders. [Add the picture](settings/asset_workflow.md) to LedFx |

LedFx's page doesn't have these two settings, because a mistake there could lock you out or let others in.
Set them in one of these ways:

- **In the file.** Stop LedFx, open `config.json` in
  [LedFx's folder](troubleshoot/trouble.md#where-ledfx-keeps-its-files), and look for these two names. They're already there, usually
  with an empty list. Write yours between the brackets, leave the rest of the line as it is, and
  start LedFx again:

  ```json
  "allowed_hosts": ["ledfx.example.com"]
  "allowed_origins": ["https://dashboard.example.net:8080"]
  ```

- **With a command,** on the computer LedFx runs on. It applies immediately. The list that you send
  replaces the old one, so include all your names:

  ```bash
  curl -X PATCH http://localhost:8888/api/v2/config \
    -H "Content-Type: application/json" \
    -d '{"allowed_hosts": ["ledfx.example.com"]}'
  ```

## Which files LedFx reads

If a program could name any file, it could also read files that are none of its business. So
for pictures:

- LedFx only reads a picture from its own folder, or from the pictures that come with it. A path that
  leads outside these is refused, including one with `../` in it.
- What you add to LedFx has to be a picture: GIF, PNG, JPEG, WebP, BMP, TIFF or ICO. LedFx checks both the
  file's ending and its contents.

## Which addresses LedFx gets pictures from

- Only `http` and `https`.
- An address without an ending, such as `https://cdn.example.com/image/abc123`, is allowed. One
  that ends in something other than a picture, such as `.pdf`, isn't. LedFx also checks what arrives.

(which-web-pages-may-use-ledfx)=
## Which web pages may use LedFx

A page from another website, open in your browser, could try to use LedFx on your network. Browsers
say which page a request comes from (its `Origin`), and LedFx decides by that. It accepts:

| The page is from | Accepted |
|---|---|
| LedFx itself (same host and port, `http` or `https`) | yes |
| Your network, any port: `localhost`, a loopback, private (`10.x`, `172.16-31.x`, `192.168.x`), CGNAT (`100.64.x`) or link-local IP address, an IPv6 loopback, unique-local (`fd..`) or link-local (`fe80::`) address, a name without dots (`raspberrypi`), or a name that ends in `.local`, `.localhost`, `.home.arpa`, `.internal`, `.lan`, `.home`, `.localdomain` or `.fritz.box` | yes |
| `file://`, LedFx's desktop client | yes |
| An address in `allowed_origins` | yes |
| A file that you opened in the browser, or a frame without an address (`null`) | only when `allow_null_origin` is `true` |
| Anywhere else | no: `403` with `Origin not allowed` |

Anything that isn't a web page, such as a script, `curl`, Home Assistant or Node-RED, sends no `Origin`,
and is accepted.

**You need to add an address** to `allowed_origins` for:

- a web server in front of LedFx that changes the `Host`, or a public name that leads to LedFx from
  another host
- a name on your network with a different ending, such as `ledfx.example.net`, if the page of one LedFx
  controls another LedFx
- a page for LedFx, or a dashboard, on another website. No other website may use LedFx until its address is
  listed. LedFx 2 let two of them in without this

Write it as the browser shows it: `https://ledfx.example.com`, with the port if there is one. `*`
lets any website change your LedFx. Leave `allow_null_origin` at `false` unless you need it: any
website can create such a frame.

(names-that-ledfx-answers-to)=
## Names that LedFx answers to

Someone can give their website a name that points to your LedFx, and your browser then treats the
two as the same. So LedFx only answers when it's called by a name that it knows:

- any IP address
- `localhost`, a name without dots (`raspberrypi`), or one with an ending from the table above
- the name of its computer. The full name, with the domain, works once LedFx has looked it up after
  starting
- the host that it listens on: **Listen on** in the settings, or `--host`
- a name in `allowed_hosts`

This applies to scripts and Home Assistant too. If one of them calls LedFx by a name that isn't in
this list, add the name.

**You need to add a name** to `allowed_hosts`, without `https://` or the port, for:

- a web server in front of LedFx, or a name such as `ledfx.example.com`
- an app for Home Assistant that isn't [LedFx's own](https://github.com/LedFx/home-assistant-app), when
  you open Home Assistant from outside your home, through Nabu Casa (`xxxx.ui.nabu.casa`) or your own domain.
  `homeassistant.local` and an IP address don't need this. LedFx's own app, which comes with
  LedFx 3.0.0, doesn't need it either: it only lets in Home Assistant, where people have already logged in

Such a name counts as LedFx's own, so a page that you open through it needs no entry in
`allowed_origins`. `*` turns this check off.

## For programmers

- The `Origin` check runs on every `POST`, `PUT`, `PATCH` and `DELETE`, every websocket, and
  the `GET` routes of API v1 that change something or reach out to other hosts:
  `/api/find_devices`, `/api/find_lifx`, `/api/virtuals/{virtual_id}/fallback`,
  `/api/sendspin/discover`, `/api/find_openrgb` and `/api/ping/{device_id}`. Browsers send no
  `Origin` when a picture, link or form on another site asks for one of these; LedFx refuses those too, using
  `Sec-Fetch-Site` and `Sec-Fetch-Mode`.
- Every other `GET` is answered. Only accepted origins get CORS headers, so other pages can't read the
  answer. CORS never allows credentials: LedFx has no cookies and no HTTP login.
- The `Host` check runs on every request.
- Pictures over the API: [Assets](apis/assets.md) and [Cache](apis/cache.md).
