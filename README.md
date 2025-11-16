# SDE Agent - Multi-Agent AI Bug Fixing System

A production-ready multi-agent AI system for automated bug detection, fixing, and pull request management.

## Architecture Overview

The system consists of 5 specialized agents working in coordination:

1. **Manager Agent** - Central orchestrator managing workflow state, agent health, and Redis queues
2. **JIRA Monitor Agent** - Continuously monitors JIRA for new bugs
3. **Environment Setup Agent** - Clones repositories and sets up development environments
4. **Bug Fixer Agent** - AI-powered bug analysis and fixing with test generation
5. **PR Manager Agent** - Creates and manages pull requests

### Communication Flow

```
JIRA Monitor → Redis Queue → Manager → Environment Setup → Bug Fixer → PR Manager
```

All agents communicate via Redis queues and pub/sub channels, with the Manager orchestrating the workflow.

## Features

- **Automated Bug Detection**: Monitors JIRA for new bugs every 5 minutes
- **Intelligent Bug Fixing**: Uses OpenAI GPT-4 to analyze and fix bugs
- **Environment Isolation**: Each workflow runs in isolated Docker containers
- **Test Generation**: Automatically generates and runs tests for fixes
- **PR Management**: Creates pull requests with detailed descriptions
- **Workflow Control**: Pause, resume, and stop workflows via REST API
- **Health Monitoring**: Real-time health checks for all agents
- **Error Handling**: Exponential backoff retries and dead letter queues

## Prerequisites

- Python 3.11+
- Docker and Docker Compose
- Redis (included in docker-compose)
- OpenAI API key
- GitHub personal access token
- JIRA API token

## Quick Start

### 1. Clone the Repository

```bash
git clone <repository-url>
cd SDE-agent
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your credentials:

```bash
cp .env.example .env
```

Edit `.env` with your values:

```env
# AI Provider Configuration (anthropic is default, use 'openai' to switch)
AI_PROVIDER=anthropic

# Anthropic (Claude) - Primary Provider
ANTHROPIC_API_KEY=your_anthropic_api_key
ANTHROPIC_MODEL=claude-3-5-sonnet-20241022

# OpenAI - Fallback Provider (optional if using Anthropic)
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=gpt-4

# GitHub
GITHUB_TOKEN=your_github_token
GITHUB_USERNAME=your_username

# JIRA
JIRA_SERVER=https://your-domain.atlassian.net
JIRA_EMAIL=your_email@example.com
JIRA_API_TOKEN=your_jira_token
JIRA_PROJECT_KEYS=PROJ1,PROJ2
```

**Note**: The system uses **Claude (Anthropic)** as the primary AI provider by default. Set `AI_PROVIDER=openai` to use OpenAI instead. See `.env.example` for all configuration options.

### 3. Start with Docker Compose

```bash
docker compose up -d redis sde-agent
```

This will start:

- Redis server on port 6379
- SDE Agent API on port 8000

### 3a. Local Development (Faster Iteration)

For faster development without Docker rebuilds, run locally:

**Option 1: Using the helper script**
```bash
# Bash script (Linux/Mac)
./run_local.sh

# Or Python script (cross-platform)
python run_local.py
```

**Option 2: Manual setup**
```bash
# 1. Create virtual environment
python3 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Start Redis (Docker only for Redis)
docker compose up -d redis

# 4. Run the application
python main.py
# Or with auto-reload:
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

**Benefits of local development:**
- ✅ No Docker rebuilds needed
- ✅ Auto-reload on code changes (`--reload` flag)
- ✅ Better debugging with IDE integration
- ✅ Faster iteration cycle

See [LOCAL_DEV.md](LOCAL_DEV.md) for detailed local development guide.

### 4. Verify Installation

Check system health:

```bash
curl http://localhost:8000/api/v1/health
```

Check agent health:

```bash
curl http://localhost:8000/api/v1/agents/health
```

## Usage

### Starting a Workflow Manually

You can start a workflow via the REST API:

```bash
curl -X POST http://localhost:8000/api/v1/workflows/start \
  -H "Content-Type: application/json" \
  -d '{
    "bug_key": "PROJ-123",
    "repository_url": "https://github.com/owner/repo",
    "bug_summary": "Bug description",
    "bug_description": "Detailed bug description",
    "priority": "High",
    "components": ["component1"]
  }'
```

### Monitoring Workflows

List all workflows:

```bash
curl http://localhost:8000/api/v1/workflows
```

Get specific workflow status:

```bash
curl http://localhost:8000/api/v1/workflows/{workflow_id}
```

### Workflow Control

Pause a workflow:

```bash
curl -X POST http://localhost:8000/api/v1/workflows/{workflow_id}/pause
```

Resume a workflow:

```bash
curl -X POST http://localhost:8000/api/v1/workflows/{workflow_id}/resume
```

Stop a workflow:

```bash
curl -X POST http://localhost:8000/api/v1/workflows/{workflow_id}/stop
```

## Workflow States

- **IDLE**: Initial state
- **MONITORING**: Monitoring for new bugs
- **SETTING_UP**: Setting up development environment
- **FIXING**: Analyzing and fixing the bug
- **CREATING_PR**: Creating pull request
- **COMPLETED**: Workflow completed successfully
- **FAILED**: Workflow failed
- **PAUSED**: Workflow paused

## API Endpoints

### Health & Status

- `GET /api/v1/health` - System health check
- `GET /api/v1/agents/health` - Agent health status

### Workflows

- `POST /api/v1/workflows/start` - Start new workflow
- `GET /api/v1/workflows` - List all workflows
- `GET /api/v1/workflows/{id}` - Get workflow status
- `POST /api/v1/workflows/{id}/pause` - Pause workflow
- `POST /api/v1/workflows/{id}/resume` - Resume workflow
- `POST /api/v1/workflows/{id}/stop` - Stop workflow

## Development

### Local Development Setup

1. Install dependencies:

```bash
pip install -r requirements.txt
```

2. Start Redis:

```bash
docker run -d -p 6379:6379 redis:7-alpine
```

3. Set environment variables (see `.env.example`)

4. Run the application:

```bash
python main.py
```

### Project Structure

```
SDE-agent/
├── main.py                 # Application entry point
├── config/                 # Configuration management
│   ├── settings.py        # Pydantic settings
│   └── config.yaml        # Configuration file
├── agents/                # Agent implementations
│   ├── base_agent.py     # Base agent class
│   ├── manager.py         # Manager orchestrator
│   ├── jira_monitor.py   # JIRA monitoring
│   ├── env_setup.py      # Environment setup
│   ├── bug_fixer.py      # Bug fixing agent
│   └── pr_manager.py     # PR management
├── models/                # Data models
│   ├── workflow.py       # Workflow state models
│   └── events.py         # Event models
├── utils/                 # Utility modules
│   ├── ai_client.py      # OpenAI client
│   ├── github_helper.py  # GitHub operations
│   ├── jira_helper.py    # JIRA operations
│   ├── docker_manager.py # Docker management
│   ├── redis_client.py   # Redis client
│   └── logger.py         # Logging setup
└── api/                   # REST API
    ├── app.py            # FastAPI app
    └── routes.py         # API routes
```

## Configuration

Configuration is managed through environment variables and `config/config.yaml`. See `.env.example` for all available options.

### Key Configuration Options

- `JIRA_MONITOR_INTERVAL_SECONDS`: How often to check for new bugs (default: 300)
- `WORKFLOW_TIMEOUT_SECONDS`: Maximum workflow duration (default: 3600)
- `MAX_RETRIES`: Maximum retry attempts (default: 3)
- `RETRY_BACKOFF_BASE`: Exponential backoff base (default: 2)

## Error Handling

The system includes comprehensive error handling:

- **Exponential Backoff**: Automatic retries with exponential backoff
- **Dead Letter Queue**: Failed workflows are sent to `dlq:failed` for manual inspection
- **Health Checks**: All agents report health status regularly
- **Graceful Degradation**: System continues operating even if individual agents fail

## Logging

Logs are structured JSON format by default. Log level can be configured via `LOG_LEVEL` environment variable.

## Limitations (MVP Scope)

This MVP version includes:

- ✅ Core workflow orchestration
- ✅ Basic agent implementations
- ✅ Redis-based state management
- ✅ REST API for management
- ✅ Docker containerization

Not included in MVP:

- ❌ PostgreSQL (Redis only)
- ❌ HashiCorp Vault (environment variables)
- ❌ Prometheus/Grafana (basic logging)
- ❌ WebSocket support (REST API only)
- ❌ Advanced monitoring dashboards

## Troubleshooting

### Redis Connection Issues

Ensure Redis is running and accessible:

```bash
docker ps | grep redis
redis-cli ping
```

### Docker Permission Issues

If running locally, ensure Docker socket is accessible:

```bash
sudo chmod 666 /var/run/docker.sock
```

### Agent Health Check Failures

Check agent logs:

```bash
docker logs sde-agent
```

Verify environment variables are set correctly.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests
5. Submit a pull request

## License

MIT License

## Support

For issues and questions, please open an issue on GitHub.
