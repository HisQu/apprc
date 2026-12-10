"""AppRC declaration and typed settings for the distributable example."""

import apprc as rc

MyRC = rc.AppRC(
    app_id="apprc-demo",
    display_name="AppRC Demo",
    command_name="apprc-demo",
    paths=rc.Paths(config=True),
    user_dotenv=rc.UserDotenv(),
    bootstrap_env_prefix="APPRC_DEMO",
)


@MyRC.config("server", prefix="APPRC_DEMO_", title="Server")
class ServerSettings(rc.Config):
    port: int = rc.field(
        "APPRC_DEMO_PORT",
        default=8765,
        title="Port",
        description="Local TCP port of the greeting server.",
        restart_required=True,
    )
    greeting: str = rc.field(
        "APPRC_DEMO_GREETING",
        default="Hello from AppRC",
        title="Greeting",
        description="Text returned by the greeting server.",
    )
