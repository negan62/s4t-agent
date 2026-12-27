"""Waits, then returns the message it gets. Useful for testing timeouts. Call it with PluginCall."""

import time

from iotronic_lightningrod.modules.plugins import Plugin


class Worker(Plugin.Plugin):
    def __init__(self, uuid, name, q_result=None, params=None):
        super().__init__(uuid, name, q_result, params)

    def run(self):
        time.sleep(float(self.params["seconds"]))
        self.q_result.put("ECHO: " + str(self.params["message"]))
