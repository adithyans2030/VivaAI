"""VivaIQ Structured Logging Configuration."""

import logging
import sys


class StructuredFormatter(logging.Formatter):
    """Custom logging formatter outputting clean, readable log messages."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = self.formatTime(record, "%Y-%m-%d %H:%M:%S")
        request_id = getattr(record, "request_id", "-")
        return f"[{timestamp}] [{record.levelname:<7}] [{record.name}] [req:{request_id}] {record.getMessage()}"


def _ignore_windows_connection_reset(record: logging.LogRecord) -> bool:
    """Drop asyncio's "Exception in callback _ProactorBasePipeTransport._call_connection_lost" errors.

    On Windows these appear whenever a browser or client drops a connection abruptly (tab closed,
    WebSocket cut, page reload). The connection is already gone; nothing failed in VivaIQ.
    """
    exc = record.exc_info[1] if record.exc_info else None
    if (
        isinstance(exc, (ConnectionResetError, ConnectionAbortedError))
        and "_call_connection_lost" in record.getMessage()
    ):
        return False
    return True


def setup_logging(debug: bool = True) -> logging.Logger:
    """Configure root logger for the application."""
    log_level = logging.DEBUG if debug else logging.INFO

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredFormatter())

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    # Clear existing handlers to prevent duplicate output
    root_logger.handlers = [handler]

    # Suppress overly chatty external libraries. DEBUG=true is for VivaIQ's own messages; these log
    # every HTTP header (model downloads, update checks) or every audio segment at DEBUG.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("aiosqlite").setLevel(logging.WARNING)
    logging.getLogger("alembic").setLevel(logging.WARNING)  # logs every plugin it loads at INFO
    for chatty in ("httpcore", "httpcore2", "httpx", "httpx2", "huggingface_hub", "urllib3", "chromadb"):
        logging.getLogger(chatty).setLevel(logging.WARNING)
    logging.getLogger("faster_whisper").setLevel(logging.INFO if debug else logging.WARNING)
    logging.getLogger("asyncio").addFilter(_ignore_windows_connection_reset)

    logger = logging.getLogger("vivaiq")
    logger.setLevel(log_level)
    return logger


logger = logging.getLogger("vivaiq")
