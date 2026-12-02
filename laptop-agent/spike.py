import json
import shutil
import subprocess
import sys
import time

# Make sure special characters print properly on Windows
sys.stdout.reconfigure(encoding="utf-8")


def run_task(prompt, workdir):
    # Find the full path of the opencode program
    exe = shutil.which("opencode")
    if exe is None:
        raise SystemExit("opencode not found. Is it installed and on PATH?")

    cmd = [exe, "run", "--format", "json", prompt]

    # Start OpenCode as a child process, inside the chosen folder
    proc = subprocess.Popen(
        cmd,
        cwd=workdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # merge errors into the same stream
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,  # deliver output line by line
    )

    start = time.time()
    session_id = None
    total_tokens = 0
    total_cost = 0.0

    # Read each line the moment OpenCode prints it
    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue

        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            print("[raw]", line)
            continue

        session_id = event.get("sessionID", session_id)
        kind = event.get("type")
        part = event.get("part", {})

        if kind == "tool_use":
            state = part.get("state", {})
            print(f"[tool] {part.get('tool')} -> {state.get('title')} ({state.get('status')})")
        elif kind == "text":
            print(f"[agent] {part.get('text')}")
        elif kind == "step_finish":
            total_tokens += part.get("tokens", {}).get("total", 0)
            total_cost += part.get("cost", 0)

    proc.wait()

    print("\n--- SUMMARY ---")
    print("Session ID :", session_id)
    print("Time taken :", round(time.time() - start, 1), "seconds")
    print("Tokens     :", total_tokens)
    print("Cost       :", total_cost)
    print("Exit code  :", proc.returncode)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit('Usage: python spike.py "your prompt" [folder]')

    prompt = sys.argv[1]
    folder = sys.argv[2] if len(sys.argv) > 2 else r"C:\sandbox\test1"
    run_task(prompt, folder)