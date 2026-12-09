from datetime import date
import os
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

import calc_and_storage
import commands


class TestGuidedGradeCommand(unittest.TestCase):
    def setUp(self):
        clock = patch("exam_calendar.today", return_value=date(2026, 12, 1))
        clock.start()
        self.addCleanup(clock.stop)
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.data_file = os.path.join(self.temporary_directory.name, "users.json")
        patcher = patch.object(calc_and_storage, "DATA_FILE", self.data_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user_id = "GUIDED_GRADE_USER"
        self.seed_data()

    def seed_data(self):
        calc_and_storage.save_data(
            {
                "users": {
                    self.user_id: {
                        "courses": {
                            "統計學": {
                                "grading": {"作業": 20, "期中考": 30, "期末考": 50},
                                "grades": {},
                                "events": [],
                            }
                        },
                        "pending": None,
                    }
                }
            }
        )

    def send(self, text, user_id=None):
        return commands.handle_text(user_id or self.user_id, text)

    def user_data(self, user_id=None):
        return calc_and_storage.load_data()["users"][user_id or self.user_id]

    def test_delete_course_confirm_cancel_and_user_isolation(self):
        self.send("配分 統計學 期末100", "other")
        self.send("確認", "other")
        self.send("成績 統計學 作業 90")
        self.send("確認")
        self.send("考試 統計學 小考 2027-06-10")
        self.send("確認")
        self.assertIn("找不到", self.send("刪除課程 不存在"))
        self.assertIn("成績 1 筆，考試 1 場", self.send("刪除課程 統計學"))
        self.send("取消")
        self.assertIn("小考", self.send("全部考試"))
        self.send("刪除課程 統計學")
        self.assertIn("已刪除", self.send("確認"))
        self.assertNotIn("統計學", self.user_data()["courses"])
        self.assertNotIn("小考", self.send("全部考試"))
        self.assertIn("統計學", self.user_data("other")["courses"])

    def test_unknown_command_shows_full_help_and_preserves_pending(self):
        self.send("刪除課程 統計學")
        before = self.user_data()
        help_text = self.send("說明")
        result = self.send("刪除 統計學")
        self.assertEqual(result, "無法辨識這個指令。\n" + help_text)
        for command in ("刪除課程 課名", "關閉提醒 課名 日期", "確認日曆 確認碼", "引導試算 課名"):
            self.assertIn(command, result)
        self.assertEqual(self.user_data(), before)

    def start_until_item(self, score="85"):
        self.send("新增成績")
        self.send(score)
        return self.send("統計學")

    def start_grading(self, course_name="新課程"):
        self.assertIn("課程名稱", self.send("開始配分"))
        self.assertIn("第一個評分項目", self.send(course_name))

    def add_grading_item(self, name, weight, continue_after=True):
        self.send(name)
        result = self.send(str(weight))
        if continue_after:
            self.assertIn("繼續", result)
        return result

    def test_normal_guided_grade_flow_saves_only_after_confirmation(self):
        self.assertIn("請輸入這次的成績分數", self.send("新增成績"))
        self.assertIn("請輸入課程名稱", self.send("85"))
        course_prompt = self.send("統計學")
        self.assertIn("作業、期中考、期末考", course_prompt)
        preview = self.send("期中考")
        self.assertIn("成績預覽", preview)
        self.assertEqual(self.user_data()["courses"]["統計學"]["grades"], {})
        self.assertEqual(self.user_data()["pending"]["type"], "grade")

        result = self.send("確認")
        self.assertIn("已儲存為 85 分", result)
        self.assertEqual(
            self.user_data()["courses"]["統計學"]["grades"]["期中考"], 85
        )

    def test_over_100_score_warns_and_preserves_original_score(self):
        self.send("新增成績")
        warning = self.send("105")
        self.assertIn("警告", warning)
        self.send("統計學")
        preview = self.send("期中考")
        self.assertIn("105", preview)
        self.assertIn("警告", preview)
        self.send("確認")
        self.assertEqual(
            self.user_data()["courses"]["統計學"]["grades"]["期中考"], 105
        )

    def test_invalid_score_keeps_ask_score_step(self):
        self.send("新增成績")
        result = self.send("abc")
        self.assertIn("分數格式錯誤", result)
        self.assertEqual(self.user_data()["flow"]["step"], "ask_score")
        self.assertNotIn("score", self.user_data()["flow"]["data"])

    def test_missing_course_keeps_ask_course_step(self):
        self.send("新增成績")
        self.send("85")
        result = self.send("不存在的課")
        self.assertIn("找不到課程", result)
        self.assertEqual(self.user_data()["flow"]["step"], "ask_course")
        self.assertNotIn("course", self.user_data()["flow"]["data"])

    def test_missing_item_keeps_ask_item_step(self):
        self.start_until_item()
        result = self.send("小考")
        self.assertIn("找不到評分項目", result)
        self.assertEqual(self.user_data()["flow"]["step"], "ask_item")
        self.assertIsNone(self.user_data()["pending"])

    def test_overwrite_preview_shows_old_and_new_scores(self):
        user = self.user_data()
        user["courses"]["統計學"]["grades"]["期中考"] = 72
        calc_and_storage.save_data({"users": {self.user_id: user}})

        self.start_until_item("90")
        preview = self.send("期中考")
        self.assertIn("原成績：72 分", preview)
        self.assertIn("新成績：90 分", preview)
        self.assertEqual(
            self.user_data()["courses"]["統計學"]["grades"]["期中考"], 72
        )

    def test_cancel_mid_flow_clears_flow_without_changing_course(self):
        self.send("新增成績")
        self.send("85")
        result = self.send("取消")
        self.assertIn("已取消", result)
        self.assertIsNone(self.user_data()["flow"])
        self.assertIsNone(self.user_data()["pending"])
        self.assertEqual(self.user_data()["courses"]["統計學"]["grades"], {})

    def test_flow_is_isolated_between_user_ids(self):
        self.send("新增成績", user_id="USER_A")
        self.send("新增成績", user_id="USER_B")
        self.send("88", user_id="USER_A")

        data = calc_and_storage.load_data()["users"]
        self.assertEqual(data["USER_A"]["flow"]["step"], "ask_course")
        self.assertEqual(data["USER_A"]["flow"]["data"]["score"], 88)
        self.assertEqual(data["USER_B"]["flow"]["step"], "ask_score")
        self.assertEqual(data["USER_B"]["flow"]["data"], {})

    def test_confirm_while_flow_is_incomplete_does_not_advance_or_save(self):
        self.send("新增成績")
        before = self.user_data()["flow"]
        result = self.send("確認")
        self.assertIn("請先完成目前問題", result)
        self.assertEqual(self.user_data()["flow"], before)
        self.assertIsNone(self.user_data()["pending"])

    def test_help_does_not_change_active_flow(self):
        self.send("新增成績")
        before = self.user_data()["flow"]
        help_text = self.send("說明")
        self.assertIn("新增成績", help_text)
        self.assertEqual(self.user_data()["flow"], before)

    def test_flow_is_cleared_when_pending_preview_is_created(self):
        self.start_until_item()
        preview = self.send("期中考")
        user = self.user_data()
        self.assertIn("成績預覽", preview)
        self.assertIsNone(user["flow"])
        self.assertEqual(user["pending"]["type"], "grade")

    def test_grading_flow_adds_four_items_and_waits_for_confirmation(self):
        self.start_grading()
        for index, (item, weight) in enumerate(
            [("作業", 20), ("期中考", 30), ("期末考", 40), ("出席", 10)]
        ):
            self.add_grading_item(item, weight)
            if index < 3:
                self.assertIn("下一個評分項目", self.send("繼續"))

        preview = self.send("完成")
        self.assertIn("總計：100%", preview)
        self.assertEqual(self.user_data()["flow"], None)
        self.assertEqual(self.user_data()["pending"]["grading"], {
            "作業": 20, "期中考": 30, "期末考": 40, "出席": 10
        })
        self.assertNotIn("新課程", self.user_data()["courses"])
        self.send("確認")
        self.assertEqual(
            self.user_data()["courses"]["新課程"]["grading"],
            {"作業": 20, "期中考": 30, "期末考": 40, "出席": 10},
        )

    def test_grading_flow_can_continue_to_add_multiple_items(self):
        self.start_grading()
        for index in range(3):
            self.add_grading_item(f"項目{index + 1}", 25)
            if index < 2:
                self.assertIn("下一個評分項目", self.send("繼續"))
        self.assertEqual(len(self.user_data()["flow"]["data"]["grading"]), 3)

    def test_grading_flow_rejects_duplicate_item(self):
        self.start_grading()
        self.add_grading_item("作業", 50)
        self.send("繼續")
        result = self.send("作業")
        self.assertIn("已存在", result)
        self.assertEqual(self.user_data()["flow"]["step"], "ask_item")
        self.assertEqual(self.user_data()["flow"]["data"]["grading"], {"作業": 50})

    def test_grading_flow_rejects_non_integer_weight(self):
        self.start_grading()
        self.send("作業")
        result = self.send("20.5")
        self.assertIn("整數", result)
        self.assertEqual(self.user_data()["flow"]["step"], "ask_weight")
        self.assertEqual(self.user_data()["flow"]["data"]["grading"], {})

    def test_grading_flow_rejects_negative_and_over_100_weights(self):
        self.start_grading()
        self.send("作業")
        for invalid_weight in ("-1", "101"):
            result = self.send(invalid_weight)
            self.assertIn("0 到 100", result)
            self.assertEqual(self.user_data()["flow"]["step"], "ask_weight")
            self.assertEqual(self.user_data()["flow"]["data"]["grading"], {})

    def test_90_percent_cannot_be_saved_and_can_be_completed_after_more_items(self):
        self.start_grading()
        for item, weight in (("作業", 30), ("期中考", 30), ("期末考", 30)):
            self.add_grading_item(item, weight)
            if item != "期末考":
                self.send("繼續")
        result = self.send("完成")
        self.assertIn("不足 100%", result)
        self.assertIsNone(self.user_data()["pending"])
        self.assertEqual(self.user_data()["flow"]["step"], "ask_continue")

        self.send("繼續")
        self.send("出席")
        self.send("10")
        result = self.send("完成")
        self.assertIn("總計：100%", result)
        self.assertEqual(self.user_data()["pending"]["type"], "grading")

    def test_100_percent_grading_saves_after_confirmation(self):
        self.start_grading()
        self.add_grading_item("作業", 100)
        preview = self.send("完成")
        self.assertIn("總計：100%", preview)
        self.send("確認")
        self.assertEqual(self.user_data()["courses"]["新課程"]["grading"], {"作業": 100})

    def test_110_percent_warns_and_saves_without_scaling(self):
        self.start_grading()
        self.add_grading_item("作業", 100)
        self.send("繼續")
        self.add_grading_item("加分", 10)
        preview = self.send("完成")
        self.assertIn("總計：110%", preview)
        self.assertIn("警告", preview)
        self.assertEqual(self.user_data()["pending"]["grading"], {"作業": 100, "加分": 10})
        self.send("確認")
        self.assertEqual(
            self.user_data()["courses"]["新課程"]["grading"],
            {"作業": 100, "加分": 10},
        )

    def test_grading_changes_preserve_existing_records(self):
        stored_user = self.user_data()
        course = stored_user["courses"]["統計學"]
        course["grades"]["作業"] = 88
        course["events"].append({"name": "期末考", "date": "2026-12-25"})
        course["target_score"] = 85
        original_course = deepcopy(course)
        calc_and_storage.save_data({"users": {self.user_id: stored_user}})

        self.start_grading("統計學")
        self.add_grading_item("期末考", 90)
        self.send("繼續")
        self.add_grading_item("出席", 10)
        self.assertIn("作業", self.send("完成"))
        self.send("取消")
        self.assertIn("作業", self.send("配分 統計學 期末考100"))
        self.assertIsNone(self.user_data()["pending"])
        self.start_grading("統計學")
        self.add_grading_item("作業", 100)
        preview = self.send("完成")
        self.assertIn("只更新配分", preview)
        self.assertEqual(self.user_data()["courses"]["統計學"], original_course)

        self.send("確認")
        original_course["grading"] = {"作業": 100}
        self.assertEqual(self.user_data()["courses"]["統計學"], original_course)
        self.assertIn("只更新配分", self.send("配分 統計學 作業40 期末考60"))
        self.assertIn("配分已更新", self.send("確認"))
        original_course["grading"] = {"作業": 40, "期末考": 60}
        self.assertEqual(self.user_data()["courses"]["統計學"], original_course)

    def test_cancel_grading_flow_preserves_existing_course(self):
        stored_user = self.user_data()
        course = stored_user["courses"]["統計學"]
        course["grades"]["作業"] = 91
        course["events"].append({"name": "期中考", "date": "2026-12-25"})
        course["target_score"] = 85
        original_course = deepcopy(course)
        calc_and_storage.save_data({"users": {self.user_id: stored_user}})

        self.start_grading("統計學")
        self.add_grading_item("新配分", 50)
        self.assertEqual(self.user_data()["courses"]["統計學"], original_course)
        self.send("取消")
        self.assertEqual(self.user_data()["courses"]["統計學"], original_course)
        self.assertIsNone(self.user_data()["flow"])
        self.assertIsNone(self.user_data()["pending"])

    def test_grading_flow_limits_course_to_20_items(self):
        self.start_grading()
        for index in range(20):
            self.add_grading_item(f"項目{index + 1}", 5)
            if index < 19:
                self.send("繼續")

        result = self.send("繼續")
        self.assertIn("20 個項目", result)
        self.assertEqual(len(self.user_data()["flow"]["data"]["grading"]), 20)
        self.assertEqual(self.user_data()["flow"]["step"], "ask_continue")

    def test_grading_flow_is_isolated_between_user_ids(self):
        self.send("開始配分", user_id="USER_A")
        self.send("開始配分", user_id="USER_B")
        self.send("新課程A", user_id="USER_A")

        users = calc_and_storage.load_data()["users"]
        self.assertEqual(users["USER_A"]["flow"]["step"], "ask_item")
        self.assertEqual(users["USER_A"]["flow"]["data"]["course"], "新課程A")
        self.assertEqual(users["USER_B"]["flow"]["step"], "ask_course")
        self.assertEqual(users["USER_B"]["flow"]["data"], {})

    def test_other_menu_entry_does_not_replace_active_flow_or_pending(self):
        self.send("開始配分")
        flow_before = deepcopy(self.user_data()["flow"])
        result = self.send("新增成績")
        self.assertIn("請先完成", result)
        self.assertEqual(self.user_data()["flow"], flow_before)

        self.send("取消")
        self.start_grading()
        self.add_grading_item("作業", 100)
        self.send("完成")
        pending_before = deepcopy(self.user_data()["pending"])
        result = self.send("新增成績")
        self.assertIn("請先輸入", result)
        self.assertEqual(self.user_data()["pending"], pending_before)

    def test_exam_information_sorts_by_date_then_course_and_is_user_scoped(self):
        data = calc_and_storage.load_data()
        stats = data["users"][self.user_id]["courses"]["統計學"]
        stats["events"] = [
            {"name": "期末考", "date": "2026-12-20"},
            {"name": "小考", "date": "2026-12-10"},
        ]
        data["users"][self.user_id]["courses"]["物理"] = {
            "grading": {"期末考": 100},
            "grades": {},
            "events": [{"name": "期中考", "date": "2026-12-10"}],
        }
        data["users"]["OTHER_USER"] = {
            "courses": {
                "他人的課": {
                    "events": [{"name": "不應出現", "date": "2026-12-01"}]
                }
            },
            "pending": None,
        }
        calc_and_storage.save_data(data)

        result = self.send("全部考試")
        lines = result.splitlines()
        self.assertEqual(lines[1:], [
            "2026-12-10｜物理｜期中考",
            "2026-12-10｜統計學｜小考",
            "2026-12-20｜統計學｜期末考",
        ])
        self.assertNotIn("不應出現", result)

    def test_exam_information_handles_empty_and_malformed_events(self):
        self.assertIn("目前沒有已登記考試", self.send("考試資訊"))
        data = calc_and_storage.load_data()
        events = data["users"][self.user_id]["courses"]["統計學"]["events"]
        events.extend([
            {"name": "錯誤日期", "date": "2026/12/01"},
            {"date": "2026-12-02"},
            None,
            "bad event",
        ])
        calc_and_storage.save_data(data)
        self.assertIn("目前沒有已登記考試", self.send("考試資訊"))

    def test_exam_information_limits_output_to_20_and_reports_remaining(self):
        data = calc_and_storage.load_data()
        data["users"][self.user_id]["courses"]["統計學"]["events"] = [
            {"name": f"考試{i}", "date": f"2026-12-{i:02d}"}
            for i in range(1, 23)
        ]
        calc_and_storage.save_data(data)

        result = self.send("全部考試")
        self.assertEqual(len(result.splitlines()), 22)
        self.assertIn("2026-12-20｜統計學｜考試20", result)
        self.assertNotIn("考試21", result)
        self.assertIn("全部考試 2", result)
        self.assertIn("考試22", self.send("全部考試 2"))

    def test_exam_information_prefers_data_layer_list_function_when_available(self):
        with patch.object(
            calc_and_storage,
            "list_all_exams",
            return_value=[
                {"course": "統計學", "name": "期中考", "date": "2026-12-10"}
            ],
            create=True,
        ) as list_exams:
            result = self.send("全部考試")
        list_exams.assert_called_once()
        self.assertIn("2026-12-10｜統計學｜期中考", result)

    def test_learning_goal_menu_shows_set_query_and_trial_options(self):
        result = self.send("學習目標")
        self.assertIn("設目標 統計學 85", result)
        self.assertIn("查目標 統計學", result)
        self.assertIn("試算 統計學 目標 85 項目 期末考", result)

    def test_trial_buttons_and_assumptions_preserve_grades(self):
        self.send("設目標 統計學 80")
        self.send("確認")
        menu = commands.line_payload(self.send("學習目標"))
        self.assertEqual(menu["quickReply"]["items"][0]["action"]["text"], "查目標 統計學")
        self.assertIn("逐步試算", self.send("查目標 統計學"))
        self.assertIn("作業", self.send("引導試算 統計學"))
        self.assertIn("期中考", self.send("80"))
        self.assertIn("所需分數：80 分", self.send("80"))
        self.assertEqual(self.user_data()["courses"]["統計學"]["grades"], {})
        self.assertIsNone(self.user_data()["flow"])

    def test_upcoming_exams_today_and_three_future_entries(self):
        data = calc_and_storage.load_data()
        course = data["users"][self.user_id]["courses"]["統計學"]
        course["events"] = [{"name":f"考試{i}", "date":f"2026-12-{i:02d}"} for i in range(1,12)]
        calc_and_storage.save_data(data)
        with patch("exam_calendar.today", return_value=date(2026, 12, 8)):
            result = self.send("考試資訊")
        self.assertIn("考試8（今天）", result)
        self.assertIn("考試10（還有 2 天）", result)
        self.assertNotIn("考試11", result)

    def test_grade_query_menu_lists_courses_and_query_commands(self):
        result = self.send("成績查詢")
        self.assertIn("統計學", result)
        self.assertIn("查成績 統計學", result)
        self.assertIn("總成績 統計學", result)

    def test_grade_query_menu_explains_when_no_courses_exist(self):
        result = self.send("成績查詢", user_id="EMPTY_USER")
        self.assertIn("目前沒有已建立的課程", result)
        self.assertIn("新增配分", result)

    def test_set_target_waits_for_confirmation_before_saving(self):
        preview = self.send("設目標 統計學 85")
        self.assertIn("學習目標預覽", preview)
        self.assertEqual(self.user_data()["pending"], {
            "type": "target", "course": "統計學", "score": 85
        })
        self.assertNotIn("target_score", self.user_data()["courses"]["統計學"])

        result = self.send("確認")
        self.assertIn("已設定為 85 分", result)
        self.assertEqual(self.user_data()["courses"]["統計學"]["target_score"], 85)
        self.assertIsNone(self.user_data()["pending"])

    def test_set_target_rejects_missing_course_and_invalid_scores(self):
        self.assertIn("找不到課程", self.send("設目標 不存在 85"))
        for score in ("-1", "101", "abc", "nan", "inf"):
            with self.subTest(score=score):
                result = self.send(f"設目標 統計學 {score}")
                self.assertTrue("目標" in result or "分數" in result)
                self.assertIsNone(self.user_data()["pending"])

    def test_query_target_shows_known_weighted_sum_and_unknown_items(self):
        data = calc_and_storage.load_data()
        course = data["users"][self.user_id]["courses"]["統計學"]
        course["target_score"] = 85
        course["grades"] = {"作業": 90, "期中考": 80}
        calc_and_storage.save_data(data)

        result = self.send("查目標 統計學")
        self.assertIn("學期目標：85 分", result)
        self.assertIn("目前已知加權累計：42 分", result)
        self.assertIn("尚未輸入（未計入累計）：期末考", result)
        self.assertIn("「期末考」占 50%，達標所需分數：86 分", result)

    def test_query_target_explicitly_reports_missing_target(self):
        result = self.send("查目標 統計學")
        self.assertIn("尚未設定學期目標", result)
        self.assertIn("目前已知加權累計：0 分", result)
        self.assertIn("尚未輸入（未計入累計）", result)



if __name__ == "__main__":
    unittest.main()
