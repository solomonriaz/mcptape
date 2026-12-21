"""What recording costs and what replaying saves. Writes results.json."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

CALLS, DELAY = 200, 0.02
TOY = [sys.executable, "toy_server.py"]
TAPE = [sys.executable, "mcptape.py"]


def session(command, calls=CALLS):
    """Milliseconds per call, one after the other, and the answers."""
    server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)  # fmt: skip
    times, answers = [], []
    for i in range(calls):
        call = {"name": "roll", "arguments": {"sides": i + 2}}
        message = {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": call}
        begin = time.perf_counter()
        print(json.dumps(message), file=server.stdin, flush=True)
        answers.append(json.loads(server.stdout.readline())["result"])
        times.append(1000 * (time.perf_counter() - begin))
    server.stdin.close()
    server.wait()
    return round(median(times), 3), answers


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        fast, slow = str(Path(folder, "fast")), str(Path(folder, "slow"))
        session(TOY)  # warm up
        direct, _ = session(TOY)
        recording, _ = session([*TAPE, "record", fast, "--", *TOY])
        slow_direct, _ = session([*TOY, str(DELAY)])
        _, original = session([*TAPE, "record", slow, "--", *TOY, str(DELAY)])
        replays = [session([*TAPE, "replay", slow]) for _ in range(20)]
        results = {
            "calls": CALLS,
            "ms_per_call_direct": direct,
            "ms_per_call_recording": recording,
            "ms_per_call_slow_server": slow_direct,
            "ms_per_call_replay": median(t for t, _ in replays),
            "replays_identical": sum(answers == original for _, answers in replays),
            "replays": len(replays),
            "live_runs_identical": sum(session(TOY)[1] == original for _ in range(20)),
        }
    print(json.dumps(results, indent=2))
    with open("results.json", "w") as file:
        json.dump(results, file, indent=2)
