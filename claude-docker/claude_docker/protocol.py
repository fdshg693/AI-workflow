"""Bounded messages on Docker's attached stdin/stdout."""

import base64
import json
from typing import BinaryIO

MAX_PATCH = 8 * 1024 * 1024
MAX_REQUEST = 16 * 1024 * 1024
MAX_ARCHIVE = 192 * 1024 * 1024
MAX_FRAME = 24 * 1024 * 1024
CHUNK = 64 * 1024


def send(stream: BinaryIO, message: dict) -> None:
    stream.write(json.dumps(message, ensure_ascii=True).encode("ascii") + b"\n")
    stream.flush()


def receive(stream: BinaryIO) -> dict:
    line = stream.readline(MAX_FRAME + 1)
    if not line:
        raise EOFError("Docker protocol stream closed")
    if len(line) > MAX_FRAME or not line.endswith(b"\n"):
        raise ValueError("Invalid Docker protocol frame size")
    message = json.loads(line)
    if not isinstance(message, dict):
        raise ValueError("Invalid Docker protocol message")
    return message


def encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode(value: str) -> bytes:
    return base64.b64decode(value, validate=True)
