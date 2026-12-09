"""Validate a task-scoped MCP endpoint supplied to a native CLI process."""
import os
from urllib.parse import urlsplit


def kernel_endpoint():
    value = os.environ.get("NATSUM_KERNEL_MCP_URL")
    if not value:
        return None
    url = urlsplit(value)
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port
            or url.username or url.password or url.query or url.fragment or len(url.path) < 2):
        raise ValueError("Invalid local kernel MCP endpoint")
    return value
