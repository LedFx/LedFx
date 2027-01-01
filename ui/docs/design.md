# The web UI: design

LedFx's web page, in Svelte 5, Vite, TypeScript, Tailwind CSS 4 and shadcn-svelte, in the folder `ui/`. It took the place of the page
of LedFx 2: see [How it ships](#9-how-it-ships).

## 1. Why, and what for

It is to be cohesive, modern, understandable, data-driven and easily maintained. It is built on LedFx's schemas for everything, on API v2, and on
ids that aren't names. It lives in LedFx's repository, so that both change together.

- **Goals:** someone new gets from "LedFx is running" to "my strip reacts to music" without the docs. A new effect or device type in
  LedFx appears here with no change here. An API change that breaks the UI fails `npm run verify`, not a user.
- **Not goals:** a plugin system; Electron; supporting LedFx releases before API v2.
- **Would be a failure:** hand-built forms per effect, or an id made from a name.

## 2. A single page, with a router of its own

Vite builds static files, which fit the fixed routes that LedFx serves. The router is small and typed, and uses the part after `#`
(`src/lib/router.svelte.ts`). SvelteKit isn't used: its server features would be dead weight here, and it wants to own the output layout.

## 3. Information architecture

| Section | What it holds | Backend words |
|---|---|---|
| **Lights** (home) | Every light with its live picture, effect and on/off | virtuals |
| **Light** | Large preview, effect, presets, settings, and where its LEDs are | virtual, segments |
| **Devices** | Hardware: type, address, online, which lights use it. Add and remove | devices |
| **Scenes** | Saved looks, playlists of them, and color pads | scenes, playlists, venues |
| **Audio** | Input device, level, frequency range, and what LedFx hears | audio, melbanks |
| **Explore** | Everything LedFx can do, by what people want, each with the way there | — |
| **Settings** | LedFx's own settings and integrations | core, integrations |

"Light" is the word for a virtual. A section enters the navigation when it works: there are no empty pages.
Wide screens have a side bar; phones have a bar at the bottom with the same items.

### Main flows

- **First steps:** on top of *Lights*, four steps: add a device, choose the sound, choose an effect, save it as a scene. Each ticks itself off from what LedFx has (`src/lib/first-steps.ts`), each that can be done now has a button, and they go once all are done or somebody closes them, which this browser remembers. Without a sound input the others are enough. *Try it on the screen* adds a light on a device that sends nothing and starts an effect on it; its page says whether LedFx hears any sound, and leads to real LEDs. For the first step it doesn't count, and doesn't hold up the others.
- **Find out what there is:** *Explore* lists each feature with a sentence on what you get, and *You use this* when LedFx has one. While there is no light, it says on top that most of it needs one. The list is `src/lib/features.ts`; the integrations are LedFx's, with its summaries. A test fails for a page that neither the menu (`src/lib/sections.ts`) nor Explore reaches.
- **Set an effect:** Lights → a light → choose an effect by its picture (search, or filter by category). It starts at once, with the settings this light
  last used for that effect. The settings appear beside the preview and apply as they change.
- **Add a device:** LedFx looks for devices by itself (`GET /found-devices`) and adds none. What it found is on *Devices* while there is something, or always if that page opened without a device, on *Add a device*, and named in the first of the first steps: a row each, with its type and what comes next: *Add*, *Set up* for a bridge, *Choose* for a server, *Use this address* for a light that LedFx has at an old one. Several are added at once with *Add N devices*. *Ignore* takes one away until somebody presses *Show ignored*. An added row stays, with a link to its light. *Search* (*Search again* once LedFx has looked) asks every type that needs nothing typed; a type whose search fails is named in one line. A type that is behind a bridge or a server leads to adding that first (`hub_type`). All of this is in LedFx's schemas (`found_by_itself`, `has_to_be_on`, `discoverable`, `ask_when_adding`), so a new type needs no change here. Below that,
  *choose a type* (a list you can filter) → a form from that type's schema, with what the first light needs, the rest under *Advanced* → LedFx makes the
  device and its light → the light's page opens. The id comes from the answer. A device's settings are saved together,
  not one by one as an effect's: half an address would send to the wrong place.
- **A bridge or a server** (a *hub* in LedFx's API; people read "bridge" or "server"): *Set up*, or *Add* with an address, opens one dialog that says what to press while LedFx waits (`pair-dialog.svelte`), an OpenRGB server is added by its address, and both lead to the hub's page: how it is, what is behind it to add (`GET /hubs/{id}/available-devices`), its name and address. LedFx's words for what is wrong stand there once; a device behind it links to it. Closing the dialog cancels the pairing. *Devices* shows the devices of each hub below it.
- **A light of several devices:** Lights → *New light* → pick the devices → how should they play: *as one long strip*, *as one picture*, or *the same on each*, as three small pictures.
  *As one picture* goes on to the page below.
- **Where the LEDs are:** one picture, seen from the front. Each device is a block that you drag to its place. Nobody makes gaps: a place without an LED is one. A device that says its rows and columns starts in that shape. The way there is on the page of a light that has no effect yet and its LEDs in one row (`place-leds.svelte`), as after adding a device, and always in its *Light settings*.
  *No LED here* marks a place that the wire skips, *Leave an LED dark* an LED that isn't to shine. *Find the order of the LEDs* lights one LED, then a line, then one LED again, with the rest dark, and asks
  each time where you see it: three answers cover all 16 wirings of a panel. *Check* lights the LED you press. *Around a screen or window* makes the four sides from their counts.
  LedFx stores segments only, so `src/lib/layout/layout.ts` finds the blocks in them again. What no wiring explains stays as it is, and can still be moved. The words segment, matrix
  rows, virtual and calibration don't appear.
- **Integrations:** Settings → *Add an integration* → what it is good for, a type to choose, with its icon and sentence → a page that says what you get and what has to be there first, with the maker's own steps, beside a short form. If another way suits most people better, as LedFx's own integration does for Home Assistant, the page says so first. For MQTT, Home Assistant and Music Assistant a search above the form fills in the address and port → its
  page, which says how the connection goes, what to look at when there is none, and what to do next. The texts are in `src/lib/integration-guides.ts`.
- **A second light like one:** *Light settings* → ⋯ → *Duplicate…* → a name → the copy opens, with the same parts, settings and effect, and off. Starting it turns off the lights on the same LEDs, and the dialog says so.
  LedFx makes the copy in one request.
- **One strip, several effects:** *Light settings* → *Split into several lights* → how many, on a picture of the light in its order, with borders to move and names → one new light for each, with the same settings and its slice of the segments, off and without an effect. A matrix is cut between rows. The original stays. LedFx has no request for this, so the UI makes them one by one and removes them again when one is refused. A light with a device that LedFx doesn't have can't be split, as LedFx takes no new light with one.
- **Which light uses which LEDs:** the page of a device that lights share shows live what the whole device shows, with each light at its LEDs: below a strip, or beside the rows of a matrix. Where a name doesn't fit, all lights have a number, and their names are below. Lights on a matrix that aren't whole rows, or have no room beside it, are listed below it, each with a small picture of its place. The device's own light has all the LEDs, so it is among them only if it's on when the page opens; else a sentence leads to it. A light over several devices has a line that says which part of it this device is, and leads to *Where the LEDs are* of that light; one that shows the same on each has none. When a light goes on or off, nothing on the page moves. A device with one light that has the whole of it only lists that. How the matrix is wired, LedFx knows from the device's own light, so `src/lib/layout/device-lights.ts` puts the LEDs of the preview in their places.
- **QLC+:** what can start something is what LedFx offers (`GET …/event-types`), with its scenes and effects. `src/lib/happenings.ts` only has clearer words for the events it knows; a new one shows with LedFx's.
- **Lighting desk:** *Add* → what it does (press a pad, give a color, show a plain color) → which lights → press that button or move that fader on the desk, and its numbers fill in. The channel that rises most counts; of a plain color the others are the ones after it.
  Above the list: which universes come in, and one switch that gives the lights back to LedFx.
  A link that an older LedFx stored and can't use can only be removed. One that it shows but no longer takes opens with the reason at the control when you change or switch it.
- **OSC control:** *Add* → press the button or move the fader, and its message fills in → what it does. The first message that wasn't heard in the 2 seconds before counts (`src/lib/osc.ts`), so a clock that comes all the time is only listed. A fader fills in its range too, until somebody types one.
  Above the list: the last message that somebody sent and what came of it, with *Add this message* when nothing is set up for it. A message does one thing. What it was for can be removed: the link stays, says so, and can get something else to do.
- **Make your own:** a light's effects lead to a page with LedFx's ready-made ones (`GET …/effect-recipes`) and, above them, the saved ones: run on a light, rename, duplicate, remove. Choosing a ready-made one saves a copy at once under a free name and offers a light; only the one whose page led there is chosen already. A saved effect is an effect type, so presets and scenes work as for any other. The ready-made ones show a short film; saved ones have no picture.
- **The effect editor** (`#/effect-editor/<light>/<effect>`, `src/lib/builder` and `src/lib/components/builder`) changes what a saved effect is made of. It opens from the light that runs it, or asks for one. After a reload, from a bookmark or with Back it only reads: *Show it on …* puts it on the light. *Somebody else saves it too:* with nothing unsaved the page goes on from their version, else it says so and asks before it takes that version's place.
  - *LedFx draws it.* The page keeps a draft (`…/effect-drafts`) as what is on the screen, so the light and its preview show each change. The light's own effect goes on when the page is left, when somebody chooses something else for that light, or when nobody has renewed the draft for 150 s. The page says which of them it was, and how to go on. A light's card and page say that somebody is trying something out.
  - *Dials first, layers behind one button.* The dials are what a light's settings show. A layer is one of LedFx's node types with how it mixes with those below; its form is made from the type's schema (`GET …/effect-node-types`), so a new type needs no change here.
  - *A number can follow the sound:* what, how far and how quickly. Or a formula, which LedFx checks and marks at its place. Until it is right, the light shows the version before.
  - *The document stays as it was.* `wire.ts` reads it as layers only when writing it gives the same document again. One that is built otherwise runs, and the page says that it can't be changed here.
  - *Undo* is one step for each change that somebody would name, and says what it takes back.
  - It starts with the settings that its light has. Saving changes the effect wherever it is used, and says where first. The light's settings can also be kept in the effect without opening the editor.
  - *Without music* a test beat shows what follows the sound, and while a sound can be chosen, a meter shows how loud it is now.
- **Presets:** tiles above the settings of an effect: the defaults, then your own, then LedFx's. Each shows its colors, unless the effect has none to
  choose. The one that equals the settings now is checked; your own can be renamed and removed, in the menu of the presets, while it is. *Save as preset* under a name you have replaces it. Once you change the settings of one of your own, *Update “Name”* takes the place of that menu and saves the changes to it.
- **Gradients:** the picker shows your own and LedFx's first. *Change* opens a bar with draggable stops over one color area.
- **Your colors:** *Colors* on Lights, or *All your colors* in a picker → yours first, then LedFx's, which stay as they are. Press one of yours to change its look: it goes to LedFx at once, and the lights
  that have it show below. A new name is saved on a button. *Remove* there and in a picker asks in one dialog. LedFx removes none that a light, a scene, a preset or a saved effect uses, and the dialog shows them by name; the setting that a picker removes it from keeps the look.
- **Scenes:** *Save as scene* (on Lights and Scenes) → name it and pick its lights; one that is off goes dark in the scene → a card with a stripe per light, or with a picture that somebody chose for it → press
  to start. Playlists show before there is a scene, and say that they need one. The one the lights show now is marked, as LedFx says it (`active`). When a light didn't get its part, a message says which and why. *Update scene…* in its menu overwrites it with how the selected lights look now. Removing a scene, a light or a device first says by name what goes or changes with it, as LedFx works it out. Playlists put scenes in order, with times; their cards show the scenes side by side, or a picture that somebody chose. *Play live* shows that picture too, and an icon without one.
- **Audio input:** Audio → choose the input → a live spectrum beside it, how loud it is, with a mark up to which it counts as silence, and in words whether LedFx hears sound, silence, or isn't listening because no light
  needs sound → the minimum volume and the delay below, the analysis under *Advanced*. When LedFx can't listen, every page says why and links here.
  *Add a sound server* searches for Sendspin, or takes the address of a Sendspin server or a Snapserver, and LedFx listens to it at once. A server's settings are behind its input.
- **Color pads:** a page of its own (`#/pads`), reached from the header of *Scenes* and from the lighting desk's dialog. *New set of pads* → name it and pick its lights → its page: the grid of pads, and beside it the lights, live. The pad that is on is marked, wherever it was pressed,
  and pressing it again gives the lights their own colors back. A light can be in one set, so choosing it moves it. The API calls it a pad set; the code, API v1 and config.json call it a venue, and no text shows that.
- **Now playing:** Audio names the track with its cover, when its source tells LedFx. Behind it is what the lights do with it: take the colors of the cover, run artist and title across a matrix, show the cover.
- **Silence and bands:** on *Audio*, below the input: what the lights do when the sound stops (dark, a scene, or left to another program), and how LedFx splits the sound.
- **Log:** from *Settings*. The newest line is at the bottom and stays in sight. It connects again by itself after LedFx was gone.
- **Settings:** groups of rows from the core schema. A setting that needs a restart says so (LedFx lists them beside the schema), and one restart button collects them.
 - **Backup:** an export leaves passwords and keys out unless asked. After an import, the page names what has to be entered again, and which settings LedFx kept. When LedFx couldn't read its config, every page says so and leads here.
- **Report file:** from *About* and *Log*. *Start recording* → go anywhere and make the problem happen, while every page shows that LedFx records → *Stop and save*. LedFx records, not the page, so it goes on after a reload or on another device (`src/lib/state/problem-recording.svelte.ts`). The file comes without passwords, keys, names and addresses. The page shows every part of it, so that people look through it before they post it, and says where to drop it. It sends nothing. Whoever needs no recording saves the log and the rest at once; 10 seconds of how fast the lights are come after it.
- **Licenses:** *About* → *the work of others* → everything that LedFx and this page are built with, each with its version and license. A row opens in place and shows the text, which LedFx tells only then. The page's half is written down by its build (`scripts/licenses.ts`), which stops at code it can't name.
- **Migration to opaque ids:** when LedFx has a migration report, a banner says so and links to the report: a line of counts, then only what
  needs the user (names that got a number, references that lead nowhere), and the name of the backup. *Done* acknowledges it for every browser.

### One way to do each thing

The same action is the same control, at the same place, with the same word, icon and answer, whatever page it is on and whatever it acts on. A new page takes these parts and makes none of its own.

| To | It is | Part |
|---|---|---|
| Play and pause | One button that changes between *Play* and *Pause*, never two. *Previous* is before it, *Next* after it, and *Stop* last, where there is one. The words are the same for a playlist, a song and the previews | `transport.svelte` |
| Start something | Press its card or tile. It pulses until LedFx has done it, and then has the mark. A pad has it at once. Pressing it again: a playlist pauses or plays on, a pad lets go, and a scene or an effect starts again | `start-card.svelte`, `live-tile.svelte`, `picture-tile.svelte`, `pad-grid.svelte` |
| Turn on and off | A switch, which counts at once. In a form with *Save* it waits for that. If LedFx refuses, it goes back and a message says why | `quick-switch.svelte` |
| Change, rename, duplicate or remove a thing, or copy the link to its picture | In its menu (⋯), in this order, on its card, in its row and on its page. What a page or a row is for stays a button | `more-menu.svelte` |
| Remove what LedFx has stored | It asks “Remove “X”?”, and says what else goes. Then a message says that it is removed. What isn't saved yet, or can be undone, goes without a question | `remove-dialog.svelte` |
| Name and rename | A dialog with one field and *Save* | `name-dialog.svelte` |
| Undo and redo | Two buttons, *Ctrl+Z* and *Ctrl+Shift+Z*, where changes aren’t saved yet | `undo-redo.svelte` |
| Save | *Save*, which says *Saving…* until LedFx has it. Enter saves too | `save-form.svelte`, `confirm-dialog.svelte` |
| Add | *New* for what a person makes, *Add* for what is there already. Filled in the header of the page that lists it, else with an outline. A form that adds is headed “Add WLED”, say, and its button says *Add* | |
| Search the network | *Search*, then *Search again*, with an outline where the page’s main action is another one. The search has a room of one height, in which what it finds comes last and scrolls. What it finds are rows with *Add*, or with what else comes next | `find-panel.svelte`, `found-row.svelte` |
| Choose a type | A row each, which can have an icon, a sentence and a note such as *You have 2* | `type-list.svelte` |
| Choose one of a list, which counts at once | A row each with a round mark, its name, and how it is. It counts at once, and the last one pressed stays | `radio-row.svelte`, `choice.svelte.ts` |
| Choose a few by their looks | Pictures side by side | `choice.svelte` |
| Fill in an address from the network | A search above the form. *Use* fills it in, and saves nothing | `address-search.svelte` |
| Say what an integration gives and needs | A guide beside the form, and its own part on its page | `integration-guides.ts` |
| Filter a list | “Search 12 types”. With no match it says so and has *Show all*, which clears the filter and goes back to the search | `search-field.svelte`, `no-match.svelte` |
| Change a part of an effect, such as the mask of a Blender | A row with its picture, its effect and *Change*, or *Choose an effect*. It opens the effects and settings of the part in place. The arrow above them, or Back, closes it. The parts come from `parts` in the effect’s schema. A setting that names a light, as Radial has, gets the same row below it. In a part of a part, *Change* leads to that light’s page | `part-row.svelte`, `part-head.svelte`, `parts.ts` |
| Fill the screen with the picture of a light, or of a device | A button on it, or a double click with a mouse. Both open a page of its own (`#/full-screen/<light>`, `#/device-full-screen/<device>`) with nothing but the pixels, which OBS can show too: no message, and *Pause previews* doesn’t stop it. Escape, the button or a double click leads back. A device’s page shows a picture only when lights share the device, with the button above it. The link is in the menu (⋯) of every device | `full-screen.svelte` |
| Keep what few need out of the way | A title with an arrow, closed until somebody opens it, as *Advanced* in a form | `fold.svelte` |
| Show long texts, such as those of licenses, or a log | A list of rows that open in place, each with its text in a box that scrolls | `open-row.svelte`, `scroll-text.svelte` |
| Say how something is | A dot in its color, and a word | `status-text.svelte` |
| Say what is wrong with a thing | A box with a red border above what is on its page | `trouble-box.svelte` |
| Head a part of a page | A heading in medium weight above its box, and what acts on all of it at its right | `page-section.svelte` |
| Say what comes or goes by itself, such as that LedFx hears nothing | It never moves what somebody is about to press. What is there when a page opens has its place above the rest, and its room stays when it goes. What comes later is a message over the page, or waits for the next visit | `by-itself.svelte` |
| Change a text by itself, such as when a light goes on | It has room for the longest text that can take its place | `steady-text.svelte` |
| Offer something that LedFx can do | A box with its name, a sentence and a switch, and below them how | `switch-box.svelte` |
| Tell what to know or to do | A box above what is on the page, with a button that closes it where nothing is lost by that | `notice-box.svelte` |
| Read what only one part of a page needs | A placeholder, why it failed, and reading again after a change | `reading.svelte.ts` |
| Take a number | A box. Outside a form it keeps to its limits; a form says why it can't be saved | `number-input.svelte` |
| Say why something was refused | A line in red | `error-text.svelte` |
| A list that LedFx hasn’t told yet | A placeholder, and no “nothing yet” until LedFx has said so | `link-list.svelte` |
| Name a page in a text | A link to it | |
| Link to another site | A link with a small arrow out of a box, which opens in a tab of its own | `outside-link.svelte` |
| Say when | The time as people write it where the browser is, and the date when it wasn't today, or on a page that can stay open for days | `timeOfDay`, `dayAndTime`, `trouble-text.svelte` |
| Choose from a list | In the order of the alphabet, unless it has an order of its own. What comes while a page is open comes last until the next visit | `byName`, `keptOrder` |

The focus stays on a button that changes what it does. When a button goes with what it did, the page's title gets the focus (`keepFocus`).

## 4. Visual system

- **Neutral, and dark first.** Graphite surfaces with borders instead of shadows, so the LEDs carry the color. The light theme is equal in
  function. The theme follows the system until the user chooses.
- **One accent: amber.** For what is on, chosen, or the main action. Never decoration. Green and red only mean online and failed,
  always with a word or an icon.
- **Type:** Geist, bundled (a LedFx box often has no internet). Numbers use tabular figures, so a moving value doesn't shift its neighbours.
- **Shape:** radius 10 px, a 4 px grid, touch targets of at least 40 px on phones.
- **Motion:** only the previews move on their own. *Pause previews* is in the navigation. It starts paused for people who ask their system
  for reduced motion, because effects can strobe.
- **Contrast:** WCAG AA for text and controls in both themes.

All colors are CSS variables in `src/app.css`, under shadcn's names. Components never name a color.

**Pictures of effects.** `npm run effects:pictures` runs every effect of a LedFx checkout on dummy lights to a made-up beat, and records what it
renders: one moment of a matrix effect, or two seconds of a strip from top to bottom. They are one small file. It also records a film of each ready-made effect. An effect without a picture (a new one, or
one that needs another light) shows its name on a dark tile, so nothing breaks when LedFx is newer than the pictures.

## 5. Data-driven screens

LedFx publishes standard JSON Schema for every effect, device type, integration, sound server and its own settings at
`GET /api/v2/schemas`. A form is made in two steps:

1. `parseFields(schema, options)` turns a schema into a list of **fields**: key, label, help, kind, limits, default, required, read-only, advanced.
2. `<SchemaForm>` shows each field with the control for its **kind**, and reports `change(key, value)`. It doesn't know what it is editing.

| Kind | From the schema | Control |
|---|---|---|
| toggle | boolean | switch |
| slider | number with both limits, in a range a slider can show | slider, number and reset, on one line |
| number | any other number | number box |
| (a percentage) | a slider or number with `x-ledfx-percent-of`: the value that is 100% | the same, with % behind the number. Only the controls convert (`schema/percent.ts`): a value, its limits and what is sent stay LedFx's |
| choice | `enum`, with LedFx's `x-ledfx-labels` where its values say little; or a number with several `examples`: LedFx takes others too, and makes one of these of them | select |
| reference | `x-ledfx-enum-source` (virtuals, scenes, audio devices...) | select of names that sends ids |
| references | a list of those; `x-ledfx-enum-types` says which types fit | none: whoever uses it draws a list, such as `wled-sound.svelte` |
| variant | a `discriminator`: one of several things, each with settings of its own | select, and below it the settings of the chosen one. It is sent once it has what it needs |
| color, gradient | `format` | color picker; rows of saved gradients. A saved one is stored by its id, and the light follows it when it changes; the editor can put its result in the place of one of your own |
| picture | `x-ledfx-picture` | the chosen picture, which opens all of LedFx's and your own; add one. There is no field for a web address: one that is stored stays, and says so, until another picture is chosen. A name that is taken asks: replace, or keep both. Removing one says what uses it; where it was, the control says that it is gone |
| text | string | text box |
| numbers | an array of integers | text box, with commas |
| secret | `writeOnly` | password box. LedFx never shows a stored one, which can be kept, replaced or removed |
| unsupported | anything else | the value, read-only, so that nothing is hidden or lost |

- A switch that the others depend on (LedFx's `x-ledfx-leads`) comes first, before colors and amounts.
- `X | null` is the kind of X, with "not set" allowed.
- Beside each schema LedFx lists what goes under *Advanced* (`advanced`) and what doesn't show (`hidden`).
- A setting that the schema's `if`/`then` requires is marked as needed while the condition holds, and isn't under *Advanced* then.
- **Every device type has its settings in the same order** (`SETTINGS_IN_ORDER` in `ledfx/devices/__init__.py`). At once it shows what somebody needs for the first light: name, icon, address, number of LEDs, universe, and what tells which device or port it is. Everything else is under *Advanced*. Only strips wired to this computer show the color order and the white LEDs at once, because nothing else can set them there.
- A setting's `description` is behind a button beside its name, which is always in sight, but quiet. In LedFx's own settings the text itself stays in sight. A choice that doesn't explain itself has a line below it in the list.
- An unknown `format` or source falls back to text. A new kind in LedFx is therefore usable on day one, and gets a better control later.
- **A rule to keep:** no component may test for an effect's or a device's type. If one needs special treatment, the schema must say so.

## 6. State and live updates

One store and one connection:

```
REST v2      ──► api client ──► LedFx store (runes) ──► pages
v2 websocket ──► notices ──► which part of the store is stale → read it again
             └─► frames: straight to a canvas, never into reactive state. Frame rates, the spectrum
                 and the log: to the page that shows them
```

- **Notices say what changed; REST says what it is now.** A notice never patches the store. That keeps one source for each value. Nothing polls. What a lighting desk sends comes over the websocket while something shows it (`subscribe_dmx`). A search's job is read at its notice, and every 5 s in case one is missed.
- **Of the lights, only what a notice names is read again** (`lights.ts`): a light, a device, or LedFx itself. A notice about a preset stands for the lights that run its effect. Everything is read after each connect, when something was added or removed, and after a reading that failed. When more than four lights changed, one request for the list takes less work.
- **After each connect:** subscribe to the changes, wait for LedFx's `ok`, then read everything. Nothing can fall between (`docs/api_v2.md`,
  "The websocket"). It is the same after a restart (1012) and an overflow (1013).
- **A connection that died without a close**, as when a phone slept, is noticed: after 30 s without a message, and at once when the page shows again or the browser says it is online, `live-socket.ts` asks for something, and drops the connection without an answer in 5 s. A hidden page runs no timer for it.
- **After an update of LedFx** the page is still the one of the old version. When LedFx comes back with another version or commit than it had when the page began, the page loads itself again, once. With something unsaved, a message asks for it instead (`reload-notice.svelte`).
- **Reconnect** after 0.5 s, doubling to 10 s, without end. The UI stays, marked *Reconnecting*, with its controls off.
- **Edits** go into a draft at once, so a slider never jumps back. One request runs at a time; changes made meanwhile merge into the next.
  Only changed keys are sent (`PATCH`), because v2 refuses a whole config with an old out-of-range value in it. When a request is
  refused, the draft key goes back to the server's value and the reason shows beside the setting.
- **Two ways to change something**, which differ only in when the change goes to LedFx:
  - **On a button** (`Submission`): a settings form or a dialog. For what must not be half applied, such as an address and its port. A refusal shows beside each setting, or in the dialog, which stays open; a form that worked says *Saved*. A reason beside a setting goes when somebody changes it, or when it is no longer needed.
  - **At once** (`Draft`): a slider, a field of an effect, a switch. It shows the new value at once, sends one request at a time, merges what changes meanwhile, and goes back to LedFx's value when refused. The reason shows beside the setting; a switch has no such place, so `QuickSwitch` passes it to a toast.

- **What isn't saved** isn't lost quietly. `SaveForm` tells `src/lib/state/unsaved.ts` while it holds changes, and the router asks before a link or Back leaves them, as the browser does before the tab closes. A list that is saved whole (a playlist's scenes, a light's parts and layout) also says when LedFx has got another one meanwhile: saving replaces it.
- **A page that opens once LedFx has answered** (what was just added, or the list after something was removed) opens only for who is still there: `goTo(…, { from })`, with `router.current` from before the request. Whoever went elsewhere meanwhile stays there.

  A command that sets no value, such as starting a scene or applying a preset, isn't a change of a setting: `attempt()` runs it and toasts a failure. Every component calls LedFx through `ledfx.api` (lint refuses the bare client in a component). A change in it reads what it changed before it resolves, so the page shows it before LedFx's notice comes. What each call changes is one table, `src/lib/state/changes.ts`: a new call that changes something gets a row there, and no component names what to read again. A call that runs again and again while somebody drags a slider says there which light it changes. A removal resolves before that reading, so its page can be left before the store forgets what it shows. Presets and the links of QLC+ and a desk are not in the store: what shows them reads them. A desk's links are read again when their integration is, which LedFx's notice about a change of them causes.
- **What only one page needs** stays out of the store, but is read the same way: `ledfx.presetsOf(type)` reads presets while something shows them (`createSubscriber`), and again on LedFx's notice.
- **Svelte's own advice** ([best practices](https://svelte.dev/docs/svelte/best-practices)) holds: the store is passed with `createContext`, answers of LedFx are `$state.raw`, a DOM observer is an `{@attach}`, and an `$effect` only talks to something outside Svelte (LedFx, a canvas, a timer). The `{#key}` blocks are deliberate: each makes a new page, effect or step, so that none keeps another one's state.
- **Frames:** a preview subscribes only while it is on the screen and the tab is visible, and asks LedFx for no more pixels than it
  shows there (`max_pixels`, rounded up to a power of two so that dragging a window larger doesn't ask anew each time). One light alone gets
  all that the screen has, at up to 120 frames a second; the cards of the start page get one LED per CSS pixel at 60, since many together
  must not flood a phone. LedFx's setting `preview_max_fps` can lower both. Drawing happens at most once per display frame, for all lights
  together, and only the newest frame is drawn. A canvas has one pixel per LED, but never more than there is room for.

  `npm run bench:previews` measures it with made-up frames, made smaller as LedFx does. On a busy machine without a GPU, sent 120 a second
  (2026-12-22):

  | Light | Sent per frame | Script per frame | Drawn per second | Of the browser's main thread |
  |---|---|---|---|---|
  | 256×256 | 197 KB | 0.23 ms | 120 | 12 % |
  | 512×512 | 197 KB | 0.21 ms | 120 | 11 % |
  | Strip of 65,535 | 3 KB | 0.14 ms | 120 | 8 % |

  Not measured with a GPU, on a phone, or over Wi-Fi.

## 7. Ids

LedFx's ids say nothing about a name (`dev_…`, `vrt_…`, `scn_…`), and a device and its own light have different ones.

- An id is a text that LedFx gave. The UI never makes one, takes one apart, shows one, or sends one with a create.
- `DeviceId` and `VirtualId` are different TypeScript types, so passing one for the other doesn't compile.
- A device's own light is the one whose `is_device` is the device's id. A light's devices come from its segments; the segment id `gap` is no device.
- Ids in URLs are percent-encoded. An unknown one shows *not found* with a link home, since old bookmarks will break.
- The browser stores no ids (`src/lib/state/preferences.svelte.ts`). If it ever does, the store must be rewritten from the migration report.
- The end-to-end tests run on a config with opaque ids, where every device id differs from its light's.

## 8. Types and the API

Generated, never written by hand. API v2 comes from the spec beside this folder; the rest from a snapshot in `api/`:

| File | Made from |
|---|---|
| `v2.d.ts` | LedFx's `openapi/ledfx-v2.json` |
| `live.d.ts`, `live-messages.ts` | LedFx's `openapi/ledfx-v2-asyncapi.json`: what is in each message of API v2's websocket, who sends it, which message opens which, and at which byte the parts of a binary one begin. `live-socket.ts` takes its types from there, so `socket.open({ type: 'subscribe_virtual_diagnostics', … })` knows what comes back, and a renamed field or message fails to compile |
| `schemas.json` | `ledfx --dump-v2-schemas`: every settings schema, for the unit tests and the diff between LedFx versions |

`npm run api:types` writes the types again and `npm run api:pull` renews the snapshot too. `npm run api:check` fails when the types don't match LedFx's spec.

## 9. How it ships

**LedFx serves the build at `/`.** `npm run build` writes `ledfx/web/`, which is not committed: CI builds it once, for the wheel, the frozen builds and Docker. LedFx serves
fixed paths only, so it has `index.html`, `static/` (with its icons in `static/icons/`), `manifest.json` and both service worker files, and routing uses the
part after `#`. The two service workers only remove themselves and their caches: browsers that used the UI before this one have one that would go
on serving it.

**Browsers that still have the page of LedFx 2 come here by themselves**, or after a reload. A script of that page that LedFx no longer has reloads it, and its bookmarks lead to the part that has
the same, or to the lights: `/classic/` and `/callback/` in `ledfx/web_page.py`, what is after the `#` in `router.svelte.ts`. What that page kept in the browser stays there, as its MIDI and gamepad
mappings can still be saved to a file (`old-mappings.ts`).

**The source lives in LedFx, in `ui/`.** An API change and its UI change are then one pull request, and LedFx's CI runs the checks of this folder (the job "Web UI"). Two repositories need a UI release, a
bundling PR and a backend PR, in that order. The [test bed](../../testbed/README.md) is beside it in `testbed/`, not in here: most of it tests LedFx.

## 10. Quality

- **Static:** svelte-check (strict), ESLint, Prettier, and the API check.
- **Vitest:** schema parsing against every schema LedFx has, the websockets, the edit queue, frame decoding, the router.
- **Playwright:** a real LedFx with dummy devices serves the built UI. It all runs in a network namespace that has only loopback, so nothing
  can reach an LED on the network, a broker or discovery.

## 11. Texts

Every text that this app shows is in `messages/en.json`. Paraglide compiles it into typed functions (`npm run texts`; the dev server and the build do it themselves), so a missing text or a forgotten value fails to compile. What comes from LedFx, such as the names and help of settings and the reasons for a refusal, is in LedFx's own catalogue (`ledfx/translations/`).

**Another language** is another file, `messages/de.json`, and its name in `locales` in `project.inlang/settings.json`. With that the settings offer a choice, and until somebody chooses, the browser's language counts. A text that is missing shows in English. `e2e/languages.spec.ts` opens every page in a made-up language, LedFx's catalogue too, and fails when a text shows without it.

**What LedFx says** comes in English, with the key of the sentence and its values beside it. `answer()` in `src/lib/api/http.ts` puts the translated sentence in its place, for every answer alike, so components show what they get. The schemas are asked for in the language of the page. LedFx's sentences are never cut, put in lower case or gone on with: `withStop()` ends one where another follows.

- **Whole sentences.** Never put one together from parts, and give no component a piece of one, such as `of="the topic"`: other languages have another order. The caller passes the whole text.
- **Typographic marks:** ’ for an apostrophe, and “ ” around a name. `messages.test.ts` holds it.
- **Numbers** choose between texts with `plural`, never with `=== 1` or an added "s". See `removal_scenes`.
- **A link or emphasis inside a sentence** is markup in the message, shown with `<ParaglideMessage>`. See `about_everyone`.
- **Names in a sentence** are joined with `inWords()`; a bare list in a card with `listed()`, both in `src/lib/text.ts`.
- **A button that says less than it does** ("Copy", beside a topic) has the whole in `aria-label`, and starts with what it shows.
- **Keys** are `<component or page>_<what>`, in the order of the alphabet. What several places say is `action_…` (buttons), `page_…` (names of pages) or `shared_…`. Two places that happen to say the same, but could differ in another language, have a key each.
- **Not** `m[key]()`: nobody could tell which texts are used. A choice is a map of functions, as in `src/lib/removal.ts`.
- **What stays as it is** in every language, such as a command, a log line or somebody's name, has `translate="no"`.
- Lint refuses loose texts in components. It can't see all of them.
