import unittest

import calc_and_storage


class TestListAllExams(unittest.TestCase):
    def test_lists_exams_by_date_then_course(self):
        user_data = {
            "courses": {
                "統計學": {
                    "events": [
                        {"name": "期末考", "date": "2026-12-20"},
                        {"name": "小考", "date": "2026-12-10"},
                    ]
                },
                "物理": {
                    "events": [{"name": "期中考", "date": "2026-12-10"}]
                },
            }
        }

        self.assertEqual(
            calc_and_storage.list_all_exams(user_data),
            [
                {"course": "物理", "name": "期中考", "date": "2026-12-10"},
                {"course": "統計學", "name": "小考", "date": "2026-12-10"},
                {"course": "統計學", "name": "期末考", "date": "2026-12-20"},
            ],
        )

    def test_skips_missing_invalid_and_malformed_events(self):
        user_data = {
            "courses": {
                "統計學": {
                    "events": [
                        {"name": "有效考試", "date": "2026-12-15"},
                        {"name": "錯誤日期", "date": "2026/12/16"},
                        {"name": "不存在日期"},
                        {"date": "2026-12-17"},
                        {"name": "   ", "date": "2026-12-18"},
                        None,
                        "not an event",
                    ]
                },
                "物理": {"events": "invalid event collection"},
                "化學": None,
            }
        }

        self.assertEqual(
            calc_and_storage.list_all_exams(user_data),
            [{"course": "統計學", "name": "有效考試", "date": "2026-12-15"}],
        )

    def test_missing_courses_returns_empty_list(self):
        self.assertEqual(calc_and_storage.list_all_exams({}), [])

    def test_rejects_invalid_user_or_course_data(self):
        with self.assertRaisesRegex(ValueError, "使用者資料"):
            calc_and_storage.list_all_exams(None)
        with self.assertRaisesRegex(ValueError, "課程資料"):
            calc_and_storage.list_all_exams({"courses": []})


class TestTargetScoreValidation(unittest.TestCase):
    def test_accepts_finite_target_scores_between_zero_and_100(self):
        for score in (0, 85, 100, 85.5):
            with self.subTest(score=score):
                valid, _ = calc_and_storage.validate_target_score(score)
                self.assertTrue(valid)

    def test_rejects_target_scores_outside_range_or_not_finite_numbers(self):
        for score in (-1, 101, float("nan"), float("inf"), "85", True):
            with self.subTest(score=score):
                valid, _ = calc_and_storage.validate_target_score(score)
                self.assertFalse(valid)


class TestTargetScoreRegression(unittest.TestCase):
    def test_required_score_is_63_75_when_midterm_is_105(self):
        self.assertEqual(
            calc_and_storage.required_score(
                {"作業": 20, "期中考": 30, "出席": 10, "期末考": 40},
                {"作業": 90, "期中考": 105, "出席": 100},
                "期末考",
                85,
            ),
            63.75,
        )


if __name__ == "__main__":
    unittest.main()
