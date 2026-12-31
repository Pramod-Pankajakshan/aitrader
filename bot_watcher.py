#!/usr/bin/env python3
"""
bot_watcher.py — SimpleBot auto-restart watcher
================================================
Run this INSTEAD of running simplebot.py directly.

Usage:
    python3 bot_watcher.py

What it does:
  1. Asks for your keystore password once on startup
  2. Launches simplebot.py, pipes the password to stdin automatically
  3. Polls every 3 seconds for:
       - simplebot.py mtime changed  → new version deployed → restart
       - deploy.flag mtime changed   → dashboard triggered deploy → restart
       - restart.flag mtime changed  → dashboard force-restart button → restart
  4. On restart: kills old bot, verifies dead, relaunches with saved password
  5. Writes watcher_state.json after every launch so dashboard shows live status

To run with auto-recovery if the watcher itself crashes:
    while true; do python3 bot_watcher.py; echo "Watcher restarting in 5s..."; sleep 5; done
"""

import json, os, signal, subprocess, sys, time, getpass
from datetime import datetime
from pathlib import Path

# ── Config ────────────────────────────────────────────────────────────────────
BOT_DIR      = os.path.dirname(os.path.abspath(__file__))
SIMPLEBOT    = os.path.join(BOT_DIR, "simplebot.py")
MCP_DIR      = os.path.join(BOT_DIR, "llm", "mcp")
STATE_FILE   = os.path.join(BOT_DIR, "watcher_state.json")
DEPLOY_FLAG  = os.path.join(BOT_DIR, "deploy.flag")
RESTART_FLAG = os.path.join(BOT_DIR, "restart.flag")
POLL_SEC     = 3    # how often to check for changes
MCP_CHECK_EVERY = 10  # check MCP container every N poll cycles (~30s)

# ── Helpers ───────────────────────────────────────────────────────────────────
def log(msg):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[WATCHER {ts}] {msg}", flush=True)

def get_mtime(path):
    try:
        return os.path.getmtime(path)
    except FileNotFoundError:
        return 0.0

def write_state(status, pid=None, trigger=None, error=None):
    state = {
        "status":       status,           # running | crashed | stopped
        "pid":          pid,
        "trigger":      trigger,          # startup | deploy | restart_flag | mtime
        "last_restart": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "error":        error,
        "bot_dir":      BOT_DIR,
    }
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        log(f"⚠️  Could not write state file: {e}")

def is_alive(proc):
    """Return True if subprocess is still running."""
    if proc is None:
        return False
    return proc.poll() is None

def kill_bot(proc):
    """Gracefully kill the bot process, then SIGKILL if it resists."""
    _cleanup_pass_file()   # in case bot crashed before reading it
    if proc is None or not is_alive(proc):
        return
    pid = proc.pid
    log(f"  Sending SIGTERM to PID {pid}...")
    try:
        proc.terminate()
    except Exception:
        pass
    # Wait up to 5 seconds for graceful exit
    for _ in range(10):
        time.sleep(0.5)
        if not is_alive(proc):
            log(f"  PID {pid} exited cleanly.")
            return
    # Still alive — force kill
    log(f"  PID {pid} still alive after 5s — sending SIGKILL")
    try:
        proc.kill()
        proc.wait(timeout=3)
    except Exception as e:
        log(f"  SIGKILL error: {e}")

PASS_FILE = os.path.join(BOT_DIR, ".bot_pass")

def _write_pass_file(password):
    """Write password to temp file (chmod 600). Bot reads and deletes it on startup."""
    try:
        with open(PASS_FILE, "w") as f:
            f.write(password)
        os.chmod(PASS_FILE, 0o600)
    except Exception as e:
        log(f"  ❌ Could not write .bot_pass: {e}")
        raise

def _cleanup_pass_file():
    """Remove .bot_pass if it still exists (e.g. bot crashed before reading it)."""
    try:
        if os.path.exists(PASS_FILE):
            os.remove(PASS_FILE)
            log("  🗑  Cleaned up stale .bot_pass")
    except Exception:
        pass

def launch_bot(password):
    """Write .bot_pass then launch simplebot.py. Bot reads and deletes the file on startup."""
    log(f"  Launching: python3 {SIMPLEBOT}")
    try:
        _write_pass_file(password)
        proc = subprocess.Popen(
            [sys.executable, SIMPLEBOT],
            cwd=BOT_DIR,
            stdout=open(os.path.join(BOT_DIR, "watcher.log"), "a"),
            stderr=subprocess.STDOUT,
        )
        return proc
    except Exception as e:
        _cleanup_pass_file()
        log(f"  ❌ Launch failed: {e}")
        return None

def verify_running(proc, wait_sec=3):
    """Wait a moment then confirm the process is still alive."""
    for _ in range(wait_sec * 2):
        time.sleep(0.5)
        if not is_alive(proc):
            return False
    return True

# ── MCP Docker helpers ────────────────────────────────────────────────────────

def _docker_compose_cmd():
    """Return ['docker-compose'] or ['docker','compose'] depending on what's installed."""
    result = subprocess.run(["docker", "compose", "version"],
                            capture_output=True, timeout=5)
    if result.returncode == 0:
        return ["docker", "compose"]
    return ["docker-compose"]

def mcp_is_running():
    """Return True if the Binance LLM MCP container is up."""
    try:
        out = subprocess.check_output(
            ["docker", "ps", "--format", "{{.Names}}"],
            timeout=5, stderr=subprocess.DEVNULL
        ).decode()
        return any(name in out for name in ("binance_llm_mcp", "binance-mcp", "mcp_binance"))
    except Exception:
        return False

def mcp_start():
    """Start the MCP container via docker-compose. Returns True on success."""
    if not os.path.isdir(MCP_DIR):
        log(f"⚠  MCP dir not found: {MCP_DIR} — skipping")
        return False
    try:
        cmd = _docker_compose_cmd() + ["up", "-d"]
        result = subprocess.run(cmd, cwd=MCP_DIR, capture_output=True,
                                timeout=60, text=True)
        if result.returncode == 0:
            log("🐳 MCP container started")
            return True
        else:
            log(f"⚠  MCP start failed: {result.stderr.strip()[:200]}")
            return False
    except Exception as e:
        log(f"⚠  MCP start error: {e}")
        return False

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print()
    print("╔══════════════════════════════════════════════════════════╗")
    print("║           SimpleBot Watcher — Auto-restart               ║")
    print("║  Ctrl+C to stop watcher (bot stops too)                  ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print()

    # Ask for password once
    password = getpass.getpass("  Keystore password: ")
    print()

    if not os.path.exists(SIMPLEBOT):
        log(f"❌ Cannot find {SIMPLEBOT} — check BOT_DIR")
        sys.exit(1)

    # ── Start MCP container ───────────────────────────────────────────────────
    log("🐳 Checking Binance LLM MCP container...")
    if mcp_is_running():
        log("   ✅ MCP container already running")
    else:
        log("   ▶  Starting MCP container...")
        mcp_start()
    mcp_poll_counter = 0

    # Record initial mtimes so we don't false-trigger on old flags
    last_bot_mtime     = get_mtime(SIMPLEBOT)
    last_deploy_mtime  = get_mtime(DEPLOY_FLAG)
    last_restart_mtime = get_mtime(RESTART_FLAG)

    proc = None
    try:
        # Initial launch
        log("▶  Starting bot (initial launch)...")
        proc = launch_bot(password)
        if proc and verify_running(proc):
            log(f"✅ Bot running — PID {proc.pid}")
            write_state("running", pid=proc.pid, trigger="startup")
        else:
            stderr = ""
            if proc:
                try:
                    _, stderr = proc.communicate(timeout=2)
                    stderr = (stderr or b"").decode(errors="replace")
                except Exception:
                    pass
            log(f"❌ Bot crashed on startup!")
            if stderr:
                log(f"   stderr: {stderr[:300]}")
            write_state("crashed", trigger="startup", error=stderr[:300] if stderr else "exited immediately")
            # Keep watching — a deploy might fix it

        # ── Poll loop ─────────────────────────────────────────────────────────
        while True:
            time.sleep(POLL_SEC)

            # ── MCP health check (every ~30s) ─────────────────────────────────
            mcp_poll_counter += 1
            if mcp_poll_counter >= MCP_CHECK_EVERY:
                mcp_poll_counter = 0
                if not mcp_is_running():
                    log("⚠  MCP container is down — restarting...")
                    mcp_start()

            # Check if bot died on its own
            if proc and not is_alive(proc):
                rc = proc.returncode
                log(f"⚠️  Bot process died (rc={rc}) — will relaunch on next trigger or now")
                write_state("crashed", trigger="self_exit", error=f"exit code {rc}")
                proc = None
                # Auto-relaunch if it crashed (not a deliberate stop)
                log("↻  Auto-relaunching after crash...")
                proc = launch_bot(password)
                if proc and verify_running(proc):
                    log(f"✅ Bot running — PID {proc.pid}")
                    write_state("running", pid=proc.pid, trigger="auto_relaunch")
                else:
                    log("❌ Relaunch failed — waiting for next trigger")
                    write_state("crashed", trigger="auto_relaunch", error="exited immediately")
                    proc = None
                continue

            # Check for file changes
            cur_bot_mtime     = get_mtime(SIMPLEBOT)
            cur_deploy_mtime  = get_mtime(DEPLOY_FLAG)
            cur_restart_mtime = get_mtime(RESTART_FLAG)

            trigger = None
            if cur_bot_mtime > last_bot_mtime + 0.5:
                trigger = "mtime"
                log(f"📦 simplebot.py changed (mtime {cur_bot_mtime:.0f} > {last_bot_mtime:.0f})")
            elif cur_deploy_mtime > last_deploy_mtime + 0.5:
                trigger = "deploy"
                log(f"🚀 deploy.flag updated — deploy triggered")
            elif cur_restart_mtime > last_restart_mtime + 0.5:
                trigger = "restart_flag"
                log(f"🔄 restart.flag updated — force restart triggered")

            if trigger:
                # Update recorded mtimes BEFORE restarting so we don't re-trigger
                last_bot_mtime     = cur_bot_mtime
                last_deploy_mtime  = cur_deploy_mtime
                last_restart_mtime = cur_restart_mtime

                write_state("restarting", trigger=trigger)

                log(f"  Stopping current bot...")
                kill_bot(proc)
                proc = None
                time.sleep(1)

                log(f"  Relaunching bot...")
                proc = launch_bot(password)
                if proc and verify_running(proc, wait_sec=3):
                    log(f"✅ Bot running — PID {proc.pid}  (trigger: {trigger})")
                    write_state("running", pid=proc.pid, trigger=trigger)
                else:
                    stderr = ""
                    if proc:
                        try:
                            _, err = proc.communicate(timeout=2)
                            stderr = (err or b"").decode(errors="replace")[:300]
                        except Exception:
                            pass
                    log(f"❌ Bot crashed after restart! Check simplebot.py for errors.")
                    if stderr:
                        log(f"   stderr: {stderr}")
                    write_state("crashed", trigger=trigger, error=stderr or "exited immediately")
                    proc = None

    except KeyboardInterrupt:
        print()
        log("🛑 Watcher stopped by user — killing bot...")
        kill_bot(proc)
        write_state("stopped", trigger="user_interrupt")
        log("Goodbye.")
        sys.exit(0)

if __name__ == "__main__":
    main()
