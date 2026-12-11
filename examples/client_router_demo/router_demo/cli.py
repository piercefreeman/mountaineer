from click import command, option

from mountaineer.cli import handle_build, handle_runserver


@command()
@option("--host", default="127.0.0.1")
@option("--port", default=5010)
def runserver(host: str, port: int):
    handle_runserver(
        package="router_demo",
        webservice="router_demo.main:app",
        webcontroller="router_demo.app:controller",
        host=host,
        port=port,
    )


@command()
def build():
    handle_build(webcontroller="router_demo.app:controller")
