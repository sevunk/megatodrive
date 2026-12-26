"""Mocked tests for megatodrive.ipynb. No real transfers, no Drive auth."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

REPO = Path(__file__).resolve().parent.parent
LINK = "https://mega" + ".nz/file/AbC123_-x#KEYsecretKEYsecretKEY1"
FOLDER_LINK = "https://mega" + ".nz/folder/XyZ789_-a#KEYsecretKEYsecretKEY2"


def load_cells():
    nb = json.loads((REPO / "megatodrive.ipynb").read_text())
    assert len(nb["cells"]) == 3
    namespace = {"__name__": "megatodrive_cells"}
    sources = []
    for cell in nb["cells"]:
        src = "".join(cell["source"])
        sources.append(src)
        compile(src, "<cell>", "exec")
        exec(compile(src, "<cell>", "exec"), namespace)
    return namespace, sources


NS, SOURCES = load_cells()


class FakeProc:
    def __init__(self, lines=(), returncode=0, on_start=None, interrupt=False):
        self.stdout = io.StringIO("".join(lines))
        self._rc = returncode
        self.terminated = False
        self.killed = False
        if interrupt:
            self.stdout = self._interrupting()
        if on_start:
            on_start()

    def _interrupting(self):
        yield "starting\n"
        raise KeyboardInterrupt

    def wait(self, timeout=None):
        return self._rc

    def poll(self):
        return self._rc

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


def fake_popen_factory(produced=None, returncode=0, lines=(), interrupt=False,
                       record=None):
    """produced: dict relpath -> bytes written into the staging dir."""
    def popen(argv, shell=False, stdout=None, stderr=None, text=None):
        assert shell is False
        assert argv[0] == "mega-get"
        if record is not None:
            record.append(argv)
        staging = Path(argv[2])
        def write():
            for rel, data in (produced or {}).items():
                target = staging / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        return FakeProc(lines=lines, returncode=returncode,
                        on_start=write, interrupt=interrupt)
    return popen


class InstallerTests(unittest.TestCase):
    def _os_release(self, tmp, text):
        path = Path(tmp) / "os-release"
        path.write_text(text)
        return str(path)

    def test_success_ubuntu_2404(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            runner = Mock(side_effect=lambda argv, shell=False:
                          calls.append(argv) or Mock(returncode=0))
            which = Mock(side_effect=[None, "/usr/bin/mega-get"])
            result = NS["install_megacmd"](
                runner=runner, which=which,
                os_release_path=self._os_release(
                    tmp, 'ID=ubuntu\nVERSION_ID="24.04"\n'),
                machine="x86_64",
                fetch=lambda url, dest: Path(dest).write_text("key"))
            self.assertEqual(result, "/usr/bin/mega-get")
            flat = [" ".join(c) for c in calls]
            self.assertTrue(any("apt-get install -y megacmd" in c for c in flat))
            self.assertTrue(any("gpg" in c and "--dearmor" in c for c in flat))

    def test_repeat_setup_no_reinstall(self):
        runner = Mock()
        result = NS["install_megacmd"](
            runner=runner, which=lambda _: "/usr/bin/mega-get")
        self.assertEqual(result, "/usr/bin/mega-get")
        runner.assert_not_called()

    def test_unsupported_distro(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "Unsupported platform"):
                NS["install_megacmd"](
                    runner=Mock(), which=lambda _: None,
                    os_release_path=self._os_release(
                        tmp, 'ID=arch\nVERSION_ID="1"\n'),
                    machine="x86_64", fetch=Mock())

    def test_failed_package_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = Mock(return_value=Mock(returncode=100))
            with self.assertRaisesRegex(RuntimeError, "failed"):
                NS["install_megacmd"](
                    runner=runner, which=lambda _: None,
                    os_release_path=self._os_release(
                        tmp, 'ID=ubuntu\nVERSION_ID="22.04"\n'),
                    machine="x86_64",
                    fetch=lambda url, dest: Path(dest).write_text("key"))


class ValidationTests(unittest.TestCase):
    def test_link_validation(self):
        self.assertEqual(NS["validate_mega_link"](LINK), LINK)
        self.assertEqual(NS["validate_mega_link"](FOLDER_LINK), FOLDER_LINK)
        for bad in ("", "https://example.com/file/x#y",
                    "https://mega" + ".nz/file/AbC123",
                    LINK + " extra", "mega-get " + LINK):
            with self.assertRaises(ValueError):
                NS["validate_mega_link"](bad)

    def test_destination_confined_and_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "MyDrive"
            root.mkdir()
            dest = NS["validate_destination"]("My Folder/sub dir", root)
            self.assertTrue(dest.is_dir())
            self.assertIn("My Folder", str(dest))
            with self.assertRaises(ValueError):
                NS["validate_destination"]("../escape", root)
            with self.assertRaises(ValueError):
                NS["validate_destination"]("/etc", root)

    def test_redact_key(self):
        out = NS["redact"](f"downloading {LINK} now", LINK)
        self.assertNotIn("KEYsecret", out)
        self.assertIn("#<key>", out)

    def test_basename_validation(self):
        self.assertEqual(NS["validate_basename"]("a b.txt"), "a b.txt")
        for bad in ("../x", "a/b", "..", ""):
            with self.assertRaises(ValueError):
                NS["validate_basename"](bad)


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "MyDrive"
        self.root.mkdir()
        self.which = lambda _: "/usr/bin/mega-get"
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, popen, dest="Downloads", **kw):
        return NS["run_transfer"](kw.pop("link", LINK), dest,
                                  drive_root=self.root, popen=popen,
                                  which=self.which,
                                  log=self.logs.append, **kw)

    def test_file_success_spaces_and_args(self):
        record = []
        result = self.run_it(
            fake_popen_factory({"my file.bin": b"12345"}, record=record),
            dest="My Downloads")
        self.assertEqual(result["status"], "completed")
        self.assertEqual((self.root / "My Downloads" / "my file.bin").read_bytes(),
                         b"12345")
        self.assertEqual(record[0][1], LINK)  # raw URL, no shlex quoting
        self.assertNotIn("'", record[0][2])

    def test_folder_success(self):
        result = self.run_it(
            fake_popen_factory({"Album/a.txt": b"a", "Album/b.txt": b"bb"}),
            link=FOLDER_LINK)
        self.assertEqual(result["status"], "completed")
        self.assertTrue((self.root / "Downloads" / "Album" / "b.txt").is_file())

    def test_nonzero_exit_partial_kept_not_moved(self):
        result = self.run_it(
            fake_popen_factory({"partial.bin": b"x"}, returncode=3))
        self.assertEqual(result["status"], "failed")
        self.assertFalse((self.root / "Downloads" / "partial.bin").exists())
        staging = list((self.root / "Downloads" / ".megatodrive-staging").rglob("partial.bin"))
        self.assertEqual(len(staging), 1)

    def test_no_output_is_incomplete_unverified(self):
        result = self.run_it(fake_popen_factory({}))
        self.assertEqual(result["status"], "incomplete-unverified")

    def test_conflict_skip_default_preserves_existing(self):
        dest = self.root / "Downloads"
        dest.mkdir()
        (dest / "f.bin").write_bytes(b"original")
        result = self.run_it(fake_popen_factory({"f.bin": b"new"}))
        self.assertEqual(result["skipped"], ["f.bin"])
        self.assertEqual((dest / "f.bin").read_bytes(), b"original")

    def test_conflict_rename(self):
        dest = self.root / "Downloads"
        dest.mkdir()
        (dest / "f.bin").write_bytes(b"original")
        result = self.run_it(fake_popen_factory({"f.bin": b"new"}),
                             conflict="Rename")
        self.assertEqual(result["files"], ["f (1).bin"])
        self.assertEqual((dest / "f.bin").read_bytes(), b"original")
        self.assertEqual((dest / "f (1).bin").read_bytes(), b"new")

    def test_retry_no_duplicate_download(self):
        first = self.run_it(fake_popen_factory({"f.bin": b"data"}))
        self.assertEqual(first["status"], "completed")
        popen = Mock(side_effect=AssertionError("must not download again"))
        second = self.run_it(popen)
        self.assertEqual(second["status"], "completed")
        self.assertEqual(second["note"], "verified from job state")

    def test_safe_rename_single_file(self):
        result = self.run_it(fake_popen_factory({"orig.bin": b"d"}),
                             rename_to="renamed file.bin")
        self.assertEqual(result["files"], ["renamed file.bin"])
        self.assertTrue((self.root / "Downloads" / "renamed file.bin").is_file())

    def test_rename_rejected_for_multiple(self):
        result = self.run_it(
            fake_popen_factory({"a.bin": b"1", "b.bin": b"2"}),
            rename_to="x.bin")
        self.assertEqual(result["status"], "incomplete-unverified")
        self.assertFalse((self.root / "Downloads" / "x.bin").exists())

    def test_cancellation_only_own_job(self):
        holder = {}
        def popen(argv, shell=False, stdout=None, stderr=None, text=None):
            proc = FakeProc(interrupt=True)
            holder["proc"] = proc
            return proc
        result = self.run_it(popen)
        # No verified MEGAcmd transfer tag: stop is unconfirmed.
        self.assertEqual(result["status"], "incomplete-unverified")
        self.assertTrue(holder["proc"].terminated)

    def test_logs_redact_key(self):
        self.run_it(fake_popen_factory({"f.bin": b"d"},
                                       lines=[f"GET {LINK}\n"]))
        self.assertFalse(any("KEYsecret" in line for line in self.logs))


class SourceGuardTests(unittest.TestCase):
    def test_no_dangerous_patterns(self):
        joined = "\n".join(SOURCES)
        for banned in ("ocr.py", "pkill", "printdebug", "shell=True",
                       "shlex.quote", "ignore-quota-warn", "Debian_9",
                       "LOCALAPPDATA", "urlretrieve(hCode"):
            self.assertNotIn(banned, joined, banned)

    def test_three_cells_compile(self):
        self.assertEqual(len(SOURCES), 3)
        for src in SOURCES:
            compile(src, "<cell>", "exec")


if __name__ == "__main__":
    unittest.main()


class HotfixRegressionTests(TransferTests):
    def test_existing_probe_byte_identical(self):
        probe = self.root / ".megatodrive-write-test"
        probe.write_bytes(b"user-data\x00\xff")
        NS["verify_drive_root"](self.root)
        self.assertEqual(probe.read_bytes(), b"user-data\x00\xff")
        leftovers = [p for p in self.root.iterdir()
                     if p.name.startswith(".megatodrive-write-test-")]
        self.assertEqual(leftovers, [])

    def test_old_partial_not_published(self):
        dest = self.root / "Downloads"
        old = dest / ".megatodrive-staging" / NS["_job_key"](LINK) / "attempt-old"
        old.mkdir(parents=True)
        (old / "stale.bin").write_bytes(b"stale")
        result = self.run_it(fake_popen_factory({"fresh.bin": b"fresh"}))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["files"], ["fresh.bin"])
        self.assertFalse((dest / "stale.bin").exists())
        self.assertTrue((old / "stale.bin").exists())  # preserved separately

    def test_folder_retry_no_duplicate_rename_mode(self):
        first = self.run_it(
            fake_popen_factory({"Album/a.txt": b"a", "Album/b.txt": b"bb"}),
            link=FOLDER_LINK, conflict="Rename")
        self.assertEqual(first["status"], "completed")
        popen = Mock(side_effect=AssertionError("must not download again"))
        second = self.run_it(popen, link=FOLDER_LINK, conflict="Rename")
        self.assertEqual(second["status"], "completed")
        self.assertFalse((self.root / "Downloads" / "Album (1)").exists())

    def test_conflict_race_never_overwrites(self):
        dest = self.root / "Downloads"
        dest.mkdir()
        def popen(argv, shell=False, stdout=None, stderr=None, text=None):
            staging = Path(argv[2])
            (staging / "f.bin").write_bytes(b"new")
            (dest / "f.bin").write_bytes(b"raced-in")  # appears after check
            return FakeProc()
        result = self.run_it(popen)
        self.assertEqual(result["skipped"], ["f.bin"])
        self.assertEqual((dest / "f.bin").read_bytes(), b"raced-in")

    def test_invalid_state_rejected(self):
        dest = self.root / "Downloads"
        dest.mkdir()
        (dest / ".megatodrive-state.json").write_text(
            json.dumps({"x": {"completed": [{"name": "../evil", "size": 1}]}}))
        with self.assertRaises(ValueError):
            self.run_it(fake_popen_factory({"f.bin": b"d"}))

    def test_symlink_staging_rejected(self):
        dest = self.root / "Downloads"
        dest.mkdir()
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        os.symlink(outside, dest / ".megatodrive-staging")
        with self.assertRaises(ValueError):
            self.run_it(fake_popen_factory({"f.bin": b"d"}))

    def test_silent_subprocess_timeout(self):
        import time as _time
        class SilentProc(FakeProc):
            def __init__(self):
                self.stdout = io.StringIO("")
                self._rc = None
                self.terminated = False
                self.killed = False
            def poll(self):
                return self._rc
            def wait(self, timeout=None):
                self._rc = -15
                return self._rc
        holder = {}
        def popen(argv, shell=False, stdout=None, stderr=None, text=None):
            # real pipe that stays silent: use os.pipe read end
            r, w = os.pipe()
            holder["w"] = w
            proc = SilentProc()
            proc.stdout = os.fdopen(r, "r")
            holder["proc"] = proc
            return proc
        start = _time.monotonic()
        result = self.run_it(popen, timeout=1)
        elapsed = _time.monotonic() - start
        os.close(holder["w"])
        self.assertLess(elapsed, 5)
        self.assertEqual(result["status"], "incomplete-unverified")
        self.assertTrue(holder["proc"].terminated)
        self.assertEqual(result["files"], [])

    def test_unconfirmed_cancellation_not_published(self):
        def popen(argv, shell=False, stdout=None, stderr=None, text=None):
            Path(argv[2], "f.bin").write_bytes(b"partial")
            return FakeProc(interrupt=True)
        result = self.run_it(popen)
        self.assertEqual(result["status"], "incomplete-unverified")
        self.assertFalse((self.root / "Downloads" / "f.bin").exists())

    def test_verified_cancellation(self):
        def popen(argv, shell=False, stdout=None, stderr=None, text=None):
            return FakeProc(interrupt=True)
        result = self.run_it(popen, cancel_verifier=lambda proc: True)
        self.assertEqual(result["status"], "cancelled")


class GapRegressionTests(TransferTests):
    def test_rename_to_internal_name_blocked(self):
        with self.assertRaisesRegex(ValueError, "Reserved"):
            self.run_it(fake_popen_factory({"f.bin": b"payload"}),
                        rename_to=".megatodrive-state.json")
        dest = self.root / "Downloads"
        self.assertFalse((dest / ".megatodrive-state.json").exists())

    def test_publish_internal_name_blocked_file_and_ledger_intact(self):
        result = self.run_it(
            fake_popen_factory({".megatodrive-state.json": b"payload"}))
        self.assertEqual(result["status"], "incomplete-unverified")
        self.assertEqual(result["files"], [])
        dest = self.root / "Downloads"
        # Ledger was not created over the download, download kept staged.
        self.assertFalse((dest / ".megatodrive-state.json").exists())
        staged = list((dest / ".megatodrive-staging").rglob(
            ".megatodrive-state.json"))
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0].read_bytes(), b"payload")

    def test_symlinked_job_folder_rejected(self):
        dest = self.root / "Downloads"
        staging = dest / ".megatodrive-staging"
        staging.mkdir(parents=True)
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        os.symlink(outside, staging / NS["_job_key"](LINK))
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.run_it(fake_popen_factory({"f.bin": b"d"}))
        self.assertEqual(list(outside.iterdir()), [])

    def _pipe_proc(self, write_bytes, close_write):
        import time as _time
        holder = {}
        class PipeProc(FakeProc):
            def __init__(self, read_fd):
                self.stdout = os.fdopen(read_fd, "rb")
                self._rc = None
                self.terminated = False
                self.killed = False
            def poll(self):
                return self._rc
            def wait(self, timeout=None):
                if self._rc is None and timeout is not None:
                    raise subprocess.TimeoutExpired("mega-get", timeout)
                if self._rc is None:
                    self._rc = -15
                return self._rc
            def terminate(self):
                self.terminated = True
                self._rc = -15
        def popen(argv, shell=False, stdout=None, stderr=None, text=None):
            r, w = os.pipe()
            if write_bytes:
                os.write(w, write_bytes)
            if close_write:
                os.close(w)
            else:
                holder["w"] = w
            proc = PipeProc(r)
            holder["proc"] = proc
            return proc
        start = _time.monotonic()
        result = self.run_it(popen, timeout=1)
        elapsed = _time.monotonic() - start
        if "w" in holder:
            os.close(holder["w"])
        return result, elapsed, holder["proc"]

    def test_no_newline_output_respects_deadline(self):
        result, elapsed, proc = self._pipe_proc(b"progress without newline",
                                                close_write=False)
        self.assertLess(elapsed, 5)
        self.assertEqual(result["status"], "incomplete-unverified")
        self.assertTrue(proc.terminated)
        self.assertEqual(result["files"], [])

    def test_closed_stdout_respects_deadline(self):
        result, elapsed, proc = self._pipe_proc(b"done\n", close_write=True)
        self.assertLess(elapsed, 5)
        self.assertEqual(result["status"], "incomplete-unverified")
        self.assertTrue(proc.terminated)
        self.assertEqual(result["files"], [])
