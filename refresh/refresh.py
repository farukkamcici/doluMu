#!/usr/bin/python3 -I
"""Monthly refresh of the transit snapshots in frontend/public/data, from a machine in Türkiye (README.md).

    refresh.py STATE_DIR              fetch, check, commit, push, keep the issue; until the month is done
    refresh.py STATE_DIR --dry-run    fetch and check only

This process handles no downloaded data. Each step runs in its own sandbox and sees only what it needs:

    clone     github.com, no key          -> repo/      main as it is now
    fetch     the two İBB hosts, no key   -> new/       the four build scripts behind guard.mjs
    check     no network, no key          -> good/      only complete, plausible files get here
    commit    no network, no key          good/ -> repo/, unless main holds commits that are not released
    push      github.com, the deploy key  repo/ -> main

The issue comes last, from this process with the PC's gh login.
"""
import fcntl
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import time
import unicodedata
from fnmatch import fnmatchcase

SLUG = "farukkamcici/doluMu"
REMOTE = f"https://github.com/{SLUG}.git"
PUSH = f"git@github.com:{SLUG}.git"
KEY = os.path.expanduser("~/.config/dolumu-push/id_ed25519")  # a deploy key: it can write to this repo only
HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"  # api.github.com/meta
SSH = f"ssh -F none -i /key -o IdentitiesOnly=yes -o BatchMode=yes -o HostKeyAlgorithms=ssh-ed25519 -o KnownHostsCommand='/usr/bin/echo github.com {HOST_KEY}'"
# A commit message with one of these starts no deploy.
SKIPPED = re.compile(r"\[(skip ci|ci skip|no ci|skip actions|actions skip)\]|^skip-checks: ?true$", re.M | re.I)
DATA = "frontend/public/data"
ISSUE = "Monthly data refresh: not complete"
AUTHOR = ("DoluMu data refresh", "153227378+farukkamcici@users.noreply.github.com")
MB = 1024 * 1024

# Source: build script, what it writes, time limit in seconds (guard.mjs lets one request a second through).
SOURCES = {
    "Bus stops": ("build-bus-stops.mjs", "bus_stops.json", 45 * 60),
    "Bus route geometry": ("build-bus-routes.mjs", "bus_routes", 20 * 60),
    "Metro topology": ("build-metro-topology.mjs", "metro_topology.json", 20 * 60),
    "Rail station ridership": ("build-rail-ridership.mjs", "rail_ridership.json", 15 * 60),
}
GUARD_LINE = re.compile(rb"^guard: ((?:(?:api|data)\.ibb\.gov\.tr: )?(?:HTTP \d{3}|[a-z -]{1,40}))$", re.M)


class Failed(Exception):
    """The text is ours alone: it goes to the log and into a public issue."""


# --- check: old/ and new/ -> good/ ---------------------------------------------------------------------------------------


def need(ok: bool, what: str) -> None:
    if not ok:
        raise Failed(f"unexpected {what}")


def near(what: str, new: int, old: int, low: float = 0.9, high: float = 1.25) -> None:
    """The scripts have fixed floors; this compares with the file that would be replaced."""
    if not low * old <= new <= high * old:
        raise Failed(f"{what}: {new}, before {old}")


def same(what: str, new: set, old: set) -> None:
    """The same things as before, not only as many."""
    left = len(new & old)
    if left < 0.9 * len(old):
        raise Failed(f"{what}: {left} of {len(old)} old ones left")
    near(what, len(new), len(old))


def is_text(value, limit: int = 300) -> bool:
    """Shown on the website: no tag can start, no control characters (metro directions are named "A->B")."""
    return isinstance(value, str) and len(value) <= limit and not any(c == "<" or unicodedata.category(c) in ("Cc", "Cs") for c in value)


def is_int(value, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def in_region(lat, lng) -> bool:
    return type(lat) in (int, float) and type(lng) in (int, float) and 40 <= lat <= 42.5 and 26.5 <= lng <= 31


def has_keys(value, keys: str) -> bool:
    return isinstance(value, dict) and set(value) == set(keys.split())


def read_file(path: str, limit: int) -> bytes:
    """A plain file only, never through a link."""
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        info = os.fstat(file.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_size <= limit, "file")
        return file.read()


def parse(data: bytes):
    def refuse(_):
        raise ValueError

    return json.loads(data, parse_constant=refuse)


def check_stops(new: dict, old: dict) -> str:
    need(has_keys(new, "source updatedAt stops") and is_text(new["source"]) and is_text(new["updatedAt"], 10), "file shape")
    codes, lines = set(), set()
    for stop in new["stops"]:
        code, name, lat, lng, district, calls, flags = stop
        need(is_text(code, 20) and is_text(name) and is_text(district) and is_int(flags, 0, 7), "stop")
        need(in_region(lat, lng), "stop position")
        need(is_text(calls, 5000) and calls != "" and all(call[-2:] in (":G", ":D") for call in calls.split(" ")), "lines at a stop")
        codes.add(code)
        lines.update(call[:-2] for call in calls.split(" "))
    need(len(codes) == len(new["stops"]), "duplicate stop")
    same("stops", codes, {stop[0] for stop in old["stops"]})
    same("lines", lines, {call[:-2] for stop in old["stops"] for call in stop[5].split(" ")})
    for bit in (1, 2, 4):
        near(f"stops with facility {bit}", *(sum(stop[6] & bit > 0 for stop in side["stops"]) for side in (new, old)), 0.8, 2)
    return f"{len(codes)} stops, {len(lines)} lines"


def check_route(name: str, line: dict) -> int:
    """Returns the number of points."""
    need(has_keys(line, "code name variants") and is_text(line["code"], 20) and is_text(line["name"]), "line")
    need(name == re.sub(r"[^A-Za-z0-9-]", lambda c: f"_{ord(c[0]):x}", line["code"]) + ".json", "file name")
    need(isinstance(line["variants"], list) and line["variants"] != [], "line without a route")
    points = outside = 0
    for route in line["variants"]:
        need(has_keys(route, "id dir depar name lengthM durationS ring coords"), "route")
        need(is_text(route["id"], 60) and is_text(route["depar"], 20) and is_text(route["name"]) and route["dir"] in ("G", "D"), "route")
        need(is_int(route["lengthM"], 0, 10**6) and is_int(route["durationS"], 0, 10**6) and type(route["ring"]) is bool, "route")
        need(route["coords"] != [] and all(len(set(map(tuple, part))) > 1 for part in route["coords"]), "route without a shape")
        for part in route["coords"]:
            for lng, lat in part:
                need(type(lng) in (int, float) and type(lat) in (int, float) and abs(lng) <= 180 and abs(lat) <= 90, "position")
                points += 1
                outside += not in_region(lat, lng)
    need(outside <= points * 0.05, "positions outside the region")  # İETT has a few stray points (0, 0)
    return points


def stations(topology: dict) -> list[dict]:
    return [station for line in topology["lines"].values() for station in line["stations"]]


def check_topology(new: dict, old: dict) -> str:
    need(has_keys(new, "metadata lines") and has_keys(new["metadata"], "generated_at source total_lines total_stations"), "file shape")
    need(is_text(new["metadata"]["generated_at"], 30) and is_text(new["metadata"]["source"]), "metadata")
    for code, line in new["lines"].items():
        need(has_keys(line, "id name description description_en color first_time last_time is_active stations"), "line")
        need(re.fullmatch(r"[A-Z]{1,3}\d{1,2}[A-Z]?", code) is not None and line["name"] == code and is_int(line["id"], 1, 10**6), "line")
        need(re.fullmatch(r"#[0-9a-f]{6}", line["color"]) is not None and line["is_active"] is True, "line")
        need(all(is_text(line[key]) for key in ("description", "description_en", "first_time", "last_time")), "line")
        need(len({station["name"] for station in line["stations"]}) == len(line["stations"]), "duplicate station")
        for station in line["stations"]:
            need(has_keys(station, "id name description order coordinates accessibility directions"), "station")
            need(is_int(station["id"], 1, 10**6) and is_int(station["order"], 0, 10**4), "station")
            need(is_text(station["name"]) and is_text(station["description"]), "station")
            at = station["coordinates"]
            need(at is None or has_keys(at, "lat lng") and in_region(at["lat"], at["lng"]), "station position")
            access = station["accessibility"]
            need(has_keys(access, "elevator escalator wc babyRoom masjid") and all(type(v) is bool for v in access.values()), "station")
            for direction in station["directions"]:
                need(has_keys(direction, "id name") and is_int(direction["id"], 1, 10**6) and is_text(direction["name"]), "direction")
    now, before = stations(new), stations(old)
    need(new["metadata"]["total_lines"] == len(new["lines"]) and new["metadata"]["total_stations"] == len(now), "metadata")
    need(len({station["id"] for station in now}) == len(now), "duplicate station")
    same("lines", set(new["lines"]), set(old["lines"]))
    same("stations", *({station["id"] for station in side} for side in (now, before)))
    near("directions", *(sum(len(s["directions"]) for s in side) for side in (now, before)))
    near("stations with a position", *(sum(s["coordinates"] is not None for s in side) for side in (now, before)))
    return f"{len(new['lines'])} lines, {len(now)} stations"


def check_ridership(new: dict, old: dict, known: dict[str, set[str]]) -> str:
    need(has_keys(new, "source year metric metro marmaray") and is_text(new["source"]) and is_text(new["metric"]), "file shape")
    need(is_int(new["year"], old["year"], old["year"] + 5), "year")
    for part, name in (("metro", "metro stations"), ("marmaray", "Marmaray stations")):
        for key, taps in new[part].items():
            need(key in known[part], "unknown station")
            need(is_int(taps, 1, 10**6), "entries")
        same(name, set(new[part]), set(old[part]))
        near(f"entries, {name}", sum(new[part].values()), sum(old[part].values()), 0.5, 2)
    return f"{len(new['metro'])} metro and {len(new['marmaray'])} Marmaray stations, {new['year']}"


def content(name: str, value: dict) -> dict:
    """Without the date of the run: a new date alone is not a change."""
    if name == "bus_stops.json":
        return {**value, "updatedAt": None}
    if name == "metro_topology.json":
        return {**value, "metadata": {**value["metadata"], "generated_at": None}}
    return value


def check_source(name: str, old: str, new: str, good: str) -> tuple[bool, str]:
    """Copies the new files to `good` if they are in order and differ. Returns whether they do, and a summary."""
    before, after = os.path.join(old, name), os.path.join(new, name)
    if name != "bus_routes":
        data = read_file(after, 20 * MB)
        was, now = parse(read_file(before, 20 * MB)), parse(data)
        if name == "rail_ridership.json":  # after the topology in SOURCES, so a station that is new this month is known
            topologies = [path for path in (os.path.join(folder, "metro_topology.json") for folder in (old, good)) if os.path.exists(path)]
            marmaray = parse(read_file(os.path.join(old, "marmaray_stations.json"), MB))["stations"]
            known = {str(station["id"]) for path in topologies for station in stations(parse(read_file(path, 20 * MB)))}
            summary = check_ridership(now, was, {"metro": known, "marmaray": {str(station["order"]) for station in marmaray}})
        else:
            summary = {"bus_stops.json": check_stops, "metro_topology.json": check_topology}[name](now, was)
        if content(name, now) == content(name, was):
            return False, summary
        with open(os.path.join(good, name), "xb") as file:
            file.write(data)
        return True, summary

    need(not os.path.islink(after), "file")
    names = os.listdir(after)
    old_names = os.listdir(before)
    same("lines", set(names), set(old_names))
    files, points = {}, 0
    for file_name in names:
        files[file_name] = read_file(os.path.join(after, file_name), 5 * MB)
        points += check_route(file_name, parse(files[file_name]))
    was = {file_name: read_file(os.path.join(before, file_name), 5 * MB) for file_name in old_names}
    near("bytes", sum(map(len, files.values())), sum(map(len, was.values())), 0.8, 1.5)
    summary = f"{len(files)} lines, {points} points"
    if files == was:
        return False, summary
    os.mkdir(os.path.join(good, name))
    for file_name, data in files.items():
        with open(os.path.join(good, name, file_name), "xb") as file:
            file.write(data)
    return True, summary


def check(old: str, new: str, good: str, sources: list[str]) -> dict:
    report = {}
    for source in sources:
        try:
            changed, summary = check_source(SOURCES[source][1], old, new, good)
            report[source] = {"ok": True, "changed": changed, "text": summary}
        except Failed as error:
            report[source] = {"ok": False, "text": f"check: {error}"}
        except Exception as error:  # any: the data is not ours, and one source must not stop the others
            report[source] = {"ok": False, "text": f"check: unexpected content ({type(error).__name__})"}
    return report


# --- clone, commit, push -------------------------------------------------------------------------------------------------


def git(repo: str, *args: str) -> str:
    config = ("core.hooksPath=/dev/null", "core.quotePath=false", "http.followRedirects=false", "credential.helper=",
              f"user.name={AUTHOR[0]}", f"user.email={AUTHOR[1]}", "commit.gpgSign=false", "gc.auto=0")  # fmt: skip
    command = ["git", "-C", repo, *(part for entry in config for part in ("-c", entry)), *args]
    done = subprocess.run(command, stdout=subprocess.PIPE, text=True, timeout=600)
    if done.returncode:
        raise Failed(f"git {args[0]} failed")
    return done.stdout.strip()


def clone(repo: str) -> None:
    git(repo, "clone", "--quiet", "--single-branch", "--branch", "main", REMOTE, repo)


def waiting(repo: str) -> list[str]:
    """Commits on main with a skip mark that no later `released:` commit covers: a push would ship them too (README.md).

    First parents only: what a merge brought in was never on main on its own.
    """
    ours = [f"{DATA}/{name}" + "/*" * (name == "bus_routes") for _, name, _ in SOURCES.values()]
    history = git(repo, "log", "--first-parent", "--diff-merges=first-parent", "--no-renames", "--name-only", "--format=%x00%H%x00%B%x00")
    held = []
    for sha, message, names in zip(*[iter(history.split("\0")[1:])] * 3):
        others = [name for name in names.split("\n") if name and not any(fnmatchcase(name, path) for path in ours)]
        if others and SKIPPED.search(message):
            held.append(sha)
        if message.startswith("released:"):
            break
    return held


def hashes(source: str, old: str, good: str) -> list[str]:
    """Of the source's file or folder on main, and of the checked one. Empty if anything is missing."""
    found = []
    try:
        for path in (os.path.join(folder, SOURCES[source][1]) for folder in (old, good)):
            files = [os.path.join(path, name) for name in sorted(os.listdir(path))] if os.path.isdir(path) else [path]
            parts = [(os.path.basename(file), hashlib.sha256(read_file(file, 20 * MB)).hexdigest()) for file in files]
            found.append(hashlib.sha256(json.dumps(parts).encode()).hexdigest())
    except (Failed, OSError):
        return []
    return found


def put(source: str, origin: str, target: str) -> None:
    name = SOURCES[source][1]
    origin, target = os.path.join(origin, name), os.path.join(target, name)
    if name == "bus_routes":
        shutil.rmtree(target)
        shutil.copytree(origin, target, symlinks=True)
    else:
        shutil.copyfile(origin, target, follow_symlinks=False)


def commit(repo: str, good: str, changed: dict[str, str]) -> dict:
    """One commit with every changed source on the main that was cloned, or the commits it has to wait for."""
    held = waiting(repo)
    if held or not changed:
        return {"waiting": held, "commit": None}
    for source in changed:
        put(source, good, os.path.join(repo, DATA))
    git(repo, "add", "--all", "--", DATA)
    body = "\n".join(f"- {source}: {text}" for source, text in changed.items())
    git(repo, "commit", "--quiet", "-m", "chore(data): monthly refresh of transit snapshots", "-m", body)
    return {"waiting": [], "commit": git(repo, "rev-parse", "HEAD")}


def push(repo: str, sha: str) -> None:
    """Never forced: if main moved since the clone, GitHub refuses it."""
    git(repo, "push", "--quiet", PUSH, f"{sha}:refs/heads/main")


# --- the issue -----------------------------------------------------------------------------------------------------------


def gh(*args: str) -> str:
    done = subprocess.run([os.path.expanduser("~/bin/gh"), *args, "-R", SLUG], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, timeout=120)
    if done.returncode:
        raise Failed(f"gh {args[0]} {args[1]} failed")
    return done.stdout


def keep_issue(failing: dict[str, tuple[bool, str]], held: list[str], today: str) -> None:
    """One issue while something is not refreshed. The repo is public: only our words, source names, dates and commits.

    It is found by its title, so a run that is killed right after opening it leaves nothing behind.
    """
    found = json.loads(gh("issue", "list", "--state", "open", "--author", "@me", "--search", f'in:title "{ISSUE}"', "--json", "number,title"))
    numbers = [str(issue["number"]) for issue in found if issue["title"] == ISSUE]
    if not failing and not held:
        for number in numbers:
            gh("issue", "close", number, "--comment", f"Complete on {today}.")
        return
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in held):
        raise Failed("unexpected commit name")
    body = ["The monthly refresh on the PC (`refresh/README.md`) is not complete. The app keeps the old data.", ""]
    for source, (retry, since) in failing.items():
        body.append(f"- **{source}**: {'could not be fetched' if retry else 'refused by the check'} (since {since})")
    if held:
        body += ["- Checked data waits, because no `released:` commit on `main` covers these yet:", *(f"  - {sha}" for sha in held)]
    body += ["", f"Last try: {today}. The details are in the journal on the PC. The job updates this issue and closes it."]
    if numbers:
        gh("issue", "edit", numbers[0], "--body", "\n".join(body))
    else:
        gh("issue", "create", "--title", ISSUE, "--body", "\n".join(body))


# --- the run -------------------------------------------------------------------------------------------------------------


def no_sockets() -> int:
    """A system call filter for bwrap, as an open file: whoever runs behind it cannot make a socket, so has no network.

    Not an empty network namespace: bwrap calls bind to set one up, and the unit forbids bind.
    """
    allow, refuse, kill = 0x7FFF0000, 0x00050001, 0x80000000  # refuse: EPERM
    program = [
        (0x20, 0, 0, 4), (0x15, 1, 0, 0xC000003E), (0x06, 0, 0, kill),  # anything but x86-64
        (0x20, 0, 0, 0), (0x35, 3, 0, 0x40000000), (0x15, 2, 0, 41), (0x15, 1, 0, 425),  # x32 calls, socket, io_uring_setup
        (0x06, 0, 0, allow), (0x06, 0, 0, refuse),
    ]  # fmt: skip
    file = os.memfd_create("filter")
    os.write(file, b"".join(struct.pack("HBBI", *line) for line in program))
    os.lseek(file, 0, os.SEEK_SET)
    return file


def run_in(box: list[str], command: list[str], offline: bool, **options) -> subprocess.CompletedProcess:
    if not offline:
        return subprocess.run([*box, *command], **options)
    file = no_sockets()
    try:
        return subprocess.run([*box, "--seccomp", str(file), *command], pass_fds=[file], **options)
    finally:
        os.close(file)


def sandbox(read: dict[str, str], write: dict[str, str], env: dict[str, str]) -> list[str]:
    """The system read-only and the given paths (inside: outside), nothing else: no home folder, no other process."""
    command = "/usr/bin/bwrap --unshare-all --share-net --die-with-parent --new-session --clearenv --ro-bind /usr /usr".split()
    command += "--symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 --proc /proc --dev /dev --tmpfs /tmp".split()
    for path in ("/etc/ssl/certs", "/etc/ssl/openssl.cnf", "/etc/resolv.conf", "/etc/nsswitch.conf", "/etc/hosts", "/etc/passwd"):
        command += ["--ro-bind", path, path]
    for inside, outside in read.items():
        command += ["--ro-bind", outside, inside]
    for inside, outside in write.items():
        command += ["--bind", outside, inside]
    for name, value in {"PATH": "/usr/bin:/tools", "HOME": "/tmp", "LANG": "C.UTF-8", **env}.items():
        command += ["--setenv", name, value]
    return [*command, "--chdir", "/"]


def newest_node() -> str:
    found = glob.glob(os.path.expanduser("~/.nvm/versions/node/v*/bin/node"))
    if not found:
        raise Failed("no Node.js under ~/.nvm")
    return max(found, key=lambda path: [int(n) for n in re.findall(r"\d+", path.split("/")[-3])])


def step(name: str, argument: object, read: dict[str, str], write: dict[str, str], env: dict[str, str] | None = None, seconds: int = 1800) -> dict:
    """Runs a step of this file in a sandbox; the argument goes in and the result comes out as JSON."""
    box = sandbox({"/refresh.py": os.path.abspath(__file__), **read}, write, env or {})
    command = ["/usr/bin/python3", "-I", "/refresh.py", "--step", name]
    offline = name not in ("clone", "push")
    done = run_in(box, command, offline=offline, input=json.dumps(argument), stdout=subprocess.PIPE, text=True, timeout=seconds)
    if done.returncode:
        raise Failed(f"{name} failed")
    return json.loads(done.stdout)


def inside(name: str) -> int:
    argument = json.load(sys.stdin)
    result = {}
    try:
        if name == "clone":
            clone("/repo")
        elif name == "check":
            result = check("/old", "/new", "/good", argument)
        elif name == "commit":
            result = commit("/repo", "/good", argument)
        else:
            push("/repo", argument)
    except Failed as error:
        log(name, str(error))
        return 1
    print(json.dumps(result))
    return 0


def fetch(source: str, new: str, log_path: str) -> str | None:
    """Runs one build script on the copy in `new`. Returns why it failed, or None."""
    script, _, seconds = SOURCES[source]
    here = os.path.dirname(os.path.abspath(__file__))
    scripts = next(p for p in (os.path.join(here, "scripts"), os.path.join(here, "../frontend/scripts")) if os.path.isdir(p))
    box = sandbox(
        {"/tools/node": newest_node(), "/app/guard.mjs": os.path.join(here, "guard.mjs"), f"/app/scripts/{script}": os.path.join(scripts, script)},
        {"/app/public/data": new},
        {},
    )
    command = ["/tools/node", "--max-old-space-size=4096", "--import", "/app/guard.mjs", f"/app/scripts/{script}"]
    # What a script prints can quote an answer, so it stays in a file. Only the guard's own last line is passed on.
    with open(log_path, "w+b") as output:
        try:
            code = run_in(box, command, offline=False, stdin=subprocess.DEVNULL, stdout=output, stderr=output, timeout=seconds).returncode
        except subprocess.TimeoutExpired:
            return f"not finished after {seconds // 60} minutes"
        if code == 0:
            return None
        output.seek(max(0, output.seek(0, os.SEEK_END) - 64 * 1024))
        said = GUARD_LINE.findall(output.read())
    return said[-1].decode() if said else f"the script stopped (exit {code}): too little data or an unexpected answer"


def log(name: str, what: str) -> None:
    print(f"{name}: {what}", file=sys.stderr, flush=True)


def read_state(path: str) -> dict:
    """done: the last month that is complete. results: of `month`, per source. since: first day of a failure."""
    shape = {"ok": bool, "retry": bool, "changed": bool, "text": str, "hashes": list}
    try:
        with open(path, encoding="utf-8") as file:
            state = json.load(file)
        if (
            {key: type(value) for key, value in state.items()} == {"done": str, "month": str, "results": dict, "since": dict}
            and {*state["results"], *state["since"]} <= set(SOURCES)
            and all({key: type(value) for key, value in result.items()} == shape for result in state["results"].values())
            and all(re.fullmatch(r"\d{4}-\d\d-\d\d", day) for day in state["since"].values())
        ):
            return state
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {"done": "", "month": "", "results": {}, "since": {}}


def write_state(path: str, state: dict) -> None:
    with open(path + ".tmp", "w", encoding="utf-8") as file:
        json.dump(state, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(path + ".tmp", path)


def run(directory: str, dry: bool) -> None:
    state_path, today = os.path.join(directory, "state.json"), time.strftime("%Y-%m-%d")
    state = read_state("" if dry else state_path)
    if state["done"] == today[:7]:
        return
    if not dry and not os.path.isfile(KEY):
        raise Failed("no deploy key (refresh/README.md)")
    if state["month"] != today[:7]:
        state |= {"month": today[:7], "results": {}}
    results, since = state["results"], state["since"]

    def save() -> None:
        if not dry:
            write_state(state_path, state)

    # Only good/ stays from the day before: files that were checked and could not be pushed yet.
    work = os.path.join(directory, "dry" if dry else "work")
    repo, new, good, logs = (os.path.join(work, name) for name in ("repo", "new", "good", "logs"))
    for path in (repo, new, logs):
        shutil.rmtree(path, ignore_errors=True)
    for path in (repo, logs):
        os.makedirs(path)

    # First, so that without a network nothing else is tried. The repo is public: no key needed.
    step("clone", None, {}, {"/repo": repo})
    old = os.path.join(repo, DATA)
    shutil.copytree(old, new, symlinks=True)

    # Kept data counts only while it and the file on main are still the ones that were compared.
    kept = [s for s in SOURCES if s in results and results[s]["changed"] and results[s]["hashes"] == hashes(s, old, good) != []]
    nothing_yet = not any(result["ok"] for result in results.values())
    todo = [s for s in SOURCES if nothing_yet or s not in results or results[s]["retry"] or results[s]["changed"] and s not in kept]
    for source in kept:
        put(source, good, new)
    shutil.rmtree(good, ignore_errors=True)
    os.mkdir(good)
    for source in todo:
        started = time.monotonic()
        why = fetch(source, new, os.path.join(logs, SOURCES[source][0] + ".log"))
        results[source] = {"ok": why is None, "retry": why is not None, "changed": False, "text": why or "", "hashes": []}
        log(source, f"{why or 'fetched'} ({time.monotonic() - started:.0f} s)")
    ready = [source for source in SOURCES if source in kept or source in todo and results[source]["ok"]]
    for source, result in step("check", ready, {"/old": old, "/new": new}, {"/good": good}).items():
        results[source] = {"retry": False, "changed": False, "hashes": hashes(source, old, good), **result}
    for source in SOURCES:
        result = results[source]
        if result["ok"]:
            since.pop(source, None)
        else:
            since.setdefault(source, today)
        log(source, f"{('changed' if result['changed'] else 'unchanged') if result['ok'] else 'keeps its old file'}: {result['text']}")
    save()

    changed = {} if dry else {source: results[source]["text"] for source in SOURCES if results[source]["changed"]}
    held = []
    if changed or dry:
        made = step("commit", changed, {"/good": good}, {"/repo": repo})
        held = made["waiting"]
        log("commit", f"waits for a released: commit after {' '.join(held)}" if held else "main holds nothing back")
    if dry:
        log("dry run", f"nothing committed or pushed; the files are in {work}")
        return
    if changed and not held:
        step("push", made["commit"], {"/repo": repo, "/key": KEY}, {}, {"GIT_SSH_COMMAND": SSH})
        log("push", f"{made['commit']}: {', '.join(changed)}")
        for source in changed:
            results[source]["changed"] = False
        save()

    failing = {source: (results[source]["retry"], since[source]) for source in SOURCES if not results[source]["ok"]}
    keep_issue(failing, held, today)
    if not held and len(failing) < len(SOURCES) and not any(retry for retry, _ in failing.values()):
        state["done"] = today[:7]
        save()
        shutil.rmtree(work)


def main(args: list[str]) -> int:
    if len(args) == 2 and args[0] == "--step":
        return inside(args[1])
    if len(args) not in (1, 2) or args[1:] not in ([], ["--dry-run"]) or args[0].startswith("-"):
        print("usage: refresh.py STATE_DIR [--dry-run]", file=sys.stderr)
        return 2
    with open(os.path.join(args[0], "lock"), "w", encoding="ascii") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("refresh", "another run is still going")
            return 0
        try:
            run(args[0], dry=len(args) == 2)
        except (Failed, OSError, subprocess.SubprocessError) as error:
            log("refresh", f"{error if isinstance(error, Failed) else type(error).__name__}; the next day tries again")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
