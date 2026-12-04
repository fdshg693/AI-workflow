"""Relay Claude's HTTP requests over stdio without giving Docker network access."""

from contextlib import suppress
from http.client import HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import BinaryIO

from .protocol import CHUNK, MAX_REQUEST, decode, encode, receive, send

API_HOST = "api.anthropic.com"
API_PATHS = {"/v1/messages", "/v1/messages/count_tokens"}
REQUEST_HEADERS = ("content-type", "anthropic-version", "anthropic-beta")
RESPONSE_HEADERS = ("content-type", "retry-after", "request-id")


def allowed_path(path: str) -> bool:
    route, _, query = path.partition("?")
    return route in API_PATHS and query in {"", "beta=true"}


def forward(message: dict, stream: BinaryIO, key: str) -> None:
    path = message["path"]
    data = decode(message["body"])
    if not allowed_path(path) or len(data) > MAX_REQUEST:
        raise ValueError("Unexpected Anthropic API request")
    headers = {
        name: message["headers"][name] for name in REQUEST_HEADERS if name in message["headers"]
    }
    headers["x-api-key"] = key
    connection = HTTPSConnection(API_HOST, timeout=30)
    started = False
    try:
        connection.request("POST", path, body=data, headers=headers)
        response = connection.getresponse()
        send(
            stream,
            {
                "status": response.status,
                "headers": {
                    name: response.getheader(name)
                    for name in RESPONSE_HEADERS
                    if response.getheader(name) is not None
                },
            },
        )
        started = True
        while chunk := response.read1(CHUNK):
            send(stream, {"chunk": encode(chunk)})
        send(stream, {"end": True})
    except (HTTPException, OSError):
        if not started:
            send(stream, {"status": 502, "headers": {"content-type": "application/json"}})
            send(stream, {"chunk": encode(b'{"error":{"message":"Anthropic API relay failed"}}')})
            send(stream, {"end": True})
        else:
            send(stream, {"abort": True})
    finally:
        connection.close()


def local_server(requests: BinaryIO, responses: BinaryIO) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *_args) -> None:
            pass

        def do_POST(self) -> None:
            if not allowed_path(self.path):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", ""))
                if not 0 < size <= MAX_REQUEST:
                    raise ValueError
            except ValueError:
                self.send_error(413)
                return
            body = self.rfile.read(size)
            send(
                requests,
                {
                    "type": "api",
                    "path": self.path,
                    "headers": {
                        name: self.headers[name] for name in REQUEST_HEADERS if name in self.headers
                    },
                    "body": encode(body),
                },
            )
            response = receive(responses)
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(response["status"])
                for name, value in response["headers"].items():
                    self.send_header(name, value)
                self.end_headers()
            while "chunk" in (frame := receive(responses)):
                with suppress(BrokenPipeError, ConnectionResetError):
                    self.wfile.write(decode(frame["chunk"]))
                    self.wfile.flush()
            if frame.get("abort"):
                self.close_connection = True

    return HTTPServer(("127.0.0.1", 0), Handler)
