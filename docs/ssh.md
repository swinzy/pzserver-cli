# Servers on other machines

`pz-server` works over SSH by running the same `pz-server` on the server's machine. It uses your normal SSH setup (`~/.ssh/config`, keys, agent) and stores no passwords.

## Set up
1. On your computer, add the server. `--host` is what you would type after `ssh`, `--server` the server's name on that machine:
   ```bash
   pz-server servers add myserver --host ssh:myserver --server zomboid
   ```
2. Run `pz-server hosts install <name>`. It asks, then copies itself to `~/.local/bin/pz-server` on the other machine, which needs Python 3.11 or later. Run it again after an update. `--command /other/path/pz-server` in step 1 changes the place.
3. On the other machine, add or create the server as described in the [README](../README.md).

All commands then work as usual. `mods install` and `files put` send files over, and `files get` and `export` bring files back. Only `servers` has to run on the other machine itself.

A change with `-r` is finished even if the connection breaks in the middle, so the server does not stay stopped.

## Restricted keys
For someone, or a program, that should only do some things. Make a key pair for this alone, and put the public key into `~/.ssh/authorized_keys` on the server's machine, as one line:

```
restrict,from="192.0.2.10",command="$HOME/.local/bin/pz-server -s zomboid serve --read-only" ssh-ed25519 AAAA...
```

What comes after `serve` says what the key may do:

| | `--read-only` | `--no-passwords` | nothing |
|---|---|---|---|
| `status`, `log`; `files list`, `show` and `get`; showing settings, mods and the list of backups | yes | yes | yes |
| Change settings and sandbox options | no | yes, except passwords and tokens | yes |
| Add, install, enable, disable, remove and order mods | no | yes | yes |
| `files put` and `files remove`, only in `data/mod_storage/` | no | yes | yes |
| Show pending changes | yes | yes | yes |
| Make changes `--pending`, cancel or apply them | no | yes, except passwords and tokens | yes |
| `start`, `stop`, `restart`, also `--when-empty` and `--backup` | no | yes | yes |
| `export` without passwords, `backups create` | no | yes | yes |
| Console commands (`send`) | no | only `players`, `save` and `servermsg` | all |
| Set passwords and tokens | no | no | yes |
| Show passwords and tokens | no | no | no |
| `backups get` | with `--allow-backup-download` | no | with `--allow-backup-download` |
| `backups restore` and `delete` | no | no | with `--allow-backup-changes` |

No key gets a shell, port forwarding, file transfer, `servers` or `hosts`. Without `-s zomboid` a key may use all servers that are described there.

### What these limits do not stop
**Read this before you give a key to anyone.**

- **Whoever can add mods can get the passwords.** Mods are programs that run inside the server. A few lines are enough to read `RCONPassword`, the password for joining and the Discord token, and to write them into a log in a form that is not recognised and hidden. This also goes for Workshop mods, because anyone can publish one. So `--no-passwords` prevents accidents: it does not stop someone who means harm. Give it only to people and programs that you trust.
- **A key with nothing after `serve` can take over the game server.** It sees no passwords, but it can set new ones, and console commands can reset any player's password or make anyone an admin.
- **Every key that can change things can do damage,** for example with bad settings or by removing mods. Make backups, and keep copies where the key cannot reach them.
- **Backups hold everything:** settings with their passwords, and all player accounts. Treat a copy like a list of passwords. If one gets into the wrong hands, change all passwords and tokens.
- **Hiding goes by names and known patterns.** Settings count as secret if their name says so, such as `...Password`, `...Token` or `Webhook...`, and the game's own log lines about passwords are known. A mod that keeps a password under another name, or logs it in its own way, is not recognised.
- **Every key, even with `--read-only`, sees personal data:** player names, Steam IDs, IP addresses and chat in the logs.
- `pz-server` itself enforces these limits. The key belongs to the account that runs the server, so this is weaker than a separate account or a read-only mount.

If you think that a key was misused: remove its line from `authorized_keys`, remove mods that you do not know, change the passwords and tokens in the settings and the admins' passwords, and check who is an admin.
