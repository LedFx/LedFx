# Crash reports

LedFx sends crash reports to its developers' projects at [Sentry](https://sentry.io), and only when the user agrees: the setting `crash_reports` is `null` until somebody chooses, and only `true` sends. `--offline` stops them whatever the setting says. Releases report to the project `ledfx-v3`, everything else, such as a checkout, to `ledfx-v2-dev`. LedFx 2 and the first candidates of 3.0.0 report to `ledfx-v2-rel`, so that an error LedFx 2 sends very often can't keep out reports of LedFx 3.

## What sends one

- an exception that nobody catches, also in a thread
- a line that is logged as an error or worse, with or without an exception

So log what is no fault of LedFx, such as a light without power, as a warning at most. The exceptions for a connection that the other side ended (`ConnectionResetError`, `ConnectionAbortedError`) send none. Nor does what aiosendspin logs about its connection, as those are faults of the server.

## One report for what goes on failing

A light that can't be drawn logs an error every 5 seconds, for as long as that goes on. Only the first one is sent. `_SentLately` in `ledfx/crash_reports.py` drops each report of a kind that went out before, until that kind hasn't come for half an hour. One that never stops is sent once a day. This holds for every error, whoever logs it, so a loop needs nothing of its own for it. The log still has all of them.

Two reports are of the same kind if these are the same:

- the type of the error, the line that raised it, and the last line of LedFx's own code on the way there. An error that was raised from another one, or a group of errors, counts with all of them
- without an error, the place that logged the line, and the way there if the line has it (`stack_info=True`)

Texts don't count, so two lights with the same fault send one report. LedFx forgets what it has sent when it stops, and when somebody turns the reports off.

A report that can't be sent is tried again 3 times, for about 11 minutes. So one about file handles that ran out gets through once some are free.

## What is in a report

`clean_report` in `ledfx/crash_reports.py` makes a report from a list of what may be in it. To see one, open `GET /api/v2/system/crash-report-example`.

- the time, the version of LedFx, and the commit if it isn't a release
- the version of Python, and whether the system is Linux, macOS or Windows
- the type of the error, and the functions and lines of code it went through
- the thread it happened in, by what it does: `Sender` for the thread `Sender: Kitchen`. In Sentry it is the tag `thread`
- the code of an error of the operating system, such as `ENOSPC`
- where in the code the last lines of the log came from: `ledfx.devices, add_device, line 412`

No text is in it, neither an error's nor a log line's, as any of them can hold the name of a device, an address, a path or a password. To read a line of the log, look up its place in the code of that release. The place starts with the name of the logger if that is a module, and with the name of the file if not, as a library can name a logger after a device.

This has a consequence for errors that are logged without an exception: a report shows only the place. Where that doesn't say enough, log them with `exc_info`, or with `stack_info=True` for the way there.

The thread is one of the list `THREADS` in `ledfx/crash_reports.py`, or `other`: a thread of a library or a plugin can have any name. It is the thread that logged the error, or that ended with it. An error in the work of a pool or a task is raised again in the thread that waits for it, so the tag can say `Main loop` or `MainThread`. Then the stack goes through `concurrent/futures/thread.py` if the work ran in a pool.

## Nothing but reports

Sentry's SDK can send much more than reports: each line of the log, times, counts, files. LedFx turns that off (`_reporter` in `ledfx/crash_reports.py`), and `_ReportSender` passes on nothing but reports, whatever the SDK hands to it.

Before LedFx takes a new major version of the SDK, read its migration guide and look for settings that mean something else now. In version 3, the `level` that LedFx used for the log lines in a report became the level from which each line of the log is sent by itself. The tests in `tests/test_crash_reports.py` send reports to a server on your computer, and fail when a report has a new entry or something else goes out.

## Where the answer comes from

- a client, through `PATCH /api/v2/config`. API v1 refuses the setting
- `--crash-reports yes` or `no`, or `"crash_reports": true` in `config.json` while LedFx is stopped
- LedFx's setup, which leaves nothing if nobody chose, and otherwise `yes` or `no` in `crash-reports-answer.txt` in the config folder (`ledfx/setup_answers.py`; `check-for-updates-answer.txt` is the same for `check_for_updates`). LedFx deletes the file when it starts, and counts the answer once. While `config.json` can't be saved, a yes in it doesn't count, and a no waits in the file until it can be stored

An imported config never changes the answer, and a reset forgets it.

## Try it

```console
ledfx -c a_test_config --crash-reports yes --sentry-crash-test
```

LedFx crashes while it starts, and the report goes to Sentry: from a checkout to the project for development. Without a `yes` it crashes too, and nothing goes out.

## Check list for the maintainers

Check these in Sentry before a release that changes what is sent, and once a year. They hold for all three projects.

- **Where:** the address that LedFx sends to belongs to an organization in Sentry's United States region. Sentry [can't move an organization](https://docs.sentry.io/organization/data-storage-location/) to another region.
- **How long:** Sentry keeps errors for [at most 90 days](https://docs.sentry.io/security-legal-pii/security/data-retention-periods/) on LedFx's plan, a sponsored one for open source, and [backups](https://sentry.io/security/) of them for at most 14 days more. LedFx sends nothing but errors. If the plan has changed, correct the time here and in [Privacy](../privacy.md). A report keeps the time of the plan it came in under, so after a change to a shorter time, the pages keep the longer one until the reports from before are gone.
- **IP addresses:** Sentry sees the address a report comes from, as every server does. "Prevent Storing of IP Addresses" is on in Settings > Security & Privacy.
- **Places:** Sentry can derive a place from an address [also with that switch on](https://docs.sentry.io/security-legal-pii/scrubbing/server-side-scrubbing/#geographic-information). The rule `[Remove] [Anything] from [$user.geo.**]` under Advanced Data Scrubbing removes it. It is there since 27 December 2026: most reports from before have a place.
- **Who:** only people who work on LedFx's errors are members.
- **What:** open a few new reports. Is there a name, an address or a path in one? Then `clean_report` lets something through.
