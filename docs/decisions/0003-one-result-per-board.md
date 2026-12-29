# 3. A fleet call gives one result per board

IoTronic has no plugin call for a whole fleet, so we call each board and own the partial failures.
Every requested board gets exactly one result:

| Result | Meaning |
| --- | --- |
| succeeded | The board confirmed it, directly or later in the call history |
| failed | The board or IoTronic refused or reported an error |
| offline | IoTronic knew that the board was offline, and sent nothing |
| unknown | Sent but not confirmed. It may have run, or may still run |
| not_attempted | Surely nothing was sent, for example because time ran out first |

One board's error never stops the others. When time runs out, the client's `SendMark` tells apart
what was already on its way (unknown) and what was not (not_attempted). In doubt it says unknown.

After a run, we read IoTronic's call history for the unknown boards. We note the newest entry before
the run, and look only at entries after it, so clocks don't matter. Exactly one entry for the board
and action with a final result counts as proof. Anything else stays unknown. The history names
neither the plugin nor the caller, so this assumes that no other program does the same action on
the same board at that moment. The plugin's present state is shown only as a hint, because the
plugin may have run before too.

Code builds the summary text, so a language model can't hide a failed board.
