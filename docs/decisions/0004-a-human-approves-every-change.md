# 4. A human approves every change

A language model can misread a goal, or follow instructions hidden in a board name or in a plugin's
output. So it can only propose. The way of a change is:

1. A write tool stores a plan: the exact board IDs, plugin, action and parameters, who asked, and
   when it expires. Our rules in `policy.toml` are checked first. Anything not listed is refused.
2. A human sees the plan in a terminal and types `yes`. The approval belongs to the plan's
   fingerprint (SHA-256), not only to its ID. A changed plan has no approval.
3. The plan runs once. Changing its state in the database is one step, so only one of two programs
   can start it. All rules are checked again just before.

If a program stops while it runs a plan, the plan stays `running` and can never run again, because
its boards may already have been changed.

The approval is in `policy/approval.py`. Only the command line imports it, and a test checks that. No
tool can approve, and `s4t approve` refuses input that doesn't come from a terminal.

The audit log is written before a plan starts. If that fails, the plan doesn't run. Values whose name
sounds secret are hidden, but a secret inside a normal text can't be recognised.

What this doesn't protect against: someone who can already write files as the same user can change
the database, the policy and the log. The code inside a plugin can also change on the server between
the approval and the run. We only notice if the plugin was replaced by another one.
