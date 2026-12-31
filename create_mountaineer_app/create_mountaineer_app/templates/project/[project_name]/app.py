from mountaineer.app import AppController

from {{project_name}}.config import AppConfig
{% if create_stub_files %}
from {{project_name}}.controllers.detail import DetailController
from {{project_name}}.controllers.home import HomeController
{% endif %}

controller = AppController(config=AppConfig())
{% if create_stub_files %}

controller.register(HomeController())
controller.register(DetailController())
{% endif %}
{% if use_kamal %}


@controller.app.get("/up", include_in_schema=False)
async def healthcheck():
    return {"status": "ok"}
{% endif %}
