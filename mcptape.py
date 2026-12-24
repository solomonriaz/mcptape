"""Record a session with an MCP server, and play it back later without the server.

    mcptape record session.jsonl -- python my_server.py
    mcptape replay session.jsonl

Both commands speak MCP over stdin and stdout, so a client can start either one in place of the
server. A tape is a text file with one message per line.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, BinaryIO

_SUBSCRIPTION = "io.modelcontextprotocol/subscriptionId"
Message = dict[str, Any]


def record(path: str, command: list[str], source: BinaryIO, sink: BinaryIO) -> int:
    """Starts the server and passes every line through unchanged, writing a copy to the tape."""
    lock = threading.Lock()
    with open(path, "x", encoding="utf-8") as tape:  # never overwrites a tape
        try:
            server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except OSError:
            tape.close()
            os.remove(path)  # an empty tape would be in the way of the next try
            raise
        assert server.stdin and server.stdout

        def note(sender: str, line: bytes) -> None:
            try:
                message = json.loads(line)
            except ValueError:
                if line.strip():
                    print(f"mcptape: the {sender} sent a line that is not JSON", file=sys.stderr)
                return
            with lock:
                tape.write(json.dumps({"from": sender, "message": message}) + "\n")
                tape.flush()  # a crash should not lose the interesting part

        def listen() -> None:
            try:
                for line in source:
                    note("client", line)
                    server.stdin.write(line)
                    server.stdin.flush()
                server.stdin.close()
            except (BrokenPipeError, ValueError):
                return  # the server has gone, and the loop below notices
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                server.terminate()

        threading.Thread(target=listen, daemon=True).start()
        try:
            for line in server.stdout:
                note("server", line)
                sink.write(line)
                sink.flush()
        except BrokenPipeError:
            server.terminate()  # the client has gone
        with lock:  # do not close the tape in the middle of a line
            return server.wait()


@dataclass
class Exchange:
    """A request on the tape and everything the server sent because of it."""

    request: Message
    replies: list[Message] = field(default_factory=list)
    used: bool = False

    @property
    def token(self) -> Any:
        return (self.request.get("params") or {}).get("_meta", {}).get("progressToken")


def _key(message: Message) -> str:
    """What makes two requests the same: the method and the parameters, without ids and
    metadata. Clients introduce themselves with a version, so introductions always match."""
    if message["method"] == "initialize":
        return "initialize"
    params = {k: v for k, v in (message.get("params") or {}).items() if k != "_meta"}
    return json.dumps([message["method"], params], sort_keys=True)


class Tape:
    def __init__(self, lines: Iterable[str]) -> None:
        self.exchanges: list[Exchange] = []
        self.greeting: list[Message] = []  # sent before the client said anything
        self.unknown: list[Message] = []  # requests that were not on the tape
        waiting: dict[Any, Exchange] = {}
        for number, line in enumerate(lines, 1):
            try:
                entry = json.loads(line)
                sender, message = entry["from"], entry["message"]
                if not isinstance(message, dict):
                    raise TypeError("batches are not supported")
                if sender == "client":
                    if "method" in message and "id" in message:
                        exchange = waiting[message["id"]] = Exchange(message)
                        self.exchanges.append(exchange)
                elif "method" not in message:
                    waiting.pop(message["id"]).replies.append(message)
                elif "id" in message:
                    raise ValueError("requests from the server to the client are not supported")
                else:
                    self._notification(message, waiting)
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"line {number} of the tape: {error}") from error

    def _notification(self, message: Message, waiting: dict[Any, Exchange]) -> None:
        params = message.get("params") or {}
        subscription = (params.get("_meta") or {}).get(_SUBSCRIPTION)
        owner = waiting.get(subscription) if subscription is not None else None
        if owner is None and "progressToken" in params:
            owner = next((e for e in waiting.values() if e.token == params["progressToken"]), None)
        if owner is None and self.exchanges:
            owner = self.exchanges[-1]
        (owner.replies if owner else self.greeting).append(message)

    def answer(self, request: Message) -> list[Message]:
        """The messages to send back, with ids and tokens changed to the ones in use now."""
        key = _key(request)
        match = next((e for e in self.exchanges if not e.used and _key(e.request) == key), None)
        if match is None:
            if request["method"] == "ping":  # clients send these when they like
                return [{"jsonrpc": "2.0", "id": request["id"], "result": {}}]
            self.unknown.append(request)
            error = {"code": -32000, "message": f"mcptape: not on the tape: {key}"}
            return [{"jsonrpc": "2.0", "id": request["id"], "error": error}]
        match.used = True
        token = (request.get("params") or {}).get("_meta", {}).get("progressToken")
        replies = []
        for reply in match.replies:
            reply = json.loads(json.dumps(reply))
            params = reply.get("params") or {}
            if "method" not in reply:
                reply["id"] = request["id"]
            elif "progressToken" in params and params["progressToken"] == match.token:
                if token is None:
                    continue  # nobody asked for progress this time
                params["progressToken"] = token
            if (params.get("_meta") or {}).get(_SUBSCRIPTION) == match.request["id"]:
                params["_meta"][_SUBSCRIPTION] = request["id"]
            replies.append(reply)
        return replies

    @property
    def unused(self) -> list[Exchange]:
        return [e for e in self.exchanges if not e.used]


def replay(path: str, source: BinaryIO, sink: BinaryIO) -> int:
    with open(path, encoding="utf-8") as file:
        tape = Tape(file)

    def send(messages: list[Message]) -> None:
        for message in messages:
            sink.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        sink.flush()

    send(tape.greeting)
    for line in source:
        try:
            message = json.loads(line)
            asked = "method" in message and "id" in message
        except (ValueError, TypeError):
            send([{"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "not JSON"}}])
            continue
        if asked:
            send(tape.answer(message))
    done = len(tape.exchanges) - len(tape.unused)
    print(f"mcptape: {done} of {len(tape.exchanges)} recorded requests were made", file=sys.stderr)
    for request in tape.unknown:
        print(f"mcptape: not on the tape: {_key(request)}", file=sys.stderr)
    return 1 if tape.unknown else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcptape", description=(__doc__ or "").split("\n")[0])
    commands = parser.add_subparsers(dest="action", required=True)
    recorder = commands.add_parser("record", help="run a server and record the session")
    recorder.add_argument("tape")
    recorder.add_argument(
        "command", nargs=argparse.REMAINDER, help="-- and how to start the server"
    )
    commands.add_parser("replay", help="answer from a tape").add_argument("tape")
    args = parser.parse_args(argv)
    try:
        if args.action == "replay":
            return replay(args.tape, sys.stdin.buffer, sys.stdout.buffer)
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("record needs -- and the command that starts the server")
        return record(args.tape, command, sys.stdin.buffer, sys.stdout.buffer)
    except (OSError, ValueError) as error:
        print(f"mcptape: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
