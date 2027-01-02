LedFx
=====

LedFx makes your LEDs dance to your music. It is a free program for a computer in your home: it
listens to the music and sends live effects to your LED strips, panels and bulbs. You control it
in a browser.

.. image:: /_static/guide/lights.webp
   :alt: Five lights on LedFx's page, each with an effect that moves with the music

What do you want to do?
-----------------------

.. grid:: 1 2 3 3
   :gutter: 3

   .. grid-item-card:: :octicon:`rocket;1.1em` Start with LedFx
      :link: /installing
      :link-type: doc

      Install it, then take the first steps.

   .. grid-item-card:: :octicon:`light-bulb;1.1em` Add your lights
      :link: /guide/add_a_light
      :link-type: doc

      WLED, Philips Hue, Nanoleaf, and many more.

   .. grid-item-card:: :octicon:`device-desktop;1.1em` Try it without lights
      :link: /guide/try_without_lights
      :link-type: doc

      See the effects on the screen first.

   .. grid-item-card:: :octicon:`unmute;1.1em` Let LedFx hear your music
      :link: /guide/where_is_your_music
      :link-type: doc

      What the computer plays, a microphone, or a sound server.

   .. grid-item-card:: :octicon:`paintbrush;1.1em` Choose effects and colors
      :link: /guide/effects
      :link-type: doc

      By their picture. Then make them yours.

   .. grid-item-card:: :octicon:`bookmark;1.1em` Keep scenes
      :link: /settings/scenes
      :link-type: doc

      Bring your lights back with one press.

   .. grid-item-card:: :octicon:`apps;1.1em` Join devices, or build a matrix
      :link: /guide/combine_devices
      :link-type: doc

      One light from several devices, and where its LEDs are.

   .. grid-item-card:: :octicon:`home;1.1em` Use Home Assistant
      :link: /guide/home_assistant
      :link-type: doc

      Your lights and scenes, beside the others in your home.

   .. grid-item-card:: :octicon:`sliders;1.1em` Use a lighting desk
      :link: /howto/soundswitch_dmx
      :link-type: doc

      DMX, SoundSwitch and other programs.

   .. grid-item-card:: :octicon:`search;1.1em` My light isn't found
      :link: /devices/finding_devices
      :link-type: doc

      Why LedFx may not see it, and how to add it yourself.

   .. grid-item-card:: :octicon:`pulse;1.1em` Lights that lag
      :link: /troubleshoot/network
      :link-type: doc

      Wi-Fi, too many LEDs, or a slow computer.

   .. grid-item-card:: :octicon:`tools;1.1em` Something doesn't work
      :link: /troubleshoot/trouble
      :link-type: doc

      Common problems, and how to ask for help.

Do you write a program of your own? See :doc:`the API </api_v2>`. Do you want to work on LedFx
itself? See :doc:`how to contribute </contributing>`.

These pages are about LedFx 3. If you know LedFx 2, or yours looks different, see
:doc:`/guide/coming_from_ledfx_2`.

You can also ask on `Discord <https://discord.gg/xyyHEquZKQ>`_. LedFx's code is on
`GitHub <https://github.com/LedFx/LedFx>`_, under the GNU GPLv3 license.

.. toctree::
   :hidden:
   :caption: Start here

   /installing
   /launch
   /guide/first_steps
   /guide/try_without_lights
   /howto/example_setup
   What is new in 3.0.0 </release_notes/3.0.0>

.. toctree::
   :hidden:
   :caption: Using LedFx

   /guide/add_a_light
   /guide/combine_devices
   /guide/effects
   /settings/scenes
   /settings/playlists
   /guide/play_live
   /guide/color_pads
   /guide/lights_off
   /settings/general
   /guide/coming_from_ledfx_2

.. toctree::
   :hidden:
   :caption: Music and sound

   /guide/where_is_your_music
   /settings/audio
   /settings/now_playing
   /guide/song_moments
   /settings/sendspin
   /settings/snapcast
   /howto/sound_level
   /settings/beats_and_notes

.. toctree::
   :hidden:
   :caption: Matrix and pictures

   /guide/place_your_leds
   /settings/pictures
   /howto/keybeat

.. toctree::
   :hidden:
   :caption: With other programs

   /guide/home_assistant
   /howto/soundswitch_dmx
   /howto/osc_control
   /howto/wled_sound_effects

.. toctree::
   :hidden:
   :caption: Devices and effects

   /devices/index_devices
   /effects/index_effects

.. toctree::
   :hidden:
   :caption: Trouble and help

   /troubleshoot/trouble
   /troubleshoot/network
   /howto/how_many_leds
   /howto/report

.. toctree::
   :hidden:
   :caption: Security and privacy

   /howto/https
   /privacy
   /security
   /code-signing-policy

.. toctree::
   :hidden:
   :caption: API

   API v2 </api_v2>
   API v1 </apis/api>

.. toctree::
   :hidden:
   :caption: For developers

   /contributing
   /developer/developer
   /developer/architecture
   /developer/guides
   /developer/docs
