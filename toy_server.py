"""A small MCP server without dependencies, for the tests and the benchmark. Its answers change
every time, which is what makes a real server hard to test against."""

import json
import random
import sys
import time


def send(message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def main():
    delay = float(sys.argv[1]) if len(sys.argv) > 1 else 0
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message["method"], message.get("params") or {}
        if method == "initialize":
            result = {
                "protocolVersion": params["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "dice", "version": "1"},
            }
        elif method == "tools/list":
            schema = {"type": "object", "properties": {"sides": {"type": "integer"}}}
            result = {"tools": [{"name": "roll", "inputSchema": schema}]}
        elif method == "tools/call":
            time.sleep(delay)
            token = (params.get("_meta") or {}).get("progressToken")
            if token is not None:
                progress = {"progressToken": token, "progress": 1, "total": 2}
                send({"method": "notifications/progress", "params": progress})
            sides = params["arguments"].get("sides", 6)
            text = f"{random.randint(1, sides)} at {time.time_ns()}"
            result = {"content": [{"type": "text", "text": text}]}
        else:
            send({"id": message["id"], "error": {"code": -32601, "message": "unknown method"}})
            continue
        send({"id": message["id"], "result": result})


if __name__ == "__main__":
    main()
