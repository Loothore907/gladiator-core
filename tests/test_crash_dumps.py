"""`gladiator serve` runs with core dumps off, and with --own-keys it doesn't start without that."""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Run in a child, so the settings it changes are its own. It says what it started with, then starts `gladiator serve`
# and stops it at the first thing serve does after the settings (reading the invites), before any request can come.
CHILD = """
import ctypes, resource, subprocess, sys
sys.path.insert(0, sys.argv[1])
libc = ctypes.CDLL(None)
print(resource.getrlimit(resource.RLIMIT_CORE), libc.prctl(3, 0, 0, 0, 0))  # 3: PR_GET_DUMPABLE
import gladiator
from unittest import mock
def stop(*a, **k):
    kid = subprocess.run([sys.executable, "-c", "import resource; print(resource.getrlimit(resource.RLIMIT_CORE))"],
                         capture_output=True, text=True).stdout.strip()
    print(resource.getrlimit(resource.RLIMIT_CORE), libc.prctl(3, 0, 0, 0, 0), kid)
    raise SystemExit(0)
with mock.patch("engine.serve.read_invites", stop):
    sys.argv = ["gladiator", "serve"]
    gladiator.main()
"""


def _core_on():
    import resource  # not on Windows, where these tests are skipped

    # the child starts with core files allowed up to the hard limit, so the test shows serve turning them off
    hard = resource.getrlimit(resource.RLIMIT_CORE)[1]
    resource.setrlimit(resource.RLIMIT_CORE, (hard, hard))


@unittest.skipUnless(sys.platform == "linux", "Linux settings")
class CrashDumpTests(unittest.TestCase):
    def test_serve_turns_core_files_off_before_anything_else(self):
        done = subprocess.run(
            [sys.executable, "-c", CHILD, str(ROOT)],
            capture_output=True,
            text=True,
            timeout=60,
            preexec_fn=_core_on,
        )
        lines = done.stdout.strip().splitlines()
        self.assertEqual(len(lines), 2, (done.stdout, done.stderr))
        before, after = lines
        # A machine whose hard limit is already 0 can't show the change: fail rather than pass on nothing.
        self.assertFalse(before.startswith("(0, 0)"), "core files were already off: this test would prove nothing")
        self.assertTrue(before.endswith(" 1"), before)  # dumpable at the start
        self.assertEqual(after, "(0, 0) 0 (0, 0)", done.stderr)  # off for it, not dumpable, and off for a child

    def test_own_keys_refuses_to_start_when_a_setting_cant_be_made(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import gladiator; from unittest import mock\n"
            "with mock.patch.object(gladiator, 'no_crash_dumps', lambda: ['not dumpable (errno 1)']), "
            "mock.patch('engine.serve.read_invites', side_effect=AssertionError('went on')):\n"
            "    gladiator.main(['serve', '--own-keys'])\n"
        )
        done = subprocess.run([sys.executable, "-c", code, str(ROOT)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("Not taking visitors' keys: a crash could write one to disk.", done.stderr)
        self.assertIn("not dumpable (errno 1)", done.stderr)
        self.assertNotIn("went on", done.stderr)

    def test_the_image_starts_with_core_files_off(self):
        lines = (ROOT / "docker-entrypoint.sh").read_text(encoding="utf-8").splitlines()
        code = [line for line in lines if line and not line.startswith("#")]
        self.assertEqual(code[:2], ["set -e", "ulimit -c 0"])
