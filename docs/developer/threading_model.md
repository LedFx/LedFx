# Threading model

LedFx runs one asyncio event loop, `LedFxCore.loop`, beside several kinds
of threads. This page says which context owns which state, how work
crosses from one to another, and the rules new code follows. The helpers
it names are in `ledfx/loop_thread.py`.

## Who owns what

| Context | Where it runs | What it owns or does |
| --- | --- | --- |
| Main loop | `LedFxCore.loop` (`ledfx/core.py`): the API, WebSocket clients, integrations' handlers, timers | The registries (virtuals, devices, effects, scenes, integrations), `ConfigStore.data`, the Virtual and Device lifecycle (create, activate, update, delete), every asyncio object, and the now-playing state. |
| Drawing thread | One for each `LedFxCore`, or two while one can't keep up: `LedFxCore.drawing` (`ledfx/drawing.py`), threads `Drawing 1` and `Drawing 2`. They run while something is drawn: see [Drawing](#drawing) | Produces frames only: runs the steps of time-based effects, assembles each virtual's frame, flushes it to the devices, submits previews. |
| Sender threads | One per active device whose sends can wait (`Device.SENDS_CAN_WAIT`): `FrameSender` in `ledfx/devices/frame_sender.py`, thread `Sender: <device name>` | Send the newest frame through the device's output, so that a serial line, a TCP connection or a DTLS stream doesn't hold up the drawing. |
| Audio producers | Whoever has a block of sound calls `AudioInputSource._audio_sample_callback` (`ledfx/effects/audio.py`): PortAudio's thread, or the thread of the Sendspin or Snapcast stream, which has a loop of its own (`ledfx/sendspin/stream.py`, `ledfx/snapcast/stream.py`). Sound from a browser comes on the main loop (`ledfx/api/web_audio.py`), and so does the silence while a browser or PortAudio sends nothing (`ledfx/silence_feed.py`) | Analyse audio and notify subscribers (`_invoke_callbacks`), so an effect's `audio_data_updated` can run on any of these, or on the drawing thread: see [Sound and frames](#sound-and-frames). They report to the loop through a crossing, such as `SilenceSceneController.report_volume`. |
| Foreign library threads | paho (`MqttClient` in `ledfx/integrations/mqtt.py`, used by the MQTT and MQTT_HASS integrations), WinRT events (`ledfx/nowplaying/providers/smtc.py`), pystray and Cocoa (`ledfx/__main__.py`, `ledfx/mac_tray.py`) | Adapters: copy the library's data and hand it to the loop. audio-hotplug is created with `loop=` (`LedFxCore._start_audio_device_monitor`), so its callback already runs on the loop. |
| Executor | `LedFxCore.thread_executor`, also the loop's default executor (`run_in_executor`, `asyncio.to_thread`) | Blocking I/O: files, sockets, HTTP. The loop applies the result, after checking it is still current (a generation check): see [Blocking I/O off the loop](#blocking-io-off-the-loop). |
| Small pools | `AssetWork` in `ledfx/assets.py` (two threads, `Pictures`), `PreviewSampler` in `ledfx/preview.py` (one, `Preview`), the silence scene's journal in `ledfx/silence_scene.py` (one, `Silence journal`) | Work that would fill the executor or slow the drawing down, or whose writes must stay in order. |
| Name lookups | A daemon thread for each host name (`ledfx/name_lookup.py`), thread `Name lookup: <host>` | Ask the system for a host's address. LedFx's exit waits for the executor, but not for these: see [Name lookups](#name-lookups). |

### The names of the threads

A thread's name says what it does, and after a colon what it works for. A pool
counts its threads: `Worker_0`, `Worker_1`.

| Name | What it does | Where |
| --- | --- | --- |
| `MainThread` | The main loop, or the tray's icon if LedFx has one | `ledfx/__main__.py` |
| `Main loop` | The main loop, beside the tray's icon | `ledfx/__main__.py` |
| `Console log` | Writes the log to the console. A console can stop taking text, and then only this thread waits | `ledfx/console_log.py` |
| `Drawing 1`, `Drawing 2`, `Drawing slow lights`, `Drawing watch`. One that takes the place of a thread whose draw hangs: `Drawing 1 after hang` | See [Drawing](#drawing) | `ledfx/drawing.py` |
| `Sender: <device>` | Sends the frames of a device whose sends can wait | `ledfx/devices/frame_sender.py` |
| `Audio: PortAudio` | Hears an input of this computer. PortAudio starts it, and its first block names it | `ledfx/effects/audio.py` |
| `Audio: Sendspin`, `Audio: Snapcast` | Hear a server on the network | `ledfx/sendspin/stream.py`, `ledfx/snapcast/stream.py` |
| `Sendspin work_<n>` | Blocking work of the Sendspin library | `ledfx/sendspin/stream.py` |
| `Live beat` | Finds the beat with Beat This! Live, if somebody chose it. It ends after 10 seconds without sound | `ledfx/effects/live_beat.py` |
| `Audio change` | Opens or closes the audio input | `ledfx/effects/audio.py` |
| `Audio devices` | Lists the audio devices anew when no input is in use | `ledfx/audio_service.py` |
| `Worker_<n>` | Blocking work: files, sockets, HTTP | `LedFxCore.thread_executor` in `ledfx/core.py` |
| `Ending workers_0` | Waits for the workers as LedFx stops | `ledfx/core.py` |
| `Pictures_<n>` | Reads and scales pictures | `ledfx/assets.py` |
| `Preview_0` | Makes the previews for the page | `ledfx/preview.py` |
| `Silence journal_0` | Writes down what the silence scene changed | `ledfx/silence_scene.py` |
| `Name lookup: <host>` | Asks the system for the address of a host | `ledfx/name_lookup.py` |
| `Own name lookup` | Asks the system for this computer's full name | `ledfx/api/origin_policy.py` |
| `MQTT: <broker>` | Talks to an MQTT broker. paho starts it. Only `MQTT` if no plain host can be read from the address | `ledfx/integrations/mqtt.py` |
| `MQTT stop` | Ends that connection | `ledfx/integrations/mqtt.py` |
| `MIDI search` | Looks for a Launchpad | `ledfx/launchpad_discovery.py` |
| `Now playing: <app>` | Asks Windows for the song that an app plays | `ledfx/nowplaying/providers/smtc.py` |
| `Cover download` | Fetches the cover of a song | `ledfx/nowplaying/` |
| `Update check`, `Update list`, `Update list wait` | Look for a new version, check its signed list, and wait for that | `ledfx/updates.py` |
| `Update question` | Asks from the tray whether to update | `ledfx/tray_update.py` |
| `Update download`, `Update install` | Fetch an update and get it ready | `ledfx/self_update.py` |

Libraries name some of their own: `AudioDeviceMonitor` (audio-hotplug),
`sentry-sdk.BackgroundWorker` (crash reports) and `lifx-udp-discovery-coordinator`.
`Dummy-<n>` is a thread of the system that called into LedFx. NumPy's OpenBLAS starts one
thread less than the computer has processors. Python doesn't know those, and the system
shows them with the name of the process.

To see them:

- **LedFx's log** names the thread when a method runs on the wrong one, when a drawing
  thread had an error, and when any thread ended with an error that nobody caught.
- **A crash report** says what the thread does, without the part after the colon: see
  [Crash reports](crash_reports.md#what-is-in-a-report).
- **`py-spy dump --pid <pid>`** shows the name and the stack of each thread that Python
  knows, with every version of Python.
- **`top -H -p <pid>`** on Linux shows the processor time of each thread. It has the names
  with Python 3.14 or newer, which gives them to the system when a thread starts.
  `/proc/<pid>/task/*/comm` has them too. Linux keeps 15 bytes: `Audio: PortAudi`.
  The main thread has the name of the process there.

## Crossing to the loop

Only these hand work from another thread to the loop:

- `call_on_loop(loop, fn, *args)` for a call, and `start_on_loop(loop, coro)`
  for a coroutine to start and forget: see [Helpers](#helpers).
- `asyncio.run_coroutine_threadsafe(coro, loop)` for a coroutine whose
  result the caller waits for.
- `Events.fire_event` (`ledfx/events.py`): safe from any thread; each
  listener runs on the loop.
- `ConfigStore.request_save` (`ledfx/configuration/store.py`): safe from
  any thread; it arms the debounced save on the loop.
- `PreviewSampler.submit` (`ledfx/preview.py`): safe from any thread; it
  keeps the newest frame and wakes one tick on the loop.

These must never run off the loop thread, as asyncio objects are not
thread-safe: `loop.call_later` and `loop.call_at`, `loop.create_task`
and `asyncio.create_task`, any method of an asyncio `Queue`, `Event`,
`Lock` or `Future`, and `TimerHandle.cancel`. Hand the work to the
loop and do it there.

## Helpers

`ledfx/loop_thread.py` imports only the standard library, so any module
can use it:

- `on_loop_thread(loop)`: whether the caller is running inside `loop`.
- `assert_loop_thread(loop)`: the first line of a method that is loop
  only. When `loop` is running and the caller is on another thread (or
  inside another loop), it raises `RuntimeError` in the tests and in dev
  mode (`dev_mode` in the config). For users it logs an error with the
  stack, once for each method and place that calls it, and the call goes on.
  While no loop runs (startup, shutdown, tests without a loop) it does
  nothing, because the thread that owns the object is then the only caller.
  Every method that changes the state of a manager, a virtual or the config
  store starts with it. `tests/test_loop_only_methods.py` lists the public
  methods that don't, so a new method needs one or the other.
- `call_on_loop(loop, fn, *args)`: queues `fn(*args)` on the loop. It
  never runs `fn` inline, even when the caller is already on the loop:
  `fn` always runs after the caller returns to the loop, so a caller
  holding a lock or iterating a list is never re-entered, and calls run
  in the order they were made. Once the loop has closed, it drops the call
  with a debug log, where `loop.call_soon_threadsafe` raises.
- `Generation`: `next()` starts a new generation and returns its
  `GenerationTicket`; `current()` reads the ticket in progress without
  advancing; `ticket.is_current()` says whether no newer generation has
  started. See the next section.
- `start_on_loop(loop, coro)`: starts `coro` as a task on the loop, from
  any thread, through `call_on_loop`. asyncio keeps only a weak reference
  to a task, so a task nobody holds can be garbage collected while it
  waits; this keeps it until it finishes, and logs an exception it raises
  (a cancellation is not logged). Use it instead of
  `loop.create_task(coro)` whenever the caller drops the task.
- `log_failure_of(task)`: logs what a task raises as soon as it ends. For
  a task its owner keeps to cancel it but never awaits.
- `await on_a_daemon_thread(work, name)`: `work()` on a daemon thread of its
  own, and what it returns or raises. For a call that may never return: LedFx's
  exit waits for the executor's threads, but not for this one. A caller that
  shares the outcome, or doesn't wait for it, uses `start_on_a_daemon_thread`.
- `off_the_loop(loop, work, *args)`: the same for a caller that needs no
  outcome and may be on any thread. On the loop it starts a daemon thread, and
  anywhere else it runs `work` right there.
- `wait_despite_cancel(work)`: waits until a call in the executor, or a
  task that awaits one, has finished, even when the waiter is cancelled
  meanwhile; the waiter then ends cancelled. For work that must not run
  on behind what the waiter does next, such as closing a sender.
- `apply_if_current(work, lock=, is_current=, apply=, failure=,
  on_failure=)`: awaits blocking work handed to the executor, then
  applies its outcome under the owner's lock only if it is still current.
  See the next section.

## Blocking I/O off the loop

Blocking work (HTTP, a socket handshake, a file) runs in the
executor, and its result is applied on the loop. Between the two, the
state the work was for can change: the user edits the device's address,
deactivates it, or a newer lookup starts. A result for a superseded state
must be dropped, not applied over the newer one.

The owner keeps a `Generation` (`ledfx/loop_thread.py`), named for
what it guards, and calls its `next()`, under its lock, whenever it
changes in a way that makes earlier work stale: a new sender, a
deactivation, a new session. Work keeps the `GenerationTicket` of the
generation it started in (`current()`), and its outcome is applied only
while `ticket.is_current()`. `apply_if_current` is the way to do it:

```python
resolved = await apply_if_current(
    look_up(address),
    lock=self.device_lock,
    is_current=ticket.is_current,
    apply=self._use_destination,  # runs under device_lock
    failure=OutputNotReady,
    on_failure=self._mark_unresolved,  # runs under device_lock
)
```

A device's address refresh works this way
(`AddressLookupDevice.resolve_address` in `ledfx/devices/__init__.py`):
it takes the supervisor's `config_ticket()` under `device_lock`, looks
the address up (`look_up` in
`ledfx/devices/addresses.py`), and applies the result only while that
ticket is current, so a lookup for an address the user has since
changed is dropped. See [Device output](#device-output) for what the
result does.

- **The work** is an awaitable already off the loop: a
  `loop.run_in_executor(executor, blocking_call)` future, or a coroutine
  that awaits one. It runs without the lock, so the drawing thread is never
  kept waiting on the network.
- **The check and the change** happen together under the owner's lock:
  `is_current()` and then `apply(result)`, or `on_failure(error)` when
  the work raised `failure`. Nothing can supersede the outcome between
  them. A stale outcome, result or failure, is dropped.
- **Errors surface.** Any other exception from the work, and any exception
  from `apply` or `on_failure`, propagates to the caller.
- It returns whether the result was applied, so a caller runs its
  follow-up (a success callback) only then, outside the lock.
- **A stale result that holds a resource** (an open socket or sender)
  goes to `discard=`, when given, after the lock is released, so it can
  be closed rather than leaked.
- To start the work from another thread, hand it to the loop first (see
  [Crossing to the loop](#crossing-to-the-loop)), with the ticket read
  under the lock at that moment.

## Drawing

`Drawing` (`ledfx/drawing.py`) keeps a list of what draws, each a
`Drawn`: a virtual's frames (`Virtual.draw_frame`), a time-based effect's
steps (`TemporalEffect.step`), a draft that is on no light
(`Drafts._draw_on_screen`, while a preview wants it), or anything else with a
function that draws once and returns the seconds until it is due again. One thread draws the
most overdue first. Many threads would queue for Python's interpreter lock,
and with many lights that costs more than the drawing.

- **A second thread draws beside it while one can't keep up and two draw more**, on a
  computer where LedFx may use three cores or more, and while Python has its interpreter
  lock (`most_threads`). Both take the most overdue light from the same list, so all
  lights keep the same rate. A light is never drawn on both at once, but one frame can
  be drawn on the one and the next on the other. No third one: much of what an effect
  does needs Python's interpreter lock.
- **LedFx tries whether the second one helps** (`Drawing._choose_threads`). Two draw
  large matrices with Smoke nearly twice as fast, but many small lights slower, as
  these are mostly Python, which only one thread at a time can run.
    - **The try:** one thread has been full for a second, and frames began over 1 ms
      late on average, so lights lost some. Then two draw for a second. They stay if
      they drew 1.1 times as many frames, or if they drew no fewer and the lights lose
      none any more. In a container that has the time of one processor, two stand still
      together now and then: that is fewer frames, though most begin on time.
    - **The number that didn't win is tried again** now and then, for a second, and only
      while lights lose frames. When the number changes, that is 4 s after the last try
      began, as something else may have kept the computer busy, such as the start of
      LedFx. Each time the same number wins again, the wait is four times as long, up to
      10 minutes. A try of two costs up to a third of the frames, and one of one up to
      half. One is also tried when two draw fewer frames than one did.
    - **When the lights change,** the numbers from before say nothing any more. That is
      when a light, an effect or a part of one comes or goes, or gets another rate, size
      or setting. The better number stays for now, but the count starts anew, and a try
      that runs ends undecided. The next try of two comes at most 10 s after the last one,
      and one of one at most 30 s. So with changes all the time, the tries cost 2 or 3% of
      the frames. In return, the wrong number may go on for that long, or longer when some
      lights have gone to late work: the try of one then counts beside that thread.
    - **Changes that come all the time** are what the lights show, as with a quick
      playlist, or while somebody drags a slider. So those from 1 s to 5 s after a first
      one are counted with (`COUNT_ANEW_AFTER_S`). Otherwise no try would ever end.
    - **The second one also goes** once the drawing would keep one thread busy for less
      than half of the time. As it did help, it may come back without a wait.
- **Their names say what they do**: `Drawing 1`, `Drawing 2` and `Drawing slow
  lights`. Either of the first two may be the one that goes. A thread in place of one
  whose draw hangs says so: `Drawing 1 after hang`, then `Drawing 1 after hang 2`.
- **With two threads a light's cost is its processor time**, or half the time by the
  clock if that is more (`Drawing._cost_of`). By the clock alone a draw that waits for
  the other thread's interpreter lock looks slow, and its light would become late work.
- **While the loop computes, the lights hardly move.** A frame gives the interpreter lock
  up when it sends, and gets it back a millisecond later (`SWITCH_INTERVAL_S`). So a
  long piece of work on the loop costs each light about as much time as it takes, and a
  light makes up only a millisecond of that. Where every light changes, such as with a
  setting for all of them, loop over `Drawing.in_turns(...)`: every millisecond it sleeps
  for another one, and the lights are drawn. The loop waits too, so nobody sees half of
  the change. It is for a change that has to be one. Anything else awaits something in
  between (`ledfx/api/v2/core/turns.py`).
- **Between two draws a thread waits, and doesn't sleep.** The wait is over when the
  next one is due, or as soon as another one is due before that
  (`_Lane.due_sooner`). Of two threads only one waits for the time; the other waits
  for work. Windows would end the wait at its next clock tick, up to 15.6 ms late, so
  there it is one for a finer timer and an event (`ledfx/timed_condition.py`).
- **A light keeps its frame rate** although each wait ends a little late: a
  virtual's next frame counts from when the last one was due, not from when it began.
- **A late frame is drawn once**, not made up for: of the time that a frame began
  late, at most 1 ms comes off the pause before the next. When there is more to
  draw than the computer can, all lights slow down together. After 10 s
  without any time to spare, LedFx logs a warning, at most every 10 minutes.
- **One slow light doesn't slow down the others.** What takes 25 ms or
  longer to draw on average goes to a second thread for late work,
  `Drawing slow lights`. A slow frame now and then moves nothing, as a computer
  has something else to do at times. Late work is tried on the first thread
  again after 2 s, then after twice as long each time it is still slow there,
  at most 10 minutes. It may have been slow only because two threads were
  drawing. A light that gets another effect is tried again at once. One that
  stays too slow for its frame rate is named in a warning. A light that draws only every
  second frame (`ledfx/effect_builder/pace.py`) is late work sooner, from 80% of the time
  of one frame on: that lane has pauses, so nothing else would show that the others wait.
  What it leaves out isn't counted as a quick draw (`LeftOut`).
- **Nor do several large ones.** Each may take less than 25 ms, and all of them
  together longer than a frame has. When the lights are still behind for half a second
  with two threads, or with one where two don't help or aren't possible, and frames begin
  4 ms late or more, the costliest light goes to late work too, if it takes 4 ms or longer.
  It is tried on the first thread again like any late work. Many small lights stay: they
  are quickest on one thread.
- **A frame takes an effect's first step itself** if it comes before it: the
  effect has nothing to show until then, and the light would be black. The step
  that was planned then only says when the next one is due.
- **There is only one thread for late work.** With a second one large lights gained
  little, as many effects hold Python's interpreter lock while they draw, and the
  small lights and the sound lost by it.
- **A draw must not wait.** `Virtual.draw_frame` takes `Virtual.lock` only
  if it is free, and is due again 1 ms later if not. A device whose sends
  can wait sends from a thread of its own ([Device output](#device-output)).
- **A draw that hangs** (100 ms) keeps its thread, and the others go on, on
  a new one. Its stack is logged, at most every 10 minutes. A draw
  that hangs counts as a slow one; or it is dropped, if it asks for that
  (`WhenItHangs.IS_DROPPED`). A thread `Drawing watch` looks for hangs.
- **Threads give way after 1 ms**, not Python's 5 (`SWITCH_INTERVAL_S`), in
  the whole process: the lights wait that long for the interpreter lock each
  time they send while late work computes. Windows makes that a tick of its clock,
  15.6 ms at most. A shorter tick brought two drawing threads no more frames with
  LedFx's own effects, which give the lock up often.
- **A draw that raises** is logged, and due again. After 10 failing frames
  in a row a virtual sends black until a frame works again.
- **No error ends a drawing thread** or the watch, as the lights would then stand
  still until LedFx starts again. It is logged, and the thread goes on. A
  lane whose thread could not be started gets one from the watch.
- **Taking something off the list** (`Drawing.remove`) waits for a draw of
  it that is running, until it has run for as long as the caller says, and never
  for the pause between two draws. One that has hung for longer isn't waited for.
- **A new effect for a light that hangs** doesn't wait for the frame, which holds
  `Virtual.lock` and the effect's lock. Once that has been drawn for
  `FRAME_STOP_SECONDS`, `Virtual._between_frames` leaves it behind: the light gets a
  new lock and new frames. When the frame ends after all, it sends nothing, and the
  loop stops the effect that it drew. Only a frame that was sending already when it
  was left behind sends the rest, so its light can show it until the next frame, or
  stay lit after a clear.
- **Other settings for an effect that hangs** can't be given to it, as the frame holds
  its lock. `VirtualManager._change_settings` starts it anew with them. Whoever changes
  a running effect uses that, and not `Effect.update_config`: a person, a change for
  all lights, a saved color. While an earlier frame of the light still hangs, a change
  waits only `HANG_AFTER_S` for the present one, or many changes would add up.
- **What still waits for a frame that hangs**, and the loop with it: a new effect,
  another draft, and taking off, changing or saving one, when it is the draft that hangs,
  as an effect of LedFx in its layers may; and what else takes the light's or the effect's lock on the loop: new segments, another config, a
  flash and a color override. So does a change of a music effect that hangs as it
  hears the sound (`audio_data_updated`), not as it is drawn: no frame holds its lock
  then, and stopping it waits for that.

### Sound and frames

The analysis never waits for a frame: one slow light would delay the sound for all
of them, and the sound card would lose blocks. `Effect.lock` is held while a frame
is drawn. If the audio thread finds it taken, it notes that there is a block to hear,
and goes on. The thread that drew hands the newest block to the effect as soon as the
frame has ended (`AudioReactiveEffect._hear_what_came`).

- **A frame that takes less than a block** (17 ms) misses nothing by that.
- **After a longer frame** `audio_data_updated` is called once for each block that
  came, as many effects filter and count from block to block, but at most
  `MOST_LATE_BLOCKS` times. All calls get the newest sound. A beat, an onset or a drum
  that one of the blocks had comes with the first call only (`LateBlock`).
- **`AudioInputSource.block_lock`** is held while a block is worked out and told to all,
  and while the drawing thread hands one over. Without it an effect could read a part
  of one block and a part of the next, or have a detector hear a block twice. The
  drawing thread only tries to take it, as the audio thread may hold it for long: all
  lights on that thread would wait. If it is taken, the block comes at the end of the
  audio thread's round, or before or after the next frame.

## Device output

Every `Device` (`ledfx/devices/__init__.py`) has an `OutputSupervisor`
(`ledfx/devices/output_supervisor.py`) that opens and closes its output
on the loop. The device never opens or closes it itself.

- **Wanting, not opening.** `activate` and `deactivate` only say
  whether output is wanted, and a config or address change only says
  that the open output is out of date. They are safe from any thread
  and return at once. The supervisor runs one step at a time on the
  loop until what is open matches what is wanted: it closes an output
  that is unwanted or out of date, and opens a missing one, retrying a
  failure with backoff.
- **The supervisor's lock is a leaf lock.** Whether output is wanted,
  the published output and why the device is offline, if it is
  (`ledfx.trouble.Trouble`), sit behind the supervisor's own
  `threading.Lock`. It is never held while the
  supervisor calls the device, so reading the state never waits for a
  frame being sent or a config change.
- **Sends are counted, not locked against.** `Device.flush` sends
  through the output `supervisor.start_send()` hands out, which counts
  the sends in flight under that lock until `finish_send`. An output taken out of
  service is unpublished at once, so no new send starts on it, and it
  closes only after the sends already using it finish: the last one sets
  an `asyncio.Event` on the loop (through `call_on_loop`) that the
  closing step awaits. Nothing polls.
- **`device_lock` keeps the config whole.** A config update holds the
  device's `device_lock` (an `RLock`) while it changes what the output
  is opened from, and `flush` holds it for each send, so a frame never
  goes out under a half-applied config. Hooks the supervisor calls take
  it briefly to read the config; none holds it across an `await`.
- **A send that can wait has a thread of its own.** A device whose
  sends can wait (`SENDS_CAN_WAIT`: serial, TCP, DTLS, a strip's driver)
  has a `FrameSender` while output is wanted. `flush` hands it a copy
  of the frame and returns at once, without taking `device_lock`; a
  newer frame replaces one not sent yet. The send counts as in flight
  from the hand-over, so the output stays open until the last frame,
  usually the black one, has gone out, also once output is no longer
  wanted. The sender sends under `device_lock`, and drops a frame drawn
  for an older config. Every device class says whether its sends can
  wait: `tests/test_frame_sender.py` checks.
- **An open is current or it is dropped.** Each open gets an
  `OpenAttempt` for the config generation it started in. It goes stale
  when output stops being wanted, the config changes or shutdown starts.
  The device checks `attempt.is_current()` under `device_lock` before
  it stores anything it found (a probed LED count, a looked-up address);
  the supervisor publishes the output only if the attempt is still
  current, and otherwise closes it unpublished and does not count the
  failure. A device whose connect blocks for seconds can end it early in
  `_interrupt_open`, which the supervisor calls on the loop once when an
  attempt goes stale.
- **Addresses.** An `AddressLookupDevice` looks its address up in the
  executor as part of each open, and connects to the result
  (`_connect_to`). A refresh (`resolve_address`) that finds a new
  address marks the open output out of date and hands the address to
  the reopen, which does not look it up again. While an output is
  published, a refresh leaves `online` alone: the frames it sends are
  the better evidence.
- **Probing a streaming device.** A device whose state can change
  behind a working output (a WLED reflashed with a new LED count) gives
  a probe period (`_probe_period`: seconds, or None for no probing).
  While its output is published, a background task probes it once a
  period, and at once on an output reopened after a loss; it is probed
  again each time output is wanted after it was not. The periods are
  waited through the supervisor's scheduler (`call_later`), so tests
  hold or record them. A probe that fails shows the device offline,
  though its output stays published and streaming; it is retried with
  the supervisor's backoff, and the first probe that answers shows the
  device online again. A probe that stores a new value (an LED count)
  reopens the output. WLED probes every 30 s (the environment variable
  `LEDFX_WLED_PROBE_PERIOD_S` sets another period), and waits up to
  `WLED_INFO_TIMEOUT_S` (3 s) for each reply: an ESP8266 on a busy
  network can take over a second to answer.
- **Sessions.** Some devices show LedFx's frames only after a request
  made when the output opens: a Nanoleaf over UDP, a Twinkly and a Govee.
  One that lost its power forgets that, and nothing fails. The device
  makes a `SessionWatch` (`ledfx/devices/session_watch.py`) with its
  output, and stops it first in `_disconnect`. Its task on the loop asks
  the device every `CHECK_PERIOD_S` (5 s) whether it still streams, only
  while it gets frames. It reports the output lost when the device
  restarted, or stopped streaming while it did not answer or got no frames
  (LedFx was paused, or the sends failed). A device that stops from one
  answer to the next was turned off, or taken over by another app, and is
  left alone. A Govee can't tell
  whether it streams: it is reported when it answers that it is on after
  three questions without an answer. An answer that can't be read changes
  nothing.
- **Connectionless outputs.** A UDP sender has no connection to lose.
  `ConnectionlessOutput` (`ledfx/devices/native_packet.py`) keeps it
  published when a send fails, and reports only the change: offline at
  the first failed send, online again once `QUIET_BEFORE_REACHABLE_S`
  (4 s) pass with no send failing: longer than the 3 s or so between
  the OS's reports about a host that is off. A UDP realtime or OSC
  device waits one keepalive interval longer, as it sends an unchanged
  frame only that often. Once every send has failed for
  `FAILING_BEFORE_LOST_S` (10 s), with none succeeding between, it
  raises `OutputLost`, and the supervisor reopens it with a new sender:
  a connected UDP socket keeps the source address it connected from, so
  after the host's own address changes only a new socket sends again.
  A repeated frame through a sender that skips repeats (UDP realtime's
  minimised traffic, OSC) does not count as a send that succeeded,
  unless the same repeat has just failed: that keepalive is still due,
  so it goes out. A quiet spell ends the failing one. The sends and a background probe
  each report for themselves (`PeerCheck`): the device shows online
  only while neither finds it unreachable. An output opened after a
  loss, of any kind, is published offline, and the device shows online
  once a frame goes through it (a frame the output drops, raising
  `FrameDropped`, does not count): one still out of reach does not go
  online and offline again at every reopen. An output that connected
  without asking the device (a WLED with a stored LED count), while the
  device was offline, stays offline until the background prepare or the
  probe at once after a loss finds that it answers: a UDP frame goes
  through to a device that is off. A
  connected output that fails reports itself lost
  (`supervisor.report_lost`), and the supervisor closes and reopens it.
- **Art-Net and sACN devices that have a universe in common.** One packet has all
  channels of a universe, so they share a sender (`SharedUniverses` in
  `ledfx/devices/shared_universes.py`, one for each protocol in the
  `DeviceContext`). The loop puts devices into groups and takes them out, in
  `_make_sender` and `_disconnect`. Each device has an output of its own
  (`SharedOutput`), so its supervisor and its `ConnectionlessOutput` work as for any
  other. The drawing threads fill in each device's channels. Whoever completes a
  round sends: the last of the lights that keep up, or a light that brings its second
  frame. A light keeps up while it brought a frame in each of the last
  `KEEPS_UP_AFTER_ROUNDS` rounds. A frame that no other follows is sent from the
  executor, after `SENT_AFTER_S`. An error of the sender reaches each device with
  its next frame. The first device that gives the sender up has the others open a new
  one too. A device alone in its universes sends each frame at once.
  A device that is changed closes its output and opens it again, so `join` refuses the
  channels that a device leaves to all others for `LEFT_FOR_GOOD_AFTER_S`.
- **A server that hangs.** Its system still takes connections, and some data
  on each, so a frame that went out proves little. `OpcTcpOutput`
  (`ledfx/devices/open_pixel_control.py`) gives a send `SEND_TIMEOUT_S` (1 s),
  with a small send buffer so that it fills soon. After such a timeout, frames
  don't count as gone through (`FrameDropped`) until the server has taken them
  for `READS_AGAIN_AFTER_S` (10 s), or a connection failed in between.

### Name lookups

The system can take half a minute to give up on a DNS server that doesn't
answer, and nothing can interrupt it. So no thread that the exit waits for looks
a name up (`ledfx/name_lookup.py`):

- **On the loop**, `LedFxLoop` looks names up on daemon threads. aiohttp,
  `asyncio.open_connection` and `look_up` all ask the loop. Two that ask for
  the same name wait for one lookup. A thread with a loop of its own (the
  Sendspin and Snapcast streams) uses `LedFxLoop` too.
- **In the executor**, a download calls `look_up_blocking`. As LedFx stops, it
  raises an `OSError` at once (`lookups_given_up` in `LedFxCore.async_stop`),
  so the download fails and the thread ends.
- **A device's own requests** go to the address that `look_up` found
  (`address_text`), never to the host name: the library would look it up again.
- **A library that looks names up itself**, as `requests` does for the update
  check, runs in `on_a_daemon_thread`.
- **The machine's own full name**, which requests may be addressed to, has the
  daemon thread `Own name lookup` (`ledfx/api/origin_policy.py`). The start
  doesn't wait for it either.

### Shutdown order

`LedFxCore.async_stop` stops the running playlist and then sends
`LedFxShutdownEvent`. `VirtualManager._on_shutdown` retires every virtual
(`Virtual.retire`) and forgets the temporary effects, takes the virtuals and the
steps of their effects off the drawing, and sends each a last black frame. The
loop runs on for seconds after that, so a request, a message or a timer can still
ask for an effect: a retired virtual refuses it with a RuntimeError, so nothing
lights the devices again. Once the devices are shut down, `async_stop` stops the drawing, and waits at most
`DRAWING_STOP_SECONDS` for a frame that is drawn at that moment.

Once `LedFxCore.start` has returned, the entry point (`ledfx/__main__.py`)
closes the loop. After an in-place restart (exit code 4) it makes a new core
with a loop of its own. When an update is ready, it has the updater install that instead
(`self_update.hand_over`), the last thing that this LedFx does. A thread that outlives the stop, such as one a driver
hangs in, must not raise when it posts to the closed loop: use
`call_on_loop`.

`LedFxCore.async_stop` shuts the devices down after the HTTP server
stops and before it cancels the remaining tasks and stops the executor.
`DeviceManager.async_shutdown_devices` shuts every device down at
once, each through `shut_down`, which stops waiting for a device after its
`SHUTDOWN_TIMEOUT_S` and logs a warning, so one stuck device cannot hold
up exit. It leaves that shutdown running rather than cancelling it: a
blocking call in `_run_blocking` cannot be cut short, and the core's
executor still waits for it when it stops. The core's cancel reaches an
open or a close still running then. What it holds is still released: an
open gives `_run_blocking` a `discard`, which closes a result that
arrives after the cancel (a serial port), and E1.31's `stop_service`
closes the sender itself once its service call has returned. For each
device, `Device.async_shutdown` (final) runs two steps in this order:

1. `_stop_output`: stop wanting output and wait, at most
   `OUTPUT_CLOSE_TIMEOUT_S`, for the supervisor to close it.
2. `_drain`: wait for the device's own background work (cleanup
   retries). It starts once that wait returns, which may be at its
   timeout, with the output still closing: `_drain` must not rely on
   the output being closed. Work that belongs to the
   output stops with it, in `_disconnect`: E1.31's maintenance task,
   for one.

A device overrides the steps, never `async_shutdown` itself, so the
order holds for every device.

## Lock order

Take locks in this order, and never the other way round:

1. `Virtual.lock` (`ledfx/virtuals.py`)
2. `AudioInputSource.block_lock` (`ledfx/effects/audio.py`). The audio thread holds
   it while it tells everybody about a block, so what subscribes must wait for no
   other lock of this list. An effect only tries to take its own. A part of an effect
   is drawn while the lock of that effect is held, and tries `block_lock` then: as
   it never waits for it, the order holds. The made-up sound of a draft
   (`ledfx/effect_builder/made_up_audio.py`) has a `block_lock` of its own. The drawing
   thread takes that one while it holds the lock of the draft's effect, to tell the
   effects in its layers
3. `Effect.lock` (`ledfx/effects/__init__.py`). An effect that runs others as its
   parts (`ledfx/effects/parts.py`) takes its own first, then that of a part. The
   audio thread tells the parts themselves, and never takes the lock of the effect
   that has them. An effect that people build runs the effects in its layers the same
   way. Saving a draft takes the lock of the draft's effect first, then that of the
   saved one, which isn't on a light yet, to hand them over
4. `Device.lock` (`ledfx/devices/__init__.py`)
5. a device's `device_lock`
6. `SharedOutput._filling` (`ledfx/devices/shared_universes.py`), held while a device
   fills in its channels and sends. The loop takes it too, to move a device to another
   sender
7. leaf locks, which call nothing that takes another lock: a device's
   `OutputSupervisor` lock, its `FrameSender`'s condition, `Drawing`'s
   condition, `Events._lock`, `PreviewSampler._lock`,
   `ConfigStore._write_lock`, `rpi_ws281x._LIBRARY_LOCK` and the like.

The drawing thread holds `Virtual.lock` while it assembles and flushes a
frame, so code holding a device or effect lock must not call into a
virtual. It never waits for that lock: the loop may hold it while it waits
for a step of an effect to end.

A frame that shows another light doesn't wait for the `Effect.lock` of that light's
effect, which is held for as long as a frame of it takes. It takes the last picture
that is complete (`Twod.get_matrix`, `Virtual.undimmed_frame`).

## Rules for contributors

- **No threading lock across an `await`.** The loop could run anything
  else meanwhile, including code that wants the same lock.
- **`Effect.lock` is not reentrant** (a plain `threading.Lock`): a method
  that holds it must not call another that takes it.
- **No blocking I/O on the loop or on the drawing thread.** Files,
  sockets and HTTP go to the executor, host names to
  [Name lookups](#name-lookups) (ruff's ASYNC rules refuse the plain
  cases inside a coroutine, but not in a function it calls). What the drawing
  thread waits for, every light waits for.
- **A thread that another one joins waits on a `threading.Event`**, which
  the stop sets, not in a long `time.sleep`: whoever stops it, often the
  loop, would wait out the sleep.
- **What an effect changes belongs in `self`**, also in a plugin: two lights can be
  drawn at the same time. A buffer or a list in the class or the module, changed by
  each light that has the effect, gives wrong pictures.
- **What draws again and again goes on the drawing thread** as a `Drawn`,
  not on a thread of its own.
- **Timers that change state use `loop.call_later`**, armed on the loop,
  not `threading.Timer`: the callback then runs on the loop, and
  cancelling it is a plain `TimerHandle.cancel` there.
- **A thread has a name** that says what it does, in the style of the
  [others](#the-names-of-the-threads), and differs from them within its first 15
  characters. `tests/test_thread_names.py` fails for one without a name, and
  for one that isn't in `THREADS` in `ledfx/crash_reports.py`.
- **Event payloads are copies.** An event carries values or copies,
  never a live list or array another thread may still change.
- **Swap shared lists as tuples.** A list that another thread iterates is
  replaced by a new tuple rather than changed in place, as
  `Events.add_listener` does with `Events._listeners`.
- **Every public method says where it may run**: "loop only" (and calls
  `assert_loop_thread` first, if it changes state) or "safe from any thread".

## Examples to follow

- `Events.fire_event` (`ledfx/events.py`): filters on the calling thread,
  then each listener runs on the loop through `call_on_loop`.
- `Virtual.assemble_frame` (`ledfx/virtuals.py`): the drawing thread takes
  the effect that has faded out of its slot, and `call_on_loop` hands it to
  the loop, which stops it and removes it from the effect registry.
- `PreviewSampler` (`ledfx/preview.py`): the drawing thread submits copies
  under a leaf lock; only the loop's `_tick` creates timers.
- Hue (`ledfx/devices/hue.py`): `_connect_to` starts the entertainment
  zone in the executor, then connects only while its `OpenAttempt` is
  current: a deactivate or config change during a zone start that takes
  seconds stops the zone instead of streaming to it.
- `ImageAsset` (`ledfx/effects/utils/image_asset.py`): the image
  effects ask for their image when they first render, the executor reads
  it and makes its frames, resized to the matrix, and the loop hands it to
  the effect under `Effect.lock` while the request is current; a superseded
  load is closed. The effect draws nothing until its first image arrives,
  and its last frames until new ones are made (for new rows, say).
- The asset, thumbnail and image cache routes (`ledfx/api/assets*.py` and
  `ledfx/api/cache_images*.py` in v1, `ledfx/images.py` for v2): each hands its
  file work to `asyncio.to_thread`, and what decodes pictures (a thumbnail, a
  list, an upload) to the two threads of `core.asset_work` (`AssetWork`), as
  decoded pictures take much memory. The covers of songs
  (`ledfx/nowplaying/`) are decoded there too. Requests can then overlap, so
  `ledfx/assets.py` holds a lock while one of the user's files is read, written
  or removed, or a folder made or removed, and another while a metadata cache is
  read and written back. v1's lists and all deletes wait for their turn on the
  loop (`AssetWork.metadata`), so that they don't fill the executor. A
  thumbnail made from a picture that an upload replaced meanwhile is not
  kept in the cache.
- `MqttClient` (`ledfx/integrations/mqtt.py`): paho's callbacks (`on_connect`,
  `on_message` and so on) hand the client and its data to the loop and do
  nothing else. The loop drops a call from a client that is no longer the current
  one: each client started gets a ticket, and a stop or a newer start
  ends it. A client is stopped (`disconnect`, then `loop_stop`, which
  joins paho's thread) on a daemon thread of its own, not the executor:
  exit waits for the executor's work, and a client still trying to reach
  an unreachable broker would hold exit up. `IntegrationManager.remove`
  unregisters an integration and drops its stored entry before anything
  awaits, then awaits its `deactivate_and_wait` and its `on_delete`:
  nothing can switch it back on while it stops, and one added meanwhile
  under the freed id keeps its own entry. As LedFx stops,
  `LedFxCore.async_stop` has `close_all_connections` switch every integration
  off at the same time. It waits for that for at most
  `INTEGRATIONS_CLOSE_SECONDS` after the devices are shut down, then cancels
  the tasks still running: a connection left open would outlive an in-place
  restart.
- `PlaylistManager` (`ledfx/playlists.py`): start, stop, pause, skip and
  the other commands await the old runner's end halfway, and another
  command could run there. Each holds the manager's `asyncio.Lock` from
  start to end, so they take turns. The runner never takes it, as the
  command holding it may be waiting for the runner.
- `SilenceSceneController.report_volume` and the other `report_*` methods
  (`ledfx/silence_scene.py`): the audio thread records a classification
  change and hands it to the loop's `_handle_activity`.
- `AudioInputSource.unsubscribe` (`ledfx/effects/audio.py`): safe from
  any thread; it hands the stream's idle stop to the loop, which arms it
  with `call_later` (5 s). The close is a stream change (below).
  `LedFxCore.async_stop` closes the stream whoever listens
  (`AudioService.close`) before it shuts the executor down, and none is
  opened again: an in-place restart runs the next core in the same process,
  and the stream state is shared by the whole class. The stop waits for that
  close, but at most `SHUTDOWN_CLOSE_SECONDS`, as a driver can hang. The
  source then drops its queued changes, and an open that ends later closes
  only its own stream.
- `AudioInputSource._change_stream` (`ledfx/effects/audio.py`): every
  open, close, reopen, config change and hotplug refresh of the audio
  stream is a stream change. They run one at a time, in the order asked
  for, outside any lock. A thread that asks while another change runs
  returns at once, and the thread making that change makes the new one
  after it: no subscribe or config change waits for a Sendspin close.
  A change asked for on the loop runs on a daemon thread
  (`off_the_loop`), not in the executor, whose work the stop waits for.
  So the stream has not changed yet when the call returns.
  As a config change can run on another thread, its write-back to the
  shared audio config goes through `AudioService.write_back_audio_config`,
  which drops it once the loop has stored a newer config.
- `StallWatch` (`ledfx/stall_watch.py`): the audio thread counts the blocks it
  has analysed, and a timer on the loop looks at the count every 2.5 s while a
  PortAudio stream is open. If none came, or the stream has ended, the reopening
  is a stream change. It checks in its turn that nothing has changed since. The
  tries come after 5 s, 10 s and so on up to every 60 s. They open no input but
  the one that stalled or the chosen one, and only the first to fail says why in
  the log; the others say it at debug. Until the input opens
  (`_input_away`), an effect that starts and a config change do the same. A
  device list change and a choice of another input, also one with the same name,
  end that. An id or an index that LedFx itself corrects doesn't. Until then only
  the very same input will do (`find_very_same`), not another one with its name: a
  try lists the devices when nobody plugged one in or out, and a card that is busy
  for a moment isn't listed. So a sound card that comes back with a new number, and
  without a notice from the system, stays silent until the device list is refreshed
  or somebody chooses an input.
  If another input is chosen while the first is away, and it doesn't open either,
  LedFx goes on trying that one in the same way.
  PipeWire sends nothing to a stream that nobody has linked to a source, and would
  link a new one to the default source. So on Linux a quiet stream that is open
  counts only where LedFx knows that PipeWire has no part in it: on a sound card
  (`hw:`), and on an input of PortAudio's PulseAudio backend with a real PulseAudio
  of the same user. That is decided once the stream is open
  (`ledfx/pipewire_route.py`). On every other input of a Linux computer only a
  stream that has ended or didn't open counts, and while PipeWire is away,
  `PipeWireWatch` goes first there. ALSA's `pulse` and `default` are among those:
  PulseAudio's going ends their streams. On Windows and macOS a quiet stream counts
  on every input, except on a WASAPI loopback, whose stream has to end.
- `AudioInputSource.restart_portaudio` (`ledfx/effects/audio.py`): PortAudio looks at the
  devices only when it starts, and the process has one PortAudio. This is the
  only place that restarts it, off the loop, under a lock that an open takes
  first, and never for a core that is stopping: a restart ends every open
  stream, which may be the next core's. Each start leaves its device list in
  `ledfx.audio_devices._portaudio_devices`, and every reader of the devices
  reads that, on any thread, never PortAudio itself. If PortAudio did not
  start, an open tries it again after 5 seconds, and then after twice as long
  each time, up to an hour (`PortAudioRetry`), as each failed import of
  sounddevice stays in memory. A choice of input, a change of the system's
  devices and a restart of LedFx start that over (`let_portaudio_try_again`).
