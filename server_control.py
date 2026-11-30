"""Starting, stopping and listing review servers (chapter `server`; review 2026-11-30, D1–D6).

Foreground: one address line, then warnings only (``--verbose`` adds the request lines). Background: a detached
process that logs to ``.em-browser/review-PORT.log`` and records itself in ``.em-browser/review-PORT.pid``. The
browser opened by ``--open`` never writes into em-browser's terminal.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

LOG_LIMIT = 1024 * 1024      # past this the log moves to .log.1 (review Q3)
START_WAIT = 5.0             # seconds a background start waits for the server to answer (D3)


def state_dir(root: Path) -> Path:
    """``.em-browser/`` at the project root; it ignores itself in git, so the project's .gitignore stays as it is."""
    folder = Path(root) / ".em-browser"
    folder.mkdir(exist_ok=True)
    ignore = folder / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return folder


def log_file(root: Path, port: int) -> Path:
    return state_dir(root) / f"review-{port}.log"


def pid_file(root: Path, port: int) -> Path:
    return state_dir(root) / f"review-{port}.pid"


def rotate(log: Path, limit: int = LOG_LIMIT) -> Path | None:
    """Move a log past ``limit`` bytes to ``.log.1`` (one old file kept); the new run appends to a fresh log."""
    if log.exists() and log.stat().st_size > limit:
        old = log.with_name(log.name + ".1")
        os.replace(log, old)
        return old
    return None


def open_browser(url: str) -> None:
    """Open the page in its own session with its output thrown away (D2); fall back to Python's webbrowser."""
    opener = shutil.which("xdg-open") if sys.platform.startswith("linux") else shutil.which("open")
    if opener:
        subprocess.Popen([opener, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        webbrowser.open(url)


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def port_in_use_message(root: Path, host: str, port: int) -> str:
    """D6: who holds the port, and how to free it."""
    record = read_record(root, port)
    if record and alive(record["pid"]) and is_review_server(record["pid"]):
        return (f"port {port} is in use (em-browser review, pid {record['pid']}); "
                f"em-browser review --stop --port {port}")
    return f"port {port} on {host} is in use; choose another with --port"


def read_record(root: Path, port: int) -> dict | None:
    path = Path(root) / ".em-browser" / f"review-{port}.pid"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_record(root: Path, port: int, record: dict) -> None:
    pid_file(root, port).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def remove_record(root: Path, port: int, pid: int | None = None) -> None:
    """Remove the pid file; with ``pid``, only when it still records that process."""
    record = read_record(root, port)
    if record is not None and (pid is None or record.get("pid") == pid):
        (Path(root) / ".em-browser" / f"review-{port}.pid").unlink(missing_ok=True)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def command_line(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        try:
            return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                                  check=False).stdout
        except OSError:
            return ""


def is_review_server(pid: int) -> bool:
    """D5: only a process that is an em-browser review server may be stopped."""
    cmd = command_line(pid)
    return ("em_browser" in cmd or "em-browser" in cmd) and " review " in f" {cmd} "


def start_background(argv: list[str], root: Path, host: str, port: int, review: Path, model: Path) -> int:
    """D3: the same command without --background, detached, logging to the project's log file."""
    if not port_free(host, port):
        print(port_in_use_message(root, host, port), file=sys.stderr)
        return 1
    log = log_file(root, port)
    rotated = rotate(log)
    child_argv = [a for a in argv if a not in ("--background", "--open")] + ["--verbose"]
    with log.open("a", encoding="utf-8") as out:
        out.write(f"--- {datetime.datetime.now().isoformat(timespec='seconds')} em-browser {' '.join(argv)}\n")
        out.flush()
        process = subprocess.Popen([sys.executable, "-m", "em_browser", *child_argv], stdin=subprocess.DEVNULL,
                                   stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                                   cwd=os.getcwd())
    url = f"http://{host}:{port}/"
    write_record(root, port, {"pid": process.pid, "port": port, "host": host, "url": url, "review": str(review),
                              "model": str(model), "log": str(log),
                              "started": datetime.datetime.now().isoformat(timespec="seconds")})
    deadline = time.monotonic() + START_WAIT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        if not port_free(host, port):
            print(f"em-browser review: {url} in the background (pid {process.pid}); log {rel(log, root)}"
                  + (f"; previous log moved to {rel(rotated, root)}" if rotated else ""))
            print(f"stop it with: em-browser review --stop --port {port}")
            if "--open" in argv:
                open_browser(url)
            return 0
        time.sleep(0.1)
    if process.poll() is None:
        process.terminate()
    remove_record(root, port, process.pid)
    print(f"em-browser review did not start; the end of {rel(log, root)}:", file=sys.stderr)
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]:
        print(f"  {line}", file=sys.stderr)
    return 1


def stop(root: Path, port: int) -> int:
    """D5: stop the background server recorded for ``port``; never another program."""
    record = read_record(root, port)
    if record is None:
        print(f"not-found: no em-browser review server on port {port} in this project", file=sys.stderr)
        return 1
    pid = int(record["pid"])
    if not alive(pid):
        remove_record(root, port)
        print(f"port {port}: the server (pid {pid}) had already stopped; removed its pid file")
        return 0
    if not is_review_server(pid):
        remove_record(root, port)
        print(f"conflict: pid {pid} is no longer an em-browser review server; it was left alone and the outdated "
              f"pid file removed", file=sys.stderr)
        return 1
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 5
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    remove_record(root, port, pid)
    print(f"stopped em-browser review on port {port} (pid {pid}); log kept: {record.get('log')}")
    return 0


def running(root: Path) -> list[dict]:
    """The background servers of the project that are still running; outdated pid files are removed."""
    folder = Path(root) / ".em-browser"
    servers = []
    for path in sorted(folder.glob("review-*.pid")) if folder.exists() else []:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if alive(int(record["pid"])) and is_review_server(int(record["pid"])):
            servers.append(record)
        else:
            path.unlink(missing_ok=True)
    return servers


def status(root: Path) -> int:
    servers = running(root)
    if not servers:
        print("no em-browser review server is running in this project")
        return 0
    for s in servers:
        print(f"port {s['port']}  pid {s['pid']}  {s['url']}  review {rel(Path(s['review']), root)}  "
              f"log {rel(Path(s['log']), root)}")
    return 0


def rel(path: Path | None, root: Path) -> str:
    if path is None:
        return ""
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve()))
    except ValueError:
        return str(path)
