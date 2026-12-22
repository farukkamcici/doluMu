# Refresh: the monthly transit snapshots

Rebuilds the files in `frontend/public/data` from İBB's open data once a month: it runs the four build scripts in `frontend/scripts`,
checks what they made and puts it in one commit on `main`. İBB drops connections from outside Türkiye, so it cannot run on GitHub's
machines. Python and Node.js only, no packages. How the production job is installed and operated is documented privately.

| Source | Host | Requests |
|---|---|---|
| Bus stops | `api.ibb.gov.tr` | about 800 |
| Bus route geometry | `data.ibb.gov.tr` | 1 (257 MB) |
| Metro topology | `api.ibb.gov.tr` | about 250 |
| Rail station ridership | both | 3 (15 to 100 MB) |

At most one request a second, about 20 minutes in all.

## The parts

- `refresh.py` runs the steps one after the other: clone, fetch, check, commit, push. Its first lines describe each.
- `guard.mjs` replaces `fetch` in the build scripts: the two hosts above, no redirects, a size limit, one request a second.
- `check_*` in `refresh.py`: a file replaces the old one only if every item in it is right, nearly all old ids are still there and its
  counts are near the old ones. Otherwise the old file stays. A new date alone is not a change.

A source that cannot be fetched or is refused keeps its old file, and the others are committed. One issue, *Monthly data refresh: not
complete*, says so and closes itself. In January and February the ridership may fail: İBB's new yearly file has too few days then.

## What a commit on `main` does

It ships the website and the engine, because the path is `frontend/public/data/**`. **Both ship all of `main`**, also earlier commits that
were held back with `[skip ci]`. So a commit on `main` with a skip mark that touches anything besides the refresh's own data holds the job
back until a later commit whose subject starts with `released:`. Whoever releases `main` writes that commit, after checking that the
server runs `main`'s head; empty and with the mark, it starts no deploy:

```bash
git commit --allow-empty -m "released: the server runs $(git rev-parse --short HEAD) [skip ci]"
```

A forgotten one only delays the data, and the issue names the commits. Bad data: revert the commit.

## Run locally

From a connection in Türkiye. A build script writes its file into `frontend/public/data`:

```bash
node --import ./refresh/guard.mjs frontend/scripts/build-metro-topology.mjs
```

The whole job without publishing (Linux with `bwrap`, `git` and Node.js from nvm), and the offline tests:

```bash
python3 -I refresh/refresh.py "$(mktemp -d)" --dry-run
python3 -m unittest discover -s refresh/test
node --test refresh/test/*.test.mjs
```
