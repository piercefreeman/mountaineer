{% if use_github_actions %}
from mountaineer.config import get_config

from {{ project_name }}.config import AppConfig


def test_registered_config():
    config = get_config()
    assert isinstance(config, AppConfig)
    assert config.PACKAGE == "{{ project_name }}"
{% endif %}
