# Security policy

## Which versions get fixes

| Version | Gets security fixes |
|---|---|
| The [newest release](https://github.com/LedFx/LedFx/releases/latest) | Yes |
| Every older one | No: please update |

LedFx tells you when there is a newer release, unless you turned that off. It doesn't install it: download the new setup or app, or update the Python package or the container the way you installed it.

## Report a vulnerability

Please report it privately on GitHub: [Report a vulnerability](https://github.com/LedFx/LedFx/security/advisories/new). You need a GitHub account. Only you and LedFx's maintainers can read the report, and you can work on the fix with us there. Please don't open a public issue, and don't write about it in a public chat, before there is a fix.

It helps to say:

- the version of LedFx, and how you installed it
- what somebody can do with it, and what they need for it: the same network, or a web page you open
- the steps to see it happen

LedFx is made by volunteers. If you hear nothing for a week, write again in the same report.

## Good to know

- LedFx is made for a network you trust. Its API has no login: who can reach it can control it. Don't open its port to the internet.
- [Security](https://docs.ledfx.app/en/latest/security.html) in the docs explains which websites and which files LedFx lets in.
- [Privacy](https://docs.ledfx.app/en/latest/privacy.html) says what LedFx sends over the internet.
