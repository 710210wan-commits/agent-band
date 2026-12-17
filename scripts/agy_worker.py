"""Wait for the parent to install the Windows Job before spawning agy."""
import json
import os
import subprocess
import sys


def default_model(lines, wire):
    """Query an empty ACP session without starting a turn or approving requests."""
    requests = [("initialize", dict(protocolVersion=1, clientCapabilities={})),
                ("session/new", dict(cwd=os.getcwd(), mcpServers=[]))]
    for seq, (method, params) in enumerate(requests, 1):
        print(json.dumps(dict(jsonrpc="2.0", id=seq, method=method, params=params)), file=wire, flush=True)
        for line in lines:
            msg = json.loads(line)
            if "method" in msg and "id" not in msg:
                continue  # notification only
            if msg.get("id") != seq or "method" in msg or "error" in msg:
                raise ValueError("unexpected ACP response")
            result = msg["result"]
            if seq == 2:
                return result["models"]["currentModelId"]
            if result.get("protocolVersion") != 1:
                raise ValueError("unsupported ACP protocol")
            break
        else:
            raise ValueError("missing ACP response")


if __name__ == "__main__":
    if sys.stdin.buffer.read(1) != b"1":
        sys.exit(3)
    if sys.argv[2:] == ["acp"]:
        with subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              encoding="utf8") as agent:
            try:
                print(default_model(agent.stdout, agent.stdin))
            finally:
                agent.kill()
        sys.exit(0)
    sys.exit(subprocess.run(sys.argv[1:], input=sys.stdin.buffer.read()).returncode)
