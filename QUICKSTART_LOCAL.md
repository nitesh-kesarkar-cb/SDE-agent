# Quick Start: Local Development

Get up and running locally in 3 steps:

## Step 1: Setup Environment

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

## Step 2: Configure

```bash
# Create .env file (copy from example if it exists)
# Add your credentials:
# - OPENAI_API_KEY
# - GITHUB_TOKEN, GITHUB_USERNAME
# - JIRA_SERVER, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT_KEYS
```

## Step 3: Start Services & Run

```bash
# Terminal 1: Start Redis (Docker)
docker compose up -d redis

# Terminal 2: Run the app (with auto-reload)
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

That's it! The app will auto-reload when you change code.

## Or Use the Helper Script

```bash
# One command does everything
./run_local.sh
# or
python run_local.py
```

## Test It

```bash
# Health check
curl http://localhost:8000/api/v1/health
```

## Making Changes

1. Edit code in your editor
2. Save the file
3. Server auto-reloads (if using `--reload`)
4. Test your changes immediately!

No Docker rebuilds needed! 🎉

