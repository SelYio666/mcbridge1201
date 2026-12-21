import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import desk
from migration import files, shutdown
from migration.shutdown import classify

JOIN = "[10:00:00] [Server thread/INFO]: Alex joined the game"
STOP = "[10:00:01] [Server thread/INFO]: Stopping server"
SAVE = "[10:00:02] [Server thread/INFO]: ThreadedAnvilChunkStorage: All dimensions are saved"
ERR = "[10:00:03] [Server thread/ERROR]: Exception stopping the server"
FATAL = "[10:00:00] [Server thread/FATAL]: Server crash"
WARN = "[10:00:03] [Server thread/WARN]: Exception stopping the server"
AUTO = "[09:59:59] [Server thread/INFO]: Automatic save"
CHAT = "[10:00:01] [Server thread/INFO]: <Alex> [Server thread/ERROR]: Exception stopping the server [Server thread/FATAL]: boom"
STACK_DH = "\tat com.seibel.distanthorizons.core.wrapper.ServerLevelWrapper.getWorldFolderName(ServerLevelWrapper.java:42)"
STACK_OTHER = "\tat java.lang.Thread.run(Thread.java:1)"

class TestClassify(unittest.TestCase):
    def test_auto_save_before_join(self):
        self.assertEqual(classify([AUTO, JOIN, STOP, SAVE])["state"], "saved")

    def test_missing_stop_marker(self):
        self.assertEqual(classify([JOIN, SAVE])["state"], "incomplete")

    def test_error_before_complete(self):
        self.assertEqual(classify([JOIN, ERR, SAVE])["state"], "stop_before_save")

    def test_error_after_complete(self):
        self.assertEqual(classify([JOIN, STOP, SAVE, ERR])["state"], "stop_after_save")

    def test_warn_is_not_error(self):
        self.assertEqual(classify([JOIN, STOP, SAVE, WARN])["state"], "saved")

    def test_chat_spoof_ignored(self):
        self.assertEqual(classify([JOIN, CHAT])["state"], "incomplete")

    def test_fatal_wins(self):
        self.assertEqual(classify([JOIN, FATAL, STOP, SAVE])["state"], "fatal")

    def test_stack_dh(self):
        r = classify([JOIN, STOP, SAVE, ERR, STACK_DH])
        self.assertEqual(r["state"], "stop_after_save")
        self.assertTrue(r["dh"])

    def test_stack_other(self):
        self.assertFalse(classify([JOIN, STOP, SAVE, ERR, STACK_OTHER])["dh"])

    def test_keys(self):
        self.assertEqual(set(classify([JOIN, STOP, SAVE])), {"state", "dh"})


    def test_prior_save_and_join_do_not_establish_shutdown_save(self):
        self.assertEqual(classify([JOIN, SAVE, STOP, ERR])["state"], "stop_before_save")
        self.assertEqual(classify([JOIN, SAVE, STOP])["state"], "incomplete")
        self.assertEqual(classify([JOIN, STOP, ERR, SAVE])["state"], "stop_before_save")

    def test_session_boundary_cannot_complete_prior_session(self):
        start = "[10:00:00] [Server thread/INFO]: Starting integrated minecraft server version 1.21.1"
        for lines in ([JOIN, STOP, start, SAVE], [JOIN, STOP, JOIN, SAVE], [JOIN, STOP, SAVE, STOP]):
            self.assertEqual(classify(iter(lines))["state"], "multiple")

    def test_stack_must_be_attached_to_error(self):
        for lines in ([STACK_DH, ERR], [ERR, WARN, STACK_DH], [ERR, CHAT, STACK_DH],
                      [ERR, STACK_DH.replace("distanthorizons", "other")]):
            self.assertFalse(classify(lines)["dh"])
        self.assertTrue(classify([ERR, "java.lang.IllegalStateException: unavailable", STACK_OTHER, STACK_DH])["dh"])

    def test_ignores_chat_and_probe_lines(self):
        for event in (JOIN, STOP, SAVE, ERR, FATAL):
            chat = "[10:00:00] [Server thread/INFO]: <Alex> " + event
            self.assertEqual(classify([chat, "JOINED", "SAVE_OK", SAVE])["state"], "incomplete")


class InputTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name).resolve() / "hidden-user.log"

    def test_size_encoding_and_early_exit(self):
        with patch.object(shutdown, "MAX_LINE", 8), patch.object(shutdown, "MAX_TOTAL", 12):
            for raw in (b"abc\x00", b"\xff", b"12345678\n", b"123456\n123456\n"):
                self.log.write_bytes(raw)
                with self.assertRaises(files.Refused):
                    shutdown.inspect_log(self.log)
            self.log.write_bytes(b"abcdefgh")
            self.assertEqual(shutdown.inspect_log(self.log)["state"], "incomplete")
            self.log.write_bytes(b"ok\nbad\xff")
            with patch.object(shutdown, "classify", side_effect=lambda lines: next(lines)):
                with self.assertRaises(files.Refused):
                    shutdown.inspect_log(self.log)

    def test_invalid_source_refused_without_private_filename(self):
        for path in [self.log, self.log.with_suffix(".gz")]:
            with self.assertRaises(files.Refused) as err:
                shutdown.inspect_log(path)
            self.assertNotIn("hidden-user", str(err.exception))

    def test_desktop_summary_redaction_and_lifetime(self):
        self.log.write_text("\n".join((JOIN, STOP, SAVE, ERR, STACK_DH, "private-data")), encoding="utf-8-sig")
        before = files.transfer(self.log)
        session = desk.Desk()
        self.assertEqual(session.handle("shutdown", {"path": str(self.log)})["phase"], "busy")
        for _ in range(300):
            state = session.handle("state", {})
            if state["phase"] != "busy":
                break
            time.sleep(.01)
        self.assertEqual(state["phase"], "done")
        result = state["result"]["shutdown"]
        self.assertEqual(result["state"], "stop_after_save")
        self.assertTrue(result["dh"])
        body = session.documents[state["links"]["shutdown.json"]]
        self.assertEqual(json.loads(body), result)
        for secret in ["hidden-user", "private-data", "Alex", "getWorldFolderName"]:
            self.assertNotIn(secret, body + json.dumps(state))
        self.assertEqual(before, files.transfer(self.log))
        session.handle("shutdown", {"path": str(self.log.with_suffix(".gz"))})
        self.assertNotIn(state["links"]["shutdown.json"], session.documents)
        for _ in range(300):
            if session.handle("state", {})["phase"] != "busy":
                break
            time.sleep(.01)
        self.assertEqual(session.handle("state", {})["phase"], "error")

class InventorySignatureTest(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _inventory(self, *sigs):
        with patch.object(files, "signature", side_effect=sigs) as sig:
            return files.inventory(self.root), sig

    def test_time_change_refused(self):
        with self.assertRaises(files.Refused):
            self._inventory(("t1", 7), ("t2", 7))

    def test_directory_identity_change_refused(self):
        with self.assertRaises(files.Refused):
            self._inventory(("t1", 7), ("t1", 8))

    def test_matching_signatures_not_refused(self):
        reads = 3 if files.WINDOWS else 2
        (tree, stamps), sig = self._inventory(*[("t1", 7)] * reads)
        self.assertEqual(sig.call_count, reads)
        self.assertEqual(set(stamps), {"."})

    def test_directory_change_reasons(self):
        before = (1, 2, 3, 4, 4096, 987, 321)
        for index, label in ((1, "目录标识"), (4, "目录大小"), (5, "修改时间")):
            after = list(before)
            after[index] += 1
            with self.assertRaisesRegex(files.Refused, label):
                self._inventory(before, tuple(after))


if __name__ == "__main__":
    unittest.main()
