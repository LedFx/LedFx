LedFx
=====

LedFx makes your LEDs dance to your music. It is a free program for a computer in your home: it
listens to the music and sends live effects to your LED strips, panels and lamps. You control it
in a browser.

.. image:: /_static/guide/lights.webp
   :alt: Five lights on LedFx's page, each with an effect that moves with the music

What do you want to do?
-----------------------

.. list-table::
   :widths: 40 60

   * - **Start with LedFx**
     - :doc:`Install it </installing>`, then take the :doc:`/guide/first_steps`.
       No LEDs yet? :doc:`/howto/dummy_matrix`
   * - **Add your lights**
     - :doc:`/guide/add_a_light`, and a page for each :doc:`kind of device </devices/index_devices>`
   * - **Let LedFx hear your music**
     - :doc:`/guide/where_is_your_music` finds the best way for you
   * - **Choose effects and colors**
     - :doc:`/guide/effects`
   * - **Bring your lights back with one press**
     - :doc:`/settings/scenes` and :doc:`/settings/playlists`, and :doc:`/guide/play_live` for a party
   * - **Join several devices, or build a matrix**
     - :doc:`/howto/virtuals` and :doc:`/howto/mapping`
   * - **Use Home Assistant**
     - :doc:`/guide/home_assistant`
   * - **Use a lighting desk**
     - :doc:`/howto/soundswitch_dmx`
   * - **Fix what doesn't work**
     - :doc:`Lights that lag </troubleshoot/network>`,
       :doc:`lights that don't follow the music </settings/directing_audio>`,
       :doc:`other problems </troubleshoot/trouble>`, and how to :doc:`ask for help </howto/report>`
   * - **Write a program, or work on LedFx**
     - The :doc:`API </api_v2>`, and :doc:`how to contribute </contributing>`

These pages are about LedFx 3. If yours looks different, see :doc:`/guide/classic_page`.

You can also ask on `Discord <https://discord.gg/xyyHEquZKQ>`_. LedFx's code is on
`GitHub <https://github.com/LedFx/LedFx>`_, under the GNU GPLv3 license.

.. toctree::
   :hidden:
   :caption: Using LedFx

   /guide/first_steps
   /guide/add_a_light
   /guide/where_is_your_music
   /guide/effects
   /settings/scenes
   /settings/playlists
   /guide/play_live
   /guide/color_pads
   /guide/lights_off
   /howto/virtuals
   /howto/mapping
   /settings/asset_workflow
   /settings/general
   /howto/dummy_matrix
   /howto/example_config
   /guide/classic_page

.. toctree::
   :hidden:
   :caption: Music and sound

   /settings/directing_audio
   /settings/now_playing
   /guide/spotify
   Music Assistant (Sendspin) </settings/sendspin>
   Snapcast </settings/snapcast>
   /howto/dummy_vumeter
   /configuring

.. toctree::
   :hidden:
   :caption: With other programs

   /guide/home_assistant
   /howto/soundswitch_dmx
   WLED's own sound effects </howto/wled_sound_effects>

.. toctree::
   :hidden:
   :caption: Installing

   /installing
   /launch
   /howto/https
   /privacy
   /security
   /code-signing-policy

.. toctree::
   :hidden:
   :caption: Devices and effects

   /devices/index_devices
   /effects/index_effects
   A GIF that follows the beat </howto/keybeat>

.. toctree::
   :hidden:
   :caption: When something doesn't work

   Lights that lag, and the network </troubleshoot/network>
   Other problems </troubleshoot/trouble>
   /howto/tips
   Report a problem </howto/report>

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
   Work on these pages </README>
