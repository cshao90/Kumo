"""Model swaps must be reversible. Session end releases every reference."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import weakref
import gc

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pkg"))
import contextual


class PlaybackResources(unittest.TestCase):
    def test_final_release_and_ordinary_close(self):
        with patch.dict(sys.modules, {"opencc": Mock()}), patch.object(
            contextual.atexit, "register"
        ) as start, patch.object(contextual.atexit, "unregister") as finish:
            t = contextual.Translator(Path("."), 1)
            t.cuda = ("local",)
            start.assert_called_once_with(t.close)
            swapped = t.server = Mock()
            swapped.poll.return_value = None
            t.close()
            swapped.kill.assert_called_once()
            swapped.wait.assert_called_once()
            self.assertEqual(t.cuda, ("local",))
            finish.assert_not_called()
            exit_server = t.server = Mock()
            exit_server.poll.return_value = 0
            t.dispose()
            finish.assert_called_once_with(t.close)
            exit_server.kill.assert_not_called()
            exit_server.wait.assert_called_once()
            self.assertIsNone(t.server)
            self.assertIsNone(t.cuda)
            self.assertTrue(t.cancel())
            t.dispose()
            exit_server.wait.assert_called_once()

    def test_cleanup_before_server_creation_is_idempotent(self):
        t = object.__new__(contextual.Translator)
        t.dispose()
        t.close()
        t.dispose()
        self.assertIsNone(t.server)
        self.assertFalse(t.cuda_active)
        with self.assertRaises(contextual.Jumped):
            t.start()

    def test_dispose_does_not_allow_relaunch(self):
        with patch.dict(sys.modules, {"opencc": Mock()}):
            t = contextual.Translator(Path("."), 1)
            t.dispose()
            with self.assertRaises(contextual.Jumped):
                t.start()

    def test_finished_session_no_atexit_reference(self):
        with patch.dict(sys.modules, {"opencc": Mock()}):
            t = contextual.Translator(Path("."), 1)
            ref = weakref.ref(t)
            t.dispose()
            del t
            gc.collect()
            self.assertIsNone(ref())
