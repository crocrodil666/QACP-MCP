# Connecting an MCP client to QACP

Endpoint: `https://qacp-mcp.onrender.com/mcp` (Streamable HTTP, protocol 2025-06-18)
Health: `https://qacp-mcp.onrender.com/healthz`

QACP follows the QAC Lab bridge contract: one JSON-RPC 2.0 request per POST,
JSON response, and every `tools/call` result is
`{"content":[{"type":"text","text":"<JSON>"}]}`. Parse `content[0].text`; the
same object is also returned in `structuredContent`.

## 1. Initialize

PowerShell:

```powershell
$base = 'https://qacp-mcp.onrender.com'
$init = @{jsonrpc='2.0';id=1;method='initialize';params=@{
  protocolVersion='2025-06-18';capabilities=@{};clientInfo=@{name='my-client';version='1.0'}}}
$init | ConvertTo-Json -Depth 6 | ForEach-Object {
  Invoke-RestMethod "$base/mcp" -Method Post -ContentType 'application/json' -Body $_
}
```

curl:

```bash
curl -s https://qacp-mcp.onrender.com/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
```

## 2. List tools

```bash
curl -s https://qacp-mcp.onrender.com/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
```

## 3. Call a tool

```bash
curl -s https://qacp-mcp.onrender.com/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"fetch_ieso_demand","arguments":{"year":2024}}}'
```

Unwrap the text:

```python
import json, httpx
r = httpx.post("https://qacp-mcp.onrender.com/mcp", json={
    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
    "params": {"name": "run_matched_benchmark", "arguments": {"seed": 42}}})
payload = json.loads(r.json()["result"]["content"][0]["text"])
print(payload["summary"], payload["chart"]["series"])
```

## 4. Authentication

Public read-only tools accept anonymous requests so the QAC Lab marketplace
bridge (which sends no auth header) can install and call the plugin. If
`MCP_AUTH_TOKEN` is set on a private deployment and
`MCP_ALLOW_ANONYMOUS=false`, send:

```
Authorization: Bearer <MCP_AUTH_TOKEN>
```

`GET /mcp` also opens an SSE compatibility stream with a 15-second heartbeat.

## 5. Claude Desktop / VS Code

- `clients/claude_desktop_stdio.json` runs the server locally over stdio.
- `clients/vscode_mcp.json` points VS Code at the hosted HTTP endpoint.

Copy the relevant file and replace the path / token placeholder.
