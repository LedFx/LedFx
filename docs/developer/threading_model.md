# Threading model

LedFx runs one asyncio event loop, `LedFxCore.loop`, beside several kinds
of threads. This page says which context owns which state, how work
crosses from one to another, and the rules new code follows. The helpers
it names are in `ledfx/loop_thread.py`.

## Who owns what

| Context | Where it runs | What it owns or does |
| --- | --- | --- |
| Main loop | `LedFxCore.loop` (`ledfx/core.py`): the API, WebSocket clients, integrations' handlers, timers | The registries (virtuals, devices, effects, scenes, integrations), `ConfigStore.data`, the Virtual and Device lifecycle (create, activate, update, delete), every asyncio object, and the now-playing state. |
| Render threads | One per active virtual: `Virtual.thread_function` in `ledfx/virtuals.py`, started by `Virtual.activate` as thread `Virtual: <id>` | Produce frames only: assemble the effect, flush it to the devices, submit previews. |
| Audio producers | The PortAudio callback, `AudioInputSource._audio_sample_callback` in `ledfx/effects/audio.py`; or the Sendspin stream's own thread and loop in `ledfx/sendspin/stream.py` | Analyse audio and notify subscribers (`_invoke_callbacks`). They report to the loop through a crossing, such as `SilenceSceneController.report_volume`. |
| Foreign library threads | paho (`MqttClient` in `ledfx/integrations/mqtt.py`, used by the MQTT and MQTT_HASS integrations), WinRT events (`ledfx/nowplaying/providers/smtc.py`), pystray and Cocoa (`ledfx/__main__.py`, `ledfx/mac_tray.py`) | Adapters: copy the library's data and hand it to the loop. audio-hotplug is created with `loop=` (`LedFxCore._start_audio_device_monitor`), so its callback already runs on the loop. |
| Executor | `LedFxCore.thread_executor`, also the loop's default executor (`run_in_executor`, `asyncio.to_thread`) | Blocking I/O: files, DNS, sockets, HTTP. The loop applies the result, after checking it is still current (a generation check): see [Blocking I/O off the loop](#blocking-io-off-the-loop). |

## Crossing to the loop

Only these hand work from another thread to the loop:

- `loop.call_soon_threadsafe(fn, *args)`, or `call_on_loop(loop, fn, *args)`
  from `ledfx/loop_thread.py`, which also drops the call (with a debug
  log) once the loop has closed.
- `start_on_loop(loop, coro)` from `ledfx/loop_thread.py` to start a
  coroutine and forget it: it keeps the task until it finishes and logs
  what it raises.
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
  only. It raises `RuntimeError` when `loop` is running and the caller is
  on another thread (or inside another loop). While no loop runs (startup,
  shutdown, tests without a loop) it does nothing, because the thread
  that owns the object is then the only caller. `ConfigStore.transaction`
  and `ConfigStore.mutate` use it.
- `call_on_loop(loop, fn, *args)`: queues `fn(*args)` on the loop. It
  never runs `fn` inline, even when the caller is already on the loop:
  `fn` always runs after the caller returns to the loop, so a caller
  holding a lock or iterating a list is never re-entered, and calls run
  in the order they were made. `MqttClient` uses it for paho's callbacks.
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
- `apply_if_current(work, lock=, is_current=, apply=, failure=,
  on_failure=)`: awaits blocking work handed to the executor, then
  applies its outcome under the owner's lock only if it is still current.
  See the next section.

## Blocking I/O off the loop

Blocking work (DNS, HTTP, a socket handshake, a file) runs in the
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
    resolve_destination(self._ledfx.loop, self._ledfx.thread_executor, address),
    lock=self.device_lock,
    is_current=ticket.is_current,
    apply=self._use_destination,  # runs under device_lock
    failure=ValueError,
    on_failure=self._mark_unresolved,  # runs under device_lock
)
```

Address lookups already work this way for every `NetworkedDevice`
(`ledfx/devices/__init__.py`): `resolve_address` snapshots an
`AddressLookup` (the address and a ticket of `_output_generation`),
and publishes its result only while `lookup.is_current()`: the output
has not moved on and the address is unchanged. A device changes it
only through these hooks:

- `_destination_lock`: the lock publication holds (`device_lock` for
  E1.31 and native packet devices, `_publication_lock` for Hue; the
  base uses `Device.lock`).
- `_needs_lookup(address)`: whether an address needs a lookup at all
  (E1.31's `multicast` does not).
- `_use_destination(destination)`: publish the result (the base sets
  `_destination` and `_online`; E1.31 and native packet devices build
  their sender too).
- `_mark_unresolved(error)`: the lookup failed (the base goes offline
  and logs a warning).
- `_output_generation.next()`: called by the device when its output
  changes (a new sender, a new Hue session), so lookups started for the
  old one are dropped.
- `_schedule_resolution()`: start a lookup from any thread.

- **The work** is an awaitable already off the loop: a
  `loop.run_in_executor(executor, blocking_call)` future, or a coroutine
  that awaits one. It runs without the lock, so a render thread is never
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

## Lock order

Take locks in this order, and never the other way round:

1. `Virtual.lock` (`ledfx/virtuals.py`)
2. `Effect.lock` (`ledfx/effects/__init__.py`)
3. `Device.lock` (`ledfx/devices/__init__.py`)
4. a device's own `device_lock` (E1.31, native packet, Nanoleaf) or
   `_publication_lock` (Hue)
5. leaf locks, which call nothing that takes another lock: `Events._lock`,
   `PreviewSampler._lock`, `ConfigStore._write_lock` and the like.

The render thread holds `Virtual.lock` while it assembles and flushes a
frame, so code holding a device or effect lock must not call into a
virtual.

## Rules for contributors

- **No threading lock across an `await`.** The loop could run anything
  else meanwhile, including code that wants the same lock.
- **`Effect.lock` is not reentrant** (a plain `threading.Lock`): a method
  that holds it must not call another that takes it.
- **No blocking I/O on the loop or under the render locks.** Files, DNS,
  sockets and HTTP go to the executor; a render thread holding
  `Virtual.lock` must not wait on the network or the disk.
- **Timers that change state use `loop.call_later`**, armed on the loop,
  not `threading.Timer`: the callback then runs on the loop, and
  cancelling it is a plain `TimerHandle.cancel` there.
- **Event payloads are copies.** An event carries values or copies,
  never a live list or array another thread may still change.
- **Swap shared lists as tuples.** A list that another thread iterates is
  replaced by a new tuple rather than changed in place, as
  `Events.add_listener` does with `Events._listeners`.
- **Every public method says where it may run**: "loop only" (and, when
  it matters, calls `assert_loop_thread`) or "safe from any thread".

## Examples to follow

- `Events.fire_event` (`ledfx/events.py`): filters on the calling thread,
  then each listener runs on the loop through `call_soon_threadsafe`.
- `PreviewSampler` (`ledfx/preview.py`): render threads submit copies
  under a leaf lock; only the loop's `_tick` creates timers.
- Hue (`ledfx/devices/hue.py`): `_schedule_activation` hands each
  activation to the loop with the ticket of its session
  (`_output_generation`), and results from the executor are applied
  only while that ticket is current.
- E1.31 (`ledfx/devices/e131.py`: `_start_maintenance`): maintenance is
  handed to the loop with the ticket of the sender it serves.
- `NetworkedDevice.resolve_address` (`ledfx/devices/__init__.py`):
  every networked device's address lookup, through `apply_if_current`.
- `ImageAsset` (`ledfx/effects/utils/image_asset.py`): the image
  effects ask for their image when they first render, the executor reads
  it (and makes Keybeat2d's frames), and the loop hands it to the effect
  under `Effect.lock` while the request is current; a superseded load is
  closed. The effect draws nothing until its first image arrives.
- `MqttClient` (`ledfx/integrations/mqtt.py`): paho's `on_connect` and
  `on_message` hand the client and its data to the loop and do nothing
  else. The loop drops a call from a client that is no longer the current
  one: each client started gets a ticket, and a stop or a newer start
  ends it. A client is stopped (`disconnect`, then `loop_stop`, which
  joins paho's thread) on a daemon thread of its own, not the executor:
  exit waits for the executor's work, and a client still trying to reach
  an unreachable broker would hold exit up. `IntegrationManager.remove`
  unregisters an integration and drops its stored entry before anything
  awaits, then awaits its `deactivate_and_wait` and its `on_delete`:
  nothing can switch it back on while it stops, and one added meanwhile
  under the freed id keeps its own entry.
- `SilenceSceneController.report_volume` and the other `report_*` methods
  (`ledfx/silence_scene.py`): the audio thread records a classification
  change and hands it to the loop's `_handle_activity`.
- `AudioInputSource.unsubscribe` (`ledfx/effects/audio.py`): safe from
  any thread; it hands the stream's idle stop to the loop, which arms it
  with `call_later` (5 s, or at once while LedFx is stopping) and hands
  the blocking stream close to the executor.
