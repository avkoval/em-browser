"""Running the reviewer (examples/em-browser/event-model.yaml, chapter `server`; review 2026-11-30).

These start real processes on free ports. One test per model scenario, named after it.
"""

import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import server_control

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "examples" / "library" / "event-model.yaml"

try:
    import uvicorn  # noqa: F401
except ImportError:  # the [server] extra is not installed
    uvicorn = None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str) -> int:
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.status


@unittest.skipIf(uvicorn is None, "needs the [server] extra")
class Server(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / ".git").mkdir()
        (self.root / "model").mkdir()
        shutil.copy(LIBRARY, self.root / "model" / "event-model.yaml")
        (self.root / "model" / "review.org").write_text("* Decisions\n\n** TODO D1 Something\n", encoding="utf-8")
        self.port = free_port()
        self.processes = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
                process.wait(5)
        record = server_control.read_record(self.root, self.port)
        if record and server_control.alive(record["pid"]):
            os.kill(record["pid"], signal.SIGTERM)

    def em(self, *args, wait=True):
        command = [sys.executable, "-m", "em_browser", *args]
        if wait:
            return subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=30,
                                  env={**os.environ, "PYTHONPATH": str(ROOT)})
        process = subprocess.Popen(command, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.processes.append(process)
        return process

    def review_args(self, *extra):
        return ["review", "model/event-model.yaml", "--review", "model/review.org", "--port", str(self.port), *extra]

    def wait_for_server(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                return get(f"http://127.0.0.1:{self.port}/")
            except OSError:
                time.sleep(0.1)
        self.fail("the server did not start")

    def foreground_output(self, *extra):
        process = self.em(*self.review_args(*extra), wait=False)
        self.wait_for_server()
        get(f"http://127.0.0.1:{self.port}/")
        process.send_signal(signal.SIGINT)
        out, _ = process.communicate(timeout=10)
        return out

    # --- start-review-server -----------------------------------------------------------------------------------
    def test_in_the_foreground_the_terminal_shows_the_address_and_then_only_warnings(self):
        out = self.foreground_output()
        self.assertEqual(out.splitlines()[0], f"em-browser review: http://127.0.0.1:{self.port}/ (Ctrl+C stops)")
        self.assertNotIn("GET /", out)
        self.assertNotIn("INFO", out)

    def test_with_verbose_every_request_is_logged_too(self):
        self.assertIn('"GET / HTTP/1.1" 200', self.foreground_output("--verbose"))

    def test_in_the_background_the_server_detaches_and_logs_to_a_file(self):
        result = self.em(*self.review_args("--background"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"http://127.0.0.1:{self.port}/ in the background", result.stdout)
        self.assertEqual(get(f"http://127.0.0.1:{self.port}/"), 200)
        record = server_control.read_record(self.root, self.port)
        self.assertEqual((record["port"], Path(record["review"]).name), (self.port, "review.org"))
        log = self.root / ".em-browser" / f"review-{self.port}.log"
        time.sleep(0.3)
        self.assertIn('"GET / HTTP/1.1" 200', log.read_text(encoding="utf-8"))

    def test_a_port_already_in_use_is_reported_not_a_traceback(self):
        self.assertEqual(self.em(*self.review_args("--background")).returncode, 0)
        pid = server_control.read_record(self.root, self.port)["pid"]
        result = self.em(*self.review_args())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"port {self.port} is in use (em-browser review, pid {pid}); em-browser review --stop --port "
                      f"{self.port}", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    # Review 2026-12-08 (free port).
    def test_without_a_port_the_server_takes_the_next_free_one_after_8765(self):
        self.assertEqual(self.em(*self.review_args("--background")).returncode, 0)
        pid = server_control.read_record(self.root, self.port)["pid"]
        port, note = server_control.choose_port(self.root, "127.0.0.1", self.port, explicit=False)
        self.assertGreater(port, self.port)
        self.assertEqual(note, f"port {self.port} is in use (em-browser review, pid {pid}); using {port}")
        with socket.socket() as other:              # a port held by another program: no holder in the note
            other.bind(("127.0.0.1", 0))
            other.listen()
            held = other.getsockname()[1]
            port, note = server_control.choose_port(self.root, "127.0.0.1", held, explicit=False)
            self.assertEqual(note, f"port {held} is in use; using {port}")

    def test_in_the_background_the_next_free_port_names_the_log_and_pid_files(self):
        self.assertEqual(self.em(*self.review_args("--background")).returncode, 0)
        shutil.copy(self.root / "model" / "review.org", self.root / "model" / "review-2.org")
        args = ["review", "model/event-model.yaml", "--review", "model/review-2.org", "--background"]
        import em_browser
        cwd = os.getcwd()
        os.chdir(self.root)                         # the detached child starts in the project, as from a terminal
        try:
            with mock.patch("em_browser.DEFAULT_PORT", self.port):
                self.assertEqual(em_browser.serve_review(args[1:]), 0)
        finally:
            os.chdir(cwd)
        records = sorted(p.name for p in (self.root / ".em-browser").glob("review-*.pid"))
        self.assertEqual(len(records), 2, records)
        other = next(int(name[7:-4]) for name in records if name != f"review-{self.port}.pid")
        self.addCleanup(self.em, "review", "model/event-model.yaml", "--stop", "--port", str(other))
        self.assertGreater(other, self.port)
        self.assertTrue((self.root / ".em-browser" / f"review-{other}.log").exists())
        self.assertEqual(get(f"http://127.0.0.1:{other}/"), 200)

    def run_in_project(self, args, **patches):
        """``em-browser`` in-process from the project folder, with the default port moved to this test's port."""
        import em_browser
        cwd, out = os.getcwd(), io.StringIO()
        os.chdir(self.root)
        try:
            with mock.patch("em_browser.DEFAULT_PORT", self.port), redirect_stdout(out):
                code = em_browser.serve_review(args)
        finally:
            os.chdir(cwd)
        return code, out.getvalue()

    def test_a_running_reviewer_of_the_same_model_and_review_is_reused_instead_of_starting_a_second_one(self):
        process = self.em(*self.review_args(), wait=False)
        self.wait_for_server()
        with mock.patch("server_control.open_browser") as opened:
            code, out = self.run_in_project(["model/event-model.yaml", "--review", "model/review.org", "--open"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), f"em-browser review: http://127.0.0.1:{self.port}/ is already running "
                                      f"(pid {process.pid})")
        opened.assert_called_once_with(f"http://127.0.0.1:{self.port}/")
        self.assertEqual(len(list((self.root / ".em-browser").glob("review-*.pid"))), 1)

    def test_a_reviewer_of_the_same_model_with_another_review_file_is_not_reused(self):
        self.em(*self.review_args(), wait=False)
        self.wait_for_server()
        shutil.copy(self.root / "model" / "review.org", self.root / "model" / "review-2.org")
        code, out = self.run_in_project(["model/event-model.yaml", "--review", "model/review-2.org", "--background"])
        other = int(out.split("http://127.0.0.1:", 1)[1].split("/", 1)[0])
        self.addCleanup(self.em, "review", "model/event-model.yaml", "--stop", "--port", str(other))
        self.assertEqual(code, 0)
        self.assertGreater(other, self.port)

    def test_a_foreground_reviewer_is_listed_by_status_and_stopped_by_its_port(self):
        process = self.em(*self.review_args(), wait=False)
        self.wait_for_server()
        record = server_control.read_record(self.root, self.port)
        self.assertEqual((record["pid"], record["mode"], record["log"]), (process.pid, "foreground", None))
        status = self.em("review", "model/event-model.yaml", "--status")
        self.assertIn(f"port {self.port}  pid {process.pid}", status.stdout)
        self.assertIn("foreground", status.stdout)
        self.assertEqual(self.em("review", "model/event-model.yaml", "--stop", "--port", str(self.port)).returncode, 0)
        process.wait(timeout=10)
        self.assertIsNone(server_control.read_record(self.root, self.port))

    def test_when_the_next_twenty_ports_are_in_use_too_the_start_is_refused(self):
        with mock.patch("server_control.port_free", return_value=False):
            with self.assertRaises(SystemExit) as refused:
                server_control.choose_port(self.root, "127.0.0.1", 8765, explicit=False)
        self.assertEqual(str(refused.exception), "ports 8765–8784 are in use; choose another with --port")

    def test_the_log_is_appended_and_moved_aside_when_it_passes_1_mb(self):
        log = server_control.log_file(self.root, self.port)
        log.write_text("x" * (server_control.LOG_LIMIT + 10), encoding="utf-8")
        result = self.em(*self.review_args("--background"))
        self.assertIn("previous log moved to", result.stdout)
        self.assertEqual(log.with_name(log.name + ".1").stat().st_size, server_control.LOG_LIMIT + 10)
        self.assertLess(log.stat().st_size, 10_000)

    def test_the_log_file_stays_inside_the_project(self):
        self.em(*self.review_args("--background"))
        folder = self.root / ".em-browser"
        self.assertTrue((folder / f"review-{self.port}.log").exists())
        self.assertEqual((folder / ".gitignore").read_text(encoding="utf-8"), "*\n")

    # --- stop-review-server ------------------------------------------------------------------------------------
    def test_a_background_server_is_stopped_by_its_port(self):
        self.em(*self.review_args("--background"))
        pid = server_control.read_record(self.root, self.port)["pid"]
        result = self.em("review", "--stop", "--port", str(self.port))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(server_control.alive(pid) and server_control.is_review_server(pid))
        self.assertIsNone(server_control.read_record(self.root, self.port))
        self.assertTrue(server_control.log_file(self.root, self.port).exists())

    def test_a_stale_pid_file_is_cleaned_up(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        server_control.write_record(self.root, self.port, {"pid": dead.pid, "port": self.port})
        result = self.em("review", "--stop", "--port", str(self.port))
        self.assertEqual(result.returncode, 0)
        self.assertIn("had already stopped", result.stdout)
        self.assertIsNone(server_control.read_record(self.root, self.port))

    def test_stopping_a_port_with_no_em_browser_server_is_refused(self):
        result = self.em("review", "--stop", "--port", str(self.port))
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-found", result.stderr)

    def test_a_process_that_is_not_em_browser_is_never_stopped(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.processes.append(other)
        server_control.write_record(self.root, self.port, {"pid": other.pid, "port": self.port})
        result = self.em("review", "--stop", "--port", str(self.port))
        self.assertEqual(result.returncode, 1)
        self.assertIn("conflict", result.stderr)
        self.assertIsNone(other.poll())

    # --- show-server-status ------------------------------------------------------------------------------------
    def test_the_status_lists_the_background_servers_of_the_project(self):
        self.em(*self.review_args("--background"))
        result = self.em("review", "--status")
        self.assertIn(f"port {self.port}", result.stdout)
        self.assertIn(f"http://127.0.0.1:{self.port}/", result.stdout)
        self.assertIn("review model/review.org", result.stdout)

    def test_no_running_server_is_said_plainly(self):
        self.assertEqual(self.em("review", "--status").stdout.strip(),
                         "no em-browser review server is running in this project")


class BrowserOutput(unittest.TestCase):
    def test_the_browser_starts_in_its_own_session_with_its_output_thrown_away(self):
        with mock.patch("server_control.subprocess.Popen") as popen, \
                mock.patch("server_control.shutil.which", return_value="/usr/bin/xdg-open"):
            server_control.open_browser("http://127.0.0.1:8765/")
        kwargs = popen.call_args.kwargs
        self.assertEqual((kwargs["stdout"], kwargs["stderr"]), (subprocess.DEVNULL, subprocess.DEVNULL))
        self.assertTrue(kwargs["start_new_session"])


if __name__ == "__main__":
    unittest.main()
