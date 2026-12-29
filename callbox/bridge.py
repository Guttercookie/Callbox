"""How the parts of Callbox reach each other's local servers.

In the old two-app setup, Call Strip and Cam Remote found each other through bridge.json files.
In Callbox they run in one process, so each server just registers its port and key here.
Nothing here is reachable from outside the PC.
"""
REG = {}


def set_core(port, key):
    """Core's page server (pages, /events, /api)."""
    REG["core"] = {"port": int(port), "key": key}


def core():
    return REG.get("core")


def set_remote_overlay(port, key):
    """The Remote plugin's overlay server (ticker, popups)."""
    REG["remote_overlay"] = {"port": int(port), "key": key}


def remote_overlay():
    return REG.get("remote_overlay")
