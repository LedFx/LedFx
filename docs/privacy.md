# Privacy

LedFx runs on your computer and talks to the lights and devices in your network. It needs no account, shows no advertising and collects no usage statistics. This page is about LedFx 3.0.0: what it sends over the internet, to whom, and how to turn that off.

| What | To whom | When | What is in it | How to turn it off |
|---|---|---|---|---|
| **Crash reports** | LedFx's developers, at [Sentry](https://sentry.io/privacy/) | Only after you agreed, when something goes wrong in LedFx | The version of LedFx and Python, the kind of system, the kind of error, where in the code and in which thread it happened, and which steps in the code came before it | Off until you turn it on: **Crash reports** under **Settings** (`crash_reports`) |
| **The look for a new version** | [GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement) | Only after you agreed: at once, when LedFx starts, and about once a day while it runs. If one of its own questions gets no answer, LedFx asks again within the hour. And when you look for updates yourself | The question which release is the newest. A release candidate also asks for the last ten releases | Off until you turn it on: **Check for updates** under **Settings** (`check_for_updates`) |
| **The search for album covers** | [MusicBrainz](https://metabrainz.org/privacy) and the [Cover Art Archive](https://coverartarchive.org/) at the [Internet Archive](https://archive.org/about/terms) | Only with [Now Playing](settings/now_playing.md) on, when a player on this computer starts a track and gives no cover, or a song starts on Spotify's Soloist | The artist, the title and the album | Off until you turn it on: **Players on LedFx's computer** under **Audio**, **Show it on your lights** (`now_playing_enabled`) |
| **Pictures from the web** | The website with the picture | When an effect, a scene or a cover uses a web address. Music Assistant and Sendspin servers can name such an address for a cover. LedFx keeps a copy, so not each time | The address of the picture | Use pictures from your computer. For covers, switch off or remove Music Assistant, or choose another input than the Sendspin server |
| **Services you connect** | The address you enter: an MQTT broker, Home Assistant, QLC+, Music Assistant, a Sendspin or Snapcast server | While you use them | What the service is for, such as the names of your scenes. For Music Assistant: the access token that you made there, which goes to no other address, and play, pause and skip when you press them. It tells LedFx what plays, and gives the covers | Remove them from LedFx. Most run in your own network |

LedFx's web page, in your browser, asks nobody but LedFx. A link to another website opens it only when you
press the link. **Report a problem**, under **About**, tells GitHub three things with that press: the version
of LedFx, the system of its computer, such as `Windows-11-10.0.26100-SP0`, and how it was installed. They are
in the form that opens, where you can change them. Nobody else sees them until you send it.

As with every request on the internet, the other side sees your IP address.

**Spotify:** LedFx talks to Soloist, Spotify's own speaker program, on the same computer. It asks Spotify's own servers only for a picture whose address is there: one that you entered, or a cover that Music Assistant or a Sendspin server names. What Soloist sends is up to Spotify: see [its privacy policy](https://www.spotify.com/legal/privacy-policy/).

**What stays on your computer:** the [moments in songs](guide/spotify.md) that you chose, with the title and the artist of each song. LedFx sends them to nobody.

**The support package**, a file for a [report about a problem](howto/report.md), stays there too until you post it. LedFx makes it when you ask for it, from its settings and from `ledfx.log.json`, in which it notes what it does. It leaves out passwords, names and addresses, and sends the file to nobody. Everybody can read what you post on GitHub, so look through it first: a short number stays in it, and a word that is also one of LedFx's own, such as `red`.

Looking for devices, and sending to them, stays in your own network, unless you enter the address of a device somewhere else. LedFx looks for devices while it runs; **Look for devices** under **Settings** (`find_devices`) turns that off. **Look for WLEDs at the start** (`scan_on_startup`) is another: with it on, LedFx also adds the WLEDs that it finds after its start.

## Nothing at all: `--offline`

With the [command line option](launch.md) `--offline`, LedFx sends no crash reports, doesn't look for new versions, not even if you press the button, and doesn't look for devices by itself, whatever the settings say. Pictures, covers and services that you turned on or entered yourself go on working.

## Crash reports

LedFx sends none until somebody agrees, and no answer is a no. You can answer in several ways, and change it at any time:

- in LedFx's setup for Windows
- on LedFx's page, under **Lights**, in the box with the questions before you start: check **Send crash reports**, or leave it empty, and press **Save**
- later with **Crash reports** under **Settings**: choose, and press **Save**. It holds at once. Another client can show the setting too
- start LedFx once with `--crash-reports yes`, or `no`. LedFx stores the answer
- write `"crash_reports": true`, or `false`, into `config.json` while LedFx is not running

No messages are in a report, neither an error's nor the log's, as they can hold the names of your devices, addresses, paths of files and settings. The name of your computer is left out too. Of a thread, the report says what it does, such as `Sender`, and not for which device. If you added code of your own to LedFx, such as an effect, a report can show the names of its files and functions. To see what a report looks like, open `/api/v2/system/crash-report-example` on your LedFx, for example `http://localhost:8888/api/v2/system/crash-report-example`. LedFx makes it for you and doesn't send it.

Sentry stores the reports in the United States. It keeps them for [at most 90 days](https://docs.sentry.io/security-legal-pii/security/data-retention-periods/), and its [backups](https://sentry.io/security/) of them for at most 14 days more. It stores neither your IP address nor a place with a report.

An imported config never turns crash reports on.

## The look for a new version

LedFx doesn't look by itself until somebody agrees, and no answer is a no. You can answer in several ways, and change it at any time:

- in LedFx's setup for Windows
- on LedFx's page, under **Lights**, in the same box: check **Look for new versions**, or leave it empty
- later with **Check for updates** under **Settings**: choose, and press **Save**. It holds at once. Another client can show the setting too
- start LedFx once with `--check-for-updates yes`, or `no`. LedFx stores the answer
- write `"check_for_updates": true`, or `false`, into `config.json` while LedFx is not running

If you want to know yourself, you always get an answer, whatever the setting says: **Check for updates** on the page, under **About**, and **Check for Update** in the menu of LedFx's icon ask GitHub once.

LedFx 2 looked at every start without asking you. So LedFx also asks you if you update from it. An imported config never turns the look on. As an app in Home Assistant, LedFx never looks by itself, whatever the setting says: Home Assistant updates it.

## For the signing of LedFx

[SignPath's terms](https://signpath.org/terms.html) for free code signing ask three things of a program that sends data to others: a privacy policy that says so, that the setup shows it, and that the setup lets you turn it off. They also ask to name the privacy policies of the services that a program uses. This page is that policy, and the table links to theirs.

## Questions

Ask in a [discussion or issue on GitHub](https://github.com/LedFx/LedFx/issues). If you found something that leaves your computer and shouldn't, [report it privately](https://github.com/LedFx/LedFx/security/advisories/new).
