import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import calc_and_storage as storage
import commands


class TestUserStorage(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "users.json"
        patcher = patch.object(storage, "DATA_FILE", self.source)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.a = "TEST_LINE_A"
        self.b = "TEST_LINE_B"

    def save_course(self, user_id, course_name):
        data = storage.load_user_data(user_id)
        data["courses"][course_name] = {
            "grading": {"作業": 100},
            "grades": {"作業": 80},
            "events": [{"name": "期末考", "date": "2026-12-25"}],
            "target_score": 85,
        }
        storage.save_user_data(user_id, data)
        return data

    def test_add_statistics_and_reload(self):
        path = storage.get_user_path(self.a)
        self.assertEqual(path, self.source.parent / "users" / (
            hashlib.sha256(self.a.encode("utf-8")).hexdigest() + ".json"
        ))
        expected = self.save_course(self.a, "統計學")
        self.assertEqual(storage.load_user_data(self.a), expected)
        self.assertNotIn(self.a, path.read_text(encoding="utf-8"))

    def test_two_users_have_separate_courses_and_grades(self):
        first = self.save_course(self.a, "統計學")
        first_path = storage.get_user_path(self.a)
        before = first_path.read_bytes()
        self.assertEqual(storage.load_user_data(self.b)["courses"], {})
        self.assertFalse(storage.get_user_path(self.b).exists())
        second = self.save_course(self.b, "Python")
        self.assertEqual(first_path.read_bytes(), before)
        self.assertNotEqual(first_path, storage.get_user_path(self.b))
        self.assertEqual(list(storage.load_user_data(self.a)["courses"]), ["統計學"])
        self.assertEqual(list(storage.load_user_data(self.b)["courses"]), ["Python"])
        first["courses"]["統計學"]["grades"]["作業"] = 95
        storage.save_user_data(self.a, first)
        self.assertEqual(storage.load_user_data(self.a), first)
        self.assertEqual(storage.load_user_data(self.b), second)

    def test_new_python_process_reads_saved_data_from_another_working_directory(self):
        expected = self.save_course(self.a, "統計學")
        project = Path(storage.__file__).resolve().parent
        script = (
            "import json, sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import calc_and_storage as storage\n"
            "assert storage.DATA_FILE == Path(sys.argv[1]) / 'data' / 'users.json'\n"
            "storage.DATA_FILE = sys.argv[2]\n"
            "print(json.dumps(storage.load_user_data(sys.argv[3])))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script, str(project), str(self.source), self.a],
            cwd=self.source.parent, capture_output=True, text=True, check=True, timeout=15,
        )
        self.assertEqual(json.loads(result.stdout), expected)

    def test_pending_and_flow_are_isolated(self):
        first = {"courses": {}, "pending": {"type": "grading"}, "flow": None}
        second = {"courses": {}, "pending": None, "flow": {"type": "add_grade"}}
        storage.save_user_data(self.a, first)
        storage.save_user_data(self.b, second)
        self.assertEqual(storage.load_user_data(self.a), first)
        self.assertEqual(storage.load_user_data(self.b), second)

    def test_commands_store_two_accounts_and_update_only_the_current_grade(self):
        for user_id, course in ((self.a, "統計學"), (self.b, "Python")):
            self.assertIn("配分預覽", commands.handle_text(user_id, f"配分 {course} 作業100"))
            self.assertIn("配分已建立", commands.handle_text(user_id, "確認"))

        second = storage.get_user_path(self.b).read_bytes()
        commands.handle_text(self.a, "成績 統計學 作業 95")
        commands.handle_text(self.a, "確認")
        self.assertEqual(storage.load_user_data(self.a)["courses"]["統計學"]["grades"], {"作業": 95})
        self.assertEqual(list(storage.load_user_data(self.b)["courses"]), ["Python"])
        self.assertEqual(storage.get_user_path(self.b).read_bytes(), second)
        self.assertFalse(self.source.exists())

    def test_external_legacy_accounts_can_be_migrated_to_project_directory(self):
        external = self.source.parent / "external" / "users.json"
        with patch.object(storage, "DATA_FILE", external):
            storage.save_data({"users": {self.a: {"courses": {"統計學": {}}}}})

        with (
            patch.object(storage, "PROJECT_DATA_FILE", self.source),
            patch.object(storage, "EXTERNAL_LEGACY_FILE", external),
        ):
            with self.assertRaisesRegex(ValueError, "尚未搬移"):
                storage.load_user_data(self.a)
            with self.assertRaisesRegex(ValueError, "尚未搬移"):
                storage.save_user_data(self.a, {"courses": {}})
            self.assertEqual(storage.migrate_legacy_users(external), {"users": 1, "courses": 1, "created": 1})
            self.assertIn("統計學", storage.load_user_data(self.a)["courses"])
        self.assertEqual(external.read_bytes(), external.with_suffix(".json.bak").read_bytes())

    def test_corrupt_json_is_reported_and_preserved(self):
        path = storage.get_user_path(self.a)
        path.parent.mkdir()
        for original in (b'{"courses":', b'\xff', b'{"courses": []}', b'{"courses": {}, "extra": NaN}'):
            with self.subTest(original=original):
                path.write_bytes(original)
                with self.assertRaises(ValueError):
                    storage.load_user_data(self.a)
                with self.assertRaises(ValueError):
                    storage.save_user_data(self.a, {"courses": {}})
                self.assertEqual(path.read_bytes(), original)

    def test_migration_backs_up_and_verifies_data_and_can_be_repeated(self):
        first = self.save_course(self.a, "統計學")
        second = {"courses": {"Python": {"grading": {"報告": 100}}}, "pending": {"type": "grade"}}
        storage.save_data({"users": {self.a: first, self.b: second}})
        source_before = self.source.read_bytes()
        first_path = storage.get_user_path(self.a)
        first_before = first_path.stat().st_mtime_ns

        self.assertEqual(storage.migrate_legacy_users(), {"users": 2, "courses": 2, "created": 1})
        self.assertEqual(storage.migrate_legacy_users(), {"users": 2, "courses": 2, "created": 0})
        self.assertEqual(self.source.read_bytes(), source_before)
        self.assertEqual(self.source.with_suffix(".json.bak").read_bytes(), source_before)
        self.assertEqual(first_path.stat().st_mtime_ns, first_before)
        self.assertEqual(storage.load_user_data(self.b), {**second, "flow": None})

    def test_migration_conflict_preserves_both_versions(self):
        self.save_course(self.a, "統計學")
        path = storage.get_user_path(self.a)
        before = path.read_bytes()
        storage.save_data({"users": {self.a: {"courses": {}}, self.b: {"courses": {}}}})
        source_before = self.source.read_bytes()
        with self.assertRaisesRegex(ValueError, "既有使用者檔案與舊資料不同"):
            storage.migrate_legacy_users()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.source.read_bytes(), source_before)
        self.assertEqual(self.source.with_suffix(".json.bak").read_bytes(), source_before)
        self.assertFalse(storage.get_user_path(self.b).exists())

    def test_failed_replace_preserves_old_data_and_removes_temp_file(self):
        original = self.save_course(self.a, "統計學")
        path = storage.get_user_path(self.a)
        with patch.object(storage.os, "replace", side_effect=OSError("模擬寫入失敗")):
            with self.assertRaises(OSError):
                storage.save_user_data(self.a, {"courses": {}})
        self.assertEqual(storage.load_user_data(self.a), original)
        self.assertEqual(list(path.parent.iterdir()), [path])
