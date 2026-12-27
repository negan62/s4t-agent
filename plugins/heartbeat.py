"""Runs until it is stopped. Use it with PluginStart, PluginStatus, PluginStop and PluginReboot."""

import time

from iotronic_lightningrod.modules.plugins import Plugin


class Worker(Plugin.Plugin):
    def __init__(self, uuid, name, q_result=None, params=None):
        super().__init__(uuid, name, q_result, params)

    def run(self):
        while self._is_running:
            time.sleep(1)
