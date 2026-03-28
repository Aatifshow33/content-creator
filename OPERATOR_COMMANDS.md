# Operator Commands

This file is the practical command sheet for running and operating the content agent from:

```bash
cd ~/content\ writer
```

## 1. First-time setup

Create or refresh the virtual environment:

```bash
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

If you already have the repo set up, the shorter version is:

```bash
cd ~/content\ writer
source venv/bin/activate
pip install -r requirements.txt
```

## 2. Environment file

Open your environment file:

```bash
cd ~/content\ writer
open -a TextEdit .env
```

Quick sanity check for loaded keys:

```bash
cd ~/content\ writer
source venv/bin/activate
python - <<'PY'
from config import Config
print("OPENAI:", bool(Config.OPENAI_API_KEY))
print("NEWS_API:", bool(Config.NEWS_API_KEY))
print("THE_NEWS_API:", bool(Config.THE_NEWS_API_TOKEN))
print("TWITTER:", bool(Config.TWITTER_API_KEY and Config.TWITTER_ACCESS_TOKEN))
print("ENABLED_PLATFORMS:", Config.ENABLED_PLATFORMS)
print("TWITTER_FORMATS:", Config.TWITTER_FORMATS)
print("CONTENT_VOICES:", Config.CONTENT_VOICES)
PY
```

## 3. Main agent commands

Interactive mode:

```bash
cd ~/content\ writer
./venv/bin/python agent.py
```

Dry run only, never posts:

```bash
cd ~/content\ writer
./venv/bin/python agent.py --dry-run
```

Auto-post mode:

```bash
cd ~/content\ writer
./venv/bin/python agent.py --auto
```

## 4. Browser studio and dashboard

Start the dashboard on the default port:

```bash
cd ~/content\ writer
./venv/bin/python dashboard.py
```

Open it in the browser:

```bash
open http://127.0.0.1:8000
```

Start the dashboard on a different port:

```bash
cd ~/content\ writer
./venv/bin/python dashboard.py --port 8001
```

Open that alternate port:

```bash
open http://127.0.0.1:8001
```

## 5. Scheduler

Run the scheduler using `SCHEDULE_HOURS` from `.env`:

```bash
cd ~/content\ writer
./venv/bin/python scheduler.py
```

Run one job immediately, then keep scheduling:

```bash
cd ~/content\ writer
./venv/bin/python scheduler.py --now
```

## 6. Monitoring and live ops

Run monitor mode:

```bash
cd ~/content\ writer
./venv/bin/python agent.py --monitor
```

Refresh learning state manually:

```bash
cd ~/content\ writer
./venv/bin/python - <<'PY'
from learning import save_learning_state
print(save_learning_state())
PY
```

Inspect latest result files:

```bash
cd ~/content\ writer
ls -lt logs/results_*.json | head
```

Inspect latest agent logs:

```bash
cd ~/content\ writer
ls -lt logs/agent_*.log | head
tail -n 100 logs/agent_$(date +%F).log
```

## 7. Dashboard process management

Find what is using port `8000`:

```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN
```

Kill the process on `8000`:

```bash
kill $(lsof -tiTCP:8000 -sTCP:LISTEN)
```

Restart dashboard on `8000`:

```bash
cd ~/content\ writer
kill $(lsof -tiTCP:8000 -sTCP:LISTEN) 2>/dev/null || true
./venv/bin/python dashboard.py
```

Start dashboard in the background:

```bash
cd ~/content\ writer
nohup ./venv/bin/python dashboard.py > /tmp/content-agent-dashboard.log 2>&1 &
```

Check background dashboard output:

```bash
tail -f /tmp/content-agent-dashboard.log
```

## 8. Quick health checks

Compile-check the main project files:

```bash
cd ~/content\ writer
./venv/bin/python -m py_compile agent.py dashboard.py scheduler.py trends.py researcher.py generator.py monitor.py intelligence.py learning.py
```

Check dashboard API:

```bash
curl http://127.0.0.1:8000/api/data
```

Check live trends API:

```bash
curl 'http://127.0.0.1:8000/api/trends?limit=3'
```

## 9. Useful one-liners

Show the newest topics in saved results:

```bash
cd ~/content\ writer
python3 - <<'PY'
import json, glob
for path in sorted(glob.glob("logs/results_*.json"), reverse=True)[:5]:
    with open(path) as f:
        payload = json.load(f)
    items = payload["results"] if isinstance(payload, dict) else payload
    print(path)
    for item in items:
        print(" -", item.get("topic"), "|", item.get("approved"), "|", item.get("topic_bucket"))
PY
```

Check current learning summary:

```bash
cd ~/content\ writer
python3 - <<'PY'
from learning import load_learning_state
state = load_learning_state()
print("generated_at:", state.get("generated_at"))
print("lessons:")
for lesson in state.get("lessons", []):
    print("-", lesson)
print("mode_order:", state.get("preferences", {}).get("mode_order", []))
print("voice_order:", state.get("preferences", {}).get("voice_order", []))
PY
```

## 10. Recommended daily workflow

1. Start the dashboard:

```bash
cd ~/content\ writer
./venv/bin/python dashboard.py
```

2. Open the studio:

```bash
open http://127.0.0.1:8000
```

3. If you want a safe CLI pass first:

```bash
cd ~/content\ writer
./venv/bin/python agent.py --dry-run
```

4. If you want hands-on approval from the terminal:

```bash
cd ~/content\ writer
./venv/bin/python agent.py
```

5. If you want recurring runs:

```bash
cd ~/content\ writer
./venv/bin/python scheduler.py --now
```

## 11. Current project notes

- `NEWS_API_KEY` can be added later; the project falls back cleanly when it is missing or invalid.
- `THE_NEWS_API_TOKEN` is also supported as an optional article-source fallback.
- The dashboard is designed to be the main operating surface now.
- Results are written to `logs/results_*.json`.
- Learning state is written to `.cache/learning_state.json`.
- Research cache is written under `.cache/research/`.
