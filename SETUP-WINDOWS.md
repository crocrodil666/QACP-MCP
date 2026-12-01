# Windows setup (PowerShell)

Requirements: Windows 10/11, Python 3.11.x, Git, Docker Desktop (optional for
container testing).

## 1. Get the code and environment

```powershell
cd $HOME\Downloads
git clone https://github.com/crocrodil666/QACP-MCP.git
cd QACP-MCP

py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If script execution is blocked:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## 2. Configure

```powershell
Copy-Item .env.example .env
notepad .env     # set DEEPSEEK_API_KEY, and optionally EIA_API_KEY / MCP_AUTH_TOKEN
```

`PUBLIC_BASE_URL=http://127.0.0.1:8000` is correct for local use. `DATA_DIR` is
created automatically.

## 3. Run

```powershell
$env:PORT=8000
python server.py
```

In a second terminal:

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/healthz'

$b=@{jsonrpc='2.0';id=1;method='tools/list';params=@{}}
$r=Invoke-RestMethod 'http://127.0.0.1:8000/mcp' -Method Post `
  -ContentType 'application/json' -Body ($b|ConvertTo-Json)
$r.result.tools.Count      # 62

$b=@{jsonrpc='2.0';id=2;method='tools/call';params=@{
  name='fetch_ieso_demand';arguments=@{year=2024}}}
$r=Invoke-RestMethod 'http://127.0.0.1:8000/mcp' -Method Post `
  -ContentType 'application/json' -Body ($b|ConvertTo-Json -Depth 6)
($r.result.content[0].text | ConvertFrom-Json).summary
```

## 4. Test

```powershell
python tests\smoke_all_tools.py            # starts its own server, 60/60 expected
python -m pytest tests\test_protocol.py -q
python scripts\demo_e2e.py                 # writes artifacts\demo_results.json
```

## 5. Stdio mode (Claude Desktop / local clients)

```powershell
python server.py --stdio
```

Use `clients\claude_desktop_stdio.json`, replacing the path and key.

## 6. Docker on Windows

```powershell
docker build -t qacp-mcp .
docker run --rm -p 8000:8000 `
  -e PUBLIC_BASE_URL=http://localhost:8000 `
  -e DATA_DIR=/var/data `
  -v qacp-data:/var/data qacp-mcp
Invoke-RestMethod 'http://127.0.0.1:8000/healthz'
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError: app` | run from the repository root, or set `$env:PYTHONPATH='.'` |
| Port already in use | `$env:PORT=8010; python server.py` |
| `DeepSeek is not configured` | set `DEEPSEEK_API_KEY` in `.env` and restart; Hermes otherwise runs offline |
| Charts show no uncertainty | many tools have no measurement uncertainty; the field is `null` by design |
| NASA import slow on first call | the official archive is 210 MB; the server range-reads the central directory and extracts one cell (~13 s), then caches it on disk |
