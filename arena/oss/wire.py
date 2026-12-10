"""Framing for the private Docker attach stream (no sockets)."""
import struct

SIZE = struct.Struct('!I')
REQUEST_LIMIT = 256 * 1024
RESPONSE_LIMIT = 16 * 1024 * 1024
