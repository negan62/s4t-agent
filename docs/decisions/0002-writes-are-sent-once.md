# 2. Writes are sent once, and doubt is reported

A write is any call that can change a board: inject, remove, call, start, stop and restart. The
client sends it at most once. IoTronic gives a call no ID that we could use to detect a repeat, and
a frozen board ran a call after the API had already answered 500 (see `docs/api-notes.md`). So a
retry could run the operation twice.

Every error type says what is known. Only `OutcomeUnknown` leaves open whether the write ran:

- No connection: `ServiceUnavailable`. Nothing was sent.
- 400, 401, 403 or 404: IoTronic refused before it contacted the board.
- 500 with `Error in the execution of`: `BoardExecutionError`. The board confirmed the failure.
- Timeout, lost connection, any other answer: `OutcomeUnknown`.

IoTronic answers an unclear 500 for a board of someone else. So the client reads the board's owner
before each write, which costs one extra read. The server still makes the final decision.

Reads change nothing, so they are repeated up to three times with growing waits. Asking a board for a
plugin's status is a read, but it is tried once, because it can take two minutes.
