"""The server's ini file. Only the lines that change are rewritten."""
from pathlib import Path

from .errors import Problem
from .textfile import check_range, line_end, read_text, write_text


class IniFile:
    def __init__(self, path, create=False, before_save=None):
        """create: start empty if there is no such file. before_save: called before each save; may raise Problem."""
        self.path = Path(path)
        self._before_save = before_save
        text = "" if create and not self.path.exists() else read_text(self.path)
        self._end = line_end(text)
        self._lines = text.splitlines(keepends=True) if self._end == "\r\n" else text.split("\n")
        if self._end == "\n":
            # Only "\n" ends a line here; splitlines() would also break at other characters.
            self._lines = [line + "\n" for line in self._lines[:-1]] + ([self._lines[-1]] if self._lines[-1] else [])

    def _positions(self, key):
        return [i for i, line in enumerate(self._lines) if self._key(line) == key]

    @staticmethod
    def _key(line):
        name, equals, _ = line.partition("=")
        return name.strip() if equals and not line.lstrip().startswith("#") else None

    @staticmethod
    def _value(line):
        return line.partition("=")[2].rstrip("\r\n")

    def _position(self, key):
        found = self._positions(key)
        if len(found) > 1:
            raise Problem(f"{key} is {len(found)} times in {self.path}. Remove the extra lines first.")
        return found[0] if found else None

    def __contains__(self, key):
        return bool(self._positions(key))

    def get(self, key):
        position = self._position(key)
        if position is None:
            raise Problem(f"There is no {key} in {self.path}.")
        return self._value(self._lines[position])

    def about(self, key):
        """The game's comment above the key; empty if there is none."""
        position = self._position(key)
        comment = []
        while position and self._lines[position - 1].lstrip().startswith("#"):
            position -= 1
            comment.insert(0, self._lines[position].strip().lstrip("#").strip())
        return "\n".join(comment)

    def items(self):
        return [(self._key(line), self._value(line)) for line in self._lines if self._key(line)]

    def set(self, key, value, create=False):
        """create: add the key if it is not there."""
        value = str(value)
        if any(char in key + value for char in "\r\n") or "=" in key or not key.strip():
            raise Problem(f"The value of {key.strip() or 'a setting'} has to be a single line.")
        position = self._position(key)
        if position is None:
            if not create:
                raise Problem(f"There is no {key} in {self.path}.")
            if self._lines and not self._lines[-1].endswith("\n"):
                self._lines[-1] += self._end
            self._lines.append(f"{key}={value}{self._end}")
            return
        old = self._lines[position]
        now = self._value(old)
        if now.strip() in ("true", "false") and value not in ("true", "false"):
            raise Problem(f"{key} has to be true or false.")
        check_range(key, value, self.about(key))
        self._lines[position] = old[:old.index("=") + 1] + value + old[len(old.rstrip("\r\n")):]

    def remove(self, key):
        """Removes the key and the game's comment above it. The server adds both again with its default."""
        position = self._position(key)
        if position is not None:
            first = position - len(self.about(key).splitlines())
            del self._lines[first:position + 1]

    def text(self):
        return "".join(self._lines)

    def save(self, backup=True):
        """Returns the path of the backup, or None."""
        if self._before_save:
            self._before_save()
        return write_text(self.path, self.text(), backup)
