"""What can go wrong with a call. The type says what is known about the board.

Only OutcomeUnknown leaves open whether a write ran. After every other error it surely did not
succeed.
"""


class IotronicError(Exception):
    """Base class. The message is safe to show: it never contains a token or password."""


class BoardOffline(IotronicError):
    """IoTronic knows that the board is not connected, and sent nothing to it."""


class NotAllowed(IotronicError):
    """The login failed, a role is missing, or the board belongs to someone else."""


class NotFound(IotronicError):
    """The board, fleet or plugin does not exist, or the plugin is not on the board."""


class InvalidRequest(IotronicError):
    """IoTronic refused the action or its parameters."""


class BoardExecutionError(IotronicError):
    """The board itself answered that the operation failed."""


class ServiceUnavailable(IotronicError):
    """No usable answer to a read, or no connection for a write. No write was sent."""


class OutcomeUnknown(IotronicError):
    """A write was sent, and nobody confirmed the result. It may have run, or may still run.

    Never repeat the write because of this error.
    """
