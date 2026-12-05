from mountaineer.app import AppController

{% if create_stub_files %}
from {{project_name}}.controllers.detail import DetailController
from {{project_name}}.controllers.home import HomeController
{% endif %}
from {{project_name}}.config import AppConfig

controller = AppController(config=AppConfig())  # type: ignore

{% if create_stub_files %}
controller.register(HomeController())
controller.register(DetailController())
{% endif %}
