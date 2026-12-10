# AppRC demo: a distributable application

A complete uv project that AppRC can package into a native setup executable.
Running `apprc-demo` with no arguments serves a greeting on
`http://127.0.0.1:8765`; users change the greeting and port through saved
settings.

| File | Purpose |
| --- | --- |
| [`pyproject.toml`](pyproject.toml) | Package metadata, the author-only `dev` group, and `[tool.apprc.distribution]`. |
| [`src/apprc_demo/config.py`](src/apprc_demo/config.py) | The `AppRC` declaration and its typed settings. |
| [`src/apprc_demo/cli.py`](src/apprc_demo/cli.py) | Typer commands; a bare command runs `serve`. |
| [`src/apprc_demo_distr/commands.py`](src/apprc_demo_distr/commands.py) | The distribution backend behind `dist build` and `dist check`. |
| [`.gitignore`](.gitignore) | Keeps `dist/` and `.cache/` out of the committed snapshot. |

Follow [Build a Linux setup executable](../../docs/How-To-User-Guides.md#build-a-linux-setup-executable)
to build and install it. Copy this directory into its own Git repository first:
a build snapshots one committed tree with its `uv.lock`, and this directory has
no lockfile of its own.
