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

- The PC only opens connections: to these two hosts, `github.com` and `api.github.com`. The timer alone starts it. The unit cannot
  `bind` or `listen`.
- `guard.mjs` replaces `fetch` in the build scripts: fixed hosts, no redirects, no address in a private network, a size limit. The
  ridership script takes its download address out of an answer; without the guard that answer could point into the home network.
  This is a check inside the Node process, not a firewall: systemd's `IPAddressDeny` silently does nothing for user services.
- Each step has its own sandbox without a home folder. The steps that download and check do not see the GitHub key; the step that
  has it gets only checked files.
- What runs is the installed copy, never code from `main`: a push to GitHub must not run anything at home. So a change of a
  build script, `guard.mjs` or `refresh.py` needs the install step again.
- A file replaces the old one only if its shape is right and its counts are near the old ones (`check_*` in `refresh.py`). Otherwise the old
  file stays. A new date alone is not a change.
- The issue and the journal hold our own words, never text from an answer. The scripts' output stays in `work/logs`.

## What a commit on `main` does

It ships. Vercel publishes the website, and GitHub's `Deploy API` rebuilds and restarts the API, because the path is
`frontend/public/data/**`. **Both ship all of `main`**, also earlier commits that were held back from the API with `[skip ci]`.
(The old workflow never restarted the API: pushes with GitHub's own workflow token start no workflows.)

The job pushes straight to `main`, as the workflow did. Nobody reviews 800 data files a month, and an unmerged PR would leave the data old.

## What happens when

| | |
|---|---|
| A source fails or looks wrong | Its old file stays, the others are committed. One issue, *Monthly data refresh: a source fails*, names it and why. |
| It is down for months | One try a month; the same issue is updated and says since when. The next run without a failure closes it. |
| No network, GitHub down, push refused | Nothing is published; it tries again the next day. |
| Killed halfway, PC off | The next run starts from nothing. The month counts as done only after the push and the issue. |
| Two runs at once | The second one stops at the lock. |
| `main` moved meanwhile | The commit goes on top, never forced. If the data itself changed on `main`, the run stops and tries again the next day. |

So the timer ticks daily from the 3rd, and `refresh.py` stops at once when the month is done. A plain monthly timer would count a killed run as done.

In January and February the ridership may fail with "too little data": İBB's new yearly file has too few days then. It closes itself.

## Install, on the PC

Needs `bwrap`, `git`, Node.js under `~/.nvm` and `gh` in `~/bin`, logged in. From an up-to-date checkout of `main`:

```bash
install -D -m 644 -t ~/.local/lib/dolumu-refresh refresh/refresh.py refresh/guard.mjs
install -D -m 644 -t ~/.local/lib/dolumu-refresh/scripts frontend/scripts/build-*.mjs
install -m 644 refresh/systemd/dolumu-refresh.* ~/.config/systemd/user/
mkdir -p -m 700 ~/.local/state/dolumu-refresh
systemctl --user daemon-reload
systemctl --user start --no-block dolumu-refresh.service && journalctl --user -fu dolumu-refresh.service   # publishes; about 20 minutes
systemctl --user enable --now dolumu-refresh.timer
```

Never give `StateDirectory=` the name of a folder in `~/.config`, such as one that holds a key: on the first start systemd 254 and newer
links the state folder to that folder. It happened with the feed. This unit has no folder there, and `mkdir` makes the state folder first.

The key is the PC's own `gh` login, read-only in the publish step. It can write to all of Faruk's repos; a token for this repo
only (contents and issues) would be narrower.

Undo: `systemctl --user disable --now dolumu-refresh.timer; systemctl --user stop dolumu-refresh.service`. Bad data: revert the commit.

## Watching it

`~/.local/state/dolumu-refresh/state.json` names the last month done. The unit is failed only when nothing could be published:
`journalctl --user -u dolumu-refresh.service`. To run it again in the same month, delete `state.json` and start the service.

```bash
python3 -I refresh/refresh.py "$(mktemp -d)" --dry-run      # fetch and check, publish nothing, no key
python3 -m unittest discover -s refresh/test                # offline tests
node --test refresh/test/*.test.mjs
```
