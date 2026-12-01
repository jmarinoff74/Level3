"""Local Uvicorn launcher with a Windows-compatible psycopg event loop."""

from __future__ import annotations

import asyncio
import logging
import os
import sys


def _configure_event_loop_policy() -> None:
    """Select psycopg's supported loop before Uvicorn bootstraps a worker."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def _configure_logging() -> None:
    """Uvicorn's own logging config (``uvicorn.config.LOGGING_CONFIG``) only
    sets up the ``uvicorn``/``uvicorn.error``/``uvicorn.access`` loggers — it
    never touches the root logger's level or attaches a handler to it. With no
    handler anywhere in the hierarchy, Python's logging module still prints
    WARNING+ via its "handler of last resort", which is why ``LOGGER.warning``/
    ``LOGGER.exception`` calls elsewhere in this app were visible — but
    ``LOGGER.info(...)`` calls (e.g. bridge/claude_runtime's per-turn and
    per-tool-call timing) were silently dropped. Root stays at its default
    WARNING (so third-party dependency loggers don't get noisy); only this
    app's own logger namespace is bumped to INFO."""
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("central_reporting_agent").setLevel(logging.INFO)


# Windows multiprocessing imports this module in child workers without calling
# main(), so configuration must happen at import time as well as the launcher.
_configure_event_loop_policy()


def main() -> None:
    # Uvicorn creates its event loop before importing the ASGI app. Configure
    # this before Uvicorn starts so psycopg's async pool never sees Proactor.
    _configure_event_loop_policy()
    _configure_logging()
    import uvicorn

    app = "central_reporting_agent.main:app"
    host = os.getenv("CHAT_HOST", "127.0.0.1")
    port = int(os.getenv("CHAT_PORT", "8000"))
    if sys.platform == "win32":
        # Uvicorn's normal server runner creates its own default loop. Build
        # the server directly so psycopg always receives a Selector loop.
        config = uvicorn.Config(app, host=host, port=port)
        server = uvicorn.Server(config)
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(server.serve())
        return

    # The activity SSE stream never closes on its own, so a graceful shutdown
    # waits on it forever: every hot reload wedged the server on "Waiting for
    # connections to close" and the port stayed occupied by an orphaned
    # worker. Bound the wait so a reload always completes.
    uvicorn.run(
        app,
        host=host,
        port=port,
        reload=True,
        timeout_graceful_shutdown=int(os.getenv("CHAT_GRACEFUL_SHUTDOWN_SECONDS", "3")),
    )


if __name__ == "__main__":
    main()
