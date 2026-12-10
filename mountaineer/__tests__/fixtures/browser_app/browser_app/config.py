from mountaineer.config import ConfigBase


class AppConfig(ConfigBase):
    # The app is imported from a temporary folder rather than installed, so
    # it points AppController at its views directly (see app.py).
    PACKAGE: str | None = None
