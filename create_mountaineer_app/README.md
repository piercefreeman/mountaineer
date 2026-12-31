![Mountaineer Header](https://raw.githubusercontent.com/piercefreeman/mountaineer/main/media/header.png)

# Project Template

CLI to setup a basic scaffolding for mountaineer. This provides a simple base project that can be generated via UV.

```bash
uv run create-mountaineer-app
```

The generator asks independently whether to set up Kamal deployment and GitHub Actions CI.
Both default to yes. Kamal adds a local `kamal-py` deployment script, server configuration,
and a secrets example. GitHub Actions runs Ruff, ty, the frontend build, database setup,
and pytest. The generated README covers the options you selected.

## Installing UV

UV is a fast Python package installer and resolver, written in Rust. Follow their [install guide](https://github.com/astral-sh/uv#installation) to get started.

## Development

If you're making frequent changes in development, you can create a fresh project directory:

```bash
rm -rf test-project && uv run create-mountaineer-app --output-path test-project --mountaineer-dev-path ../
```

For local development on the CLI itself, install in editable mode:

```bash
uv pip install -e .
```
