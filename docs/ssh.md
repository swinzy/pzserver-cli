# Servers on other machines

`pz-server` works over SSH by running the same `pz-server` on the server's machine. It uses your normal SSH setup (`~/.ssh/config`, keys, agent) and stores no passwords.

## Set up
1. On your computer, add the server. `--host` is what you would type after `ssh`, `--server` the server's name on that machine:
   ```bash
   pz-server servers add myserver --host ssh:myserver --server zomboid
   ```
2. Run `pz-server hosts install <name>`. It asks, then copies itself to `~/.local/bin/pz-server` on the other machine, which needs Python 3.11 or later. Run it again after an update. `--command /other/path/pz-server` in step 1 changes the place.
3. On the other machine, add or create the server as described in the [README](../README.md).

All commands then work as usual. `mods install` sends the folders over, and `files get` and `export` bring files back. Only `servers` has to run on the other machine itself.

A change with `-r` is finished even if the connection breaks in the middle, so the server does not stay stopped.

## A restricted key
For someone, or a program, that may look but not touch. Make a key pair for this alone, and put the public key into `~/.ssh/authorized_keys` on the server's machine, as one line:

```
restrict,from="192.0.2.10",command="$HOME/.local/bin/pz-server -s zomboid serve --read-only" ssh-ed25519 AAAA...
```

- **Allowed:** `status`, `log`, `config list` and `get`, `sandbox list` and `get`, `mods list`, `files list`, `show` and `get`, `backups list`.
- **Refused:** everything else, also `send`, `export`, `servers` and `--show-secrets`. There is no shell, no port forwarding and no file transfer.
- Without `-s zomboid` the key may read all servers that are described there.
- **What it sees:** passwords and tokens in settings are hidden, and databases, the game's backups, archives, key files and `.env` files are not shown. Logs are shown without the passwords that the game writes into them, but with player names, Steam IDs, IP addresses and chat.
- **To allow changes too,** leave out `--read-only`. The key may then also start and stop the server, change settings and mods, send console commands, export and make backups. It still gets no shell, sees no passwords, and may not use `servers` or `hosts`. Give it only to someone you trust with the server: mods run code there, and console commands can make anyone an admin.
- **Backups** hold all passwords and accounts, so these need an option of their own after `serve`:
  - `--allow-backup-download` also allows `backups get`. It works with `--read-only` too, for a machine that only collects backups.
  - `--allow-backup-changes` also allows `backups restore` and `backups delete`. It does not go with `--read-only`.
- `pz-server` itself enforces these limits. The key belongs to the account that runs the server, so this is weaker than a separate account or a read-only mount.
