"""A message as paho hands it to on_message."""

import paho.mqtt.client as mqtt


def mqtt_message(topic: str, payload: bytes) -> mqtt.MQTTMessage:
    message = mqtt.MQTTMessage(topic=topic.encode())
    message.payload = payload
    return message
