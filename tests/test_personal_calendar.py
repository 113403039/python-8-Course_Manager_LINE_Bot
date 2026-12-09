import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import exam_calendar


class ExamRulesTest(unittest.TestCase):
    def test_reminder_colons_in_guided_and_direct_commands(self):
        import commands

        for clock in ("15:15", "15：15"):
            for guided in (True, False):
                with self.subTest(clock=clock, guided=guided):
                    exam = {"name": "期末", "date": "2027-01-10"}
                    user = {"courses": {"數學": {"events": [exam]}}}
                    command = "提醒 數學 2027-01-10 1"
                    if guided:
                        commands._handle_text(user, command, lambda: None)
                    preview = commands._handle_text(user, clock if guided else f"{command} {clock}", lambda: None)
                    self.assertIn("15:15", preview)
                    commands._handle_text(user, "確認", lambda: None)
                    self.assertEqual(exam["reminder"]["time"], "15:15")
                    self.assertEqual(exam_calendar.due_times(exam, datetime(2027, 1, 1, tzinfo=exam_calendar.TW)),
                                     [datetime(2027, 1, 9, 15, 15, tzinfo=exam_calendar.TW)])

    def test_daily_and_selected_days_use_taipei_clock(self):
        exam = {"name": "期末考", "date": "2027-01-10"}
        user = {"courses": {"數學": {"events": [exam]}}}
        for mode, count in [("每天", 7), ("1,2,7", 3), ("1,2,3,4,5,6,7", 7), ("1,2,5", 3), ("5，2，5", 2), ("2", 1)]:
            change, _ = exam_calendar.preview(
                ["提醒", "數學", exam["date"], mode, "19:37"], user
            )
            exam_calendar.apply(user, change)
            times = exam_calendar.due_times(
                exam, datetime(2027, 1, 1, tzinfo=timezone.utc)
            )
            self.assertEqual(len(times), count)
            self.assertEqual(times[0].minute, 37)
            self.assertEqual(times[0].astimezone(timezone.utc).hour, 11)
        for invalid in ("0", "8", "1,8", "1,,5"):
            self.assertIsNone(exam_calendar.preview(["提醒", "數學", exam["date"], invalid, "13:00"], user)[0])
        self.assertIsNone(
            exam_calendar.preview(["提醒", "數學", exam["date"], "1", "24:00"], user)[0]
        )

    def test_google_event_id_is_stable_across_insert_patch_delete(self):
        import google_link
        from datetime import date

        token = Mock(status_code=200)
        token.json.return_value = {"access_token": "mock"}

        def response(status):
            import requests

            r = requests.Response()
            r.status_code = status
            return r

        with (
            patch.dict(
                os.environ, GOOGLE_CLIENT_ID="test", GOOGLE_CLIENT_SECRET="test"
            ),
            patch("calendar_store.unseal", return_value="mock"),
            patch(
                "google_link.requests.post",
                side_effect=[token, response(200), token, token],
            ) as post,
            patch(
                "google_link.requests.patch", side_effect=[response(404), response(200)]
            ) as change,
            patch("google_link.requests.delete", return_value=response(410)) as remove,
        ):
            for day, removed in [(1, False), (3, False), (3, True)]:
                self.assertTrue(
                    google_link.sync(
                        "encrypted",
                        "abc123",
                        "數學",
                        "期末",
                        date(2027, 1, day),
                        removed,
                    )
                )
            self.assertEqual(post.call_args_list[1].kwargs["json"]["id"], "abc123")
            self.assertEqual(
                change.call_args.kwargs["json"]["end"]["date"], "2027-01-04"
            )
            self.assertEqual(change.call_args.args[0], remove.call_args.args[0])

    def test_reschedule_and_cancel_affect_only_selected_exam(self):
        a = {"name": "英文", "date": "2027-03-10"}
        b = {"name": "期末", "date": "2027-03-12"}
        data = {"courses": {"數學": {"events": [a, b]}}}
        for parts in [
            ["考試改期", "數學", b["date"], "2027-04-13"],
            ["取消考試", "數學", "2027-04-13"],
        ]:
            change, _ = exam_calendar.preview(parts, data)
            self.assertIsNotNone(change)
            exam_calendar.apply(data, change)
        self.assertEqual(data["courses"]["數學"]["events"], [a])


@unittest.skipUnless(
    os.getenv("CALENDAR_TEST_DATABASE"), "requires an isolated PostgreSQL database"
)
class CalendarIntegrationTest(unittest.TestCase):
    def test_link_sync_reschedule_remind_cancel(self):
        from cryptography.fernet import Fernet
        import calendar_jobs, google_link, neon_storage
        import app

        owner_id = "calendar-test-" + uuid.uuid4().hex
        key = neon_storage.user_key(owner_id)
        env = {
            "DATABASE_URL": os.environ["CALENDAR_TEST_DATABASE"],
            "GOOGLE_CLIENT_ID": "test",
            "GOOGLE_CLIENT_SECRET": "test",
            "GOOGLE_REDIRECT_URI": "https://example.test/google/callback",
            "CALENDAR_KEY": Fernet.generate_key().decode(),
            "CALENDAR_CRON_SECRET": "test",
            "CLOCK_WORKER_URL": "https://clock.invalid",
            "LINE_CHANNEL_ACCESS_TOKEN": "test",
        }
        with patch.dict(os.environ, env):
            neon_storage.initialize()

            def send(text):
                app.store_event(uuid.uuid4().hex, owner_id, text, "test-reply")

            def one(sql, params=()):
                with neon_storage.connect() as db:
                    return db.execute(sql, params).fetchone()

            send("配分 物理 期末100")
            send("確認")
            day = datetime.now(timezone.utc).date() + timedelta(days=30)
            new = day + timedelta(days=3)
            send(f"考試 物理 期末 {day}")
            send("確認")
            send(f"提醒 物理 {day} 每天")
            send("08:12")
            send("確認")
            self.assertEqual(
                one("SELECT count(*) FROM cal_due WHERE owner=%s", (key,))[0], 7
            )
            from urllib.parse import urlparse, parse_qs

            with neon_storage.user_transaction(key) as db:
                url = google_link.start(db, key).splitlines()[-1]
            state = parse_qs(urlparse(url).query)["state"][0]
            client = app.app.test_client()
            with (
                patch(
                    "google_link.requests.post",
                    return_value=Mock(
                        ok=True,
                        json=lambda: {
                            "access_token": "access",
                            "refresh_token": "refresh",
                        },
                    ),
                ),
                patch(
                    "google_link.requests.get",
                    return_value=Mock(json=lambda: {"sub": "sub"}),
                ),
            ):
                resp = client.get(
                    "/google/callback", query_string={"state": state, "code": "code"}
                )
                self.assertEqual(resp.status_code, 200)
                code = resp.get_data(as_text=True).split()[-1]
                self.assertEqual(
                    client.get(
                        "/google/callback",
                        query_string={"state": state, "code": "code"},
                    ).status_code,
                    400,
                )
            with neon_storage.user_transaction(key) as db:
                self.assertIn("錯誤", google_link.finish(db, "another-user", code))
            send("確認日曆 " + code)
            with patch("google_link.sync", return_value=True) as sync:
                calendar_jobs.run_one()
                first = sync.call_args.args[1]
                send(f"考試改期 物理 {day} {new}")
                send("確認")
                calendar_jobs.run_one()
                self.assertEqual(sync.call_args.args[1], first)
                self.assertEqual(sync.call_args.args[-2], new)
                with neon_storage.connect() as db:
                    db.execute(
                        "UPDATE cal_due SET due=now()-interval '1 minute' WHERE exam=%s AND due=(SELECT min(due) FROM cal_due WHERE exam=%s)",
                        (first, first),
                    )
                with patch(
                    "calendar_jobs.requests.post", return_value=Mock(status_code=200)
                ) as push:
                    calendar_jobs.run_one()
                    calendar_jobs.run_one()
                    self.assertEqual(push.call_count, 1)
                    self.assertEqual(push.call_args.kwargs["json"]["to"], owner_id)
                send(f"取消考試 物理 {new}")
                send("確認")
                calendar_jobs.run_one()
                self.assertTrue(sync.call_args.args[-1])
                self.assertEqual(
                    one("SELECT count(*) FROM cal_due WHERE owner=%s", (key,))[0], 0
                )
            self.assertEqual(client.post("/internal/calendar/tick").status_code, 403)

    def test_sweep_expires_only_past_exams_and_their_reminders(self):
        import calendar_store, neon_storage
        from cryptography.fernet import Fernet
        owner = neon_storage.user_key(uuid.uuid4().hex)
        today = exam_calendar.today()
        dates = [(today + timedelta(days=n)).isoformat() for n in (-1, 0, 1)]
        course = {"grades": {"期末": 83}, "grading": {"期末": 100}, "target_score": 80,
                  "events": [{"name": day, "date": day, "reminder": {"days": [1], "time": "23:59"}}
                             for day in dates]}
        with patch.dict(os.environ, DATABASE_URL=os.environ["CALENDAR_TEST_DATABASE"],
                        CALENDAR_KEY=Fernet.generate_key().decode()):
            neon_storage.initialize()
            data = {"courses": {"數學": course}}
            with neon_storage.user_transaction(owner) as db:
                calendar_store.reconcile(db, owner, data, "test")
                expired_id = course["events"][0]["calendar_id"]
                db.execute("INSERT INTO cal_due VALUES (%s,%s,now())", (owner, expired_id))
            calendar_store.expire_past_exams()
            saved = neon_storage.load(owner)["courses"]["數學"]
            self.assertEqual([e["date"] for e in saved["events"]], dates[1:])
            for field in ("grades", "grading", "target_score"):
                self.assertEqual(saved[field], course[field])
            with neon_storage.connect() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM cal_due WHERE exam=%s", (expired_id,)).fetchone())

    def test_delete_course_preserves_other_exam_at_same_time(self):
        from cryptography.fernet import Fernet
        import app, neon_storage

        owner = "delete-test-" + uuid.uuid4().hex
        key = neon_storage.user_key(owner)
        day = datetime.now(timezone.utc).date() + timedelta(days=5)
        with patch.dict(os.environ, DATABASE_URL=os.environ["CALENDAR_TEST_DATABASE"],
                        CALENDAR_KEY=Fernet.generate_key().decode(),
                        CALENDAR_CRON_SECRET="test", CLOCK_WORKER_URL="https://clock.invalid"):
            neon_storage.initialize()

            def send(text):
                app.store_event(uuid.uuid4().hex, owner, text, "token")

            for course in ["物理", "數學"]:
                for command in [f"配分 {course} 期末100", f"考試 {course} 期末 {day}",
                                f"提醒 {course} {day} 1 08:00"]:
                    send(command)
                    send("確認")
            send("刪除課程 物理")
            send("確認")
            with neon_storage.connect() as db:
                remaining = db.execute(
                    "SELECT e.course FROM cal_due d JOIN cal_exams e ON d.exam=e.id WHERE d.owner=%s",
                    (key,),
                ).fetchall()
            self.assertEqual(remaining, [("數學",)])
