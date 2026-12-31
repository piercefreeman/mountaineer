{% if create_stub_files %}
from .detail import DetailController as DetailController
from .home import HomeController as HomeController
{% else %}
# Specify sub-controllers here
# Ex: from .home import HomeController
{% endif %}