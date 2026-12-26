"""TidalWorks の Gmail（Mac に設定済みの gmail-tidalworks MCP）を、設定どおりの起動方法で呼び出す。
使い方: python3 20261224_tidal_gmail.py list
        python3 20261224_tidal_gmail.py call <tool名> '<引数JSON>'
"""
import json, os, subprocess, sys, select, time

CMD = ["/opt/homebrew/bin/uvx", "workspace-mcp", "--single-user", "--permissions", "gmail:drafts"]
ENV = dict(os.environ,
           GOOGLE_CLIENT_SECRET_PATH="/Users/omi_mmm4/Documents/tidalworks-oauth.json",
           WORKSPACE_MCP_CREDENTIALS_DIR=os.path.expanduser("~/.google_workspace_mcp/credentials-gmail-tidalworks"))


def main():
    p = subprocess.Popen(CMD, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV, text=True)
    n = [0]

    def send(method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            n[0] += 1
            msg["id"] = n[0]
        p.stdin.write(json.dumps(msg) + "\n"); p.stdin.flush()
        if notify:
            return None
        end = time.time() + 120
        while time.time() < end:
            r, _, _ = select.select([p.stdout], [], [], 1)
            if not r:
                continue
            line = p.stdout.readline()
            if not line:
                break
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("id") == n[0]:
                return d
        raise SystemExit("応答なし")

    send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "zekkei", "version": "1"}})
    send("notifications/initialized", notify=True)
    if sys.argv[1] == "list":
        only = sys.argv[2] if len(sys.argv) > 2 else None
        for t in send("tools/list")["result"]["tools"]:
            if only and t["name"] != only:
                continue
            print(t["name"], "|", json.dumps(t.get("inputSchema", {}).get("properties", {}), ensure_ascii=False)[:300] if len(sys.argv) < 3 else json.dumps(t.get("inputSchema", {}).get("properties", {}), ensure_ascii=False))
    else:
        r = send("tools/call", {"name": sys.argv[2], "arguments": json.loads(open(sys.argv[3][1:], encoding="utf-8").read() if sys.argv[3].startswith("@") else sys.argv[3])})
        for c in r.get("result", {}).get("content", []):
            print(c.get("text", ""))
        if "error" in r:
            print(r["error"])
    p.terminate()


main()
