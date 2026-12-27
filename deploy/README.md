# Local Stack4Things lab

Runs Stack4Things and four virtual boards on one computer, with Docker.

```bash
uv run python deploy/stack.py up      # start everything and register the boards
uv run python deploy/stack.py test    # inject and call a plugin on every board
uv run python deploy/stack.py status  # list the boards
uv run python deploy/stack.py down    # stop, and keep the data
uv run python deploy/stack.py reset   # stop, and delete this lab's data
```

To record how the API answers, including failures, run `uv run python deploy/record_api.py`. It stops
and freezes boards for a moment, takes about a minute, and rewrites `tests/fixtures/iotronic`.

You need Docker running, about 10 GB of free disk space and at least 4 GB of memory for Docker.

- Dashboard: http://localhost:8000/horizon (admin / s4t)
- IoTronic API: http://localhost:8812
- Keystone: http://localhost:5000

This is for a private lab only. The passwords are public defaults, and the boards run as
privileged containers. Ports are open to this computer only.

The base is the [public deployment by MDSLab](https://github.com/MDSLab/Stack4Things_DockerCompose_deployment),
at a fixed commit. It has no licence file, so `stack.py` downloads it and does not copy it into
this repository. Our changes are in `compose.override.yml`.
