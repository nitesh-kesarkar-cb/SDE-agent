# Local Development Guide

This guide helps you run the SDE Agent locally for faster development iteration without Docker rebuilds.

## Prerequisites

- Python 3.11+
- Docker (only for Redis and container management)
- Git

## Quick Setup

### 1. Install Python Dependencies

```bash
# Create virtual environment (recommended)
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Start Redis (Docker)

You only need Redis running in Docker. The Python app will run locally:

```bash
# Start only Redis
docker compose up -d redis

# Verify Redis is running
docker ps | grep redis
# Or test connection
redis-cli ping  # Should return "PONG"
```

**Alternative**: If you have Redis installed locally, you can run it directly:
```bash
redis-server
```

### 3. Configure Environment Variables

```bash
# Copy example env file
cp .env.example .env

# Edit .env with your credentials
# At minimum, you need:
# - OPENAI_API_KEY
# - GITHUB_TOKEN
# - GITHUB_USERNAME
# - JIRA_SERVER, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT_KEYS
```

### 4. Run the Application Locally

```bash
# Make sure you're in the project directory and virtual environment is activated
python main.py
```

Or use uvicorn directly:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

The `--reload` flag enables auto-reload on code changes!

## Development Workflow

### Making Code Changes

1. **Edit code** in your IDE/editor
2. **Save the file**
3. **If using `--reload`**: The server automatically restarts
4. **If using `python main.py`**: Press `Ctrl+C` and restart

### Testing Changes

```bash
# Health check
curl http://localhost:8000/api/v1/health

# Start a workflow
curl -X POST http://localhost:8000/api/v1/workflows/start \
  -H "Content-Type: application/json" \
  -d '{
    "bug_key": "SCRUM-5",
    "repository_url": "https://github.com/user/repo",
    "bug_summary": "Test bug",
    "bug_description": "Test description",
    "priority": "Medium"
  }'
```

### Viewing Logs

Logs will appear directly in your terminal. They're in JSON format by default.

To change log format to text:
```bash
export LOG_FORMAT=text
python main.py
```

## Common Issues

### Redis Connection Error

**Error**: `Timeout reading from redis:6379`

**Solution**: 
- Make sure Redis is running: `docker ps | grep redis`
- Check Redis is accessible: `redis-cli ping`
- Verify `REDIS_HOST=localhost` in `.env`

### Docker Permission Error

**Error**: `Permission denied: /var/run/docker.sock`

**Solution**:
```bash
# On Linux/Mac
sudo chmod 666 /var/run/docker.sock

# Or add your user to docker group
sudo usermod -aG docker $USER
# Then logout and login again
```

### Module Not Found

**Error**: `ModuleNotFoundError: No module named 'X'`

**Solution**:
```bash
# Make sure virtual environment is activated
source venv/bin/activate

# Reinstall dependencies
pip install -r requirements.txt
```

### OpenAI API Key Error

**Error**: `OpenAI API key not configured`

**Solution**:
- Check `.env` file exists and has `OPENAI_API_KEY=your_key`
- Verify no extra spaces around the `=` sign
- Restart the application after changing `.env`

## File Structure for Local Development

```
SDE-agent/
├── .env                 # Your local environment variables (gitignored)
├── venv/                # Virtual environment (gitignored)
├── workspaces/          # Workspace directories created by the app
├── main.py              # Entry point
├── requirements.txt      # Python dependencies
└── ...
```

## Benefits of Local Development

✅ **Fast iteration**: No Docker rebuilds needed  
✅ **Better debugging**: Direct access to Python debugger  
✅ **IDE integration**: Full code completion and debugging  
✅ **Hot reload**: Auto-reload on code changes  
✅ **Easier testing**: Run tests directly  

## Switching Back to Docker

When you're ready to test in Docker:

```bash
# Stop local app (Ctrl+C)
# Rebuild and start Docker containers
docker compose up -d --build
```

## Tips

1. **Use `--reload` flag** for automatic restarts on code changes
2. **Keep Redis in Docker** - it's easier than installing locally
3. **Use `.env` file** - don't hardcode credentials
4. **Check logs** - they appear directly in terminal
5. **Use virtual environment** - keeps dependencies isolated

