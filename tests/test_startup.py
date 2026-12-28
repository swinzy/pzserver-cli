import threading
import time
from unittest import mock

from helpers import FolderTest, write
from pzserver import Problem, StartTimeout, StartWatch, startup

READY = "*** SERVER STARTED ****\n"


class StartupTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.log = self.data / "server-console.txt"
        self.control = mock.Mock(is_running=mock.Mock(return_value=True))
        patch = mock.patch.object(startup, "POLL_SECONDS", 0.02)
        patch.start()
        self.addCleanup(patch.stop)

    def later(self, *steps):
        def run():
            for text in steps:
                time.sleep(0.1)
                write(self.log, text)
        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join)

    def test_old_log_does_not_count(self):
        write(self.log, "st:1 begin\n" + READY)
        watch = StartWatch(self.control, self.log)
        with self.assertRaises(StartTimeout):
            watch.wait(0.1)
        self.later("", "st:2 begin\n", "st:2 begin\n" + READY)
        begin = time.monotonic()
        watch.wait(5)
        self.assertGreater(time.monotonic() - begin, 0.25)

    def test_no_log_before(self):
        watch = StartWatch(self.control, self.log)
        self.later("st:1\n" + READY)
        watch.wait(5)

    def test_server_that_ends(self):
        write(self.log, "old " + READY)
        watch = StartWatch(self.control, self.log)
        self.control.is_running.return_value = False
        with self.assertRaisesRegex(Problem, r"did not start\.$"):
            watch.wait(5)
        write(self.log, "new\nPassword=abc\nbroken\n")
        with self.assertRaisesRegex(Problem, "<hidden>\nbroken") as caught:
            watch.wait(5)
        self.assertNotIn("abc", str(caught.exception))
