"""The mappings of a DMX input, by their place."""

from ledfx.integrations.dmx_input import DMXInput


def id_at(integration: DMXInput, index: int) -> str:
    return integration.stored_mappings()[index].id
