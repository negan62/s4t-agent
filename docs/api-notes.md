# How the IoTronic API behaves

Observed on 23 December 2026 on this lab (IoTronic 0.4.18.dev1, Lightning-rod 0.4.17). The calls
were made as `s4t-agent` with only the role `user_iot`, unless noted. Times are from single runs.

## Calls

| What | Request | Good answer |
| --- | --- | --- |
| List boards | `GET /v1/boards` | 200, only boards in the caller's project |
| Boards of a fleet | `GET /v1/fleets/{fleet}/boards` | 200 |
| Inject a plugin | `PUT /v1/boards/{board}/plugins` with `{"plugin": "echo", "onboot": false}` | 200, `PluginInject result: INJECTED` |
| Act on a plugin | `POST /v1/boards/{board}/plugins/{plugin}` with `{"action": "PluginCall", "parameters": {...}}` | 200, the plugin's text |
| Call history | `GET /v1/requests`, then `GET /v1/requests/{id}/results` | 200 |

Actions: `PluginCall` for plugins that return a result. `PluginStart` (`STARTED`), `PluginStatus`
(`ALIVE` or `DEAD`), `PluginStop` (`STOPPED`) and `PluginReboot` (`REBOOTED`) for running ones.
There is no fleet-wide plugin call.

## Failures

| Situation | Answer |
| --- | --- |
| Board known to be offline | 400, `Board ... is not connected.` |
| Unknown board or plugin | 404 |
| Missing parameter or unknown action | 400 |
| Bad token | 401 |
| Creating a board as `user_iot` | 403 |
| Board action such as `DevicePing`, not as admin | 403 |
| Starting a plugin that already runs | 500, `Error in the execution of PluginStart on ...: ALREADY STARTED!` |
| Stopping a plugin that doesn't run | 200, with the text `PluginStop - WARNING ... is not running!` |
| Plugin call on a board owned by someone else | 500, `catching classes that do not inherit from BaseException is not allowed` |
| Board stopped during a call | 500, the same text |
| Board frozen during a call | 500, the same text, after 20 s |
| Rebooting a plugin of the `PluginCall` kind | 500, the same text |
| Conductor not ready, or agent gone | 500, `Timed out waiting for a reply ...`, after 60 s |

## What this means for the client

- **A 500 does not mean that nothing happened.** The same text covers "not allowed" and "the board
  died halfway". Only `Error in the execution of` is a confirmed failure from the board. Treat every
  other 500 on a write as unknown.
- **Check ownership first**, because a missing permission can look like an unknown result.
- **A 200 can carry a warning.** Read the text too.
- **"online" can be wrong.** A frozen board still showed as online for about 20 s. After a restart of
  the cloud side, the stored status can be older than the restart.
- **After a client timeout, look at the call history.** A call that the client gave up on after 3 s
  was `PENDING` at first, and `COMPLETED` with result `SUCCESS` when the board finished.
- **`PENDING` is not an answer.** The history still showed it after a board had died mid-call.
  It never proves success or failure.
- **The answer to a call has no request ID, and requests carry no time.** Read the list before and
  after a call to find the new entry.
