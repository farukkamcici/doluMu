# Refresh: the monthly transit snapshots, from the PC

İBB drops connections from outside Türkiye, so GitHub's machines could not refresh `frontend/public/data` any more. A
timer on Faruk's PC in Istanbul does it from the 3rd of each month: it runs the four build scripts in `frontend/scripts`, checks what
they made and puts it in one commit on `main`. Python and Node.js only, no packages.

| Source | Host | Requests |
|---|---|---|
| Bus stops | `api.ibb.gov.tr` | about 800 |
| Bus route geometry | `data.ibb.gov.tr` | 1 (257 MB) |
| Metro topology | `api.ibb.gov.tr` | about 250 |
| Rail station ridership | both | 3 (15 to 100 MB) |

At most one request a second, about 20 minutes in all.

## Rules, and why

It runs in a home network that nobody outside may ever reach or steer. So:

- The PC only opens connections: to these two hosts, `github.com` (HTTPS and SSH) and `api.github.com`. The timer alone starts it.
  The unit cannot `bind` or `listen`.
- `guard.mjs` replaces `fetch` in the build scripts: fixed hosts, no redirects, no address in a private network, a size limit. The
  ridership script takes its download address out of an answer; without the guard that answer could point into the home network.
  This is a check inside the Node process, not a firewall: systemd's `IPAddressDeny` silently does nothing for user services.
- Each step has its own sandbox without a home folder. The steps that check the data and make the commit cannot create a socket, so
  they have no network. Only the push sees a key: a deploy key that can write to this repo and nothing else.
- What runs is the installed copy, never code from `main`: a push to GitHub must not run anything at home. So a change of a
  build script, `guard.mjs` or `refresh.py` needs the install step again.
- A file replaces the old one only if every item in it is right, nearly all old ids are still there and its counts are near the old ones
  (`check_*` in `refresh.py`). Otherwise the old file stays. A new date alone is not a change.
- The issue is written last, outside the sandboxes, with the PC's `gh` login. It holds only fixed words, source names, dates and commit
  names; the reasons are in the journal, the scripts' own output in `work/logs`.

## What a commit on `main` does

It ships. Vercel publishes the website, and GitHub's `Deploy API` rebuilds and restarts the API, because the path is
`frontend/public/data/**`. **Both ship all of `main`**, also earlier commits that were held back with `[skip ci]`.
(The old workflow never restarted the API: pushes with GitHub's own workflow token start no workflows.)

Git does not show what a push shipped, so the job does not guess. A commit on `main` with a skip mark that touches anything
besides the refresh's own data holds the job back until a later commit whose subject starts with `released:`. Nothing else clears it.

Whoever releases `main` writes that commit, after checking that the server runs `main`'s head. It only records the fact and,
empty and with the mark, starts no deploy:

```bash
git commit --allow-empty -m "released: the server runs $(git rev-parse --short HEAD) [skip ci]"
```

A forgotten one only delays the data, and the issue names the commits.

The job pushes straight to `main`, as the workflow did. Nobody reviews 800 data files a month, and an unmerged PR would leave the data old.

## What happens when

| | |
|---|---|
| A source cannot be fetched | Its old file stays, the others are committed. The next day tries that source again. |
| A source is refused by the check | Its old file stays. It is tried again next month, or the next day if no source worked at all. |
| Either of them | One issue, *Monthly data refresh: not complete*, says since when. It is updated and closes itself. |
| `main` holds commits without a `released:` | Nothing is pushed and the issue names them. The checked data stays in `work/good` for the next day. |
| Kept data or its file on `main` changed | Their hashes no longer fit: that source is fetched again. |
| No network, GitHub down | Nothing is published; it tries again the next day. |
| Killed halfway, PC off | The next run fetches again what was not pushed. The month counts as done only after the push and the issue. |
| Two runs at once | The second one stops at the lock. |
| `main` moved meanwhile | GitHub refuses the push, it is never forced. The next day tries again with the new `main`. |

So the timer ticks daily from the 3rd, and `refresh.py` stops at once when the month is done. A plain monthly timer would count a killed run as done.

In January and February the ridership may fail: İBB's new yearly file has too few days then. It is asked daily until it has enough.

## Install, on the PC

Needs `bwrap`, `git`, Node.js under `~/.nvm` and `gh` in `~/bin`, logged in. From an up-to-date checkout of `main`:

```bash
install -D -m 644 -t ~/.local/lib/dolumu-refresh refresh/refresh.py refresh/guard.mjs
install -D -m 644 -t ~/.local/lib/dolumu-refresh/scripts frontend/scripts/build-*.mjs
install -d -m 700 ~/.config/dolumu-push
ssh-keygen -q -t ed25519 -N '' -C dolumu-refresh -f ~/.config/dolumu-push/id_ed25519
~/bin/gh repo deploy-key add ~/.config/dolumu-push/id_ed25519.pub -R farukkamcici/doluMu --title dolumu-refresh --allow-write
install -m 644 refresh/systemd/dolumu-refresh.* ~/.config/systemd/user/
mkdir -p -m 700 ~/.local/state/dolumu-refresh
systemctl --user daemon-reload
systemctl --user start --no-block dolumu-refresh.service && journalctl --user -fu dolumu-refresh.service   # publishes; about 20 minutes
systemctl --user enable --now dolumu-refresh.timer
```

The key folder is not called `dolumu-refresh`: when `StateDirectory=` has the name of a folder in `~/.config`, systemd 254 and newer links
the state folder to it on the first start. GitHub removes the deploy key when the `gh` login that added it is revoked.

Undo: `systemctl --user disable --now dolumu-refresh.timer; systemctl --user stop dolumu-refresh.service`, and delete the deploy
key (`gh repo deploy-key list`). Bad data: revert the commit.

## Watching it

`~/.local/state/dolumu-refresh/state.json` names the last month done and the first day of each failure; an invalid one counts as none. The unit is failed only
when GitHub could not be reached or refused: `journalctl --user -u dolumu-refresh.service`. To run it again in the same month, delete
`state.json` and start the service.

```bash
python3 -I refresh/refresh.py "$(mktemp -d)" --dry-run      # fetch and check, publish nothing, no key
python3 -m unittest discover -s refresh/test                # offline
node --test refresh/test/*.test.mjs
```
