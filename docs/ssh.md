# Servers on other machines

`pz-server` works over SSH by running the same `pz-server` on the server's machine. It uses your normal SSH setup (`~/.ssh/config`, keys, agent) and stores no passwords.

## Set up
1. On your computer, write `~/.config/pz-server/<name>.toml`:
   ```toml
   host = "ssh:myserver"   # what you would type after ssh
   server = "zomboid"      # the server's name on that machine; not needed if it has only one
   ```
2. Run `pz-server hosts install <name>`. It asks, then copies itself to `~/.local/bin/pz-server` on the other machine, which needs Python 3.11 or later. Run it again after an update. `command = "/other/path/pz-server"` in the file changes the place.
3. On the other machine, describe the server as for a local one, in `~/.config/pz-server/zomboid.toml`.

All commands then work as usual. `mods install` sends the folders over, and `files get` brings a file back.

A change with `-r` is finished even if the connection breaks in the middle, so the server does not stay stopped.

## A key that may only read
For someone, or a program, that may look but not touch. Make a key pair for this alone, and put the public key into `~/.ssh/authorized_keys` on the server's machine, as one line:

```
restrict,from="192.0.2.10",command="$HOME/.local/bin/pz-server -s zomboid serve --read-only" ssh-ed25519 AAAA...
```

- **Allowed:** `status`, `log`, `config list` and `get`, `sandbox list` and `get`, `mods list`, `files list`, `show` and `get`.
- **Refused:** everything else, also `send` and `--show-secrets`. There is no shell, no port forwarding and no file transfer.
- Without `-s zomboid` the key may read all servers that are described there.
- **What it sees:** passwords and tokens in settings are hidden, and account databases, key files and `.env` files are not shown. Logs are shown as they are, with player names, Steam IDs, IP addresses and chat.
- `pz-server` itself makes sure that nothing is changed. The key belongs to the account that runs the server, so this is weaker than a separate account or a read-only mount.
