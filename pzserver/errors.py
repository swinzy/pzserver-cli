"""Errors of this package. Every message is written for the user."""


class Problem(Exception):
    """Something the user has to know about or solve."""


class AlreadyExists(Problem):
    """There is a file already, and it was left as it is."""


class NotAllowed(Problem):
    """This place, or this SSH key, is not for that."""


class ConnectionFailed(Problem):
    """The SSH connection could not be made, or broke."""


class StartTimeout(Problem):
    """The server is still starting; it was not stopped."""
