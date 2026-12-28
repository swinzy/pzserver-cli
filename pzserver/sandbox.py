"""<name>_SandboxVars.lua. Only the values that change are rewritten."""
import re
from dataclasses import dataclass, field
from pathlib import Path

from .errors import Problem
from .textfile import check_range, line_end, read_text, write_text

# The version that game version 42.23.0 writes.
EMPTY = "SandboxVars = {\n    VERSION = 6,\n}\n"
TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<comment>--\[\[.*?\]\]|--[^\n]*)
  | (?P<string>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\[\[.*?\]\])
  | (?P<number>-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)
  | (?P<name>[A-Za-z_]\w*)
  | (?P<symbol>[{}=,;\[\]])
""", re.VERBOSE | re.DOTALL)
CHOICE = re.compile(r"^(-?\d+) = (.+)$", re.MULTILINE)
ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}


@dataclass
class _Option:
    start: int
    end: int
    kind: str
    about: str


@dataclass
class _Table:
    start: int
    close: int = -1
    options: dict = field(default_factory=dict)
    tables: dict = field(default_factory=dict)


def _decode(raw, kind):
    if kind == "name":
        return raw == "true"
    if kind == "number":
        return int(raw) if re.fullmatch(r"-?\d+", raw) else float(raw)
    if raw.startswith("[["):
        return raw[2:-2]
    return re.sub(r"\\(.)", lambda m: ESCAPES.get(m[1], m[1]), raw[1:-1], flags=re.DOTALL)


def _encode(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return '"' + text.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t") + '"'


class SandboxFile:
    """Options are named like Zombies or ZombieLore.Speed."""

    def __init__(self, path, create=False, before_save=None):
        """create: start empty if there is no such file. before_save: called before each save; may raise Problem."""
        self.path = Path(path)
        self._before_save = before_save
        self._load(EMPTY if create and not self.path.exists() else read_text(self.path))

    def _load(self, text):
        self._text = text
        self._root = self._parse()

    def _error(self, position, what):
        line = self._text.count("\n", 0, position) + 1
        return Problem(f"Cannot read {self.path}, line {line}: {what}.")

    def _tokens(self):
        position = 1 if self._text.startswith("\ufeff") else 0
        while position < len(self._text):
            match = TOKEN.match(self._text, position)
            if not match:
                raise self._error(position, "unexpected character")
            if match.lastgroup != "space":
                yield match.lastgroup, match[0], match.start(), match.end()
            position = match.end()

    def _parse(self):
        comments, tokens = [], []
        for kind, text, start, end in self._tokens():
            if kind == "comment":
                comments.append(text.removeprefix("--").strip())
            else:
                tokens.append((kind, text, start, end, "\n".join(comments)))
                comments = []
        tokens.append(("end", "the end of the file", len(self._text), len(self._text), ""))
        index = 0

        def take(*texts):
            nonlocal index
            token = tokens[index]
            if texts and token[1] not in texts:
                raise self._error(token[2], f"expected {' or '.join(texts)}, found {token[1][:30]}")
            index += 1
            return token

        def table():
            nonlocal index
            result = _Table(take("{")[2])
            while tokens[index][1] != "}":
                first = take()
                if first[1] == "[":
                    key = take()
                    name = str(_decode(key[1], key[0]))
                    take("]")
                elif first[0] == "name":
                    name = first[1]
                else:
                    raise self._error(first[2], f"expected a name, found {first[1][:30]}")
                take("=")
                if name in result.options or name in result.tables:
                    raise self._error(first[2], f"{name} is there twice")
                if tokens[index][1] == "{":
                    result.tables[name] = table()
                else:
                    kind, text, start, end, _ = take()
                    if kind not in ("string", "number") and text not in ("true", "false"):
                        raise self._error(start, f"{name} has no simple value")
                    result.options[name] = _Option(start, end, kind, first[4])
                if tokens[index][1] != "}":
                    take(",", ";")
            result.close = take("}")[2]
            return result

        take("SandboxVars")
        take("=")
        root = table()
        if tokens[index][0] != "end":
            raise self._error(tokens[index][2], "unexpected text after the options")
        return root

    def _all(self):
        def walk(table, prefix):
            for name, option in table.options.items():
                yield prefix + name, option
            for name, inner in table.tables.items():
                yield from walk(inner, f"{prefix}{name}.")
        return {name: option for name, option in walk(self._root, "") if name != "VERSION"}

    def _option(self, name):
        option = self._all().get(name)
        if option is None:
            raise Problem(f"There is no {name} in {self.path}. "
                          "Options of a new mod appear after the server has started with it once.")
        return option

    def _get(self, option):
        return _decode(self._text[option.start:option.end], option.kind)

    def __contains__(self, name):
        return name in self._all()

    def get(self, name):
        return self._get(self._option(name))

    def about(self, name):
        """The game's comment above the option, with the meaning of each number; empty if there is none."""
        return self._option(name).about

    def choices(self, name):
        """{number: meaning}, if the option is a choice."""
        return {int(number): meaning.strip() for number, meaning in CHOICE.findall(self.about(name))}

    def items(self):
        return [(name, self._get(option)) for name, option in self._all().items()]

    def set(self, name, value, create=False):
        """The value may be text, which is turned into the type of the option.

        create: add the option if it is not there; the value then needs its real type.
        """
        if name not in self:
            if not create:
                self._option(name)
            self._add(name, value)
            return
        option = self._option(name)
        value = self._convert(name, option, value)
        self._load(self._text[:option.start] + _encode(value) + self._text[option.end:])

    def _convert(self, name, option, value):
        if option.kind == "string":
            return str(value)
        if option.kind == "name":
            if isinstance(value, bool):
                return value
            if value not in ("true", "false"):
                raise Problem(f"{name} has to be true or false.")
            return value == "true"
        text = str(value).strip()
        if isinstance(value, bool) or not re.fullmatch(r"-?(\d+\.?\d*|\.\d+)", text):
            raise Problem(f"{name} has to be a number.")
        number = _decode(text, "number")
        choices = self.choices(name)
        if choices and number not in choices:
            raise Problem(f"{name} has to be one of these: "
                          + ", ".join(f"{key} ({meaning})" for key, meaning in choices.items()) + ".")
        check_range(name, text, option.about)
        # The game writes a decimal point for every option that can have decimals.
        return float(number) if "." in self._text[option.start:option.end] else number

    def _add(self, name, value):
        *groups, last = name.split(".")
        if not all(re.fullmatch(r"[A-Za-z_]\w*", part) for part in (*groups, last)):
            raise Problem(f"Not a valid option name: {name}")
        if not isinstance(value, (bool, int, float, str)):
            raise Problem(f"Not a valid value for {name}.")
        table, depth = self._root, 1
        while groups and groups[0] in table.tables:
            table, depth = table.tables[groups.pop(0)], depth + 1
        if (groups[0] if groups else last) in {**table.options, **table.tables}:
            raise Problem(f"{name} does not fit into {self.path}.")
        end = line_end(self._text)
        lines = [f"{'    ' * (depth + i)}{group} = {{" for i, group in enumerate(groups)]
        lines.append(f"{'    ' * (depth + len(groups))}{last} = {_encode(value)},")
        lines += [f"{'    ' * (depth + i)}}}," for i in reversed(range(len(groups)))]
        # Behind the last entry, which may lack its comma; a comment may follow it.
        last_end = max([o.end for o in table.options.values()] + [t.close + 1 for t in table.tables.values()],
                       default=None)
        head, tail = self._text[:table.close], self._text[table.close:]
        if last_end is not None and not re.match(r"\s*[,;]", self._text[last_end:]):
            head = self._text[:last_end] + "," + self._text[last_end:table.close]
        self._load(head.rstrip(" \t\r\n") + end + end.join(lines) + end + "    " * (depth - 1) + tail)

    def text(self):
        return self._text

    def save(self, backup=True):
        """Returns the path of the backup, or None."""
        if self._before_save:
            self._before_save()
        return write_text(self.path, self._text, backup)
