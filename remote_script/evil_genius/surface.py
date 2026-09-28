"""Only supported ControlSurface callbacks access the Live object model."""

import Live
from _Framework.ControlSurface import ControlSurface

from ._engine.bridge import BridgeServer
from ._engine.live_adapter import LiveAdapter


class EvilGenius(ControlSurface):
    def __init__(self, c_instance):
        self._bridge = None
        super().__init__(c_instance)
        with self.component_guard():
            adapter = LiveAdapter(Live.Application.get_application(), surface_api=c_instance)
            self._bridge = BridgeServer(adapter)

    def update_display(self):
        super().update_display()
        if self._bridge is not None:
            self._bridge.pump()

    def disconnect(self):
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None
        super().disconnect()
