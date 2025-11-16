# Docker Setup for Local Development

## Quick Fix: Start Docker Desktop

The app can now start without Docker, but **Docker is required for workflows** (environment setup, running containers, etc.).

### On macOS:

1. **Open Docker Desktop**
   - Look for Docker icon in Applications
   - Or run: `open -a Docker`

2. **Wait for Docker to start**
   - You'll see "Docker Desktop is running" in the menu bar
   - This usually takes 10-30 seconds

3. **Verify Docker is running**
   ```bash
   docker ps
   # Should show running containers or empty list (not an error)
   ```

4. **Restart the app**
   ```bash
   ./run_local.sh
   # or
   uvicorn main:app --host 0.0.0.0 --port 8000 --reload
   ```

## What Changed

- ✅ App can start without Docker (for API/testing)
- ✅ Docker is initialized lazily (only when needed)
- ⚠️ Docker is still required for actual workflows

## Troubleshooting

### "Docker is not running"
- Start Docker Desktop
- Wait for it to fully start (check menu bar icon)

### "Permission denied: /var/run/docker.sock"
- Docker Desktop should handle this automatically
- If issues persist, restart Docker Desktop

### Docker Desktop won't start
- Check system requirements
- Restart your Mac
- Reinstall Docker Desktop if needed

## Note

The app will start successfully without Docker, but workflows that require Docker (like environment setup) will fail with a clear error message when attempted.

