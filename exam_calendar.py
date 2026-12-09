"""Exam edits shared by cloud and local mode. Dates and times are Asia/Taipei."""

import re
from datetime import date, datetime, time, timedelta, timezone

TW = timezone(timedelta(hours=8))
HELP = """個人考試與日曆
連結日曆｜日曆狀態｜解除日曆
考試 課名 考試名 YYYY-MM-DD
考試改期 課名 原日期 新日期
取消考試 課名 日期
提醒 課名 日期 1,2,5 20:00
提醒 課名 日期 每天 08:30
關閉提醒 課名 日期
日期使用 YYYY-MM-DD，時間為台灣 24 小時制。可單選 1 至 7 天 或逗號複選；每天代表考前 7 天至前一天。"""


def today():
    return datetime.now(TW).date()


def past_date_message(day):
    return f"考試日期 {day} 已過，請重新確認日期，並用今天或以後的日期重新輸入指令。"


def prune_expired(user, cutoff):
    changed = False
    for course in user.get("courses", {}).values():
        if not isinstance(course, dict) or not isinstance(course.get("events"), list):
            continue
        events = course["events"]
        kept = []
        for event in events:
            try:
                day = date.fromisoformat(event["date"])
            except (ValueError, TypeError, KeyError):
                kept.append(event)
                continue
            if day < cutoff:
                changed = True
            else:
                kept.append(event)
        if len(kept) != len(events):
            course["events"] = kept
    return changed


def preview(parts, user):
    cmd = parts[0]
    lengths = {"考試改期": 4, "取消考試": 3, "提醒": 5, "關閉提醒": 3}
    if len(parts) != lengths[cmd]:
        return None, HELP
    course, old = parts[1:3]
    events = user["courses"].get(course, {}).get("events", [])
    exam = next((e for e in events if e.get("date") == old), None)
    if exam is None:
        return None, "找不到這門課在指定日期的考試。可輸入「全部考試」核對。"
    change = {"type": "exam_change", "action": cmd, "course": course, "date": old}
    detail = f"{course}｜{exam['name']}｜{old}"
    if cmd == "考試改期":
        try:
            new = date.fromisoformat(parts[3]).isoformat()
        except ValueError:
            return None, "請輸入有效的新日期 YYYY-MM-DD。"
        if new < today().isoformat():
            return None, past_date_message(new)
        if new != parts[3] or any(e.get("date") == new for e in events):
            return None, "請使用 YYYY-MM-DD，並選擇該課尚未登記考試的新日期。"
        change["new_date"] = new
        detail += f" → {new}"
    elif cmd == "提醒":
        days = parts[3].replace("，", ",").split(",")
        if days == ["每天"]:
            days = list(range(1, 8))
        elif all(re.fullmatch(r"[1-7]", d) for d in days):
            days = sorted({int(d) for d in days})
        else:
            return None, "提醒天數可填 1 至 7 天，或用逗號複選；連續七天請填「每天」。"
        reminder_time = parts[4].replace("：", ":")
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", reminder_time):
            return None, "時間請填台灣時間 00:00 到 23:59，例如 08:30。"
        change["reminder"] = {"days": days, "time": reminder_time}
        detail += f"｜考前 {','.join(map(str,days))} 天，{reminder_time} 私訊你。"
    return change, f"{cmd}預覽：{detail}\n輸入「確認」套用，或「取消」。"


def apply(user, change):
    course = change["course"]
    events = user["courses"][course]["events"]
    exam = next((e for e in events if e.get("date") == change["date"]), None)
    if exam is None:
        return "原考試已變更，請重新查詢。"
    action = change["action"]
    if action == "取消考試":
        events.remove(exam)
    elif action == "考試改期":
        if any(e.get("date") == change["new_date"] for e in events):
            return "新日期已有考試，請取消後重選。"
        exam["date"] = change["new_date"]
    elif action == "提醒":
        exam["reminder"] = change["reminder"]
        user["last_reminder_time"] = change["reminder"]["time"]
    else:
        exam.pop("reminder", None)
    return f"課程「{course}」已完成{action}。"


def due_times(exam, now):
    reminder = exam.get("reminder")
    if not reminder:
        return []
    start = datetime.combine(
        date.fromisoformat(exam["date"]), time.fromisoformat(reminder["time"]), TW
    )
    return [
        when
        for days in reminder["days"]
        if (when := start - timedelta(days=days)) > now
    ]
