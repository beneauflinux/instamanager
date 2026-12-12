"""Tests für Kernlogik (ohne GUI/Browser).

Ausführen:  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.accounts import AccountManager  # noqa: E402
from core.comparison import compare, split_by_whitelist  # noqa: E402
from core.config import HARD_LIMITS, clamp_setting  # noqa: E402
from core.diagnostics import (ERROR, INFO, OK, WARNING, list_count_check,  # noqa: E402
                              run_local_checks)
from core.errors import (AccountError, AppError, ConfigurationError,  # noqa: E402
                         ExportFormatError, IncompleteDataError, SecurityCheckError)
from core.export_parser import parse_export  # noqa: E402
from core.follower_manager import FollowerManager  # noqa: E402
from core.legacy_migration import (inject_session_cookies, migrate_legacy_data,  # noqa: E402
                                   read_legacy_cookies)
from core.models import (BatchSyncReport, BatchSyncResult, CollectionResult,  # noqa: E402
                         SyncSummary, UnfollowOutcome)
from core.unfollow_manager import UnfollowManager  # noqa: E402
from core.utils import (normalize_username, parse_count, split_usernames,  # noqa: E402
                        sync_notice_text)
from core.whitelist_manager import WhitelistManager  # noqa: E402
from database.database import Database  # noqa: E402
from browser.instagram_browser import InstagramBrowser  # noqa: E402
from browser.worker import BrowserWorker  # noqa: E402


class UtilsTests(unittest.TestCase):
    def test_normalize_username(self):
        self.assertEqual(normalize_username(" @Mein_Freund "), "mein_freund")
        self.assertEqual(normalize_username("https://www.instagram.com/_u/Foo.Bar/"), "foo.bar")
        self.assertEqual(normalize_username("https://www.instagram.com/lieblingsaccount"),
                         "lieblingsaccount")
        self.assertIsNone(normalize_username("ungültig name"))
        self.assertIsNone(normalize_username("a" * 31))
        self.assertIsNone(normalize_username(""))
        self.assertIsNone(normalize_username(None))

    def test_split_usernames(self):
        valid, invalid = split_usernames("A_1, b.2\n@c3 A_1 ?? ")
        self.assertEqual(valid, ["a_1", "b.2", "c3"])
        self.assertEqual(invalid, ["??"])

    def test_parse_count(self):
        self.assertEqual(parse_count("1,234"), 1234)
        self.assertEqual(parse_count("12.345 followers"), 12345)
        self.assertEqual(parse_count("356 Follower"), 356)
        self.assertEqual(parse_count("1.2M followers"), 1_200_000)
        self.assertEqual(parse_count("1,5 Mio. Follower"), 1_500_000)
        self.assertEqual(parse_count("12K"), 12_000)
        self.assertEqual(parse_count("5 Mitglieder"), 5)
        self.assertIsNone(parse_count("abc"))
        self.assertIsNone(parse_count(None))

    def test_sync_notice_text(self):
        self.assertIsNone(sync_notice_text(None, None))
        self.assertIsNone(sync_notice_text(
            {"complete": True, "created_at": "2026-12-12T10:00:00"}, None))
        text = sync_notice_text(
            {"complete": False, "created_at": "2026-12-12T10:00:00"},
            {"created_at": "2026-11-30T08:36:03"})
        self.assertIn("Letzter Sync-Versuch: 2026-12-12 10:00:00", text)
        self.assertIn("Letzter vollständiger Sync: 2026-11-30 08:36:03", text)
        self.assertIn("Entfolgen ist gesperrt", text)
        without = sync_notice_text(
            {"complete": False, "created_at": "2026-12-12T10:00:00"}, None)
        self.assertIn("noch keinen vollständigen Sync", without)
        self.assertIn("Vorhandene Listen bleiben unverändert", without)

    def test_clamp_setting_respects_hard_limits(self):
        self.assertEqual(clamp_setting("max_unfollows_per_session", 100000),
                         HARD_LIMITS["max_unfollows_per_session"][1])
        self.assertEqual(clamp_setting("unfollow_delay_min", 0),
                         HARD_LIMITS["unfollow_delay_min"][0])
        self.assertEqual(clamp_setting("unfollow_delay_max", "45,5"), 45.5)
        self.assertEqual(clamp_setting("max_unfollows_per_day", "abc"), 60)
        self.assertEqual(clamp_setting("browser_locale", "  "), "de-DE")


class ComparisonTests(unittest.TestCase):
    def test_compare_categories_case_insensitive(self):
        result = compare(["Anna", "bob", "carl"], ["ANNA", "dora", "carl", "eve"])
        self.assertEqual(result.mutual, ["anna", "carl"])
        self.assertEqual(result.not_following_back, ["dora", "eve"])
        self.assertEqual(result.fans, ["bob"])

    def test_split_by_whitelist(self):
        allowed, protected = split_by_whitelist(["a", "B", "c"], ["b"])
        self.assertEqual(allowed, ["a", "c"])
        self.assertEqual(protected, ["b"])


class ExportParserTests(unittest.TestCase):
    FOLLOWERS = [
        {"title": "", "media_list_data": [], "string_list_data": [
            {"href": "https://www.instagram.com/alice", "value": "alice", "timestamp": 1}]},
        {"title": "bob", "string_list_data": [
            {"href": "https://www.instagram.com/bob", "timestamp": 2}]},
    ]
    FOLLOWING = {"relationships_following": [
        {"title": "alice", "string_list_data": [
            {"href": "https://www.instagram.com/_u/alice", "timestamp": 3}]},
        {"title": "", "string_list_data": [
            {"href": "https://www.instagram.com/_u/Carl.X", "timestamp": 4}]},
    ]}

    def test_zip_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "export.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                base = "connections/followers_and_following/"
                zf.writestr(base + "followers_1.json", json.dumps(self.FOLLOWERS))
                zf.writestr(base + "following.json", json.dumps(self.FOLLOWING))
                zf.writestr(base + "following_hashtags.json", json.dumps({"x": []}))
            data = parse_export(archive)
        self.assertEqual(data.followers, ["alice", "bob"])
        self.assertEqual(data.following, ["alice", "carl.x"])

    def test_folder_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "followers_1.html").write_text(
                '<a href="https://www.instagram.com/anna">anna</a>'
                '<a href="https://www.instagram.com/ben/">ben</a>', encoding="utf-8")
            (Path(tmp) / "following.html").write_text(
                '<a href="https://www.instagram.com/_u/anna">anna</a>', encoding="utf-8")
            data = parse_export(tmp)
        self.assertEqual(data.followers, ["anna", "ben"])
        self.assertEqual(data.following, ["anna"])

    def test_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "followers_1.json").write_text("[]", encoding="utf-8")
            with self.assertRaises(ExportFormatError):
                parse_export(tmp)


class DbTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.db = Database(self.dir / "test.db")
        self.am = AccountManager(self.db, self.dir / "profiles")

    def tearDown(self):
        self.db.close()
        self._tmp.cleanup()

    def make_account(self, account_id="acc1", username="tester") -> dict:
        self.assertTrue(self.db.add_account(account_id, username, username))
        account = self.db.get_account(account_id)
        assert account is not None
        return account


class AccountManagerTests(DbTestCase):
    def test_add_creates_profile_and_rename(self):
        account = self.am.add()
        self.assertTrue((self.dir / "profiles" / account["id"]).is_dir())
        renamed = self.am.rename(account["id"], "@Mein.Name")
        self.assertEqual(renamed["username"], "mein.name")
        self.assertEqual(self.am.label(renamed), "@mein.name")

    def test_duplicate_username_is_rejected(self):
        first = self.am.add()
        second = self.am.add()
        self.am.rename(first["id"], "alpha")
        with self.assertRaises(AccountError):
            self.am.rename(second["id"], "ALPHA")

    def test_detected_username_only_when_empty(self):
        account = self.am.add()
        self.assertTrue(self.am.set_detected_username(account["id"], "@Erkannt"))
        self.assertEqual(self.db.get_account(account["id"])["username"], "erkannt")
        self.assertFalse(self.am.set_detected_username(account["id"], "anders"))

    def test_remove_keeps_profile(self):
        account = self.am.add()
        profile = self.dir / "profiles" / account["id"]
        self.am.remove(account["id"])
        self.assertIsNone(self.db.get_account(account["id"]))
        self.assertTrue(profile.is_dir())

    def test_missing_account_raises(self):
        with self.assertRaises(AccountError):
            self.db.update_account("fehlt", username="test")


class DatabaseTests(DbTestCase):
    def test_settings_defaults_and_clamping(self):
        self.assertEqual(self.db.get_settings()["max_unfollows_per_session"], 30)
        self.assertNotIn("login_timeout_minutes", self.db.get_settings())
        self.db.set_settings({"max_unfollows_per_session": 9999,
                              "unfollow_delay_min": 40, "unfollow_delay_max": 20})
        settings = self.db.get_settings()
        self.assertEqual(settings["max_unfollows_per_session"], 100)
        self.assertGreaterEqual(settings["unfollow_delay_max"],
                                settings["unfollow_delay_min"])

    def test_accounts_are_isolated(self):
        self.make_account("a", "alice")
        self.make_account("b", "bob")
        self.db.replace_relationships("a", ["x", "y"], ["y", "z"])
        self.db.replace_relationships("b", ["q"], ["q"])
        self.assertEqual(self.db.get_list("a", "followers"), ["x", "y"])
        self.assertEqual(self.db.get_list("a", "following"), ["y", "z"])
        self.assertEqual(self.db.get_list("b", "followers"), ["q"])
        self.assertEqual(self.db.get_list("b", "following"), ["q"])

        self.db.replace_comparison("a", ["y"], ["z"], ["x"])
        self.db.replace_comparison("b", ["q"], [], [])
        self.assertEqual(self.db.get_comparison_category("a", "not_following_back"), ["z"])
        self.assertEqual(self.db.get_comparison_category("b", "mutual"), ["q"])

        self.db.add_sync("a", "browser", 2, 2, 2, 2, True)
        self.db.add_sync("b", "export", 1, 1, 1, 1, True, "Export")
        self.assertEqual(self.db.last_sync("a")["source"], "browser")
        self.assertEqual(self.db.last_sync("b")["source"], "export")

        self.db.log_action("a", "unfollow", "z", "success")
        self.assertEqual(self.db.count_actions_since(
            "a", "unfollow", "success", 0), 1)
        self.assertEqual(self.db.count_actions_since(
            "b", "unfollow", "success", 0), 0)
        self.assertEqual(len(self.db.recent_actions(account_id="a")), 1)
        self.assertEqual(len(self.db.recent_actions(account_id="b")), 0)

        self.db.delete_account("a")
        self.assertIsNone(self.db.get_account("a"))
        self.assertEqual(self.db.get_list("b", "followers"), ["q"])
        self.assertEqual(self.db.recent_actions(account_id="a"), [])

    def test_username_uniqueness_case_insensitive(self):
        self.make_account("a", "alice")
        self.make_account("b", "bob")
        with self.assertRaises(AccountError):
            self.db.update_account("b", username="ALICE")
        self.assertTrue(self.db.add_account("c", "", "leer"))

    def test_integrity_stats_and_tables(self):
        self.make_account("a", "alice")
        self.db.replace_relationships("a", ["x"], ["y"])
        self.assertIn("relationship_events", self.db.table_names())
        self.assertIn("sync_history", self.db.table_names())
        self.assertEqual(self.db.integrity_check(), "ok")
        stats = self.db.stats()
        self.assertEqual(stats["accounts"], 1)
        self.assertEqual(stats["usernames"], 1)
        self.assertEqual(stats["relationships"], 2)
        self.assertEqual(stats["events"], 0)

    def test_meta_roundtrip(self):
        self.assertIsNone(self.db.get_meta("x"))
        self.db.set_meta("x", "1")
        self.assertEqual(self.db.get_meta("x"), "1")
        self.db.set_meta("x", "2")
        self.assertEqual(self.db.get_meta("x"), "2")


class WhitelistTests(DbTestCase):
    def test_whitelist_case_insensitive_and_persistent(self):
        path = self.dir / "whitelist.json"
        manager = WhitelistManager(self.db, path)
        added, existing, invalid = manager.add("Account_123, MEIN_FREUND lieblingsaccount nope!")
        self.assertEqual(added, ["account_123", "mein_freund", "lieblingsaccount"])
        self.assertEqual(invalid, ["nope!"])
        self.assertTrue(manager.is_protected("ACCOUNT_123"))
        self.assertTrue(manager.is_protected("@Mein_Freund"))
        self.assertEqual(json.loads(path.read_text("utf-8"))["usernames"],
                         ["account_123", "lieblingsaccount", "mein_freund"])
        # Neustart simulieren: neue Datenbank, JSON bleibt erhalten
        self.db.close()
        self.db = Database(self.dir / "fresh.db")
        restarted = WhitelistManager(self.db, path)
        self.assertTrue(restarted.is_protected("mein_freund"))
        self.assertEqual(restarted.remove(["MEIN_FREUND"]), 1)
        self.assertFalse(restarted.is_protected("mein_freund"))

    def test_corrupt_json_does_not_crash(self):
        path = self.dir / "whitelist.json"
        path.write_text("{kaputt", encoding="utf-8")
        manager = WhitelistManager(self.db, path)
        self.assertEqual(manager.all(), [])
        self.assertTrue(path.with_suffix(".json.corrupt").exists())


class LegacyMigrationTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.dir / "legacy_root"
        self._write_accounts()
        self._write_legacy_db()
        self._write_legacy_whitelist()
        self._write_legacy_cookies()

    def _write_accounts(self):
        path = self.root / "InstagramAccountManager" / "accounts.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([
            {"id": "a1", "name": "primary"},
            {"id": "a2", "name": "other"},
        ]), encoding="utf-8")

    def _write_legacy_db(self):
        path = self.root / "instagram_manager" / "data" / "instagram_manager.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path)
        con.executescript("""
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE whitelist (username TEXT PRIMARY KEY, note TEXT, added_at TEXT NOT NULL);
            CREATE TABLE relationships (
                list_type TEXT NOT NULL,
                username  TEXT NOT NULL,
                PRIMARY KEY (list_type, username)
            );
            CREATE TABLE comparison_results (
                category TEXT NOT NULL,
                username TEXT NOT NULL,
                PRIMARY KEY (category, username)
            );
            CREATE TABLE sync_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                ts REAL NOT NULL,
                source TEXT NOT NULL,
                followers_count INTEGER NOT NULL,
                following_count INTEGER NOT NULL,
                followers_expected INTEGER,
                following_expected INTEGER,
                complete INTEGER NOT NULL,
                note TEXT
            );
            CREATE TABLE action_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                ts REAL NOT NULL,
                action TEXT NOT NULL,
                username TEXT,
                status TEXT NOT NULL,
                details TEXT
            );
        """)
        con.executemany("INSERT INTO settings(key, value) VALUES(?, ?)", [
            ("own_username", json.dumps("primary")),
            ("browser_locale", json.dumps("en-US")),
            ("max_unfollows_per_session", json.dumps(12)),
            ("unfollow_delay_min", json.dumps(30.0)),
            ("unfollow_delay_max", json.dumps(45.0)),
        ])
        con.executemany("INSERT INTO relationships(list_type, username) VALUES(?, ?)",
                        [("followers", "alice"), ("following", "alice"), ("following", "bob")])
        con.executemany(
            "INSERT INTO comparison_results(category, username) VALUES(?, ?)",
            [("mutual", "alice"), ("not_following_back", "bob")])
        con.execute(
            "INSERT INTO sync_history(created_at, ts, source, followers_count, following_count, "
            "followers_expected, following_expected, complete, note) "
            "VALUES('2026-11-18T21:42:15', 1.0, 'browser', 1, 2, 1, 2, 1, '')")
        con.execute("INSERT INTO whitelist(username, note, added_at) VALUES('bob', '', '2026-01-01')")
        con.commit()
        con.close()

    def _write_legacy_whitelist(self):
        path = self.root / "instagram_manager" / "data" / "whitelist.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "usernames": ["carol"]}), encoding="utf-8")

    def _write_legacy_cookies(self):
        path = (self.root / "InstagramAccountManager" / "profiles" / "a1"
                / "storage" / "Cookies")
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path)
        con.execute(
            "CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT, path TEXT, "
            "expires_utc INTEGER, is_secure INTEGER, is_httponly INTEGER)")
        con.execute("INSERT INTO cookies VALUES(?,?,?,?,?,?,?)",
                    (".instagram.com", "sessionid", "secret-session", "/", 0, 1, 1))
        con.execute("INSERT INTO cookies VALUES(?,?,?,?,?,?,?)",
                    (".instagram.com", "ds_user_id", "123", "/", 0, 1, 1))
        con.commit()
        con.close()

    def test_imports_accounts_data_settings_and_whitelist(self):
        report = migrate_legacy_data(self.db, self.root)
        self.assertEqual(report["accounts"], 2)
        self.assertEqual(report["relationships"], 3)
        self.assertFalse(report["already_done"])

        primary = self.db.find_account_by_username("primary")
        self.assertIsNotNone(primary)
        self.assertEqual(primary["id"], "a1")
        self.assertEqual(self.db.get_list("a1", "followers"), ["alice"])
        self.assertEqual(self.db.get_list("a1", "following"), ["alice", "bob"])
        self.assertEqual(self.db.get_comparison_category("a1", "not_following_back"), ["bob"])
        sync = self.db.last_sync("a1")
        self.assertEqual((sync["source"], sync["followers_count"], sync["following_count"]),
                         ("browser", 1, 2))
        self.assertEqual(set(self.db.list_whitelist()), {"bob", "carol"})
        settings = self.db.get_settings()
        self.assertEqual(settings["browser_locale"], "en-US")
        self.assertEqual(settings["max_unfollows_per_session"], 12)

    def test_migration_runs_only_once(self):
        migrate_legacy_data(self.db, self.root)
        second = migrate_legacy_data(self.db, self.root)
        self.assertTrue(second["already_done"])
        self.assertEqual(len(self.db.list_accounts()), 2)
        self.assertEqual(self.db.get_list("a1", "following"), ["alice", "bob"])

    def test_legacy_cookies_are_imported_once(self):
        migrate_legacy_data(self.db, self.root)
        cookies = read_legacy_cookies("a1", self.root)
        self.assertEqual(len(cookies), 2)
        session = next(c for c in cookies if c["name"] == "sessionid")
        self.assertEqual(session["value"], "secret-session")
        self.assertEqual(session["domain"], ".instagram.com")

        class FakeContext:
            def __init__(self):
                self.cookies = []

            def add_cookies(self, items):
                self.cookies.extend(items)

        context = FakeContext()
        self.assertEqual(inject_session_cookies(self.db, "a1", context, self.root), 2)
        self.assertEqual(len(context.cookies), 2)
        self.assertEqual(inject_session_cookies(self.db, "a1", context, self.root), 0)
        self.assertEqual(len(context.cookies), 2)


class FakeCollectBrowser:
    def __init__(self, followers, following, complete=True):
        self.followers = followers
        self.following = following
        self.complete = complete
        self.verified = None

    def ensure_logged_in(self):
        pass

    def verify_own_profile(self, username):
        self.verified = username

    def collect_list(self, username, kind, stop_event, progress, delay):
        names = self.followers if kind == "followers" else self.following
        return CollectionResult(sorted(names), len(names), self.complete)


class FollowerManagerTests(DbTestCase):
    def test_sync_from_browser_is_per_account(self):
        self.make_account("a", "alice")
        self.make_account("b", "bob")
        fm = FollowerManager(self.db)
        browser = FakeCollectBrowser(["m", "n"], ["m", "n", "o"])
        summary = fm.sync_from_browser("a", browser, threading.Event(),
                                       lambda message, fraction=None: None)
        self.assertTrue(summary.complete)
        self.assertEqual(browser.verified, "alice")
        stats = fm.get_stats("a")
        self.assertEqual((stats["followers"], stats["following"], stats["mutual"],
                          stats["non_followers"], stats["fans"]), (2, 3, 2, 1, 0))
        self.assertEqual(fm.get_stats("b")["followers"], 0)

    def test_incomplete_sync_keeps_existing_lists(self):
        self.make_account("a", "alice")
        fm = FollowerManager(self.db)
        progress = lambda message, fraction=None: None
        fm.sync_from_browser("a", FakeCollectBrowser(["x", "y"], ["y", "z"]),
                             threading.Event(), progress)
        first_sync = self.db.last_sync("a")
        self.assertTrue(first_sync["complete"])
        before = (self.db.get_list("a", "followers"),
                  self.db.get_list("a", "following"))

        summary = fm.sync_from_browser(
            "a", FakeCollectBrowser(["x"], ["y"], complete=False),
            threading.Event(), progress)

        self.assertFalse(summary.complete)
        self.assertIn("unverändert", summary.note)
        self.assertIn(
            f"letzter vollständiger Sync: {first_sync['created_at'].replace('T', ' ')}",
            summary.note)
        self.assertEqual(
            (self.db.get_list("a", "followers"),
             self.db.get_list("a", "following")), before)
        stats = fm.get_stats("a")
        self.assertEqual((stats["followers"], stats["following"],
                          stats["non_followers"], stats["fans"]), (2, 2, 1, 1))
        self.assertEqual(stats["last_complete_sync"]["created_at"],
                         first_sync["created_at"])
        last = self.db.last_sync("a")
        self.assertFalse(last["complete"])
        self.assertEqual((last["followers_count"], last["following_count"]), (1, 1))
        self.assertEqual(self.db.list_relationship_events("a"), [])

    def test_incomplete_first_sync_reports_missing_complete_sync(self):
        self.make_account("a", "alice")
        fm = FollowerManager(self.db)
        summary = fm.sync_from_browser(
            "a", FakeCollectBrowser([], [], complete=False),
            threading.Event(), lambda message, fraction=None: None)
        self.assertFalse(summary.complete)
        self.assertIn("noch keinen vollständigen Sync", summary.note)
        self.assertIn("vorhandene Listen bleiben unverändert", summary.note)
        self.assertNotIn("zuletzt gespeicherten", summary.note)
        self.assertIsNone(fm.get_stats("a")["last_complete_sync"])
        self.assertEqual(self.db.get_list("a", "followers"), [])

    def test_missing_username_is_reported(self):
        self.make_account("a", "")
        fm = FollowerManager(self.db)
        with self.assertRaises(ConfigurationError):
            fm.sync_from_browser("a", FakeCollectBrowser([], []), threading.Event(),
                                 lambda message, fraction=None: None)

    def test_import_export_and_stats(self):
        self.make_account("a", "alice")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "followers_1.json").write_text(json.dumps([
                {"string_list_data": [{"value": "a", "href": "https://www.instagram.com/a"}]},
                {"string_list_data": [{"value": "b", "href": "https://www.instagram.com/b"}]},
            ]), "utf-8")
            (Path(tmp) / "following.json").write_text(json.dumps({"relationships_following": [
                {"string_list_data": [{"href": "https://www.instagram.com/_u/a"}]},
                {"string_list_data": [{"href": "https://www.instagram.com/_u/c"}]},
            ]}), "utf-8")
            fm = FollowerManager(self.db)
            summary = fm.import_from_export("a", tmp)
        self.assertTrue(summary.complete)
        stats = fm.get_stats("a")
        self.assertEqual((stats["followers"], stats["following"], stats["mutual"],
                          stats["non_followers"], stats["fans"]), (2, 2, 1, 1, 1))
        self.assertEqual(stats["last_sync"]["source"], "export")


class RelationshipHistoryTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.make_account("a", "alice")
        self.make_account("b", "bob")
        self.progress = lambda message, fraction=None: None

    def test_first_snapshot_creates_no_events(self):
        self.db.replace_relationships("a", ["x", "y"], ["y", "z"])
        self.assertEqual(self.db.list_relationship_events("a"), [])
        self.assertEqual(self.db.count_relationship_events("a"), 0)

    def test_changes_are_recorded_per_account_and_filterable(self):
        self.db.replace_relationships("a", ["x", "y"], ["y", "z"])
        summary = self.db.replace_relationships("a", ["x", "z"], ["y"])
        self.assertEqual(summary["followers_lost"], 1)
        self.assertEqual(summary["followers_gained"], 1)
        self.assertEqual(summary["following_lost"], 1)
        self.assertEqual(summary["following_gained"], 0)
        events = {(e["list_type"], e["direction"], e["username"])
                  for e in self.db.list_relationship_events("a")}
        self.assertEqual(events, {("followers", "lost", "y"),
                                  ("followers", "gained", "z"),
                                  ("following", "lost", "z")})
        lost = self.db.list_relationship_events("a", "followers_lost")
        self.assertEqual([(e["direction"], e["username"]) for e in lost], [("lost", "y")])
        self.assertEqual(self.db.list_relationship_events("a", limit=1)[0]["username"], "z")
        self.assertEqual(self.db.list_relationship_events("b"), [])
        self.db.delete_account("a")
        self.assertEqual(self.db.list_relationship_events("a"), [])

    def test_incomplete_snapshot_does_not_fake_events(self):
        fm = FollowerManager(self.db)
        fm.sync_from_browser("a", FakeCollectBrowser(["x", "y"], ["y", "z"]),
                             threading.Event(), self.progress)
        self.assertEqual(self.db.list_relationship_events("a"), [])
        # Unvollständiger Lauf darf keine "entfolgt"-Ereignisse erzeugen und die
        # gespeicherten Listen nicht verändern.
        fm.sync_from_browser("a", FakeCollectBrowser(["x"], ["y"], complete=False),
                             threading.Event(), self.progress)
        self.assertEqual(self.db.list_relationship_events("a"), [])
        self.assertEqual(self.db.get_list("a", "followers"), ["x", "y"])
        self.assertEqual(self.db.get_list("a", "following"), ["y", "z"])
        # Ein vollständiger Lauf mit demselben Stand erzeugt keine Ereignisse.
        fm.sync_from_browser("a", FakeCollectBrowser(["x", "y"], ["y", "z"]),
                             threading.Event(), self.progress)
        self.assertEqual(self.db.list_relationship_events("a"), [])
        # Danach werden echte Änderungen wieder erkannt.
        fm.sync_from_browser("a", FakeCollectBrowser(["x", "y", "neu"], ["y", "z"]),
                             threading.Event(), self.progress)
        events = self.db.list_relationship_events("a")
        self.assertEqual([(e["list_type"], e["direction"], e["username"]) for e in events],
                         [("followers", "gained", "neu")])

    def test_export_import_uses_history_too(self):
        fm = FollowerManager(self.db)
        self.db.replace_relationships("a", ["x", "y"], ["x"])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "followers_1.json").write_text(json.dumps([
                {"string_list_data": [{"value": "x", "href": "https://www.instagram.com/x"}]},
            ]), "utf-8")
            (Path(tmp) / "following.json").write_text(json.dumps({"relationships_following": [
                {"string_list_data": [{"href": "https://www.instagram.com/_u/x"}]},
            ]}), "utf-8")
            fm.import_from_export("a", tmp)
        events = {(e["direction"], e["username"])
                  for e in self.db.list_relationship_events("a", "followers_lost")}
        self.assertEqual(events, {("lost", "y")})


class FakeBrowser:
    def __init__(self, outcomes=None, errors=None):
        self.outcomes = outcomes or {}
        self.errors = errors or {}
        self.calls: list[str] = []

    def ensure_logged_in(self):
        pass

    def unfollow(self, username):
        self.calls.append(username)
        if username in self.errors:
            raise self.errors[username]
        return self.outcomes.get(username, UnfollowOutcome.UNFOLLOWED)


class UnfollowManagerTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.make_account("acc1", "tester")
        self.whitelist = WhitelistManager(self.db, self.dir / "wl.json")
        self.fm = FollowerManager(self.db)
        self.um = UnfollowManager(self.db, self.whitelist, self.fm,
                                  pause=lambda seconds, event: None)
        self.stop = threading.Event()

    def load(self, followers, following, complete=True, source="browser"):
        self.db.replace_relationships("acc1", followers, following)
        self.db.add_sync("acc1", source, len(followers), len(following), None, None, complete)
        self.fm.recompute("acc1")

    def run_plan(self, browser, selected=None, account_id="acc1"):
        plan = self.um.build_plan(account_id, selected)
        return plan, self.um.execute(account_id, plan, browser, self.stop,
                                     lambda message, fraction=None: None)

    def test_plan_excludes_whitelist(self):
        self.load(["a"], ["a", "b", "c", "d"])
        self.whitelist.add("c")
        plan = self.um.build_plan("acc1")
        self.assertEqual(plan.candidates, ["b", "d"])
        self.assertEqual(plan.protected, ["c"])

    def test_execute_unfollows_and_logs(self):
        self.load(["a"], ["a", "b", "c"])
        browser = FakeBrowser()
        _, report = self.run_plan(browser)
        self.assertEqual(browser.calls, ["b", "c"])
        self.assertEqual(report.count(UnfollowOutcome.UNFOLLOWED), 2)
        self.assertEqual(self.db.get_list("acc1", "following"), ["a"])
        self.assertEqual(self.fm.get_comparison("acc1").not_following_back, [])
        statuses = [r["status"] for r in self.db.recent_actions(account_id="acc1")]
        self.assertEqual(statuses.count("success"), 2)
        lost = {(e["direction"], e["username"])
                for e in self.db.list_relationship_events("acc1", "following_lost")}
        self.assertIn(("lost", "b"), lost)
        self.assertIn(("lost", "c"), lost)

    def test_whitelist_is_rechecked_right_before_action(self):
        self.load([], ["x", "y", "z"])
        plan = self.um.build_plan("acc1")
        self.whitelist.add("y")  # NACH der Planung geschützt
        browser = FakeBrowser()
        report = self.um.execute("acc1", plan, browser, self.stop,
                                 lambda message, fraction=None: None)
        self.assertEqual(browser.calls, ["x", "z"])
        self.assertEqual(report.count(UnfollowOutcome.WHITELISTED), 1)

    def test_session_limit(self):
        self.load([], [f"u{i}" for i in range(6)])
        self.db.set_settings({"max_unfollows_per_session": 2})
        browser = FakeBrowser()
        plan, report = self.run_plan(browser)
        self.assertEqual(len(browser.calls), 2)
        self.assertIsNotNone(report.stopped_reason)
        self.assertEqual(report.remaining, 4)
        self.assertEqual(plan.quota, 2)

    def test_daily_limit_is_per_account(self):
        self.load([], ["a", "b", "c"])
        self.make_account("acc2", "other")
        self.db.set_settings({"max_unfollows_per_day": 2})
        self.db.add_sync("acc2", "browser", 0, 1, None, None, True)
        self.db.log_action("acc1", "unfollow", "old1", "success")
        self.db.log_action("acc1", "unfollow", "old2", "success")
        self.db.log_action("acc2", "unfollow", "old3", "success")
        self.db.log_action("acc2", "unfollow", "old4", "success")
        self.assertEqual(self.um.build_plan("acc1").quota, 0)
        self.assertEqual(self.um.build_plan("acc2").quota, 0)
        self.assertEqual(self.um.remaining_quota("acc2"), 0)

    def test_stops_on_security_check(self):
        self.load([], ["a", "b", "c"])
        browser = FakeBrowser(errors={"b": SecurityCheckError()})
        _, report = self.run_plan(browser)
        self.assertEqual(browser.calls, ["a", "b"])
        self.assertEqual(report.count(UnfollowOutcome.BLOCKED), 1)
        self.assertIn("Sicherheitsprüfung", report.stopped_reason)
        self.assertEqual(self.db.get_list("acc1", "following"), ["b", "c"])

    def test_stops_after_consecutive_unknown_states(self):
        self.load([], ["a", "b", "c", "d", "e"])
        browser = FakeBrowser(
            outcomes={u: UnfollowOutcome.UNKNOWN_STATE for u in "abcde"})
        _, report = self.run_plan(browser)
        self.assertEqual(len(browser.calls), 3)
        self.assertIsNotNone(report.stopped_reason)

    def test_follows_back_is_not_unfollowed_and_data_corrected(self):
        self.load([], ["a", "b"])
        browser = FakeBrowser(outcomes={"a": UnfollowOutcome.FOLLOWS_BACK})
        self.run_plan(browser)
        self.assertIn("a", self.db.get_list("acc1", "followers"))
        self.assertIn("a", self.db.get_list("acc1", "following"))
        self.assertEqual(self.fm.get_comparison("acc1").not_following_back, [])

    def test_incomplete_or_missing_data_blocks_plan(self):
        with self.assertRaises(IncompleteDataError):
            self.um.build_plan("acc1")
        self.load([], ["a"], complete=False)
        with self.assertRaises(IncompleteDataError):
            self.um.build_plan("acc1")

    def test_selection_only_accepts_known_non_followers(self):
        self.load(["m"], ["m", "n", "o"])
        plan = self.um.build_plan("acc1", ["N", "m", "unknown", "n"])
        self.assertEqual(plan.candidates, ["n"])

    def test_stop_event_halts_before_next_account(self):
        self.load([], ["a", "b", "c"])

        class StoppingBrowser(FakeBrowser):
            def unfollow(inner, username):  # noqa: N805
                result = super().unfollow(username)
                self.stop.set()
                return result

        browser = StoppingBrowser()
        _, report = self.run_plan(browser)
        self.assertEqual(browser.calls, ["a"])
        self.assertEqual(report.stopped_reason, "Vom Benutzer gestoppt.")


class DiagnosticsTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.make_account("a", "alice")
        self.make_account("b", "bob")

    def run_checks(self, sessions):
        return run_local_checks(
            self.db, sessions, check_browser=False,
            data_dir=self.dir / "data", profiles_dir=self.dir / "profiles",
            logs_dir=self.dir / "logs")

    def test_local_checks_cover_all_areas_and_flag_logged_out_session(self):
        checks = self.run_checks({"a": "logged_in", "b": "logged_out"})
        by_name = {check.name: check for check in checks}
        self.assertEqual(by_name["Python"].status, OK)
        self.assertEqual(by_name["Playwright"].status, OK)
        self.assertEqual(by_name["Integrität"].status, OK)
        self.assertEqual(by_name["Schema"].status, OK)
        self.assertEqual(by_name["@alice"].status, OK)
        self.assertEqual(by_name["@bob"].status, WARNING)
        self.assertIn("anmelden", by_name["@bob"].hint.lower())
        self.assertEqual(by_name["Datenordner"].status, OK)
        self.assertTrue((self.dir / "data").is_dir())
        self.assertEqual({check.area for check in checks},
                         {"System", "Datenbank", "Dateien", "Sessions"})

    def test_no_open_session_is_only_information(self):
        checks = self.run_checks({})
        session_checks = [check for check in checks if check.area == "Sessions"]
        self.assertEqual([check.status for check in session_checks], [INFO])
        self.assertIn("Keine Browser-Sessions", session_checks[0].detail)

    def test_missing_username_is_reported(self):
        self.db.add_account("c", "", "Account 3")
        checks = self.run_checks({})
        accounts_check = next(check for check in checks if check.name == "Accounts")
        self.assertEqual(accounts_check.status, WARNING)
        self.assertIn("1 von 3", accounts_check.detail)


class NameFilterTests(unittest.TestCase):
    def test_own_reserved_and_duplicate_names_are_removed(self):
        names = InstagramBrowser._filter_names(
            ["alice", "explore", "alice", "", None, "bob"], "ALICE")
        self.assertEqual(names, {"bob"})


class ListCountCheckTests(unittest.TestCase):
    def test_duplicate_links_are_not_counted_but_missing_names_warn(self):
        check = list_count_check("Instagram-Oberfläche", "Follower-Dialog", 22, 11, 12)
        self.assertEqual(check.status, WARNING)
        self.assertIn("11 eindeutige Namen", check.detail)
        self.assertIn("22 Link-Treffer", check.detail)
        self.assertIn("Zähler: 12", check.detail)
        self.assertIn("fehlen Namen", check.hint)

    def test_more_names_than_counter_warns_about_deleted_profile(self):
        check = list_count_check("Instagram-Oberfläche", "Follower-Dialog", 30, 15, 12)
        self.assertEqual(check.status, WARNING)
        self.assertIn("mehr Namen als der Zähler", check.hint)
        self.assertIn("gelöschtes/deaktiviertes Profil", check.hint)

    def test_matching_count_is_ok(self):
        check = list_count_check("Instagram-Oberfläche", "Follower-Dialog", 24, 24, 24)
        self.assertEqual(check.status, OK)
        self.assertIn("24 eindeutige Namen", check.detail)

    def test_large_list_visible_part_is_not_a_warning(self):
        check = list_count_check("Instagram-Oberfläche", "Follower-Dialog", 20, 10, 500)
        self.assertEqual(check.status, OK)
        self.assertIn("sichtbarer Anfang", check.detail)

    def test_unknown_counter_is_ok_when_names_were_read(self):
        check = list_count_check("Instagram-Oberfläche", "Follower-Dialog", 8, 4, None)
        self.assertEqual(check.status, OK)
        self.assertIn("nicht exakt lesbar", check.detail)


class FakeSessionBrowser:
    def __init__(self, status="logged_in", is_open=True):
        self.status = status
        self.open = is_open

    def is_open(self):
        return self.open

    def session_status(self):
        return self.status if self.open else "closed"


class BatchSyncWorkerTests(DbTestCase):
    def setUp(self):
        super().setUp()
        for account_id, name in (("a", "alice"), ("b", "bob"),
                                 ("c", "carl"), ("d", "dora")):
            self.make_account(account_id, name)
        self.progress_calls = []
        self.worker = BrowserWorker(
            self.db, self.dir / "profiles",
            post=lambda func, *args: func(*args),
            on_status=lambda statuses: None,
            on_username=lambda account_id, name: None,
        )
        self.worker._browsers = {
            "a": FakeSessionBrowser(),
            "b": FakeSessionBrowser(status="logged_out"),
            "c": FakeSessionBrowser(),
            "d": FakeSessionBrowser(),
        }

    def job(self, browser, account_id, stop_event, progress):
        progress(f"Lese {account_id} …", 0.5)
        if account_id == "c":
            raise AppError("Testfehler")
        return SyncSummary("browser", 2, 3, 2, 3, True)

    def test_error_and_missing_login_do_not_stop_others(self):
        results = self.worker._run_batch(
            ["a", "b", "c", "d"], self.job,
            lambda *args: self.progress_calls.append(args))
        self.assertEqual([(r.account_id, r.status) for r in results],
                         [("a", "ok"), ("b", "skipped"), ("c", "error"), ("d", "ok")])
        self.assertEqual(results[1].detail, "Nicht angemeldet")
        self.assertEqual(results[2].detail, "Testfehler")
        self.assertEqual(results[3].summary.followers, 2)
        # Fortschritt nur für tatsächlich gestartete Accounts, in richtiger Reihenfolge.
        self.assertEqual(sorted({call[0] for call in self.progress_calls}), [1, 3, 4])
        self.assertEqual(self.progress_calls[0][3], "Starte …")
        self.assertEqual(self.progress_calls[1][3], "Lese a …")

    def test_closed_browser_and_missing_account_are_skipped(self):
        self.worker._browsers["a"] = FakeSessionBrowser(is_open=False)
        results = self.worker._run_batch(["a", "fehlt"], self.job, None)
        self.assertEqual([r.status for r in results], ["skipped", "skipped"])
        self.assertIn("Browser", results[0].detail)
        self.assertEqual(results[1].detail, "Account nicht gefunden")

    def test_stop_cancels_remaining_accounts(self):
        self.worker.stop_event.set()
        results = self.worker._run_batch(["a", "b"], self.job, None)
        self.assertEqual([r.status for r in results], ["cancelled", "cancelled"])
        self.assertEqual(self.progress_calls, [])


class BatchSyncReportTests(unittest.TestCase):
    def test_summary_lists_every_account_and_counts(self):
        report = BatchSyncReport([
            BatchSyncResult("a", "alice", "ok",
                            summary=SyncSummary("browser", 10, 20, 10, 20, True)),
            BatchSyncResult("b", "bob", "ok",
                            summary=SyncSummary("browser", 5, 6, 8, 9, False,
                                                "Listen unvollständig")),
            BatchSyncResult("c", "", "skipped", "Nicht angemeldet"),
            BatchSyncResult("d", "dora", "error", "Zeitüberschreitung"),
        ])
        self.assertEqual(report.counts(), {"complete": 1, "incomplete": 1, "skipped": 1,
                                           "error": 1, "cancelled": 0})
        text = report.summary()
        self.assertIn("1 vollständig", text)
        self.assertIn("1 Fehler", text)
        self.assertIn("@alice: 10 Follower, 20 Following", text)
        self.assertIn("@bob: unvollständig – Listen unvollständig", text)
        self.assertIn("– Account: Nicht angemeldet", text)
        self.assertIn("@dora: Zeitüberschreitung", text)


if __name__ == "__main__":
    unittest.main()
