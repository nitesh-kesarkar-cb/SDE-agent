#!/usr/bin/env python3
"""Local development runner script."""

import os
import subprocess
import sys
from pathlib import Path


def check_venv():
    """Check if virtual environment exists, create if not."""
    venv_path = Path("venv")
    if not venv_path.exists():
        print("📦 Creating virtual environment...")
        subprocess.run([sys.executable, "-m", "venv", "venv"], check=True)
        print("✅ Virtual environment created")
    return venv_path


def install_dependencies():
    """Install Python dependencies."""
    print("📥 Installing dependencies...")
    pip_cmd = "venv/bin/pip" if os.name != "nt" else "venv\\Scripts\\pip"
    subprocess.run([pip_cmd, "install", "-q", "--upgrade", "pip"], check=True)
    subprocess.run([pip_cmd, "install", "-q", "-r", "requirements.txt"], check=True)
    print("✅ Dependencies installed")


def check_env_file():
    """Check if .env file exists."""
    if not Path(".env").exists():
        print("⚠️  .env file not found!")
        if Path(".env.example").exists():
            print("📝 Creating .env from .env.example...")
            import shutil
            shutil.copy(".env.example", ".env")
            print("✅ Created .env file. Please edit it with your credentials.")
            input("   Press Enter to continue after editing .env...")
        else:
            print("❌ .env.example not found. Please create .env manually.")
            sys.exit(1)


def check_redis():
    """Check if Redis is running."""
    print("🔍 Checking Redis connection...")
    try:
        import redis
        r = redis.Redis(host="localhost", port=6379, socket_connect_timeout=2)
        r.ping()
        print("✅ Redis is running")
        return True
    except Exception:
        print("⚠️  Redis not responding. Attempting to start Redis in Docker...")
        try:
            subprocess.run(["docker", "compose", "up", "-d", "redis"], check=True, capture_output=True)
            import time
            time.sleep(2)
            r = redis.Redis(host="localhost", port=6379, socket_connect_timeout=2)
            r.ping()
            print("✅ Redis is now running")
            return True
        except Exception as e:
            print(f"⚠️  Could not start Redis automatically: {e}")
            print("   Please ensure Redis is running on localhost:6379")
            return False


def main():
    """Main entry point."""
    print("🚀 SDE Agent - Local Development Setup")
    print("=" * 50)

    # Check/create venv
    check_venv()

    # Install dependencies
    install_dependencies()

    # Check .env file
    check_env_file()

    # Check Redis
    check_redis()

    # Run the application
    print("\n🎯 Starting SDE Agent...")
    print("   API will be available at: http://localhost:8000")
    print("   Health check: http://localhost:8000/api/v1/health")
    print("   Press Ctrl+C to stop\n")
    print("=" * 50)

    # Determine Python executable
    python_cmd = "venv/bin/python" if os.name != "nt" else "venv\\Scripts\\python"

    # Run with uvicorn and reload
    try:
        subprocess.run(
            [python_cmd, "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"],
            check=True
        )
    except KeyboardInterrupt:
        print("\n👋 Shutting down...")


if __name__ == "__main__":
    main()

