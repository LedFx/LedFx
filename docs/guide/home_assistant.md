# Home Assistant

Home Assistant can show your LedFx lights beside the other lights in your home, and start
your scenes. Automations and dashboards can then use them like anything else.

## Which way is for you

There are two ways to connect LedFx to Home Assistant. You only need one:

- **LedFx's integration** is the one we recommend. It needs no MQTT broker, and it gives
  you more: your presets, playlists and gradients, the song that's playing, and actions
  that flash your lights or show an effect for a while. It needs Home Assistant 2026.11 or
  newer and LedFx 3.0.0 or newer.
- **MQTT** is for a Home Assistant older than 2026.11, or if you'd rather keep using MQTT.
  It needs an MQTT broker, and shows your lights, your scenes and a few switches.

Don't use both, or each light appears twice.

LedFx can run on any computer at home that Home Assistant can reach: see
[Installation](../installing.md). It can also run [in a container](../installing.md#docker) beside
Home Assistant, or [inside Home Assistant itself](#run-ledfx-in-home-assistant).

**Until LedFx 3.0.0 is released, the integration and the app are release candidates too.** They
need a release candidate of LedFx 3.0.0 and don't work with LedFx 2. Back up Home Assistant before
you install them, and tell us how it goes in [LedFx#2881](https://github.com/LedFx/LedFx/issues/2881).

## Set up LedFx's integration

1. [Open LedFx's integration in your Home Assistant's Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=LedFx&repository=home-assistant-integration&category=integration)
   and press **Install**. If the Marketplace doesn't list it yet, connect a GitHub account when it asks
   you to, then open the link again and add it.

   Without the link: in Home Assistant, open **Settings > Marketplace**, press **Add from
   link**, enter `https://github.com/LedFx/home-assistant-integration` and press **Add**. Then
   open **LedFx** in the list and press **Install**.
2. The setup opens once the integration is installed. If you closed it, open **Settings >
   Devices & services**, press **Add integration** and choose **LedFx**.
3. If LedFx runs [as an app of this Home Assistant](#run-ledfx-in-home-assistant), choose **Use the
   app** and confirm. Otherwise, enter the IP address or the name of the computer that LedFx
   runs on as the **Host**. You can also paste the address of LedFx's page. The **Port** is
   usually 8888.

Home Assistant can only reach LedFx on another computer if **Listen on**, under **Advanced** in
LedFx's [settings](../settings/general.md), is `0.0.0.0`. That's the default.

If LedFx has a certificate, or a web server with one sits in front of it, open **HTTPS** in the
form and switch on **Connect over HTTPS**: see [HTTPS](../howto/https.md). Home Assistant only asks
for an **Access token** if something in front of LedFx requires one. LedFx itself has no login.

### If you used MQTT before

- **If you use the LedFx app,** the setup tells you that the lights from MQTT will go away, and
  removes LedFx's MQTT connection to Home Assistant once you confirm.
- **If you use LedFx without the app,** a repair called "Home Assistant shows the lights of LedFx
  twice" appears under **Settings > System > Repairs**. Choose **Delete the MQTT connection**.

The integration's lights are new entities, so choose them again in your automations and
dashboards. Instead of the **Scene Selector**, each LedFx scene is now a scene in Home
Assistant, and the **Scene** sensor shows which one is active. A connection to an MQTT broker
that isn't for Home Assistant stays.

### If you used another integration for LedFx

Home Assistant can only have one integration called LedFx. Uninstall the old one, such as
[hass-ledfx](https://github.com/shuricksumy/hass-ledfx), restart Home Assistant, and then install
LedFx's. Your lights, presets and scenes are stored in LedFx, so they stay:
[how to change over](https://github.com/LedFx/home-assistant-integration#coming-from-another-integration-for-ledfx).

## Set up MQTT

If you run LedFx [as an app in Home Assistant](#run-ledfx-in-home-assistant), you don't need these
steps: follow the [app's guide](https://github.com/LedFx/home-assistant-app/blob/main/ledfx/DOCS.md#through-mqtt-instead).
A new app only connects through MQTT if you switch that on. A connection that an older app made stays.

### Before you start

1. In Home Assistant, add the **MQTT** integration. It offers to set up the broker, the
   program that passes the messages on.
2. Still in Home Assistant, make a user just for LedFx, so that you never have to type
   your own password into LedFx. The names `homeassistant` and `addons` are taken.

### Connect it

1. In LedFx, open **Settings** and press **Add an integration**, then **Home
   Assistant**.
2. Press **Search** under **Find the broker** and choose yours, or type its address.
   For Home Assistant's own broker, that's the address you open Home Assistant with,
   without `http://` and without `:8123`. For another broker, it's the address of the
   computer that the broker runs on.
3. Type the **Username** and the **Password** of the user you made, or those that another broker
   has for LedFx.
4. If your broker accepts encrypted connections, switch on **Connect over TLS** and set the
   **Port** under **Advanced**, usually 8883. Without TLS, the password travels across your
   network unencrypted. With TLS, use the address in the broker's certificate, which is often
   a name rather than a number. If you signed that certificate yourself, enter the path to
   your certificate authority's file under **Certificate authority**.
5. Press **Add**.

## What you get

### With the integration

Each LedFx light is a device in Home Assistant, with:

| Name | What it does |
|---|---|
| The light | On and off, brightness, and the effect. Choosing a color starts the Single Color effect |
| **Preset** | The preset of the effect that's running |
| **Gradient** | The colors of the effect that's running, from LedFx's gradients or your own. Effects without a gradient show it as unavailable |

LedFx itself is a device too, with:

| Name | What it does |
|---|---|
| Your scenes | One scene in Home Assistant for each LedFx scene |
| **Scene** | The scene your lights are showing, whoever started it |
| **All lights** | Turns every light off, and back on with what it was showing |
| **Brightness of all lights** | At 50%, every light is half as bright as it's set to |
| **Send to the lights** | When it's off, the effects stop. [What the lights show then](#with-either) |
| **Playlist**, **Next scene**, **Previous scene**, **Pause playlist** | Start and control one of your [playlists](../settings/playlists.md) |
| **Sound input** | Chooses what LedFx listens to |
| **Sound** | Whether LedFx hears something |
| **Song** | The song that's playing, if LedFx [knows it](../settings/now_playing.md) |
| **Update** | Whether there's a newer LedFx, if **Check for updates** is on in LedFx's settings. The LedFx app has its own update entity instead |

There are three actions too: **Set effect** (`ledfx.set_effect`) starts an effect with the preset
or settings you choose, and can go back to what was showing after some seconds. **Restore
effect** ends that early, and **Flash** shows a color for a moment over the running effect.

Lights, scenes and presets that you add, rename or delete in LedFx change in Home Assistant
at once. A renamed light keeps its entity ID, so your automations keep working. The
[integration's page](https://github.com/LedFx/home-assistant-integration#what-you-get) explains each
of these in full.

### With MQTT

Home Assistant now has a device called **LedFx**, with:

| Name | What it does |
|---|---|
| Your lights | On and off, a color, an effect. New ones appear automatically |
| **Lights** | Turns off the lights that LedFx is using. When you turn them on again, they show whatever is running |
| **Scene Selector** | Starts one of your scenes |
| **Audio Selector** | Chooses what LedFx listens to |
| **Send to the lights** | When it's off, the effects stop. [What the lights show then](#with-either) |
| **Transition Type**, **Transition_Time** | How the lights change from one effect to the next |
| **Used Pixels** | How many LEDs LedFx is using |

### With either

A light running the **Blender** effect appears as one light, with the three effects that it
[mixes](effects.md#mix-effects-with-the-blender). A light that it shows as **Another light** appears
too.

When **Send to the lights** is off, all lights stay dark, because LedFx keeps sending black. To let
another program control the lights, first switch off **Dark when a light stops** under **Settings >
Advanced** in LedFx. A WLED then goes back to its own effect, and other lights keep their last
picture.

## Use it in automations

You don't have to type the examples here. Copy one, open a new automation in Home Assistant,
and press Ctrl+V (Cmd+V on a Mac): Home Assistant turns it into the visual editor's steps.

The entity IDs come from the names, such as `scene.ledfx_evening` for a scene called
"Evening". If an example does nothing, look up the real ID on the entity's page in Home
Assistant.

### Start a scene from Home Assistant

First make the [scene](../settings/scenes.md) in LedFx. With the integration, it's a scene in
Home Assistant, so you start it like any other:

```yaml
alias: Evening lights at sunset
triggers:
  - trigger: sun
    event: sunset
actions:
  - action: scene.turn_on
    target:
      entity_id: scene.ledfx_evening
```

With MQTT, choose the scene in the **Scene Selector** instead, by its name in LedFx:

```yaml
actions:
  - action: select.select_option
    target:
      entity_id: select.ledfx_scene_selector
    data:
      option: "Evening"
```

For a button on a dashboard, add a **Manual** card with this:

```yaml
type: button
name: "Evening"
icon: mdi:palette
tap_action:
  action: perform-action
  perform_action: scene.turn_on
  target:
    entity_id: scene.ledfx_evening
```

With MQTT, use `perform_action: select.select_option`, with the `target` and `data` from the
automation above.
When you rename a scene in LedFx, the integration renames it in Home Assistant too. With MQTT,
change its name in your automations and cards as well.

### Do something else when a scene starts

An automation can switch on something that LedFx doesn't control when a scene starts, such
as the ceiling light or a fan:

```yaml
alias: Fog for the party
triggers:
  - trigger: state
    entity_id: sensor.ledfx_scene
    to: "Party"
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.fog_machine
```

With MQTT, use `select.ledfx_scene_selector` instead of `sensor.ledfx_scene`. Either way, it
only runs when the scene changes: starting the scene that's already showing doesn't trigger it
again.

### More examples

The [integration's page](https://github.com/LedFx/home-assistant-integration#examples) has more: a
light that turns red when somebody rings the doorbell, a flash when the washing machine is done,
a scene that starts when the music does, a playlist from sunset on, and dimmer lights at night.

## It doesn't connect

With the integration:

- **"Could not connect to LedFx"**: open LedFx's page from another computer with the same
  address. If that doesn't work either, check **Listen on** in LedFx's settings, and the firewall
  on the computer that LedFx runs on.
- **"LedFx refused"**, with a name as the **Host**: LedFx only accepts names that it knows. Use
  its IP address, or add the name to `allowed_hosts`: see
  [Names that LedFx answers to](../security.md#names-that-ledfx-answers-to).
- **"The integration needs LedFx 3.0.0 or newer"**: update LedFx.
- **The app isn't offered**: restart the LedFx app, then press **Add integration** again.

The [integration's page](https://github.com/LedFx/home-assistant-integration#if-something-doesnt-work)
covers the rest.

With MQTT:

- Is the broker running? In Home Assistant, it's an app called *Mosquitto broker*.
- Is the address without `http://` and without `:8123`?
- Are the username and password correct?

## Run LedFx in Home Assistant

Home Assistant can run LedFx for you as an app. LedFx's page is then in Home Assistant's
sidebar, at home and away, and LedFx hears what Music Assistant plays without a sound card.
This needs Home Assistant OS on a 64-bit computer, such as a Raspberry Pi 4 or 5, and about
250 MB of memory.

1. [Add LedFx's app repository to your Home Assistant](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FLedFx%2Fhome-assistant-app).
   Or open **Settings > Apps > App store**, choose **Repositories** in the menu at the top
   right, and add `https://github.com/LedFx/home-assistant-app`.
2. Install **LedFx**, start it, and switch on **Show in sidebar**.
3. For your lights and scenes in Home Assistant, [set up LedFx's integration](#set-up-ledfxs-integration)
   too, and choose **Use the app**.

The [app's guide](https://github.com/LedFx/home-assistant-app/blob/main/ledfx/DOCS.md) explains the
rest, including how to move from another LedFx app.

## Other programs

**MQTT** under **Add an integration** is for everything else that can send a message,
such as a button or Node-RED: it can start your scenes. For Home Assistant, choose **Home
Assistant** there, or better, LedFx's integration.
