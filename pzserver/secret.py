"""Which settings must not be shown."""
import re

HIDDEN = "<hidden>"
SECRET_NAME = re.compile(r"password|passwd|passphrase|token|secret|webhook|credential|api[_-]?key|(?:(?<![a-z])|rcon)pass(?![a-z])", re.IGNORECASE)
SECRET_VALUE = re.compile(r"(?P<name>[\w.]*(?:" + SECRET_NAME.pattern + r")[\w.]*[\"']?[ \t]*[=:][ \t]*)(?P<value>\S[^\r\n]*)",
                          re.IGNORECASE)
# How the game's own logs tell of passwords. The rest of the line goes, because a password may hold spaces.
LOG_VALUES = [re.compile(rf"(?P<name>{start})(?P<value>\S[^\r\n]*)", re.IGNORECASE) for start in (
    r"\b(?:adduser|setpassword)[ \t]+(?:\"[^\"\r\n]*\"|[^\s\"]+)[ \t]+",
    r"\bchangeoption[ \t]+\"?[\w.]*(?:" + SECRET_NAME.pattern + r")[\w.]*\"?[ \t]+",
    r"\bOption : [\w.]*(?:" + SECRET_NAME.pattern + r")[\w.]* is now : ",
    r"\bcreated user [^\r\n]*? with password ",
    r"\bnew password is ",
    r"-adminpassword[ \t]+")]


def is_secret(name):
    return bool(SECRET_NAME.search(name))


def redact(text):
    """The text without passwords and tokens: in 'name = value' and 'name: value', and in the lines of the game's logs."""
    for pattern in (SECRET_VALUE, *LOG_VALUES):
        text = pattern.sub(lambda match: match["name"] + HIDDEN, text)
    return text
