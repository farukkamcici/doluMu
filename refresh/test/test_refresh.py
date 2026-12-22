"""Offline: python3 -m unittest discover -s refresh/test. Samples are cut from the real files; GitHub is a local bare repo."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("refresh", os.path.join(HERE, "../refresh.py"))
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)
SAMPLE = os.path.join(HERE, "sample")


def load(path):
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def save(path, value):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(value, file)


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        silent = mock.patch.object(refresh, "log")
        self.log = silent.start()
        self.addCleanup(silent.stop)

    def path(self, *names):
        return os.path.join(self.dir, *names)


class Check(Folder):
    def setUp(self):
        super().setUp()
        shutil.copytree(SAMPLE, self.path("new"))
        os.mkdir(self.path("good"))

    def check(self, source):
        return refresh.check(SAMPLE, self.path("new"), self.path("good"), [source])[source]

    def change(self, name, edit):
        value = load(self.path("new", name))
        edit(value)
        save(self.path("new", name), value)

    def refused(self, source, name, edit, why):
        self.change(name, edit)
        result = self.check(source)
        self.assertFalse(result["ok"])
        self.assertIn(why, result["text"])
        self.assertEqual(os.listdir(self.path("good")), [])

    def test_the_same_files_are_no_change(self):
        report = refresh.check(SAMPLE, self.path("new"), self.path("good"), list(refresh.SOURCES))
        for source, result in report.items():
            self.assertEqual((source, result["ok"], result.get("changed")), (source, True, False), result)
        self.assertEqual(os.listdir(self.path("good")), [])

    def test_a_new_date_alone_is_no_change(self):
        self.change("bus_stops.json", lambda v: v.update(updatedAt="2027-01-03"))
        self.change("metro_topology.json", lambda v: v["metadata"].update(generated_at="2027-01-03T02:00:00.000Z"))
        self.assertFalse(self.check("Bus stops")["changed"])
        self.assertFalse(self.check("Metro topology")["changed"])

    def test_a_changed_file_is_passed_on_byte_for_byte(self):
        self.change("bus_stops.json", lambda v: v["stops"][0].__setitem__(1, "YENİ AD"))
        self.assertTrue(self.check("Bus stops")["changed"])
        self.assertEqual(refresh.read_file(self.path("good", "bus_stops.json"), 10**6), refresh.read_file(self.path("new", "bus_stops.json"), 10**6))

    def test_changed_routes_are_passed_on_whole(self):
        name = sorted(os.listdir(self.path("new", "bus_routes")))[0]
        self.change(f"bus_routes/{name}", lambda v: v["variants"][0].update(lengthM=1))
        self.assertTrue(self.check("Bus route geometry")["changed"])
        self.assertEqual(sorted(os.listdir(self.path("good", "bus_routes"))), sorted(os.listdir(os.path.join(SAMPLE, "bus_routes"))))

    def test_too_small(self):
        self.refused("Bus stops", "bus_stops.json", lambda v: v["stops"].__delitem__(slice(3)), "stops: 17 of 20 old ones left")

    def test_fewer_lines(self):
        self.refused("Bus stops", "bus_stops.json", lambda v: [s.__setitem__(5, "1:G") for s in v["stops"]], "lines: 0 of")

    def test_markup(self):
        self.refused("Bus stops", "bus_stops.json", lambda v: v["stops"][0].__setitem__(1, "<img src=x>"), "unexpected stop")

    def test_far_away(self):
        self.refused("Bus stops", "bus_stops.json", lambda v: v["stops"][0].__setitem__(2, 0), "position")

    def test_wrong_types_name_only_the_error_class(self):
        self.refused("Bus stops", "bus_stops.json", lambda v: v.update(stops=[1]), "unexpected content (TypeError)")

    def test_not_json(self):
        with open(self.path("new", "rail_ridership.json"), "w", encoding="utf-8") as file:
            file.write("<html>secret")
        result = self.check("Rail station ridership")
        self.assertFalse(result["ok"])
        self.assertNotIn("secret", result["text"])

    def test_directions_lost(self):
        def edit(topology):
            for line in topology["lines"].values():
                for station in line["stations"]:
                    station["directions"] = []

        self.refused("Metro topology", "metro_topology.json", edit, "directions: 0, before")

    def test_unknown_field(self):
        self.refused("Metro topology", "metro_topology.json", lambda v: v["lines"]["F1"].update(extra=1), "unexpected line")

    def test_implausible_ridership(self):
        self.refused("Rail station ridership", "rail_ridership.json", lambda v: v["metro"].update({k: 1 for k in v["metro"]}), "entries, metro")

    def test_an_older_year(self):
        self.refused("Rail station ridership", "rail_ridership.json", lambda v: v.update(year=2024), "year")

    def test_a_route_without_a_shape(self):
        name = "bus_routes/" + sorted(os.listdir(self.path("new", "bus_routes")))[0]
        real = load(self.path("new", name))["variants"][0]["coords"]
        for coords in ([], [[]], [real[0][:1]], [[real[0][0], real[0][0]]], [*real, []]):
            self.refused("Bus route geometry", name, lambda v, coords=coords: v["variants"][0].update(coords=coords), "route without a shape")

    def test_a_station_twice(self):
        def same_id(topology):
            first, second, *_ = topology["lines"]["F1"]["stations"]
            second["id"] = first["id"]

        def same_name(topology):
            first, second, *_ = topology["lines"]["F1"]["stations"]
            second.update(id=999, name=first["name"])

        for edit in (same_id, same_name):
            shutil.copy(os.path.join(SAMPLE, "metro_topology.json"), self.path("new"))
            self.refused("Metro topology", "metro_topology.json", edit, "duplicate station")

    def test_ridership_of_an_unknown_station(self):
        for part in ("metro", "marmaray"):
            shutil.copy(os.path.join(SAMPLE, "rail_ridership.json"), self.path("new"))
            self.refused("Rail station ridership", "rail_ridership.json", lambda v, part=part: v[part].update({"99999": 5000}), "unknown station")

    def test_ridership_of_a_station_that_is_new_this_month(self):
        def new_station(topology):
            stations = topology["lines"]["F1"]["stations"]
            stations.append({**stations[0], "id": 999, "name": "YENİ"})
            topology["metadata"]["total_stations"] += 1

        self.change("metro_topology.json", new_station)
        self.change("rail_ridership.json", lambda v: v["metro"].update({"999": 5000}))
        report = refresh.check(SAMPLE, self.path("new"), self.path("good"), ["Metro topology", "Rail station ridership"])
        self.assertEqual([r["ok"] for r in report.values()], [True, True], report)

    def test_the_same_number_of_other_ids(self):
        def other_stops(v):
            for i, stop in enumerate(v["stops"]):
                stop[0] = f"x{i}"

        def other_stations(v):
            for i, station in enumerate(s for line in v["lines"].values() for s in line["stations"]):
                station["id"] = 5000 + i

        self.refused("Bus stops", "bus_stops.json", other_stops, "stops: 0 of 20 old ones left")
        self.refused("Metro topology", "metro_topology.json", other_stations, "stations: 0 of 8 old ones left")
        self.refused("Rail station ridership", "rail_ridership.json", lambda v: v.update(marmaray={}), "Marmaray stations: 0 of")

    def test_stop_facilities_lost(self):
        self.refused("Bus stops", "bus_stops.json", lambda v: [s.__setitem__(6, s[6] & 3) for s in v["stops"]], "stops with facility 4: 0, before")

    def test_file_name_must_match_the_line(self):
        first, second, *_ = sorted(os.listdir(self.path("new", "bus_routes")))
        shutil.copy(self.path("new", "bus_routes", first), self.path("new", "bus_routes", second))
        self.assertIn("file name", self.check("Bus route geometry")["text"])

    def test_links_are_not_followed(self):
        os.remove(self.path("new", "bus_stops.json"))
        os.symlink(os.path.join(SAMPLE, "bus_stops.json"), self.path("new", "bus_stops.json"))
        self.assertFalse(self.check("Bus stops")["ok"])

    def test_one_bad_source_does_not_stop_the_others(self):
        os.remove(self.path("new", "bus_stops.json"))
        report = refresh.check(SAMPLE, self.path("new"), self.path("good"), list(refresh.SOURCES))
        self.assertEqual([r["ok"] for r in report.values()], [False, True, True, True])


class Publish(Folder):
    """Two clones of a local bare repo: the job's and somebody else's."""

    CHANGED = {"Bus stops": "20 stops"}

    def setUp(self):
        super().setUp()
        self.sh("init", "-q", "--bare", "-b", "main", self.path("remote"))
        self.sh("clone", "-q", self.path("remote"), self.path("other"))
        shutil.copytree(SAMPLE, self.path("other", refresh.DATA))
        os.makedirs(self.path("other", ".github/workflows"))
        shutil.copy(os.path.join(HERE, "../..", refresh.DEPLOY), self.path("other", refresh.DEPLOY))
        self.first = self.commit("first", "src/api.py")
        for name in ("REMOTE", "PUSH"):
            patch = mock.patch.object(refresh, name, "file://" + self.path("remote"))
            patch.start()
            self.addCleanup(patch.stop)
        os.mkdir(self.path("good"))
        stops = load(os.path.join(SAMPLE, "bus_stops.json"))
        stops["stops"][0][1] = "YENİ AD"
        save(self.path("good", "bus_stops.json"), stops)

    def sh(self, *args):
        config = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgSign=false"]
        return subprocess.run(["git", *config, *args], check=True, capture_output=True, text=True).stdout.strip()

    def other(self, *args):
        return self.sh("-C", self.path("other"), *args)

    def commit(self, message, *files):
        for name in files:
            os.makedirs(os.path.dirname(self.path("other", name)), exist_ok=True)
            save(self.path("other", name), message)
        self.other("add", "-A")
        self.other("commit", "-q", "--allow-empty", "-m", message)
        self.other("push", "-q", "origin", "HEAD:main")
        return self.other("rev-parse", "HEAD")

    def on_main(self, *args):
        return self.sh("-C", self.path("remote"), *args)

    def make(self, changed=CHANGED):
        shutil.rmtree(self.path("repo"), ignore_errors=True)
        os.mkdir(self.path("repo"))
        refresh.clone(self.path("repo"))
        return refresh.commit(self.path("repo"), self.path("good"), changed)

    def waiting(self):
        return self.make({})["waiting"]

    def test_one_commit_with_only_the_changed_source(self):
        refresh.push(self.path("repo"), self.make()["commit"])
        self.assertEqual(self.on_main("log", "--format=%s", "main").splitlines(), ["chore(data): monthly refresh of transit snapshots", "first"])
        self.assertEqual(self.on_main("diff", "--name-only", "main~1", "main"), f"{refresh.DATA}/bus_stops.json")

    def test_routes_replace_the_folder(self):
        shutil.copytree(os.path.join(SAMPLE, "bus_routes"), self.path("good", "bus_routes"))
        gone = sorted(os.listdir(self.path("good", "bus_routes")))[0]
        os.remove(self.path("good", "bus_routes", gone))
        refresh.push(self.path("repo"), self.make({"Bus route geometry": ""})["commit"])
        self.assertEqual(f"D\t{refresh.DATA}/bus_routes/{gone}", self.on_main("diff", "--name-status", "main~1", "main"))

    def test_main_moved_meanwhile(self):
        made = self.make()
        moved = self.commit("code", "src/api.py")
        with self.assertRaisesRegex(refresh.Failed, "push failed"):
            refresh.push(self.path("repo"), made["commit"])
        self.assertEqual(self.on_main("rev-parse", "main"), moved)

    def test_an_unreleased_commit_stops_the_commit(self):
        for mark in ("[skip ci]", "[CI skip]", "[no ci]", "[skip actions]", "[actions skip]", "\n\nskip-checks: true"):
            held = self.commit(f"held {mark}", "src/api.py")
            made = self.make()
            self.assertEqual(made, {"waiting": [held], "commit": None}, mark)
            self.assertEqual(self.sh("-C", self.path("repo"), "rev-parse", "HEAD"), held)
            self.commit("release", "src/api.py")
            self.assertEqual(self.waiting(), [])

    def test_a_merge_counts_with_its_own_message(self):
        """The commits inside a held pull request carry no mark, but were never pushed to main on their own."""
        held = self.commit("held [skip ci]", "src/api.py")
        self.other("checkout", "-q", "-b", "work")
        save(self.path("other", "src/api.py"), "work")
        with mock.patch.dict(os.environ, GIT_COMMITTER_DATE="2090-01-01T00:00:00Z"):  # first in a log by date
            self.other("commit", "-qam", "work without a mark")
        self.other("checkout", "-q", "-")
        self.other("merge", "-q", "--no-ff", "-m", "Merge pull request [skip ci]", "work")
        self.other("push", "-q", "origin", "HEAD:main")
        self.assertEqual(self.waiting(), [self.other("rev-parse", "HEAD"), held])

    def test_a_website_commit_does_not_release_the_api(self):
        api = self.commit("api [skip ci]", "src/api.py")
        self.commit("page [skip ci]", "frontend/src/page.tsx")
        self.assertEqual(len(self.waiting()), 2)
        self.commit("website", "frontend/src/page.tsx")
        self.assertEqual(self.waiting(), [api])

    def test_held_refresh_data_does_not_wait(self):
        self.commit("data [skip ci]", f"{refresh.DATA}/rail_ridership.json", f"{refresh.DATA}/bus_routes/1.json")
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.waiting(), [])
        other_data = self.commit("other data [skip ci]", f"{refresh.DATA}/marmaray_stations.json")
        self.assertEqual(self.waiting(), [other_data])


class Issue(unittest.TestCase):
    SHA = "a" * 40

    def calls(self, number, failing, waits=(), found=()):
        made = []

        def gh(*args):
            made.append(args)
            return json.dumps(list(found)) if args[1] == "list" else "https://github.com/x/y/issues/7\n"

        with mock.patch.object(refresh, "gh", gh):
            return refresh.keep_issue(number, failing, list(waits), "2027-01-03"), made

    def test_opened_updated_closed(self):
        failing = {"Bus stops": (True, "2026-11-03"), "Metro topology": (False, "2027-01-03")}
        number, (_, created) = self.calls(None, failing)
        self.assertEqual((number, created[:2]), (7, ("issue", "create")))
        self.assertIn("**Bus stops**: could not be fetched (since 2026-11-03)", created[-1])
        self.assertIn("**Metro topology**: refused by the check (since 2027-01-03)", created[-1])
        number, made = self.calls(7, failing)
        self.assertEqual((number, [c[:3] for c in made]), (7, [("issue", "edit", "7")]))
        number, made = self.calls(7, {})
        self.assertEqual((number, [c[:3] for c in made]), (None, [("issue", "close", "7")]))
        self.assertEqual(self.calls(None, {}), (None, []))

    def test_waiting_commits_are_named(self):
        _, made = self.calls(7, {}, [self.SHA])
        self.assertIn(self.SHA, made[0][-1])
        with self.assertRaises(refresh.Failed):
            self.calls(7, {}, ["@someone"])

    def test_a_lost_number_is_found_again(self):
        """Killed between opening the issue and saving its number, or the state file is gone."""
        number, made = self.calls(None, {"Bus stops": (True, "2026-11-03")}, found=[{"number": 5, "title": "other"}, {"number": 9, "title": refresh.ISSUE}])
        self.assertEqual((number, [c[:3] for c in made][1:]), (9, [("issue", "edit", "9")]))
        self.assertIn("--search", made[0])


class Run(Folder):
    def setUp(self):
        super().setUp()
        self.steps, self.fetched, self.issues = [], [], []
        self.broken, self.failing, self.refused, self.changed, self.waits = None, {}, set(), set(), []
        self.today = "2027-01-03"

        def step(name, argument, read, write, *_):
            self.steps.append((name, argument))
            if name == self.broken:
                raise refresh.Failed(f"{name} failed")
            if name == "clone":
                shutil.copytree(SAMPLE, os.path.join(write["/repo"], refresh.DATA))
            if name == "check":
                for source in self.changed & set(argument):
                    save(os.path.join(write["/good"], refresh.SOURCES[source][1]), source)
                return {s: {"ok": s not in self.refused, "changed": s in self.changed, "text": ""} for s in argument}
            if name == "commit":
                return {"waiting": self.waits, "commit": None if self.waits else "a" * 40}
            return {}

        def fetch(source, *_):
            self.fetched.append(source)
            return self.failing.get(source)

        def keep_issue(number, failing, waits, today):
            self.issues.append((number, failing, waits))
            return 7 if failing or waits else None

        key = self.path("key")
        save(key, "")
        for name, value in (("step", step), ("fetch", fetch), ("keep_issue", keep_issue), ("KEY", key)):
            patch = mock.patch.object(refresh, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        clock = mock.patch.object(refresh.time, "strftime", lambda _: self.today)
        clock.start()
        self.addCleanup(clock.stop)

    def go(self, *args):
        for made in (self.steps, self.fetched, self.issues):
            made.clear()
        code = refresh.main([self.dir, *args])
        return code, [name for name, _ in self.steps]

    def state(self):
        return refresh.read_state(self.path("state.json"))

    def test_once_a_month(self):
        self.assertEqual(self.go(), (0, ["clone", "check"]))
        self.assertFalse(os.path.exists(self.path("work")))
        self.assertEqual(self.go(), (0, []))
        self.today, self.changed = "2027-02-03", {"Bus stops"}
        self.assertEqual(self.go(), (0, ["clone", "check", "commit", "push"]))
        self.assertEqual(self.fetched, list(refresh.SOURCES))

    def test_no_network_tries_again(self):
        self.broken = "clone"
        self.assertEqual(self.go(), (1, ["clone"]))
        self.broken = None
        self.assertEqual(self.go(), (0, ["clone", "check"]))

    def test_without_the_key_nothing_is_asked(self):
        os.remove(self.path("key"))
        self.assertEqual(self.go(), (1, []))

    def test_all_failed_is_not_done(self):
        self.failing = {source: "timeout" for source in refresh.SOURCES}
        self.go()
        self.assertEqual((self.state()["done"], self.state()["issue"]), ("", 7))
        self.today = "2027-01-04"
        self.go()
        self.assertEqual(self.fetched, list(refresh.SOURCES))
        self.assertEqual(self.issues, [(7, {source: (True, "2027-01-03") for source in refresh.SOURCES}, [])])
        self.failing = {}
        self.go()
        self.assertEqual((self.state()["done"], self.state()["issue"], self.state()["since"]), ("2027-01", None, {}))

    def test_all_refused_is_not_done(self):
        self.refused = set(refresh.SOURCES)
        self.go()
        self.assertEqual(self.state()["done"], "")
        self.go()
        self.assertEqual(self.fetched, list(refresh.SOURCES))

    def test_only_what_could_not_be_fetched_is_fetched_again(self):
        self.failing, self.refused, self.changed = {"Bus stops": "timeout"}, {"Metro topology"}, {"Rail station ridership"}
        self.assertEqual(self.go(), (0, ["clone", "check", "commit", "push"]))
        self.assertEqual(self.state()["done"], "")
        self.failing = {}
        self.assertEqual(self.go(), (0, ["clone", "check"]))
        self.assertEqual(self.fetched, ["Bus stops"])
        self.assertEqual(self.issues, [(7, {"Metro topology": (False, "2027-01-03")}, [])])
        self.assertEqual(self.state()["done"], "2027-01")

    def test_down_for_months(self):
        self.failing = {"Bus stops": "timeout"}
        self.go()
        self.today = "2027-02-03"
        self.go()
        self.assertEqual(self.fetched, list(refresh.SOURCES))
        self.assertEqual(self.issues, [(7, {"Bus stops": (True, "2027-01-03")}, [])])

    def test_checked_data_waits_for_a_release(self):
        self.changed, self.waits = {"Bus stops"}, ["b" * 40]
        self.assertEqual(self.go(), (0, ["clone", "check", "commit"]))
        self.assertEqual((self.issues, self.state()["done"]), ([(None, {}, self.waits)], ""))
        self.waits = []
        self.assertEqual(self.go(), (0, ["clone", "check", "commit", "push"]))
        self.assertEqual((self.fetched, self.steps[1][1], self.state()["done"]), ([], ["Bus stops"], "2027-01"))

    def test_a_refused_push_keeps_the_checked_data(self):
        self.changed, self.broken = {"Bus stops"}, "push"
        self.assertEqual(self.go()[0], 1)
        self.broken = None
        self.assertEqual(self.go(), (0, ["clone", "check", "commit", "push"]))
        self.assertEqual(self.fetched, [])

    def test_pushed_data_is_not_pushed_again(self):
        self.changed, self.failing = {"Bus stops"}, {"Metro topology": "timeout"}
        self.go()
        self.assertEqual(self.go(), (0, ["clone", "check"]))
        self.assertEqual(self.fetched, ["Metro topology"])

    def test_after_a_kill_the_kept_data_is_not_trusted(self):
        self.changed, self.waits = {"Bus stops"}, ["b" * 40]
        self.go()
        self.broken = "check"
        self.go()
        self.broken = None
        self.go()
        self.assertEqual(self.fetched, ["Bus stops"])

    def test_two_at_once(self):
        with open(self.path("lock"), "w", encoding="ascii") as lock:
            refresh.fcntl.flock(lock, refresh.fcntl.LOCK_EX)
            self.assertEqual(self.go(), (0, []))

    def test_dry_run_publishes_nothing(self):
        self.changed = {"Bus stops"}
        self.assertEqual(self.go("--dry-run"), (0, ["clone", "check", "commit"]))
        self.assertEqual((self.steps[2][1], self.issues), ({}, []))
        self.assertFalse(os.path.exists(self.path("state.json")) or os.path.exists(self.path("work")))


class Rules(unittest.TestCase):
    def test_steps_with_data_have_no_network(self):
        """Real: runs the sandbox. 192.0.2.1 is reserved for documentation, so nothing is asked even if this fails."""
        probe = "import socket\ntry: socket.create_connection(('192.0.2.1', 9), 1)\nexcept PermissionError: print('denied')"
        done = refresh.run_in(refresh.sandbox({}, {}, {}), ["/usr/bin/python3", "-I", "-c", probe], offline=True, stdout=subprocess.PIPE, text=True)
        self.assertEqual(done.stdout, "denied\n")

    def test_who_gets_the_network_and_the_key(self):
        for name in ("check", "commit", "clone", "push"):
            with mock.patch.object(refresh, "run_in", return_value=mock.Mock(returncode=0, stdout="{}")) as run_in:
                refresh.step(name, None, {}, {})
            self.assertEqual(run_in.call_args.kwargs["offline"], name in ("check", "commit"), name)
        with open(refresh.__file__, encoding="utf-8") as file:
            self.assertEqual(len(re.findall(r"\bKEY\b", file.read())), 3)  # its path, the check that it exists, the push step
        self.assertNotIn(os.path.expanduser("~"), " ".join(refresh.sandbox({}, {}, {})))

    def test_only_the_guards_own_words_reach_a_reason(self):
        said = refresh.GUARD_LINE.findall
        self.assertEqual(said(b"x\nguard: api.ibb.gov.tr: HTTP 503\n"), [b"api.ibb.gov.tr: HTTP 503"])
        self.assertEqual(said(b"guard: api.ibb.gov.tr: @someone <b>\nguard: evil.example: timeout\n"), [])


if __name__ == "__main__":
    unittest.main()
