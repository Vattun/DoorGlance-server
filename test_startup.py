"""Integration tests for the shared OCI entrypoint; no real Protect credentials."""
import os
import pty
import select
import socket
import ssl
import http.client
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ENTRY = Path(__file__).resolve().with_name("entrypoint.sh")


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.env = dict(os.environ, DOORGLANCE_DATA_DIR=str(self.data),
                        DOORGLANCE_LISTEN_PORT="8443")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.proc = None
        self.addCleanup(self.stop)

    def start(self):
        self.proc = subprocess.Popen([str(ENTRY), "run"], env=self.env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True)

    def stop(self):
        if self.proc:
            if self.proc.poll() is None:
                self.proc.terminate()
            try:
                self.proc.communicate(timeout=6)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.communicate()
                self.fail("Gateway failed to stop gracefully")
            self.proc = None

    def wait_ready(self):
        ctx = ssl._create_unverified_context()  # synthetic loopback TLS only
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                self.fail("Gateway exited instead of starting")
            try:
                conn = http.client.HTTPSConnection("127.0.0.1", self.port,
                                                  timeout=0.5, context=ctx)
                try:
                    conn.request("GET", "/v1/status")
                    r = conn.getresponse()
                    self.assertEqual(r.status, 401)
                    return
                finally:
                    conn.close()
            except (OSError, http.client.HTTPException):
                time.sleep(0.1)
        self.fail("Gateway did not start after configuration")

    def create_configuration(self):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
                        "-nodes", "-days", "1", "-subj", "/CN=localhost",
                        "-keyout", str(self.data / "gateway.key"),
                        "-out", str(self.data / "gateway.crt")],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        config = dict(controller="https://127.0.0.1:1", camera_id="1" * 24,
                      api_key="synthetic-only", certificate_sha256="2" * 64,
                      stream_url="rtsps://127.0.0.1:7441/test", remote_hostname="example.invalid",
                      app_token="A" * 43, camera_ip="127.0.0.1",
                      bind_address="127.0.0.1", listen_port=self.port, remote_port=8443)
        new = self.data / "gateway.json.new"
        new.write_text(json.dumps(config))
        new.replace(self.data / "gateway.json")

    def test_wait_then_start_and_restart(self):
        self.start()
        self.assertTrue(select.select([self.proc.stdout], [], [], 4)[0])
        self.assertIn("no network listener", self.proc.stdout.readline())
        self.assertIsNone(self.proc.poll())
        with socket.socket() as sock:
            self.assertNotEqual(sock.connect_ex(("127.0.0.1", self.port)), 0)
        self.create_configuration()
        self.wait_ready()
        # Even with a real PTY, a second setup cannot modify a live gateway.
        master, slave = pty.openpty()
        try:
            setup = subprocess.Popen([str(ENTRY), "setup", "--replace"],
                                     env=self.env, stdin=slave, stdout=slave,
                                     stderr=slave)
            os.close(slave)
            slave = None
            self.assertEqual(setup.wait(timeout=5), 75)
            self.assertIn(b"another setup is active", os.read(master, 8192))
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)
        self.stop()
        self.start()
        self.wait_ready()

    def test_setup_refuses_noninteractive_input(self):
        result = subprocess.run([str(ENTRY), "setup"], env=self.env,
                                input="not-a-secret\n", capture_output=True,
                                text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("private interactive terminal", result.stderr)
        self.assertFalse((self.data / "gateway.json").exists())
        self.assertNotIn("not-a-secret", result.stdout + result.stderr)

    def test_qr_is_explicit_terminal_choice(self):
        # Replace Python only for this CLI-flow test; the real QR generation
        # and authenticated gateway are exercised by other tests.
        bin_dir = self.data / "bin"
        bin_dir.mkdir()
        shim = bin_dir / "python3"
        shim.write_text(
            '#!/bin/sh\n'
            'case "$1" in\n'
            'configure.py) echo "Synthetic setup completed";;\n'
            'pair.py) echo "Synthetic QR displayed";;\n'
            '*) exit 42;;\n'
            'esac\n'
        )
        shim.chmod(0o755)
        env = dict(self.env, PATH=str(bin_dir) + ":" + os.environ["PATH"])
        for response, should_show in [(b"n\n", False), (b"y\n", True)]:
            master, slave = pty.openpty()
            process = subprocess.Popen([str(ENTRY), "setup"], env=env,
                                       stdin=slave, stdout=slave, stderr=slave)
            os.close(slave)
            try:
                output = b""
                deadline = time.monotonic() + 10
                while b"[y/N]" not in output and time.monotonic() < deadline:
                    if select.select([master], [], [], 0.1)[0]:
                        output += os.read(master, 8192)
                self.assertIn(b"Show private pairing QR now", output)
                self.assertNotIn(b"Synthetic QR displayed", output)
                os.write(master, response)
                self.assertEqual(process.wait(timeout=10), 0)
                while select.select([master], [], [], 0)[0]:
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output += chunk
                self.assertEqual(b"Synthetic QR displayed" in output, should_show)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                os.close(master)

    def test_unconfigured_shutdown(self):
        self.start()
        self.assertTrue(select.select([self.proc.stdout], [], [], 4)[0])
        self.assertIn("no network listener", self.proc.stdout.readline())
        self.stop()


if __name__ == "__main__":
    unittest.main()
