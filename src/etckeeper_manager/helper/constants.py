"""Shared constants for the privileged helper."""

DEFAULT_HELPER_SOCKET = "/run/etckeeper-manager/helper.sock"
DEFAULT_HELPER_GROUP = "etckeeper-manager"
MAX_REQUEST_BYTES = 4 * 1024 * 1024
MAX_CONCURRENT_CLIENTS = 32
REQUEST_TIMEOUT_SECONDS = 30.0
