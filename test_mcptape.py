import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from mcptape import Tape, replay

HERE = Path(__file__).parent
TOY = [sys.executable, str(HERE / "toy_server.py")]
MCPTAPE = [sys.executable, str(HERE / "mcptape.py")]


def request(id_, method, **params):
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params}


def roll(id_, sides=6, **meta):
    return request(id_, "tools/call", name="roll", arguments={"sides": sides}, **({"_meta": meta} if meta else {}))  # fmt: skip


def talk(command, messages):
    text = "".join(json.dumps(m) + "\n" for m in messages)
    done = subprocess.run(
        command, input=text, capture_output=True, text=True, timeout=30, check=False
    )
    return done, [json.loads(line) for line in done.stdout.splitlines()]


SESSION = [
    request(
        0, "initialize", protocolVersion="2025-11-25", clientInfo={"name": "a", "version": "1"}
    ),
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    request(1, "tools/list"),
    roll(2),
    roll(3, progressToken="p"),
    roll(4, sides=20),
]


@pytest.fixture
def tape(tmp_path):
    path = tmp_path / "tape.jsonl"
    done, answers = talk([*MCPTAPE, "record", str(path), "--", *TOY], SESSION)
    assert done.returncode == 0
    return path, answers


def test_a_replay_gives_the_recorded_answers(tape):
    path, recorded = tape
    done, replayed = talk([*MCPTAPE, "replay", str(path)], SESSION)
    assert done.returncode == 0 and replayed == recorded
    assert "5 of 5 recorded requests" in done.stderr


def test_other_ids_tokens_versions_and_order(tape):
    path, recorded = tape
    text = {m["id"]: m for m in recorded if "id" in m}
    session = [
        request("x", "initialize", protocolVersion="2025-06-18", clientInfo={"name": "b", "version": "9"}),
        roll("y", sides=20),
        roll("z"),
        roll("w", progressToken=77),
    ]  # fmt: skip
    done, replayed = talk([*MCPTAPE, "replay", str(path)], session)
    assert done.returncode == 0
    assert [m.get("id") for m in replayed] == ["x", "y", "z", None, "w"]
    assert replayed[1]["result"] == text[4]["result"]
    assert replayed[2]["result"] == text[2]["result"]  # the first of two equal calls
    assert replayed[3]["params"]["progressToken"] == 77
    assert replayed[4]["result"] == text[3]["result"]


def test_a_request_that_was_never_recorded_fails_loudly(tape):
    path, _ = tape
    done, (answer,) = talk([*MCPTAPE, "replay", str(path)], [roll(9, sides=100)])
    assert done.returncode == 1
    assert "not on the tape" in answer["error"]["message"] and "100" in done.stderr
    done, (answer,) = talk([*MCPTAPE, "replay", str(path)], [request(1, "ping")])
    assert done.returncode == 0 and answer["result"] == {}


def test_a_tape_is_never_overwritten(tape):
    path, _ = tape
    before = path.read_bytes()
    done, _ = talk([*MCPTAPE, "record", str(path), "--", *TOY], SESSION)
    assert done.returncode == 2 and path.read_bytes() == before


def test_the_servers_exit_code_and_missing_servers(tmp_path):
    command = [sys.executable, "-c", "raise SystemExit(3)"]
    assert talk([*MCPTAPE, "record", str(tmp_path / "a"), "--", *command], [])[0].returncode == 3
    assert talk([*MCPTAPE, "record", str(tmp_path / "b"), "--", "/no/such"], [])[0].returncode == 2
    assert talk([*MCPTAPE, "replay", str(tmp_path / "none")], [])[0].returncode == 2


def line(sender, message):
    return json.dumps({"from": sender, "message": message})


def test_answers_that_arrived_out_of_order_stay_with_their_requests():
    tape = Tape(
        [
            line("client", roll(1, sides=4)),
            line("client", roll(2, sides=8)),
            line("server", {"jsonrpc": "2.0", "id": 2, "result": "eight"}),
            line("server", {"jsonrpc": "2.0", "id": 1, "result": "four"}),
        ]
    )
    assert tape.answer(roll("a", sides=4)) == [{"jsonrpc": "2.0", "id": "a", "result": "four"}]
    assert tape.answer(roll("b", sides=8)) == [{"jsonrpc": "2.0", "id": "b", "result": "eight"}]


def test_subscriptions_follow_the_new_id():
    key = "io.modelcontextprotocol/subscriptionId"
    event = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed", "params": {"_meta": {key: 1}}}  # fmt: skip
    tape = Tape([line("client", request(1, "subscriptions/listen")), line("server", event)])
    (sent,) = tape.answer(request("new", "subscriptions/listen"))
    assert sent["params"]["_meta"][key] == "new"


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[]",
        line("server", {"jsonrpc": "2.0", "id": 5, "result": {}}),
        line("server", request(1, "sampling/createMessage")),
        line("client", [request(1, "ping")]),
    ],
)
def test_tapes_it_cannot_play_are_refused(bad):
    with pytest.raises(ValueError, match="line 1 of the tape"):
        Tape([bad])


def test_a_broken_line_from_the_client(tmp_path):
    path = tmp_path / "empty"
    path.write_text("")
    out = io.BytesIO()
    assert replay(str(path), io.BytesIO(b"oops\n5\n"), out) == 0
    assert all(json.loads(x)["error"]["code"] == -32700 for x in out.getvalue().splitlines())


def test_with_the_official_sdk(tmp_path):
    """The client of the official Python SDK, against a recording and then its replay."""
    pytest.importorskip("mcp")
    import asyncio

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    path = str(tmp_path / "sdk.jsonl")

    async def session(args):
        server = StdioServerParameters(
            command=sys.executable, args=[str(HERE / "mcptape.py"), *args]
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = await client.list_tools()
            rolled = [await client.call_tool("roll", {"sides": 6}) for _ in range(3)]
            return [t.name for t in tools.tools], [r.content[0].text for r in rolled]

    recorded = asyncio.run(session(["record", path, "--", *TOY]))
    assert asyncio.run(session(["replay", path])) == recorded


def test_a_server_that_does_not_start_leaves_no_tape(tmp_path):
    path = tmp_path / "tape.jsonl"
    done, _ = talk([*MCPTAPE, "record", str(path), "--", "no-such-server"], [])
    assert done.returncode == 2
    assert not path.exists()
