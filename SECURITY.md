# Security policy

## Which versions get fixes

| Version | Gets security fixes |
|---|---|
| The [latest release](https://github.com/LedFx/LedFx/releases/latest) | Yes |
| Every older one | No: please update |

If you let LedFx check for updates, it tells you when there is a newer release. It never updates automatically. If you used the Windows installer, press **Update now** on LedFx's page. Otherwise download the new version, or update the Python package or the container the way you installed it.

## Report a vulnerability

Please report it privately on GitHub: [Report a vulnerability](https://github.com/LedFx/LedFx/security/advisories/new). You need a GitHub account. Only you and LedFx's maintainers can read the report, and you can work on the fix with us there. Please don't open a public issue, or discuss it in a public chat, until there is a fix.

It helps if you include:

- the version of LedFx, and how you installed it
- what someone could do with it, and what they'd need: the same network, or a web page that you open
- the steps to see it happen

LedFx is made by volunteers. If you haven't heard back within a week, write again in the same report.

## Good to know

- LedFx is made for a network you trust. Its API has no login: anyone who can reach it can control it. Don't open its port to the internet.
- [Security](https://docs.ledfx.app/en/latest/security.html) in the docs explains which websites and files LedFx accepts.
- [Privacy](https://docs.ledfx.app/en/latest/privacy.html) says what LedFx sends over the internet.
