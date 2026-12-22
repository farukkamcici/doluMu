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
        self.refused("Bus stops", "bus_stops.json", lambda v: v["stops"].__delitem__(slice(3)), "stops: 17, before 20")

    def test_fewer_lines(self):
        self.refused("Bus stops", "bus_stops.json", lambda v: [s.__setitem__(5, "1:G") for s in v["stops"]], "lines: 1, before")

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

    def test_file_name_must_match_the_line(self):
        names = sorted(os.listdir(self.path("new", "bus_routes")))
        os.rename(self.path("new", "bus_routes", names[0]), self.path("new", "bus_routes", "x.json"))
        self.assertIn("file name", self.check("Bus route geometry")["text"])

    def test_links_are_not_followed(self):
        os.remove(self.path("new", "bus_stops.json"))
        os.symlink(os.path.join(SAMPLE, "bus_stops.json"), self.path("new", "bus_stops.json"))
        self.assertFalse(self.check("Bus stops")["ok"])

    def test_one_bad_source_does_not_stop_the_others(self):
        os.remove(self.path("new", "bus_stops.json"))
        report = refresh.check(SAMPLE, self.path("new"), self.path("good"), list(refresh.SOURCES))
        self.assertEqual([r["ok"] for r in report.values()], [False, True, True, True])


class Push(Folder):
    """Two clones of a local bare repo: the job's and somebody else's."""

    def setUp(self):
        super().setUp()
        self.sh("init", "-q", "--bare", "-b", "main", self.path("remote"))
        self.sh("clone", "-q", self.path("remote"), self.path("other"))
        shutil.copytree(SAMPLE, self.path("other", refresh.DATA))
        self.commit("first")
        remote = mock.patch.object(refresh, "REMOTE", "file://" + self.path("remote"))
        remote.start()
        self.addCleanup(remote.stop)
        os.mkdir(self.path("repo"))
        refresh.clone(self.path("repo"))
        os.mkdir(self.path("good"))
        self.stops = load(os.path.join(SAMPLE, "bus_stops.json"))
        self.stops["stops"][0][1] = "YENİ AD"
        save(self.path("good", "bus_stops.json"), self.stops)
        self.report = {"Bus stops": {"ok": True, "changed": True, "text": "20 stops"}, "Metro topology": {"ok": False, "text": "x"}}

    def sh(self, *args):
        config = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgSign=false"]
        return subprocess.run(["git", *config, *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.sh("-C", self.path("other"), "add", "-A")
        self.sh("-C", self.path("other"), "commit", "-q", "-m", message)
        self.sh("-C", self.path("other"), "push", "-q", "origin", "HEAD:main")

    def messages(self):
        return self.sh("-C", self.path("remote"), "log", "--format=%s", "main").splitlines()

    def push(self):
        return refresh.push_data(self.path("repo"), self.path("good"), self.report)

    def test_one_commit_with_only_the_changed_source(self):
        self.assertIn("Bus stops", self.push())
        self.assertEqual(self.messages(), ["chore(data): monthly refresh of transit snapshots", "first"])
        self.assertEqual(self.sh("-C", self.path("remote"), "diff", "--name-only", "main~1", "main"), f"{refresh.DATA}/bus_stops.json")

    def test_routes_replace_the_folder(self):
        shutil.copytree(os.path.join(SAMPLE, "bus_routes"), self.path("good", "bus_routes"))
        gone = sorted(os.listdir(self.path("good", "bus_routes")))[0]
        os.remove(self.path("good", "bus_routes", gone))
        self.report["Bus route geometry"] = {"ok": True, "changed": True, "text": ""}
        self.push()
        self.assertIn(f"D\t{refresh.DATA}/bus_routes/{gone}", self.sh("-C", self.path("remote"), "diff", "--name-status", "main~1", "main"))

    def test_nothing_changed(self):
        self.report["Bus stops"]["changed"] = False
        self.assertEqual(self.push(), "no data changes")
        self.assertEqual(self.messages(), ["first"])

    def test_main_moved_before_the_commit(self):
        save(self.path("other", "code.json"), 1)
        self.commit("code")
        self.push()
        self.assertEqual(self.messages(), ["chore(data): monthly refresh of transit snapshots", "code", "first"])

    def test_main_moved_between_fetch_and_push(self):
        real, moved = refresh.git, []

        def git(repo, *args, **options):
            if args[0] == "push" and not moved:
                moved.append(1)
                save(self.path("other", "code.json"), 1)
                self.commit("code")
            return real(repo, *args, **options)

        with mock.patch.object(refresh, "git", git), mock.patch.object(refresh.time, "sleep"):
            self.push()
        self.assertEqual(self.messages(), ["chore(data): monthly refresh of transit snapshots", "code", "first"])

    def test_the_data_on_main_changed(self):
        save(self.path("other", refresh.DATA, "marmaray_stations.json"), 1)
        self.commit("data by hand")
        with self.assertRaisesRegex(refresh.Failed, "changed during the run"):
            self.push()
        self.assertEqual(self.messages(), ["data by hand", "first"])

    def test_a_refused_push_fails_the_run(self):
        hook = self.path("remote", "hooks", "pre-receive")
        with open(hook, "w", encoding="ascii") as file:
            file.write("#!/bin/sh\nexit 1\n")
        os.chmod(hook, 0o755)
        with mock.patch.object(refresh.time, "sleep"), self.assertRaisesRegex(refresh.Failed, "push failed"):
            self.push()


class Issue(unittest.TestCase):
    BAD = {"Bus stops": {"ok": False, "text": "api.ibb.gov.tr: timeout", "since": "2026-11-03"}, "Metro topology": {"ok": True}}
    GOOD = {"Bus stops": {"ok": True}}

    def calls(self, report, open_issues):
        made = []

        def gh(*args):
            made.append(args)
            return json.dumps(open_issues)

        with mock.patch.object(refresh, "gh", gh):
            refresh.keep_issue(report, "2027-01-03")
        self.assertIn("@me", made[0])
        return made[1:]

    def test_opened_updated_closed(self):
        mine = [{"number": 5, "title": "other"}, {"number": 7, "title": refresh.ISSUE}]
        (created,) = self.calls(self.BAD, [])
        self.assertEqual(created[:2], ("issue", "create"))
        self.assertIn("api.ibb.gov.tr: timeout (failing since 2026-11-03)", created[-1])
        self.assertNotIn("Metro topology", created[-1])
        self.assertEqual([c[:3] for c in self.calls(self.BAD, mine)], [("issue", "edit", "7")])
        self.assertEqual([c[:3] for c in self.calls(self.GOOD, mine)], [("issue", "close", "7")])
        self.assertEqual(self.calls(self.GOOD, []), [])


class Run(Folder):
    def setUp(self):
        super().setUp()
        self.steps, self.broken, self.failing = [], None, {}

        def step(name, argument, read, write, *_):
            self.steps.append((name, argument))
            if name == self.broken:
                raise refresh.Failed(f"{name} failed")
            if name == "clone":
                shutil.copytree(SAMPLE, os.path.join(write["/repo"], refresh.DATA))
            if name == "check":
                return {source: {"ok": True, "changed": False, "text": ""} for source in argument}
            return {"data": "", "issue": ""}

        for name, value in (("step", step), ("fetch", lambda source, *_: self.failing.get(source))):
            patch = mock.patch.object(refresh, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def go(self, *args):
        self.steps.clear()
        code = refresh.main([self.dir, *args])
        return code, [name for name, _ in self.steps]

    def test_once_a_month(self):
        self.assertEqual(self.go(), (0, ["clone", "check", "publish"]))
        self.assertEqual(self.go(), (0, []))
        self.assertFalse(os.path.exists(self.path("work")))
        refresh.write_state(self.path("state.json"), {"month": "2026-01", "since": {}})
        self.assertEqual(self.go(), (0, ["clone", "check", "publish"]))

    def test_no_network_or_a_failed_push_tries_again(self):
        for self.broken in ("clone", "publish"):
            self.assertEqual(self.go()[0], 1)
            self.assertFalse(os.path.exists(self.path("state.json")))
        self.broken = None
        self.assertEqual(self.go()[0], 0)

    def test_after_a_kill_it_starts_from_nothing(self):
        os.makedirs(self.path("work", "good"))
        save(self.path("work", "good", "bus_stops.json"), "half")
        self.go("--dry-run")
        self.assertEqual(os.listdir(self.path("work", "good")), [])

    def test_two_at_once(self):
        with open(self.path("lock"), "w", encoding="ascii") as lock:
            refresh.fcntl.flock(lock, refresh.fcntl.LOCK_EX)
            self.assertEqual(self.go(), (0, []))

    def test_dry_run_publishes_nothing(self):
        self.assertEqual(self.go("--dry-run"), (0, ["clone", "check"]))
        self.assertFalse(os.path.exists(self.path("state.json")))

    def test_down_for_months(self):
        self.failing = {"Bus stops": "api.ibb.gov.tr: timeout"}
        refresh.write_state(self.path("state.json"), {"month": "2026-01", "since": {"Bus stops": "2025-12-03", "Metro topology": "2025-12-03"}})
        self.go()
        self.assertEqual(self.steps[1][1], [s for s in refresh.SOURCES if s != "Bus stops"])
        self.assertEqual(self.steps[2][1]["report"]["Bus stops"]["since"], "2025-12-03")
        self.assertEqual(refresh.read_state(self.path("state.json"))["since"], {"Bus stops": "2025-12-03"})


class Rules(unittest.TestCase):
    def test_only_the_publish_step_sees_the_key(self):
        with open(refresh.__file__, encoding="utf-8") as file:
            text = file.read()
        self.assertEqual(len(re.findall(r"~/\.config/gh", text)), 1)
        self.assertNotIn(os.path.expanduser("~"), " ".join(refresh.sandbox({}, {}, {})))

    def test_only_the_guards_own_words_reach_a_reason(self):
        said = refresh.GUARD_LINE.findall
        self.assertEqual(said(b"x\nguard: api.ibb.gov.tr: HTTP 503\n"), [b"api.ibb.gov.tr: HTTP 503"])
        self.assertEqual(said(b"guard: api.ibb.gov.tr: @someone <b>\nguard: evil.example: timeout\n"), [])


if __name__ == "__main__":
    unittest.main()
