"""Channel factory: returns the adapter chosen by CHANNEL in .env."""
from flask import current_app

from .console import ConsoleChannel
from .meta_cloud import MetaCloudChannel


def get_channel():
    name = current_app.config["CHANNEL"]
    if name == "meta":
        return MetaCloudChannel(current_app.config)
    return ConsoleChannel()
