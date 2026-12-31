# Installing `pz-server`

It needs Python 3.11 or later, and Linux. There are two ways. Use one of them on each machine, not both.

| | Package (RPM) | Single file |
|---|---|---|
| For | Fedora 44 and 45, AlmaLinux and other relatives of Enterprise Linux 10 | everything else, or without root |
| Where | `/usr/bin/pz-server` | `~/.local/bin/pz-server` |
| Update | `sudo dnf upgrade pz-server` | the new file from the [releases](https://github.com/swinzy/pzserver-cli/releases); on other machines `pz-server hosts install NAME` |

Updating or removing `pz-server` never touches servers, their settings, backups or pending changes, and does not restart anything.

## From the single file to the package
The old file comes first in most shells, and keys and units name its path. So change those first, and delete it last.

On the machine with the server:
1. Install the package from COPR as in the [README](../README.md#install), and check it: `/usr/bin/pz-server --version`. The version must not be older than that of `~/.local/bin/pz-server`.
2. In `~/.ssh/authorized_keys`, in each line of a restricted key, replace `$HOME/.local/bin/pz-server` with `/usr/bin/pz-server`. Keep a session open until you have tried the key.
3. If the server's unit applies pending changes, its line becomes `ExecStartPre=-/usr/bin/pz-server -s zomboid pending apply`. It counts from the next start on; run `systemctl --user daemon-reload` if you edited the file by hand.
4. Delete the old file: `rm ~/.local/bin/pz-server`. Shells that are still open need `hash -r`.

On each computer that reaches it over SSH:

5. `pz-server servers edit NAME command /usr/bin/pz-server`. With a restricted key this changes nothing, because the key's own line decides what runs, but it does no harm.

The list of servers, backups and pending changes stay where they are; both use the same folders of the same user.

`pz-server hosts install NAME` copies the single file only to machines without the package. If the package is there, it changes nothing and says so.

## Making a release
1. Set the version in `pzserver/__init__.py` and in `packaging/pz-server.spec`, and add to its `%changelog`.
2. Commit, bring it to `main`, and push the tag `vVERSION`.
3. COPR builds the package in the project `pz-tools` from the tag: package type SCM, clone URL of this repository, committish `main`, spec file `packaging/pz-server.spec`, method "make srpm" (which uses `.copr/Makefile`).
