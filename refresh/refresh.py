#!/usr/bin/python3 -I
"""Monthly refresh of the transit snapshots in frontend/public/data, from a machine in Türkiye (README.md).

    refresh.py STATE_DIR              fetch, check, commit, push, keep the issue; at most once a month
    refresh.py STATE_DIR --dry-run    fetch and check only

This process handles no downloaded data. Each step runs in its own sandbox and sees only what it needs:

    clone     github.com, no key          -> repo/      main as it is now
    fetch     the two İBB hosts, no key   -> new/       the four build scripts behind guard.mjs
    check     no key                      -> good/      only complete, plausible files get here
    publish   github.com, the key         repo/ + good/ -> one commit on main, one issue
"""
import fcntl
import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata

SLUG = "farukkamcici/doluMu"
REMOTE = f"https://github.com/{SLUG}.git"
DATA = "frontend/public/data"
ISSUE = "Monthly data refresh: a source fails"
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
    near("stops", len(codes), len(old["stops"]))
    near("lines", len(lines), len({call[:-2] for stop in old["stops"] for call in stop[5].split(" ")}))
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
        for part in route["coords"]:
            for lng, lat in part:
                need(type(lng) in (int, float) and type(lat) in (int, float) and abs(lng) <= 180 and abs(lat) <= 90, "position")
                points += 1
                outside += not in_region(lat, lng)
    need(outside <= points * 0.05, "positions outside the region")  # İETT has a few stray points (0, 0)
    return points


def check_topology(new: dict, old: dict) -> str:
    def stations(topology):
        return [station for line in topology["lines"].values() for station in line["stations"]]

    need(has_keys(new, "metadata lines") and has_keys(new["metadata"], "generated_at source total_lines total_stations"), "file shape")
    need(is_text(new["metadata"]["generated_at"], 30) and is_text(new["metadata"]["source"]), "metadata")
    for code, line in new["lines"].items():
        need(has_keys(line, "id name description description_en color first_time last_time is_active stations"), "line")
        need(re.fullmatch(r"[A-Z]{1,3}\d{1,2}[A-Z]?", code) is not None and line["name"] == code and is_int(line["id"], 1, 10**6), "line")
        need(re.fullmatch(r"#[0-9a-f]{6}", line["color"]) is not None and line["is_active"] is True, "line")
        need(all(is_text(line[key]) for key in ("description", "description_en", "first_time", "last_time")), "line")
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
    near("lines", len(new["lines"]), len(old["lines"]))
    near("stations", len(now), len(before))
    near("directions", *(sum(len(s["directions"]) for s in side) for side in (now, before)))
    near("stations with a position", *(sum(s["coordinates"] is not None for s in side) for side in (now, before)))
    return f"{len(new['lines'])} lines, {len(now)} stations"


def check_ridership(new: dict, old: dict) -> str:
    need(has_keys(new, "source year metric metro marmaray") and is_text(new["source"]) and is_text(new["metric"]), "file shape")
    need(is_int(new["year"], old["year"], old["year"] + 5), "year")
    for part, name in (("metro", "metro stations"), ("marmaray", "Marmaray stations")):
        for key, taps in new[part].items():
            need(re.fullmatch(r"\d{1,6}", key) is not None and is_int(taps, 1, 10**6), "station")
        near(name, len(new[part]), len(old[part]))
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
        check = {"bus_stops.json": check_stops, "metro_topology.json": check_topology, "rail_ridership.json": check_ridership}[name]
        summary = check(now, was)
        if content(name, now) == content(name, was):
            return False, summary
        with open(os.path.join(good, name), "xb") as file:
            file.write(data)
        return True, summary

    need(not os.path.islink(after), "file")
    names = os.listdir(after)
    old_names = os.listdir(before)
    near("lines", len(names), len(old_names))
    files, points = {}, 0
    for file_name in names:
        files[file_name] = read_file(os.path.join(after, file_name), 5 * MB)
        points += check_route(file_name, parse(files[file_name]))
    was = {file_name: read_file(os.path.join(before, file_name), 5 * MB) for file_name in old_names}
    near("bytes", sum(map(len, files.values())), sum(map(len, was.values())), 0.8, 1.5)
    summary = f"{len(files)} lines, {points} points"
    if files == was:
        return False, summary
    part = os.path.join(good, name + ".part")
    os.mkdir(part)
    for file_name, data in files.items():
        with open(os.path.join(part, file_name), "xb") as file:
            file.write(data)
    os.rename(part, os.path.join(good, name))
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


# --- clone and publish: the only steps that talk to GitHub ---------------------------------------------------------------


def git(repo: str, *args: str, may_fail: bool = False) -> str | None:
    config = ("core.hooksPath=/dev/null", "http.followRedirects=false", "credential.helper=!gh auth git-credential",
              f"user.name={AUTHOR[0]}", f"user.email={AUTHOR[1]}", "commit.gpgSign=false", "gc.auto=0")  # fmt: skip
    command = ["git", "-C", repo, *(part for entry in config for part in ("-c", entry)), *args]
    done = subprocess.run(command, stdout=subprocess.PIPE, text=True, timeout=600)
    if done.returncode and not may_fail:
        raise Failed(f"git {args[0]} failed")
    return None if done.returncode else done.stdout.strip()


def clone(repo: str) -> None:
    git(repo, "clone", "--quiet", "--depth", "1", "--single-branch", "--branch", "main", REMOTE, repo)


def push_data(repo: str, good: str, report: dict) -> str:
    """One commit with every changed source, on top of whatever main is now. Never forces."""
    changed = [source for source, result in report.items() if result.get("changed")]
    if not changed:
        return "no data changes"
    base = git(repo, "rev-parse", f"HEAD:{DATA}")
    for _ in range(3):
        git(repo, "fetch", "--quiet", "--depth", "1", "origin", "main")
        git(repo, "reset", "--quiet", "--hard", "FETCH_HEAD")
        if git(repo, "rev-parse", f"HEAD:{DATA}") != base:
            raise Failed("the data on main changed during the run")  # the check compared with other files
        for source in changed:
            name = SOURCES[source][1]
            target, origin = os.path.join(repo, DATA, name), os.path.join(good, name)
            if name == "bus_routes":
                shutil.rmtree(target)
                shutil.copytree(origin, target, symlinks=True)
            else:
                shutil.copyfile(origin, target, follow_symlinks=False)
            git(repo, "add", "--all", "--", f"{DATA}/{name}")
        body = "\n".join(f"- {source}: {report[source]['text']}" for source in changed)
        git(repo, "commit", "--quiet", "-m", "chore(data): monthly refresh of transit snapshots", "-m", body)
        if git(repo, "push", "--quiet", "origin", "HEAD:refs/heads/main", may_fail=True) is not None:
            return f"pushed {git(repo, 'rev-parse', '--short', 'HEAD')}: {', '.join(changed)}"
        time.sleep(5)  # main moved between the fetch and the push
    raise Failed("git push failed")


def gh(*args: str) -> str:
    done = subprocess.run(["gh", *args, "-R", SLUG], stdout=subprocess.PIPE, text=True, timeout=120)
    if done.returncode:
        raise Failed(f"gh {args[0]} {args[1]} failed")
    return done.stdout


def keep_issue(report: dict, today: str) -> str:
    """One open issue while a source fails. The repo is public, so only an issue of our own account counts."""
    found = json.loads(gh("issue", "list", "--state", "open", "--author", "@me", "--limit", "200", "--json", "number,title"))
    number = next((str(issue["number"]) for issue in found if issue["title"] == ISSUE), None)
    failing = {source: result for source, result in report.items() if not result["ok"]}
    if not failing:
        if number:
            gh("issue", "close", number, "--comment", f"All {len(report)} sources refreshed on {today}.")
            return f"closed issue #{number}"
        return "no issue needed"
    body = "\n".join([
        "The monthly refresh on the PC (`refresh/README.md`) could not refresh these sources. The app keeps their old data.",
        "",
        *(f"- **{source}**: {result['text']} (failing since {result['since']})" for source, result in failing.items()),
        "",
        f"Last run: {today}. The job updates this issue every month; the next run without a failure closes it.",
    ])  # fmt: skip
    if number:
        gh("issue", "edit", number, "--body", body)
        return f"updated issue #{number}"
    gh("issue", "create", "--title", ISSUE, "--body", body)
    return "opened an issue"


# --- the run -------------------------------------------------------------------------------------------------------------


def sandbox(read: dict[str, str], write: dict[str, str], env: dict[str, str]) -> list[str]:
    """The system read-only and the given paths (inside: outside), nothing else: no home folder, no other process.

    The check needs no network but has it: bwrap calls bind to set up an empty one, and the unit forbids bind.
    """
    command = "/usr/bin/bwrap --unshare-all --share-net --die-with-parent --new-session --clearenv --ro-bind /usr /usr".split()
    command += "--symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 --proc /proc --dev /dev --tmpfs /tmp".split()
    for path in ("/etc/ssl/certs", "/etc/ssl/openssl.cnf", "/etc/resolv.conf", "/etc/nsswitch.conf", "/etc/hosts"):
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
    command = sandbox({"/refresh.py": os.path.abspath(__file__), **read}, write, env or {})
    command += ["/usr/bin/python3", "-I", "/refresh.py", "--step", name]
    done = subprocess.run(command, input=json.dumps(argument), stdout=subprocess.PIPE, text=True, timeout=seconds)
    if done.returncode:
        raise Failed(f"{name} failed")
    return json.loads(done.stdout)


def inside(name: str) -> int:
    argument = json.load(sys.stdin)
    try:
        if name == "clone":
            clone("/repo")
            result = {}
        elif name == "check":
            result = check("/old", "/new", "/good", argument)
        else:
            result = {"data": push_data("/repo", "/good", argument["report"]), "issue": keep_issue(argument["report"], argument["today"])}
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
    command = sandbox(
        {"/tools/node": newest_node(), "/app/guard.mjs": os.path.join(here, "guard.mjs"), f"/app/scripts/{script}": os.path.join(scripts, script)},
        {"/app/public/data": new},
        {},
    )
    command += ["/tools/node", "--max-old-space-size=4096", "--import", "/app/guard.mjs", f"/app/scripts/{script}"]
    # What a script prints can quote an answer, so it stays in a file. Only the guard's own last line is passed on.
    with open(log_path, "w+b") as output:
        try:
            code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output, stderr=output, timeout=seconds).returncode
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
    try:
        with open(path, encoding="utf-8") as file:
            state = json.load(file)
        return {"month": str(state["month"]), "since": {s: str(state["since"][s]) for s in SOURCES if s in state["since"]}}
    except (OSError, ValueError, TypeError, KeyError):
        return {"month": "", "since": {}}


def write_state(path: str, state: dict) -> None:
    with open(path + ".tmp", "w", encoding="utf-8") as file:
        json.dump(state, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(path + ".tmp", path)


def run(directory: str, dry: bool) -> None:
    state_path = os.path.join(directory, "state.json")
    state, today = read_state(state_path), time.strftime("%Y-%m-%d")
    if state["month"] == today[:7] and not dry:
        return
    # Always from nothing: a run that was killed leaves no half state to repair.
    work = os.path.join(directory, "work")
    shutil.rmtree(work, ignore_errors=True)
    repo, new, good, logs = (os.path.join(work, name) for name in ("repo", "new", "good", "logs"))
    for path in (repo, good, logs):
        os.makedirs(path)

    # First, so that without a network nothing else is tried. The repo is public: no key needed.
    step("clone", None, {}, {"/repo": repo})
    old = os.path.join(repo, DATA)
    shutil.copytree(old, new, symlinks=True)

    report = {}
    for source, (script, _, _) in SOURCES.items():
        started = time.monotonic()
        why = fetch(source, new, os.path.join(logs, script + ".log"))
        report[source] = {"ok": why is None, "text": why or ""}
        log(source, f"{why or 'fetched'} ({time.monotonic() - started:.0f} s)")
    fetched = [source for source in SOURCES if report[source]["ok"]]
    report |= step("check", fetched, {"/old": old, "/new": new}, {"/good": good})
    for source in SOURCES:
        result = report[source]
        if not result["ok"]:
            result["since"] = state["since"].get(source, today)
        log(source, f"{('changed' if result['changed'] else 'unchanged') if result['ok'] else 'keeps its old file'}: {result['text']}")
    if dry:
        log("dry run", f"nothing committed or pushed; the files are in {work}")
        return

    # Only here is the key visible: next to checked files, with the scripts and the downloads out of sight.
    result = step(
        "publish",
        {"report": report, "today": today},
        {"/good": good, "/tools/gh": os.path.expanduser("~/bin/gh"), "/gh/hosts.yml": os.path.expanduser("~/.config/gh/hosts.yml")},
        {"/repo": repo},
        {"GH_CONFIG_DIR": "/gh", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GIT_TERMINAL_PROMPT": "0"},
    )
    log("publish", f"{result['data']}; {result['issue']}")
    write_state(state_path, {"month": today[:7], "since": {source: r["since"] for source, r in report.items() if not r["ok"]}})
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
        except (Failed, OSError, subprocess.TimeoutExpired) as error:
            log("refresh", f"{error if isinstance(error, Failed) else type(error).__name__}; the next day tries again")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
