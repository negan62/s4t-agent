# 5. The agent is `user_iot`, not admin

The agent logs in as `s4t-agent`, a separate Keystone user with only the role `user_iot`. It can use
plugins on boards that it owns. It can't create boards or ping them, and IoTronic refuses its plugin
calls to boards of other users. The setup gives it `admin_iot_project` for a moment to register the
lab's boards, and takes it away again.

So there are two independent limits. Our policy decides what the agent may ask for, and Keystone and
IoTronic decide what is possible. If our policy has a mistake, the damage stays within the agent's own
boards.
