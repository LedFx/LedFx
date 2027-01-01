# Privacy

LedFx runs on your computer and talks to the lights and devices on your network. It needs no account, shows no advertising and collects no usage statistics. This page is about LedFx 3.0.0: what it sends over the internet, to whom, and how to turn that off.

| What | To whom | When | What is in it | How to turn it off |
|---|---|---|---|---|
| **Crash reports** | LedFx's developers, at [Sentry](https://sentry.io/privacy/) | Only if you agreed, when something goes wrong in LedFx | The version of LedFx and Python, the kind of system, the kind of error, where in the code and in which thread it happened, and which steps in the code came before it | Off until you turn it on: **Crash reports** under **Settings** (`crash_reports`) |
| **Checking for a new version** | [GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement) | Only if you agreed: right away, when LedFx starts, and about once a day while it runs. If one of its own checks gets no answer, LedFx tries again within the hour. Also whenever you check for updates yourself | A request for the latest release. A release candidate also asks for the last ten releases | Off until you turn it on: **Check for updates** under **Settings** (`check_for_updates`) |
| **Looking up album covers** | [MusicBrainz](https://metabrainz.org/privacy) and the [Cover Art Archive](https://coverartarchive.org/) at the [Internet Archive](https://archive.org/about/terms) | Only with [Now playing](settings/now_playing.md) on, when a player on this computer starts a track and gives no cover, or a song starts on Spotify's Soloist | The artist, the title and the album | Off until you turn it on: **Players on LedFx's computer** under **Audio**, **Use it on your lights** (`now_playing_enabled`) |
| **Pictures from the web** | The website with the picture | When an effect, a scene or a cover uses a web address. Music Assistant and Sendspin servers can provide such an address for a cover. LedFx keeps a copy, so not every time | The address of the picture | Use pictures from your computer. For covers, switch off or remove Music Assistant, or choose an input other than the Sendspin server |
| **Services you connect** | The address you enter: an MQTT broker (for Home Assistant too), QLC+, Music Assistant, a Sendspin or Snapcast server | While you use them | What the service is for, such as the names of your scenes. For Music Assistant: the access token that you created there, which is sent to no other address, and play, pause and skip when you press them. Music Assistant tells LedFx what's playing, and provides the covers | Remove them from LedFx. Most run in your own network |

LedFx's web page, in your browser, only talks to LedFx. A link to another website opens it only when you
press the link. When you press **Report a problem**, under **About**, it tells GitHub three things: the version
of LedFx, the operating system of its computer, such as `Windows-11-10.0.26100-SP0`, and how it was installed.
They appear in the form that opens, where you can change them. Nobody else sees them until you submit the form.

As with every request on the internet, the other side sees your IP address.

**Spotify:** LedFx talks to Soloist, Spotify's own speaker program, on the same computer. It contacts Spotify's own servers only to fetch a picture hosted there: one whose address you entered, or a cover that Music Assistant or a Sendspin server points to. What Soloist sends is up to Spotify: see [its privacy policy](https://www.spotify.com/legal/privacy-policy/).

**What stays on your computer:** the [moments in songs](guide/song_moments.md) that you chose, with the title and the artist of each song. LedFx doesn't send them anywhere.

**The report file**, for a [report about a problem](howto/report.md), also stays on your computer until you post it. LedFx creates it when you ask: from its settings, from `ledfx.log.json`, where it records what it does, and from a recording of how your lights ran, which it keeps in memory for up to an hour. LedFx leaves out passwords, names and addresses, and doesn't send the file anywhere. Anyone can read what you post on GitHub, so look through it first: short numbers aren't removed, and neither are words that LedFx also uses itself, such as `red`.

Looking for devices, and sending to them, stays within your own network, unless you enter the address of a device somewhere else. LedFx looks for devices while it runs; **Look for devices** under **Settings** (`find_devices`) turns that off.

## Nothing at all: `--offline`

With the [command line option](launch.md) `--offline`, LedFx sends no crash reports, doesn't check for new versions, even when you press the button, and doesn't look for devices automatically, whatever the settings say. Pictures, covers and services that you turned on or entered yourself keep working.

## Crash reports

LedFx doesn't send any until someone agrees, and not answering counts as a no. You can answer in several ways, and change your answer at any time:

- in LedFx's Windows installer: choose **Yes** or **No**. If you choose neither, LedFx asks you on its page
- on LedFx's page, under **Lights**, in the box with the housekeeping questions: check **Send crash reports**, or leave it unchecked, and press **Save**
- later with **Crash reports** under **Settings**: make your choice, and press **Save**. It applies immediately. Another client can show the setting too
- start LedFx once with `--crash-reports yes`, or `no`. LedFx stores the answer
- write `"crash_reports": true`, or `false`, into `config.json` while LedFx isn't running

A report contains no messages, neither error messages nor log messages, because they can contain the names of your devices, addresses, file paths and settings. The name of your computer is left out too. For a thread, the report says what it does, such as `Sender`, but not which device it's for. If you added code of your own to LedFx, such as an effect, a report can show the names of its files and functions. To see what a report looks like, open `/api/v2/system/crash-report-example` on your LedFx, for example `http://localhost:8888/api/v2/system/crash-report-example`. LedFx creates it just for you to see, and doesn't send it.

Sentry stores the reports in the United States. It keeps them for [at most 90 days](https://docs.sentry.io/security-legal-pii/security/data-retention-periods/), and its [backups](https://sentry.io/security/) of them for at most 14 days more. It doesn't store your IP address or a location with a report.

Importing settings never turns crash reports on.

## The look for a new version

LedFx doesn't check automatically until someone agrees, and not answering counts as a no. You can answer in several ways, and change your answer at any time:

- in LedFx's Windows installer: choose **Yes** or **No**. If you choose neither, LedFx asks you on its page
- on LedFx's page, under **Lights**, in the same box: check **Look for new versions**, or leave it unchecked
- later with **Check for updates** under **Settings**: make your choice, and press **Save**. It applies immediately. Another client can show the setting too
- start LedFx once with `--check-for-updates yes`, or `no`. LedFx stores the answer
- write `"check_for_updates": true`, or `false`, into `config.json` while LedFx isn't running

If you check yourself, you always get an answer, whatever the setting says: **Check for updates**, under **About** or in the menu of LedFx's icon, asks GitHub once.

LedFx 2 checked at every start without asking you, so LedFx also asks you when you update from it. Importing settings never turns checking on. As an app in Home Assistant, LedFx never checks automatically, whatever the setting says: Home Assistant handles its updates.

## For code signing

[SignPath's terms](https://signpath.org/terms.html) for free code signing ask three things of a program that sends data to others: a privacy policy that says so, an installer that shows it, and an installer that lets you turn the sending off. They also ask that the privacy policies of the services that the program uses be named. This page is that policy, and the table links to theirs.

## Questions

Ask in a [discussion or issue on GitHub](https://github.com/LedFx/LedFx/issues). If you found something that leaves your computer and shouldn't, [report it privately](https://github.com/LedFx/LedFx/security/advisories/new).
