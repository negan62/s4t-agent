# How the IoTronic API behaves

Observed on 23 and 27 December 2026 on this lab (IoTronic 0.4.18.dev1, Lightning-rod 0.4.17). The calls
were made as `s4t-agent` with only the role `user_iot`, unless noted. Times are from a few runs.

The exact answers are in `tests/fixtures/iotronic`, one file per case. To record them again, run
`uv run python deploy/record_api.py`. IDs, times and addresses in the files are replaced.

## Calls

| What | Request | Good answer |
| --- | --- | --- |
| List boards | `GET /v1/boards` | 200, only boards in the caller's project |
| One board | `GET /v1/boards/{board}` | 200, also for a board of someone else. `owner` is the user ID that Keystone returns at login |
| Boards of a fleet | `GET /v1/fleets/{fleet ID}/boards` | 200. **With the fleet name: 200 and an empty list** |
| Inject a plugin | `PUT /v1/boards/{board}/plugins` with `{"plugin": "echo", "onboot": false}` | 200, `PluginInject result: INJECTED`, or `UPDATED` if it was already there |
| Remove a plugin | `DELETE /v1/boards/{board}/plugins/{plugin}` | 204, also while it runs |
| Act on a plugin | `POST /v1/boards/{board}/plugins/{plugin}` with `{"action": "PluginCall", "parameters": {...}}` | 200, the plugin's text |
| Call history | `GET /v1/requests`, then `GET /v1/requests/{id}` and `GET /v1/requests/{id}/results` | 200 |

Actions: `PluginCall` for plugins that return a result. `PluginStart` (`STARTED`), `PluginStatus`
(`ALIVE` or `DEAD`), `PluginStop` (`STOPPED`) and `PluginReboot` (`REBOOTED`) for running ones.
There is no fleet-wide plugin call.

Lists take `limit` and `marker` (the last ID of the page before), and a full page has a `next` link.
**For the boards of a fleet that link is wrong:** it points to `/v1/boards`, so it would continue with
the boards of all fleets. Keep the path and send only the `marker`.

## Failures

| Situation | Answer |
| --- | --- |
| Board known to be offline | 400, `Board ... is not connected.` |
| Unknown board or plugin, or removing a plugin that is not on the board | 404 |
| Missing parameter or unknown action | 400 |
| Bad token | 401 |
| Creating a board as `user_iot` | 403 |
| Board action such as `DevicePing`, not as admin | 403 |
| Calling a plugin that is not on the board | 500, `Error in the execution of PluginCall on ...` |
| Starting a plugin that already runs | 500, `Error in the execution of PluginStart on ...: ALREADY STARTED!` |
| Stopping a plugin that doesn't run | 200, with the text `PluginStop - WARNING ... is not running!` |
| Plugin call on a board owned by someone else | 500, `catching classes that do not inherit from BaseException is not allowed` |
| Board stopped during a call | 500, the same text |
| Board frozen during a call | 500, the same text, after 15 to 52 s |
| Rebooting a plugin of the `PluginCall` kind | 500, the same text |
| Conductor not ready, or agent gone | 500, `Timed out waiting for a reply ...`, after 60 s |

## What this means for the client

- **A 500 does not mean that nothing happened.** The same text covers "not allowed" and "the board
  died halfway". Only `Error in the execution of` is a confirmed failure from the board. Treat every
  other 500 on a write as unknown.
- **Never repeat a failed write blindly.** A frozen board ran the call as soon as it woke up, although
  the API had already answered 500. The history still said `PENDING`.
- **Check ownership first**, because a missing permission can look like an unknown result.
- **A 200 can carry a warning.** Read the text too.
- **"online" can be wrong.** A frozen board still showed as online for 16 to 50 s. After a restart of
  the cloud side, the stored status can be older than the restart.
- **After a client timeout, look at the call history.** A call that the client gave up on after 2 s
  was `PENDING` at first, and `COMPLETED` with result `SUCCESS` when the board finished.
- **`PENDING` is not an answer.** The history still showed it after a board had died mid-call.
  It never proves success or failure.
- **The answer to a call has no request ID.** Read the history before and after a call to find the new
  entry: `GET /v1/requests?marker={newest ID before}` lists only what came later. The list shows no
  times, but `GET /v1/requests/{id}` has `created_at` and `updated_at`.
