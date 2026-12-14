"""CLI entrypoint for github-custom-mcp."""

from collections.abc import Sequence

import uvicorn

from .config import ServerConfig


def main(argv: Sequence[str] | None = None) -> None:
    config = ServerConfig.from_env_and_args(argv=argv)
    from .server import create_app

    app = create_app(config)
    uvicorn.run(app, host=config.host, port=config.port, access_log=False)


if __name__ == "__main__":  # pragma: no cover
    main()
