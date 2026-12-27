"""Returns the message it gets. Call it with PluginCall."""

from iotronic_lightningrod.modules.plugins import Plugin


class Worker(Plugin.Plugin):
    def __init__(self, uuid, name, q_result=None, params=None):
        super().__init__(uuid, name, q_result, params)

    def run(self):
        self.q_result.put("ECHO: " + str(self.params["message"]))
