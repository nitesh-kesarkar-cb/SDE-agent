#!/bin/bash

# Local Development Runner Script
# This script helps you run the SDE Agent locally

set -e

echo "🚀 SDE Agent - Local Development Setup"
echo "=========================================="

# Check if virtual environment exists
if [ ! -d "venv" ]; then
    echo "📦 Creating virtual environment..."
    python3 -m venv venv
fi

# Activate virtual environment
echo "🔌 Activating virtual environment..."
source venv/bin/activate

# Install/upgrade dependencies
echo "📥 Installing dependencies..."
pip install -q --upgrade pip
pip install -q -r requirements.txt

# Check if .env exists
if [ ! -f ".env" ]; then
    echo "⚠️  .env file not found!"
    echo "📝 Creating .env from .env.example..."
    if [ -f ".env.example" ]; then
        cp .env.example .env
        echo "✅ Created .env file. Please edit it with your credentials."
        echo "   Press Enter to continue after editing .env..."
        read
    else
        echo "❌ .env.example not found. Please create .env manually."
        exit 1
    fi
fi

# Check if Redis is running
echo "🔍 Checking Redis connection..."
if command -v redis-cli &> /dev/null; then
    if redis-cli ping &> /dev/null; then
        echo "✅ Redis is running"
    else
        echo "⚠️  Redis not responding. Starting Redis in Docker..."
        docker compose up -d redis
        sleep 2
        if redis-cli ping &> /dev/null; then
            echo "✅ Redis is now running"
        else
            echo "❌ Failed to start Redis. Please start it manually."
            exit 1
        fi
    fi
else
    echo "⚠️  redis-cli not found. Assuming Redis is running in Docker..."
    docker compose up -d redis 2>/dev/null || echo "⚠️  Could not start Redis. Please ensure Redis is running."
fi

# Run the application
echo ""
echo "🎯 Starting SDE Agent..."
echo "   API will be available at: http://localhost:8000"
echo "   Health check: http://localhost:8000/api/v1/health"
echo "   Press Ctrl+C to stop"
echo ""
echo "=========================================="

# Run with auto-reload
python -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload

