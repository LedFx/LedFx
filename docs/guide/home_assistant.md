# Home Assistant

Each of your lights becomes a light in Home Assistant, with its color and its effect.
Your scenes appear as a list to choose from. Automations and dashboards can use them
all.

## Before you start

LedFx and Home Assistant talk through MQTT.

1. In Home Assistant, add the **MQTT** integration. It offers to set up the broker, the
   program that passes the messages on.
2. Still in Home Assistant, make a user just for LedFx, so that you never have to type
   your own password into LedFx. The names `homeassistant` and `addons` are taken.

Home Assistant needs nothing else for this. Other people have made custom integrations and apps
for LedFx, but you don't need any of them.

LedFx can run on any computer in your home that can reach the broker: see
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
4. If your broker accepts encrypted connections, switch on **Connect over TLS** and set the
   **Port** under **Advanced**, usually 8883. Without TLS, the password travels across your
   network unencrypted. With TLS, use the address in the broker's certificate, which is often
   a name rather than a number. If you signed that certificate yourself, enter the path to
   your certificate authority's file under **Certificate authority**.
5. Press **Add**.

## What you get

Home Assistant now has a device called **LedFx**, with:

| Name | What it does |
|---|---|
| Your lights | On and off, a color, an effect. New ones appear automatically |
| **Lights** | Turns off the lights that LedFx is using. When you turn them on again, they show whatever is running |
| **Scene Selector** | Starts one of your scenes |
| **Audio Selector** | Chooses what LedFx listens to |
| **Send to the lights** | When it's off, LedFx stops sending pictures, and all lights stay dark. If **Dark when a light stops** is off in LedFx, a WLED shows its own effect instead, and other lights keep their last picture |

A light running the **Blender** effect appears as one light, with the three effects that it
[mixes](effects.md#mix-effects-with-the-blender). A light that it shows as **Another light** appears
too, even one without LEDs on a *Dummy* device.

## Start a scene from Home Assistant

First make the [scene](../settings/scenes.md) in LedFx. Then, for an automation:

1. In Home Assistant, open **Settings > Automations & scenes** and choose **Create
   automation > Create new automation**.
2. Under **When**, add what triggers it, such as sunset.
3. Under **Then do**, press **Add action**, choose LedFx's **Scene Selector**, and then
   **Select option**.
4. As the **Option**, choose your scene, and press **Save**.

For a button on a dashboard, add a **Manual** card with this, and put your scene's name in
both places:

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

If nothing happens, look up the entity ID of your **Scene Selector** in Home Assistant: it may be
different. When you rename a scene in LedFx, change its name here too.

## Do something else when a scene starts

Home Assistant knows which scene started last. So an automation can switch on something that LedFx doesn't
control, such as the ceiling light or a fan:

1. Under **When**, choose LedFx's **Scene Selector**, and set it to trigger when its state changes **to** the name of your scene.
2. Under **Then do**, choose what should happen.

This only works if a different scene was running before: starting the same scene again doesn't change the state.

## It doesn't connect

- Is the broker running? In Home Assistant it is an app called *Mosquitto broker*.
- Is the address without `http://` and without `:8123`?
- Are the username and password correct?

## Other programs

**MQTT** under **Add an integration** is for everything else that can send a message,
such as a button or Node-RED: it can start your scenes. For Home Assistant, choose **Home
Assistant**, which gives you more.
