import json
from unittest import mock

from helpers import FolderTest, write
from pzserver import Container, Problem

PODMAN = '''#!/bin/sh
cd "$(dirname "$0")"
echo "$@" >> calls
case "$1" in
container) [ "$3" = pz ] || { echo "no such container" >&2; exit 125; }; cat details ;;
stop) cp stopped details ;;
start) cp running details ;;
esac
'''


class ContainerTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.bin = self.folder / "bin"
        write(self.bin / "podman", PODMAN).chmod(0o755)
        self.environment(PATH=f"{self.bin}:/usr/bin:/bin")
        self.details("running", "running")
        self.details("stopped", "exited", 143)
        self.details("details", "running")

    def details(self, file, status, code=0, labels=None):
        write(self.bin / file, json.dumps([{"State": {"Status": status, "ExitCode": code},
                                            "Config": {"Labels": labels}}]))

    def calls(self):
        return [line for line in (self.bin / "calls").read_text().splitlines() if not line.startswith("container")]

    def test_life(self):
        save = mock.Mock()
        container = Container("pz", save=save)
        self.assertTrue(container.is_running())
        self.assertEqual(container.stop(50), "stopped")
        save.assert_called_once_with()
        self.assertFalse(container.is_running())
        self.assertIsNone(container.stop())
        container.start()
        self.assertEqual(self.calls(), ["stop -t 50 pz", "start pz"])
        self.details("stopped", "exited", 137)
        self.assertEqual(container.stop(), "SIGKILL")

    def test_unsaved_world_is_not_stopped(self):
        container = Container("pz", "podman", mock.Mock(side_effect=Problem("RCON is off.")))
        with self.assertRaisesRegex(Problem, "not stopped. RCON is off."):
            container.stop()
        self.assertTrue(container.is_running())
        self.assertEqual(container.stop(force=True), "stopped")

    def test_container_of_a_unit(self):
        self.details("details", "running", labels={"PODMAN_SYSTEMD_UNIT": "zomboid.service"})
        for action in (Container("pz").start, Container("pz").stop):
            with self.assertRaisesRegex(Problem, 'unit = "zomboid.service"'):
                action()

    def test_missing(self):
        with self.assertRaisesRegex(Problem, "no container nope"):
            Container("nope", "podman").state()
