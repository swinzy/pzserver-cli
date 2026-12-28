"""Errors of this package. Every message is written for the user."""


class Problem(Exception):
    """Something the user has to know about or solve."""


class StartTimeout(Problem):
    """The server is still starting; it was not stopped."""
