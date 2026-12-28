"""Which settings must not be shown."""
import re

HIDDEN = "<hidden>"
SECRET_NAME = re.compile(r"password|passwd|passphrase|token|secret|webhook|credential|api[_-]?key|(?:(?<![a-z])|rcon)pass(?![a-z])", re.IGNORECASE)
SECRET_VALUE = re.compile(r"(?P<name>[\w.]*(?:" + SECRET_NAME.pattern + r")[\w.]*[\"']?[ \t]*[=:][ \t]*)(?P<value>\S[^\r\n]*)",
                          re.IGNORECASE)


def is_secret(name):
    return bool(SECRET_NAME.search(name))


def redact(text):
    """The text with the value of every 'name = value' or 'name: value' hidden whose name says that it is a secret."""
    return SECRET_VALUE.sub(lambda match: match["name"] + HIDDEN, text)
