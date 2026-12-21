# mcptape

[![tests](https://github.com/solomonriaz/mcptape/actions/workflows/tests.yml/badge.svg)](https://github.com/solomonriaz/mcptape/actions/workflows/tests.yml)

Records a session with an MCP server and plays it back without the server. Tests
get the same answers every time, with no network, no API keys and no waiting.

```bash
mcptape record session.jsonl -- python my_server.py   # use this in place of the server
mcptape replay session.jsonl                          # and this in your tests
```

Both commands speak MCP over stdin and stdout, so a client can start them like any
other server. In a client's configuration:

```json
{ "command": "mcptape", "args": ["replay", "session.jsonl"] }
```

## Inspired by Anthropic

Anthropic published the
[Model Context Protocol](https://www.anthropic.com/news/model-context-protocol)
in 2024 as an open standard, so any AI application can use any tool. Because the
protocol is open and simple, one small program can stand in for any server. I
wanted that for testing.

This is an independent project. It is not affiliated with Anthropic.

## How it works

A tape is a text file with one message per line, so you can read it, edit it and
see changes in a pull request.

```json
{"from": "client", "message": {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "roll", "arguments": {"sides": 6}}}}
{"from": "server", "message": {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "5"}]}}}
```

On replay, a request matches a recorded one when the method and the parameters are
the same. Ids, progress tokens and metadata may differ, and the answers are changed
to fit. Equal requests get their answers in the order they were recorded.

A request that is not on the tape gets an error that says so, and mcptape exits
with 1. A test should not pass by accident.

## Results

From `results.json`, written by `python benchmark.py`, with a small server that rolls
dice.

| 200 calls, one after the other | Milliseconds per call (median) |
|---|---:|
| fast server, direct | 0.02 |
| fast server, while recording | 0.10 |
| server that needs 20 ms per call | 27 |
| replay of that server | 0.06 |

All 20 replays gave the recorded answers. None of 20 live runs did, because dice are dice.

The tests also run the client of the official Python SDK against a recording and
then against its replay.

## Before you commit a tape

A tape holds everything the client and the server said. If a tool returned a
password or a customer's name, it is in the file. Look through it first.

## Limitations

- Only the stdio transport, not HTTP.
- No requests from the server to the client, such as sampling. The 2026-07-28
  version of the protocol no longer has them. Older ones do, and tapes that contain
  them are refused.
- The recorded answer to `initialize` is used whatever version the client asks for.
- Answers come at once and in one block. Bugs that depend on timing will not
  show up in a replay.

## Run the tests

```bash
pip install -e ".[dev]"
pytest -q
python benchmark.py
```

## License

MIT, for the code in this repository.
