# Home Assistant

Each of your lights becomes a light in Home Assistant, with its color and its effect.
Your scenes are there as a list to choose from. Automations and dashboards can use them
all.

## Before you start

LedFx and Home Assistant talk through MQTT.

1. In Home Assistant, add the **MQTT** integration. It offers to set up the broker, the
   program that passes the messages on.
2. Still in Home Assistant, make a user for LedFx alone, so that you never have to type
   your own password in LedFx. The names `homeassistant` and `addons` are taken.

Home Assistant needs nothing else for this. There are custom integrations and apps for LedFx
that others made, but you don't need one.

LedFx can run on any computer in your home that reaches the broker: see
[Installation](../installing.md). It can also run [in a container](../installing.md#docker) beside
Home Assistant, on the same computer.

## Connect it

1. In LedFx, open **Settings** and press **Add an integration**, then **Home
   Assistant**.
2. Press **Search** under **Find the broker** and choose yours, or type its address.
   For Home Assistant's own broker that is the address you open Home Assistant with,
   without `http://` and without `:8123`. For another broker it is the address of the
   computer that the broker runs on.
3. Type the **Username** and the **Password** of the user you made, or those that another broker
   has for LedFx.
4. If your broker takes encrypted connections, switch on **Connect over TLS** and set the
   **Port** under **Advanced**, usually 8883. Without it, the password goes through your
   network unencrypted. With TLS, use the address that is in the broker's certificate, often
   a name and not a number. If you signed that certificate yourself, enter the path of
   your authority's file under **Certificate authority**.
5. Press **Add**.

## What you get

Home Assistant has a device called **LedFx** now, with:

| Name | What it does |
|---|---|
| Your lights | On and off, a color, an effect. New ones appear by themselves |
| **Lights** | Turns off the lights that LedFx lights, and on again with what runs then |
| **Scene Selector** | Starts one of your scenes |
| **Audio Selector** | Chooses what LedFx listens to |
| **Send to the lights** | Off, LedFx sends no more pictures, and all lights stay dark. With **Dark when a light stops** off in LedFx, a WLED shows its own effect, and others keep their last picture |

A light with the effect **Blender** is one light, with the three effects that it
[mixes](effects.md#mix-effects-with-the-blender). A light without LEDs, on a *Dummy* device,
that it shows as **Another light** isn't there. Once no Blender shows that one, it appears
within half a minute. One of the lights that the page of LedFx 2 made for a Blender, if the update
[kept it](page_of_ledfx_2.md#your-blenders), stays away until you change its name or its icon.

## Start a scene from Home Assistant

First make the [scene](../settings/scenes.md) in LedFx. Then, for an automation:

1. In Home Assistant, open **Settings > Automations & scenes** and choose **Create
   automation > Create new automation**.
2. Under **When**, add what starts it, such as the sunset.
3. Under **Then do**, press **Add action**, choose LedFx's **Scene Selector**, and then
   **Select option**.
4. As the **Option**, choose your scene, and press **Save**.

For a button on a dashboard, add a card of the kind **Manual** with this, and put the name of
your scene in both places:

```yaml
type: button
name: "Evening"
icon: mdi:palette
tap_action:
  action: perform-action
  perform_action: select.select_option
  target:
    entity_id: select.ledfx_scene_selector
  data:
    option: "Evening"
```

If nothing happens, look up the entity ID of your **Scene Selector** in Home Assistant: it can be
another one. When you rename a scene in LedFx, change its name here too.

## Do something else when a scene starts

Home Assistant knows which scene started last. So an automation can switch on something that LedFx doesn't
control, such as a lamp or a fan:

1. Under **When**, choose LedFx's **Scene Selector**, and that its state changes **to** the name of your scene.
2. Under **Then do**, choose what is to happen.

It happens when another scene ran before. Starting the same scene again is no change.

## It doesn't connect

- Is the broker running? In Home Assistant it is an app called *Mosquitto broker*.
- Is the address without `http://` and without `:8123`?
- Are the user name and the password right?

## Other programs

**MQTT** under **Add an integration** is for everything else that can send a message,
such as a button or Node-RED: it starts your scenes. For Home Assistant, choose Home
Assistant, which gets more.
