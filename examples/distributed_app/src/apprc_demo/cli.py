"""Command line for the distributable example: a bare command starts the server."""

from __future__ import annotations

import sys

import typer

import apprc as rc
from apprc_demo.config import MyRC, ServerSettings


def serve(ctx: typer.Context) -> None:
    """Serve the saved greeting on 127.0.0.1 until interrupted."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state = rc.cli.state_from(ctx, rc.cli.DefaultConfigCliState)
    assert state.resolved is not None
    settings = state.resolved.build(ServerSettings)
    body = (settings.greeting + "\n").encode("utf-8")

    class Greeting(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", settings.port), Greeting)
    typer.echo(f"Serving on http://127.0.0.1:{settings.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def build_app(args: list[str]) -> typer.Typer:
    """Return the example CLI with AppRC configuration and installation commands.

    :param args: Effective command tokens, including the default action.
    :return: Typer application.
    """
    app = typer.Typer(
        cls=rc.cli.AppRCRootGroup,
        help="Serve a greeting configured through AppRC.",
        pretty_exceptions_show_locals=False,
    )
    app.command("serve")(serve)
    rc.cli.mount_app_cli(
        app,
        MyRC,
        args_provider=lambda: args,
        installation_management=True,
    )
    return app


def main() -> None:
    """Run the CLI; a bare command starts the server."""
    args = sys.argv[1:] or ["serve"]
    build_app(args)(args=args)
