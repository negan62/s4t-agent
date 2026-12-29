"""The parts of IoTronic's answers that we use. Unknown fields are ignored."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Record(BaseModel):
    model_config = ConfigDict(frozen=True)


class Board(Record):
    uuid: str
    name: str
    status: str
    fleet: str | None = None
    owner: str | None = None  # a user ID, only present when one board is read

    @property
    def online(self) -> bool:
        """What IoTronic believes. It can be wrong for almost a minute."""
        return self.status == "online"


class Fleet(Record):
    uuid: str
    name: str
    description: str | None = None


class Plugin(Record):
    uuid: str
    name: str
    callable: bool  # True: use call. False: use start, stop and restart.


class InstalledPlugin(Record):
    plugin: str  # the plugin's ID
    status: str
    onboot: bool


class Action(StrEnum):
    """The writes, with IoTronic's names for them."""

    INJECT = "PluginInject"
    REMOVE = "PluginRemove"
    CALL = "PluginCall"
    START = "PluginStart"
    STOP = "PluginStop"
    RESTART = "PluginReboot"


@dataclass
class SendMark:
    """Tells a caller that cancels a write whether the write was already on its way."""

    sent: bool = False


class PluginState(StrEnum):
    ALIVE = "ALIVE"
    DEAD = "DEAD"


class PluginResult(Record):
    """A confirmed answer to a write."""

    board_id: str
    plugin: str
    action: Action
    text: str
    warning: bool = False  # IoTronic answered 200, but the board added a warning


class CallRecord(Record):
    """One entry of IoTronic's call history. PENDING proves neither success nor failure."""

    uuid: str
    destination_uuid: str
    action: str
    status: str
    created_at: datetime | None = None  # only present when one entry is read
    updated_at: datetime | None = None


class CallResult(Record):
    board_uuid: str
    result: str
    message: str | None = None
