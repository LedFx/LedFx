"""Snapcast audio source integration for LedFx.

LedFx connects to a snapserver as a regular Snapcast client and uses the
received audio as an audio input.  Each configured server appears in the
audio device list as "SNAPCAST: <server id>".

Supported stream codecs are flac (snapserver's default, requires libsndfile) and
pcm.  Implemented in pure Python, so it is always available.

The config models use ledfx.snapcast.config, so nothing is imported here: the
stream needs the events, which need the models.
"""
