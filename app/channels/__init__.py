"""Channel factory: returns the adapter chosen by CHANNEL in .env
(console, simulator, meta or twilio)."""
from flask import current_app

from .console import ConsoleChannel
from .meta_cloud import MetaCloudChannel
from .simulator import SimulatorChannel
from .twilio_wa import TwilioChannel


def get_channel():
    name = current_app.config["CHANNEL"]
    if name == "meta":
        return MetaCloudChannel(current_app.config)
    if name == "twilio":
        return TwilioChannel(current_app.config)
    if name == "simulator":
        return SimulatorChannel()
    return ConsoleChannel()
