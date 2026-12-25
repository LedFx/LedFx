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

## Connect it

1. In LedFx, open **Settings** and press **Add an integration**, then **Home
   Assistant**.
2. Press **Search** under **Find the broker** and choose yours, or type its address.
   For Home Assistant's own broker that is the address you open Home Assistant with,
   without `http://` and without `:8123`. For another broker it is the address of the
   computer that the broker runs on.
3. Type the user name and the password of the user you made, or those that another broker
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
| **Send to the lights** | Off, LedFx sends no more pictures: a WLED shows its own effect, others keep their last picture. With **Dark when a light stops** on, all of them stay dark |

Helpers aren't there: lights without LEDs, on a *Dummy* device, that the effect **Blender**
of another light uses as its mask, foreground or background. Once no Blender uses one, it
appears within half a minute.

## It doesn't connect

- Is the broker running? In Home Assistant it is an app called *Mosquitto broker*.
- Is the address without `http://` and without `:8123`?
- Are the user name and the password right?

## Other programs

**MQTT** under **Add an integration** is for everything else that can send a message,
such as a button or Node-RED: it starts your scenes. For Home Assistant, choose Home
Assistant, which gets more.
