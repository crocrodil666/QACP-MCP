# Linux setup

Requirements: Python 3.11, git, curl, build tools for wheels (usually
prebuilt), Docker (optional).

## 1. Install and configure

```bash
git clone https://github.com/crocrodil666/QACP-MCP.git
cd QACP-MCP

python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
$EDITOR .env      # DEEPSEEK_API_KEY, optional EIA_API_KEY / MCP_AUTH_TOKEN
```

## 2. Run and verify

```bash
PORT=8000 python server.py
# second shell:
curl -s http://127.0.0.1:8000/healthz | python -m json.tool

curl -s http://127.0.0.1:8000/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' \
  | python -c "import json,sys; print(len(json.load(sys.stdin)['result']['tools']))"

curl -s http://127.0.0.1:8000/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"fetch_ieso_demand","arguments":{"year":2024}}}' \
  | python -c "import json,sys; print(json.loads(json.load(sys.stdin)['result']['content'][0]['text'])['summary'])"
```

## 3. Tests and demo

```bash
python tests/smoke_all_tools.py
python -m pytest tests/test_protocol.py -q
python scripts/demo_e2e.py
```

## 4. Stdio

```bash
python server.py --stdio
```

## 5. Docker

```bash
docker build -t qacp-mcp .
docker run --rm -p 8000:8000 \
  -e PUBLIC_BASE_URL=http://localhost:8000 \
  -e DATA_DIR=/var/data \
  -v qacp-data:/var/data qacp-mcp
curl -s http://127.0.0.1:8000/healthz
```

## 6. systemd (optional, bare metal)

```ini
# /etc/systemd/system/qacp-mcp.service
[Unit]
Description=QACP MCP server
After=network.target

[Service]
WorkingDirectory=/opt/QACP-MCP
EnvironmentFile=/opt/QACP-MCP/.env
ExecStart=/opt/QACP-MCP/.venv/bin/python server.py
Restart=always
User=qacp

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now qacp-mcp
```

## Notes

- The service binds `0.0.0.0:$PORT` as Render requires.
- Put it behind a TLS reverse proxy (Caddy/nginx) for any public deployment.
- `DATA_DIR` must be writable; SQLite uses WAL mode, so keep it on a local disk
  (Render's attached disk is fine, network filesystems are not recommended).
