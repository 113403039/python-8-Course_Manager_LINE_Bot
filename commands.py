import os
from datetime import date

import exam_calendar
import calc_and_storage
import neon_storage
import pdf_parser
import gemini_client
import platform_auth


COMMAND_HELP = """可用指令（請一次傳一則，將課名換成你的課程）

【配分與成績】
1. 配分 課名 項目比例…　例如：配分 統計學 作業30 期末70
2. 查配分 課名（也可輸入「查詢配分 課名」）
3. 成績 課名 項目 分數　例如：成績 統計學 作業 85
4. 查成績 課名
5. 總成績 課名
開始配分｜新增成績　依提示逐步輸入
成績查詢　列出可查成績的課程

【學習目標】
6. 試算 課名 目標 分數 項目 名稱 [假設 項目 分數 …]
引導試算 課名　逐步推算需要的分數
學習目標　查看課程目標選單
設目標 課名 分數｜查目標 課名

【考試與 LINE 提醒】
7. 考試 課名 考試名稱 YYYY-MM-DD
8. 查日期 YYYY-MM-DD　例如：查日期 2026-12-25
考試資訊｜近期考試　查看最近三場
全部考試　查看完整清單
考試改期 課名 原日期 新日期
取消考試 課名 日期
提醒 課名 日期 天數 HH:MM
天數可填 1 至 7，可複選（如 1,2,5），或填「每天」。
關閉提醒 課名 日期

【個人日曆】
日曆說明｜日曆狀態｜連結日曆｜解除日曆
確認日曆 確認碼　完成連結

【課程與操作】
學習平台　取得個人 Streamlit 學習平台網址
上傳課綱 PDF　由 Gemini 擷取課名與配分，確認後匯入
AI分析 課名　請 Gemini 用文字說明目前進度
刪除課程 課名　例如：刪除課程 資料結構
9. 確認　套用預覽的操作
10. 取消　放棄目前操作
說明　查看這份清單"""


def set_pending(user_data, pending_data):
    # 將操作暫存在使用者資料中，尚未修改正式課程。
    user_data["pending"] = pending_data


def _grading_conflict(user_data, course_name, grading):
    # 移除已有成績的項目會讓總分無法計算，先請使用者補回原項目。
    course = user_data.get("courses", {}).get(course_name, {})
    missing = [item for item in course.get("grades", {}) if item not in grading]
    if missing:
        return "以下項目已有成績，請在新配分中保留：" + "、".join(missing)
    return ""


def confirm_pending(user_data):
    # 確認目前待辦，並把配分或成績寫入正式課程。
    pending = user_data.get("pending")
    if not pending:
        return "目前沒有待確認的資料。"

    pending_type = pending.get("type")
    if pending_type == "grading":
        course_name = pending["course"]
        is_valid, validation_message = calc_and_storage.validate_weights(
            pending.get("grading")
        )
        if not is_valid:
            return f"待確認的配分無效：{validation_message}"
        courses = user_data.setdefault("courses", {})

        conflict = _grading_conflict(user_data, course_name, pending["grading"])
        if conflict:
            return conflict + "。請輸入「取消」後重新設定。"
        if course_name in courses:
            courses[course_name]["grading"] = pending["grading"]
            result = f"課程「{course_name}」的配分已更新。"
        else:
            courses[course_name] = {"grading": pending["grading"], "grades": {}, "events": []}
            result = f"課程「{course_name}」的配分已建立。"

    elif pending_type == "grade":
        course_name = pending.get("course")
        item = pending.get("item")
        course = user_data.get("courses", {}).get(course_name)
        grading = course.get("grading", {}) if course is not None else {}
        if not isinstance(grading, dict) or item not in grading:
            return "待確認的課程或成績項目已不存在，無法儲存。"

        score = pending.get("score")
        is_valid, validation_message = calc_and_storage.validate_score(score)
        if not is_valid:
            return f"待確認的成績無效：{validation_message}"

        course.setdefault("grades", {})[item] = score
        result = f"課程「{course_name}」的成績項目「{item}」已儲存為 {score} 分。"

    elif pending_type == "target":
        course_name = pending.get("course")
        course = user_data.get("courses", {}).get(course_name)
        if course is None:
            return f"待確認的課程「{course_name}」不存在，無法儲存目標。"
        target_score = pending.get("score")
        is_valid, validation_message = _validate_target_score(target_score)
        if not is_valid:
            return f"待確認的目標無效：{validation_message}"
        course["target_score"] = target_score
        result = f"課程「{course_name}」的學期目標已設定為 {target_score:g} 分。"

    elif pending_type == "delete_course":
        name = pending["course"]
        if user_data["courses"].pop(name, None) is None:
            result = f"課程「{name}」已不存在。"
        else:
            # 課程刪除後同步清掉個人課表中的同名課程，避免平台仍顯示舊資料。
            user_data["timetable"] = [
                row for row in user_data.get("timetable", [])
                if str(row.get("name", "")).strip() != name
            ]
            result = f"課程「{name}」已刪除。"

    elif pending_type == "exam_change":
        result = exam_calendar.apply(user_data, pending)
        if not result.startswith("課程「"):
            return result

    elif pending_type == "event":
        course_name = pending.get("course")
        exam_name = pending.get("name")
        event_date = pending.get("date")
        course = user_data.get("courses", {}).get(course_name)
        if course is None:
            return f"待確認的課程「{course_name}」不存在，無法儲存考試。"
        is_valid, validation_message = calc_and_storage.valid_date(event_date)
        if not is_valid:
            return validation_message
        added, result = calc_and_storage.add_event(course, exam_name, event_date)
        if not added:
            return result
        result = f"課程「{course_name}」{result}"

    elif pending_type == "pdf_import":
        course_name = pending["course_name"]
        grading = pending["grading"]
        is_valid, validation_message = calc_and_storage.validate_weights(grading)
        if not is_valid or validation_message.startswith("警告"):
            return f"PDF 匯入的配分無法儲存：{validation_message}"
        courses = user_data.setdefault("courses", {})
        course = courses.get(course_name)
        if course is None:
            courses[course_name] = {"grading": grading, "grades": {}, "events": []}
            course = courses[course_name]
            result = f"課程「{course_name}」已從 PDF 建立。"
        else:
            course["grading"] = grading
            course.setdefault("grades", {})
            course.setdefault("events", [])
            result = f"課程「{course_name}」的 PDF 配分已更新。"
        for exam in pending.get("exams", []):
            if not any(event.get("date") == exam["date"] for event in course["events"]):
                course["events"].append({"name": exam["name"], "date": exam["date"]})

    else:
        return "待確認資料格式不正確，無法儲存。"

    user_data["pending"] = None
    return result


def handle_pdf(user_id, pdf_bytes, file_name="課程大綱.pdf"):
    """Parse a PDF, then put only a validated preview into pending state."""
    try:
        parsed = pdf_parser.parse_syllabus(pdf_bytes)
    except Exception as error:
        return f"PDF 解析失敗。原因：{error}"

    key = neon_storage.user_key(user_id)
    with neon_storage.user_transaction(key):
        user_data = neon_storage.load(key) or {}
        user_data.setdefault("courses", {})
        user_data["pending"] = {
            "type": "pdf_import",
            "file_name": file_name[:120],
            "course_name": parsed["course_name"],
            "grading": parsed["grading"],
            "exams": parsed["exams"],
        }
        neon_storage.save(key, user_data)

    lines = [f"PDF 課綱解析預覽：{parsed['course_name']}"]
    lines.extend(f"{name}：{weight:g}%" for name, weight in parsed["grading"].items())
    if parsed["exams"]:
        lines.append("考試日期：")
        lines.extend(f"{item['name']}：{item['date']}" for item in parsed["exams"])
    else:
        lines.append("PDF 沒有找到可確認的考試日期。")
    lines.append("請輸入「確認」匯入，或輸入「取消」放棄。")
    return "\n".join(lines)


def cancel_pending(user_data):
    # 清除待辦，不碰正式課程資料。
    if not user_data.get("pending"):
        return "目前沒有待取消的資料。"
    user_data["pending"] = None
    return "已取消待確認操作，正式課程資料沒有變更。"


def _list_all_exams(user_data):
    """優先使用 A 提供的彙整函式；尚未提供時安全讀取既有 events。"""
    list_function = getattr(calc_and_storage, "list_all_exams", None)
    if callable(list_function):
        raw_exams = list_function(user_data)
    else:
        raw_exams = []
        courses = user_data.get("courses", {})
        if isinstance(courses, dict):
            for course_name, course in courses.items():
                if not isinstance(course, dict):
                    continue
                events = course.get("events", [])
                if not isinstance(events, list):
                    continue
                for event in events:
                    if isinstance(event, dict):
                        raw_exams.append(
                            {
                                "course": course_name,
                                "name": event.get("name"),
                                "date": event.get("date"),
                            }
                        )

    exams = []
    if not isinstance(raw_exams, list):
        return exams
    for event in raw_exams:
        if not isinstance(event, dict):
            continue
        course_name = event.get("course")
        exam_name = event.get("name")
        event_date = event.get("date")
        if not isinstance(course_name, str) or not course_name.strip():
            continue
        if not isinstance(exam_name, str) or not exam_name.strip():
            continue
        is_valid, _ = calc_and_storage.valid_date(event_date)
        if not is_valid:
            continue
        # Preserve the reminder projection so LINE can show the same schedule
        # that the learning platform displays.  Older records may still store
        # the two legacy fields, so normalize them here as a fallback too.
        reminder = event.get("reminder")
        if not reminder and event.get("reminder_days"):
            reminder = {
                "days": event.get("reminder_days", []),
                "time": event.get("reminder_time", ""),
            }
        exams.append(
            {
                "course": course_name,
                "name": exam_name,
                "date": event_date,
                "reminder": reminder or {},
            }
        )
    return sorted(exams, key=lambda event: (event["date"], event["course"]))


def _validate_target_score(score):
    """使用共用資料驗證規則檢查學期目標。"""
    return calc_and_storage.validate_target_score(score)


def _advance_grade_flow(user_data, answer):
    """處理新增成績流程的一個回答；完成後轉成既有的 grade pending。"""
    flow = user_data["flow"]
    step = flow.get("step")
    flow_data = flow.setdefault("data", {})

    if step == "ask_score":
        try:
            if answer.lstrip("+-").isdigit():
                score = int(answer)
            else:
                score = float(answer)
        except ValueError:
            return "分數格式錯誤，請輸入數字，例如 85 或 87.5。"

        is_valid, validation_message = calc_and_storage.validate_score(score)
        if not is_valid:
            return f"{validation_message}\n請重新輸入這次的成績分數，例如 105。"

        flow_data["score"] = score
        flow["step"] = "ask_course"
        return f"{validation_message}\n請輸入課程名稱，例如 統計學。"

    if step == "ask_course":
        course = user_data["courses"].get(answer)
        if course is None:
            courses = list(user_data["courses"])
            available = "、".join(courses) if courses else "目前沒有已建立的課程"
            return f"找不到課程「{answer}」。目前課程：{available}。請重新輸入課程名稱。"

        grading = course.get("grading", {})
        if not isinstance(grading, dict) or not grading:
            return f"課程「{answer}」目前沒有評分項目，請先建立配分。"

        flow_data["course"] = answer
        flow["step"] = "ask_item"
        return (
            f"課程「{answer}」已有評分項目：{'、'.join(grading)}。\n"
            "請輸入要登記成績的評分項目。"
        )

    if step == "ask_item":
        course_name = flow_data.get("course")
        course = user_data["courses"].get(course_name)
        grading = course.get("grading", {}) if course is not None else {}
        if not isinstance(grading, dict) or answer not in grading:
            available = "、".join(grading) if isinstance(grading, dict) else ""
            return f"找不到評分項目「{answer}」。可選項目：{available}。請重新輸入。"

        old_grades = course.get("grades", {})
        old_score = old_grades.get(answer) if isinstance(old_grades, dict) else None
        score = flow_data["score"]
        pending_data = {
            "type": "grade",
            "course": course_name,
            "item": answer,
            "score": score,
        }
        set_pending(user_data, pending_data)
        user_data["flow"] = None

        lines = [
            f"成績預覽：課程「{course_name}」",
            f"項目：{answer}",
        ]
        if old_score is not None:
            lines.append(f"原成績：{old_score} 分")
            lines.append(f"新成績：{score} 分")
        else:
            lines.append(f"分數：{score} 分")
        is_valid, validation_message = calc_and_storage.validate_score(score)
        if "警告" in validation_message:
            lines.append(validation_message)
        lines.append("請輸入「確認」儲存，或輸入「取消」放棄。")
        return "\n".join(lines)

    user_data["flow"] = None
    return "新增成績流程資料異常，已結束流程。請重新輸入「新增成績」。"


def _advance_grading_flow(user_data, answer):
    """處理新增配分的逐步輸入，直到完成後才建立 grading pending。"""
    flow = user_data["flow"]
    step = flow.get("step")
    flow_data = flow.setdefault("data", {})

    if step == "ask_course":
        if not answer.strip():
            return "課程名稱不可空白，請重新輸入課程名稱。"
        flow_data["course"] = answer
        flow_data["grading"] = {}
        flow["step"] = "ask_item"
        return "請輸入第一個評分項目名稱，例如 作業。"

    if step == "ask_item":
        if not answer.strip():
            return "評分項目名稱不可空白，請重新輸入。"
        grading = flow_data.setdefault("grading", {})
        if answer in grading:
            return f"評分項目「{answer}」已存在，請輸入不同的項目名稱。"
        if len(grading) >= 20:
            return "每門課最多設定 20 個評分項目，請輸入「完成」檢查配分。"
        flow_data["current_item"] = answer
        flow["step"] = "ask_weight"
        return f"「{answer}」占總成績幾 %？請輸入 0 到 100 的整數，例如 20。"

    if step == "ask_weight":
        if not answer.lstrip("+-").isdigit():
            return "比例必須是 0 到 100 的整數，請重新輸入。"
        weight = int(answer)
        if not 0 <= weight <= 100:
            return "比例必須介於 0 到 100，請重新輸入整數比例。"

        flow_data["grading"][flow_data.pop("current_item")] = weight
        flow["step"] = "ask_continue"
        total = sum(flow_data["grading"].values())
        return (
            f"已加入此項目，目前共 {len(flow_data['grading'])} 項、合計 {total}%。\n"
            "輸入「繼續」新增項目，或輸入「完成」檢查總配分。"
        )

    if step == "ask_continue":
        if answer == "繼續":
            if len(flow_data.get("grading", {})) >= 20:
                return "已達每門課 20 個項目的上限，請輸入「完成」檢查總配分。"
            flow["step"] = "ask_item"
            return "請輸入下一個評分項目名稱。"
        if answer != "完成":
            return "請輸入「繼續」新增項目，或輸入「完成」檢查總配分。"

        grading = flow_data.get("grading", {})
        is_valid, validation_message = calc_and_storage.validate_weights(grading)
        if not is_valid:
            if "不足 100%" in validation_message:
                return (
                    f"{validation_message}\n請輸入「繼續」補充項目；"
                    "配分達到或超過 100% 後再輸入「完成」。"
                )
            return f"{validation_message}\n請輸入「繼續」修改配分項目。"

        course_name = flow_data["course"]
        conflict = _grading_conflict(user_data, course_name, grading)
        if conflict:
            return conflict + "。請輸入「繼續」補上項目，或輸入「取消」重新設定。"
        set_pending(
            user_data,
            {
                "type": "grading",
                "course": course_name,
                "grading": dict(grading),
            },
        )
        user_data["flow"] = None
        lines = [f"配分預覽：課程「{course_name}」"]
        lines.extend(f"{item}：{weight}%" for item, weight in grading.items())
        total = sum(grading.values())
        lines.append(f"總計：{total}%")
        if total > 100:
            lines.append(validation_message)
        if course_name in user_data["courses"]:
            lines.append(
                "確認後只更新配分，原有成績、考試及學習目標都會保留。"
            )
        lines.append("請輸入「確認」儲存，或輸入「取消」放棄。")
        return "\n".join(lines)

    user_data["flow"] = None
    return "新增配分流程資料異常，已結束流程。請重新輸入「開始配分」。"


def _advance_flow(user_data, answer):
    """共用 flow 入口，依流程類型分派目前這一步。"""
    flow = user_data.get("flow") or {}
    if flow.get("type") == "reminder_time":
        change, result = exam_calendar.preview(flow["parts"] + [answer], user_data)
        if change:
            user_data["flow"] = None
            set_pending(user_data, change)
        return result
    if flow.get("type") == "trial":
        return _trial_answer(user_data, answer)
    if flow.get("type") == "add_grade":
        return _advance_grade_flow(user_data, answer)
    if flow.get("type") == "add_grading":
        return _advance_grading_flow(user_data, answer)
    user_data["flow"] = None
    return "目前流程資料異常，已結束流程。請重新開始。"


def handle_text(user_id, text):
    # 平台入口優先處理，避免使用者正處於其他多輪流程時無法取得網址。
    if text.strip() == "學習平台":
        if not os.getenv("DATABASE_URL"):
            return "學習平台需要連接 Neon 資料庫，請稍後再試。"
        link = platform_auth.link_for(user_id)
        if not link:
            return "尚未設定 STREAMLIT_URL，請管理者完成學習平台部署設定。"
        return "你的個人學習平台（連結 1 小時內有效）：\n" + link
    if os.getenv("DATABASE_URL"):
        key = neon_storage.user_key(user_id)
        with neon_storage.user_transaction(key):
            return handle_stored_text(key, text)

    data = calc_and_storage.load_data()
    key = neon_storage.user_key(user_id)
    if key in data.get("hashed_users", {}):
        user_data = data["hashed_users"][key]
    else:
        user_data = data.setdefault("users", {}).setdefault(user_id, {})
    if exam_calendar.prune_expired(user_data, exam_calendar.today()):
        calc_and_storage.save_data(data)
    return _handle_text(user_data, text, lambda: calc_and_storage.save_data(data), key)


def handle_stored_text(key, text):
    import calendar_store
    user_data = neon_storage.load(key) or {}
    calendar_store.expire_user(key, user_data, exam_calendar.today())
    return _handle_text(user_data, text, lambda: neon_storage.save(key, user_data), key)


class Choices(str):
    """Plain text in local mode, tappable message actions in LINE."""
    def __new__(cls, text, actions):
        result = super().__new__(cls, text)
        result.actions = actions
        return result


def line_payload(result):
    if isinstance(result, dict):
        return result
    payload = {"type": "text", "text": str(result)}
    if isinstance(result, Choices) and result.actions:
        payload["quickReply"] = {"items": [
            {"type": "action", "action": {"type": "message", "label": label[:10], "text": cmd}}
            for label, cmd in result.actions
        ]}
    return payload


def _page(command, parts, entries, size):
    try:
        page = int(parts[1]) if len(parts) == 2 else 1
    except ValueError:
        page = 0
    if len(parts) > 2 or not 1 <= page <= max(1, (len(entries) + size - 1) // size):
        raise ValueError("頁碼無效，請重新輸入「" + command + "」。")
    start = (page - 1) * size
    actions = []
    if page > 1:
        actions.append(("上一頁", f"{command} {page-1}"))
    if start + size < len(entries):
        actions.append(("下一頁", f"{command} {page+1}"))
    return entries[start:start+size], actions


def _trial_answer(user_data, answer):
    flow = user_data["flow"]
    course = user_data["courses"][flow["course"]]
    missing = [item for item in course["grading"] if item not in course.get("grades", {})]
    if "item" not in flow:
        if answer not in missing or not course["grading"][answer]:
            return "請輸入要反推且配分大於零的項目：" + "、".join(missing)
        flow["item"] = answer
    else:
        try:
            score = float(answer)
        except ValueError:
            return "請輸入預估分數，例如 85。"
        valid, msg = calc_and_storage.validate_score(score)
        if not valid:
            return msg
        flow["assumptions"][flow["asking"]] = score
    for item in missing:
        if item != flow["item"] and item not in flow["assumptions"]:
            if course["grading"][item] == 0:
                flow["assumptions"][item] = 0
                continue
            flow["asking"] = item
            return f"你預估「{item}」拿幾分？這個分數只用於試算。"
    user_data["flow"] = None
    required = calc_and_storage.required_score(course["grading"], course.get("grades", {}),
                                               flow["item"], course["target_score"], flow["assumptions"])
    assumptions = "、".join(f"{k} {v:g} 分" for k,v in flow["assumptions"].items())
    result = f"假設：{assumptions or '無'}\n學期目標 {course['target_score']:g} 分，「{flow['item']}」所需分數：{required:g} 分。"
    if required > 100:
        result += "若滿分為 100 分，需要額外加分。"
    return result


def _handle_text(user_data, text, save, user_key=None):
    user_data.setdefault("courses", {})
    user_data.setdefault("pending", None)
    user_data.setdefault("flow", None)

    # split() 同時去除首尾空白，並把連續空白整理成單一分隔符號。
    parts = text.split()
    if not parts:
        return "請輸入有效指令。\n" + COMMAND_HELP

    # 常見說法共用既有指令流程，不改變指令功能。
    aliases = {"查詢配分": "查配分"}
    command = aliases.get(parts[0], parts[0])
    parts[0] = command
    message = " ".join(parts)

    if command == "AI分析":
        if len(parts) != 2:
            return "正確格式：AI分析 課程名稱\n例如：AI分析 統計學"
        course_name = parts[1]
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"
        try:
            analysis = gemini_client.explain_course(course_name, course)
        except Exception as error:
            return f"AI 分析暫時無法使用：{error}"
        return "AI 課程分析：\n" + analysis

    if command == "學習平台":
        if not os.getenv("DATABASE_URL"):
            return "學習平台需要連接 Neon 資料庫，請稍後再試。"
        try:
            link = platform_auth.link_for_key(user_key) if user_key else None
        except Exception as error:
            print(f"建立學習平台連結失敗：{error}")
            link = None
        if not link:
            return "尚未設定 STREAMLIT_URL，請管理者完成學習平台部署設定。"
        return "你的個人學習平台（連結 1 小時內有效）：\n" + link

    if message == "日曆說明":
        return exam_calendar.HELP

    if message == "確認":
        if user_data.get("flow"):
            return "請先完成目前問題，或輸入「取消」。"
        pending = user_data.get("pending") or {}
        if pending.get("type") in {"event", "exam_change"}:
            cutoff = exam_calendar.today().isoformat()
            for field in ("date", "new_date"):
                day = pending.get(field)
                if day and day < cutoff:
                    user_data["pending"] = None
                    save()
                    return exam_calendar.past_date_message(day)
        result = confirm_pending(user_data)
        if result.startswith("課程「"):
            save()
        return result

    elif message == "取消":
        had_operation = bool(user_data.get("flow") or user_data.get("pending"))
        user_data["flow"] = None
        user_data["pending"] = None
        if had_operation:
            save()
            return "已取消，本次資料未儲存。"
        return "目前沒有進行中的操作。"

    elif message == "說明":
        return COMMAND_HELP

    menu_entries = {"開始配分", "新增成績", "考試資訊", "學習目標", "成績查詢", "近期考試", "全部考試", "引導試算"}
    fixed_operation_entries = {
        "刪除課程", "配分", "成績", "考試", "設目標", "查目標", "試算", "考試改期", "取消考試", "提醒", "關閉提醒"
    }

    if user_data.get("flow"):
        if command in menu_entries or command in fixed_operation_entries:
            return "你正在進行目前的操作，請先完成，或輸入「取消」後再開始其他操作。"
        result = _advance_flow(user_data, message)
        save()
        return result

    if user_data.get("pending") and (
        command in menu_entries or command in fixed_operation_entries
    ):
        return "你有待確認的操作，請先輸入「確認」或「取消」後再開始其他操作。"

    if command == "刪除課程":
        if len(parts) != 2:
            return "請輸入「刪除課程 課名」，例如「刪除課程 統計學」。"
        name = parts[1]
        course = user_data.get("courses", {}).get(name)
        if course is None:
            return f"找不到課程「{name}」。"
        exams = course.get("events", [])
        reminders = sum(1 for exam in exams if exam.get("reminder"))
        target = course.get("target_score")
        goal = "未設定" if target is None else f"{target:g} 分"
        set_pending(user_data, {"type": "delete_course", "course": name})
        save()
        return (
            f"刪除課程預覽：「{name}」\n"
            f"配分 {len(course.get('grading', {}))} 項，成績 {len(course.get('grades', {}))} 筆，"
            f"考試 {len(exams)} 場（其中 {reminders} 場已設定提醒）。\n"
            f"學期目標：{goal}。\n"
            "輸入「確認」刪除以上資料並停止本課提醒，或輸入「取消」保留課程。"
        )

    if command in {"考試改期", "取消考試", "提醒", "關閉提醒"}:
        if command == "提醒" and len(parts) == 4:
            change, result = exam_calendar.preview(parts + ["20:00"], user_data)
            if change is None:
                return result
            user_data["flow"] = {"type":"reminder_time","parts":parts}
            save()
            default = user_data.get("last_reminder_time", "20:00")
            clocks = list(dict.fromkeys([default, "08:00", "20:00"]))
            return Choices("請點選或輸入提醒時間 HH:MM（台灣時間），例如 19:30。", [(t,t) for t in clocks])
        change, result = exam_calendar.preview(parts, user_data)
        if change:
            set_pending(user_data, change)
            save()
        return result

    if message == "成績查詢":
        courses = user_data.get("courses", {})
        if not isinstance(courses, dict) or not courses:
            return "目前沒有已建立的課程，請先新增配分。"

        lines = ["課程成績查詢"]
        for course_name in courses:
            if isinstance(course_name, str) and course_name.strip():
                lines.append(
                    f"{course_name}：查成績 {course_name}｜總成績 {course_name}"
                )
        if len(lines) == 1:
            return "目前沒有已建立的課程，請先新增配分。"
        return "\n".join(lines)

    if command in {"考試資訊", "近期考試", "全部考試"}:
        exams = _list_all_exams(user_data)
        if not exams:
            return (
                "目前沒有已登記考試。\n"
                "可用「考試 課程名稱 考試名稱 YYYY-MM-DD」新增考試。"
            )
        if command == "全部考試":
            try:
                visible, actions = _page(command, parts, exams, 20)
            except ValueError as error:
                return str(error)
            lines = ["我的考試資訊"]
            for e in visible:
                reminder = e.get("reminder") or {}
                reminder_text = ""
                if reminder.get("days"):
                    reminder_text = "｜提醒 " + ",".join(str(day) + "天前" for day in reminder["days"]) + " " + str(reminder.get("time", ""))
                lines.append(f"{e['date']}｜{e['course']}｜{e['name']}{reminder_text}")
            if actions:
                lines.append("翻頁：" + "、".join(cmd for _,cmd in actions))
            return Choices("\n".join(lines), actions)
        today = exam_calendar.today()
        upcoming = [e for e in exams if e["date"] >= today.isoformat()]
        lines = ["最近三場考試（台灣時間）"]
        for exam in upcoming[:3]:
            days = (date.fromisoformat(exam["date"]) - today).days
            when = "今天" if days == 0 else f"還有 {days} 天"
            reminder = exam.get("reminder") or {}
            reminder_text = ""
            if reminder.get("days"):
                reminder_text = "｜提醒 " + ",".join(str(day) + "天前" for day in reminder["days"]) + " " + str(reminder.get("time", ""))
            lines.append(f"{exam['date']}｜{exam['course']}｜{exam['name']}（{when}）{reminder_text}")
        if not upcoming:
            lines.append("目前沒有即將到來的考試。")
        lines.append("輸入「全部考試」可查看完整清單。")
        return Choices("\n".join(lines), [("看全部", "全部考試")])

    if command == "學習目標":
        try:
            courses, pages = _page(command, parts, list(user_data["courses"]), 10)
        except ValueError as error:
            return str(error)
        lines = ["學習目標管理", "點選課程或輸入「查目標 課名」。"]
        lines.extend(f"查目標 {name}" for name in courses)
        lines.extend(["設定範例：設目標 統計學 85", "查詢範例：查目標 統計學",
                      "試算範例：試算 統計學 目標 85 項目 期末考"])
        actions = [(name, f"查目標 {name}") for name in courses if len(name) <= 140]
        return Choices("\n".join(lines), actions + pages)

    if command == "引導試算":
        name = parts[1] if len(parts) == 2 else ""
        course = user_data["courses"].get(name, {})
        if "target_score" not in course:
            return "請先建立課程並設定學期目標。"
        items = [k for k,w in course["grading"].items() if w and k not in course.get("grades", {})]
        if not items:
            return "目前沒有需要反推的項目。"
        user_data["flow"] = {"type":"trial", "course":name, "assumptions":{}}
        finals = [k for k in items if "期末" in k]
        if len(finals) == 1 or len(items) == 1:
            result = _trial_answer(user_data, (finals or items)[0])
        else:
            result = Choices("你要反推哪個項目？" + "、".join(items), [(k,k) for k in items[:13] if len(k)<=150])
        save()
        return result

    if command == "設目標":
        usage = "正確格式：設目標 課程名稱 目標分數，例如：設目標 統計學 85"
        if len(parts) != 3:
            return usage
        course_name, target_text = parts[1], parts[2]
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"
        try:
            target_score = (
                int(target_text)
                if target_text.lstrip("+-").isdigit()
                else float(target_text)
            )
        except ValueError:
            return f"目標分數必須是 0 到 100 的有限數字。\n{usage}"
        is_valid, validation_message = _validate_target_score(target_score)
        if not is_valid:
            return f"{validation_message}\n{usage}"

        set_pending(
            user_data,
            {"type": "target", "course": course_name, "score": target_score},
        )
        save()
        lines = [
            f"學習目標預覽：課程「{course_name}」",
            f"目標分數：{target_score:g} 分",
        ]
        if "target_score" in course:
            lines.append(f"目前目標：{course['target_score']} 分；確認後會更新目標。")
        lines.append("請輸入「確認」儲存，或輸入「取消」放棄。")
        return "\n".join(lines)

    if command == "查目標":
        if len(parts) != 2:
            return "正確格式：查目標 課程名稱，例如：查目標 統計學"
        course_name = parts[1]
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"
        grading = course.get("grading", {})
        if not isinstance(grading, dict) or not grading:
            return f"課程「{course_name}」尚未設定配分，無法查詢加權累計。"
        grades = course.get("grades", {})
        if not isinstance(grades, dict):
            grades = {}
        try:
            known_total = calc_and_storage.weighted_total(grading, grades)
        except (ValueError, TypeError, KeyError) as error:
            return f"課程「{course_name}」的成績資料無法計算：{error}"
        missing_items = [item for item in grading if item not in grades]
        lines = [f"課程「{course_name}」的目標與成績："]
        if "target_score" in course:
            lines.append(f"學期目標：{course['target_score']} 分")
        else:
            lines.append("尚未設定學期目標，可輸入：設目標 課程名稱 目標分數")
        lines.append(f"目前已知加權累計：{known_total:g} 分")
        if missing_items:
            lines.append("尚未輸入（未計入累計）：" + "、".join(missing_items))
        if len(missing_items) > 1 and "target_score" in course:
            cmd = f"引導試算 {course_name}"
            lines.append(f"點「逐步試算」或輸入「{cmd}」，用預估分數反推目標。")
            return Choices("\n".join(lines), [("逐步試算", cmd)] if len(cmd)<=150 else [])
        if len(missing_items) == 1 and "target_score" in course:
            item = missing_items[0]
            try:
                required = calc_and_storage.required_score(grading, grades, item, course["target_score"])
            except ValueError as error:
                lines.append(f"無法試算：{error}")
            else:
                if required == 0:
                    lines.append(f"目前已達標，「{item}」拿 0 分也能達標。")
                else:
                    lines.append(f"「{item}」占 {grading[item]}%，達標所需分數：{required:g} 分。")
                    if required > 100:
                        lines.append("若該項滿分為 100 分，需要額外加分才能達標。")
        return "\n".join(lines)

    if message == "新增成績":
        user_data["flow"] = {
            "type": "add_grade",
            "step": "ask_score",
            "data": {},
        }
        save()
        return "請輸入這次的成績分數，例如 105。"

    if message == "開始配分":
        user_data["flow"] = {
            "type": "add_grading",
            "step": "ask_course",
            "data": {},
        }
        save()
        return "請輸入課程名稱。"

    elif command == "考試":
        usage = (
            "正確格式：考試 課程名稱 考試名稱 YYYY-MM-DD\n"
            "例如：考試 統計學 期中考 2026-12-25"
        )
        if len(parts) != 4:
            return usage

        course_name, exam_name, event_date = parts[1], parts[2], parts[3]
        is_valid, date_message = calc_and_storage.valid_date(event_date)
        if not is_valid:
            return f"{date_message}\n{usage}"
        if event_date < exam_calendar.today().isoformat():
            return exam_calendar.past_date_message(event_date)
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"
        if not exam_name.strip():
            return usage
        events = course.get("events", [])
        if any(
            isinstance(event, dict)
            and event.get("date") == event_date
            for event in events
        ):
            return f"這門課已登記 {event_date} 的「{exam_name}」考試。"

        set_pending(
            user_data,
            {"type": "event", "course": course_name, "name": exam_name, "date": event_date},
        )
        save()
        return "\n".join(
            [
                f"考試日期預覽：課程「{course_name}」",
                f"考試名稱：{exam_name}",
                f"日期：{event_date}",
                "請輸入「確認」儲存，或輸入「取消」放棄。",
            ]
        )

    elif command == "查日期":
        if len(parts) != 2:
            return "正確格式：查日期 YYYY-MM-DD\n例如：查日期 2026-12-25"
        event_date = parts[1]
        is_valid, date_message = calc_and_storage.valid_date(event_date)
        if not is_valid:
            return f"{date_message}\n正確格式：查日期 YYYY-MM-DD\n例如：查日期 2026-12-25"
        try:
            events = calc_and_storage.query_events_by_date(user_data, event_date)
        except ValueError as error:
            return str(error)
        if not events:
            return "當天沒有已登記的考試"
        lines = [f"{event_date} 的考試："]
        for event in events:
            lines.append(f"{event['course']}：{event['name']}")
        return "\n".join(lines)

    elif command == "試算":
        usage = (
            "正確格式：試算 課程名稱 目標 分數 項目 目標項目 [假設 項目 分數 ...]\n"
            "例如：試算 統計學 目標 85 項目 期末考 假設 期中考 100 出席 100"
        )
        if (
            len(parts) < 6
            or parts[2] != "目標"
            or parts[4] != "項目"
            or (
                len(parts) != 6
                and (
                    len(parts) < 9
                    or parts[6] != "假設"
                    or (len(parts) - 7) % 2 != 0
                )
            )
        ):
            return usage

        course_name, target_text, target_item = parts[1], parts[3], parts[5]
        try:
            target_score = float(target_text)
        except ValueError:
            return f"目標總分必須是數字。\n{usage}"

        assumptions = {}
        try:
            for index in range(7, len(parts), 2):
                item, score_text = parts[index], parts[index + 1]
                if item in assumptions:
                    return f"假設項目「{item}」重複輸入。\n{usage}"
                assumptions[item] = float(score_text)
        except ValueError:
            return f"假設分數必須是數字。\n{usage}"

        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"

        grading = course.get("grading", {})
        if not isinstance(grading, dict) or not grading:
            return f"課程「{course_name}」尚未設定配分，無法試算。"
        grades = course.get("grades", {})
        if not isinstance(grades, dict):
            grades = {}
        if target_item not in grading:
            return f"目標項目「{target_item}」不在課程配分中。可用項目：{'、'.join(grading)}"

        missing_assumptions = [
            item for item in grading
            if item != target_item and item not in grades and item not in assumptions
        ]
        if missing_assumptions:
            return (
                "資料不足，請提供其他未知項目的假設分數："
                + "、".join(missing_assumptions) + f"\n{usage}"
            )

        try:
            required = calc_and_storage.required_score(
                grading, grades, target_item, target_score, assumptions
            )
            target_valid, target_message = calc_and_storage.validate_score(target_score)
            if not target_valid:
                return f"目標總分無效：{target_message}\n{usage}"
            assumption_messages = []
            for item, score in assumptions.items():
                valid, message = calc_and_storage.validate_score(score)
                if not valid:
                    return f"假設項目「{item}」分數無效：{message}\n{usage}"
                assumption_messages.append(f"{item}：{score:g} 分")
        except (ValueError, TypeError, OverflowError) as error:
            return f"無法試算：{error}"

        lines = [
            f"課程「{course_name}」目標總成績：{target_score:g} 分",
            "目前已知成績："
            + ("、".join(f"{item} {score:g} 分" for item, score in grades.items()) if grades else "無"),
            "假設分數：" + ("、".join(assumption_messages) if assumption_messages else "無"),
        ]
        if required == 0:
            lines.append("目前已達成目標。")
        else:
            lines.append(f"目標項目「{target_item}」所需分數：{required:g} 分")
            if required > 100:
                lines.append("目前需要超過 100 分，代表單靠該項目無法達成目標，可能需要額外加分。")
        return "\n".join(lines)

    elif command == "總成績":
        if len(parts) != 2:
            return "格式錯誤。請輸入：總成績 課程名稱\n例如：總成績 統計學"

        course_name = parts[1]
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"

        grading = course.get("grading", {})
        if not isinstance(grading, dict) or not grading:
            return f"課程「{course_name}」尚未設定配分，請先輸入配分指令。"

        grades = course.get("grades", {})
        if not isinstance(grades, dict):
            grades = {}
        missing_items = [item for item in grading if item not in grades]

        try:
            raw_total = calc_and_storage.weighted_total(grading, grades)
            if missing_items:
                lines = [f"課程「{course_name}」目前已知加權累計：{raw_total:g} 分"]
                lines.append("已輸入成績及加權貢獻：")
                if grades:
                    for item, score in grades.items():
                        contribution = score * (grading[item] / 100)
                        lines.append(
                            f"{item}：{score} 分 × {grading[item]}% = {contribution:g} 分"
                        )
                else:
                    lines.append("目前沒有已輸入的成績。")
                lines.append("尚未輸入：" + "、".join(missing_items))
                lines.append("目前結果不是最終總成績。")
                return "\n".join(lines)

            final = calc_and_storage.final_total(raw_total)
        except (ValueError, TypeError, KeyError) as error:
            return f"無法計算總成績：{error}"

        lines = [
            f"課程「{course_name}」原始總分：{raw_total:g} 分",
            f"封頂後的最終成績：{final:g} 分",
        ]
        if raw_total > 100:
            lines.append("原始總分超過 100，最終成績已封頂為 100 分。")
        return "\n".join(lines)

    elif command == "查成績":
        if len(parts) != 2:
            return "格式錯誤。請輸入：查成績 課程名稱\n例如：查成績 統計學"

        course_name = parts[1]
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"

        grading = course.get("grading", {})
        if not grading:
            return f"課程「{course_name}」尚未設定配分，請先輸入配分指令。"

        grades = course.get("grades", {})
        if not isinstance(grades, dict):
            grades = {}
        lines = [f"課程「{course_name}」的成績："]
        for item in grading:
            if item in grades:
                lines.append(f"{item}：{grades[item]} 分")
            else:
                lines.append(f"{item}：尚未輸入")
        return "\n".join(lines)

    elif command == "查配分":
        if len(parts) != 2 or not parts[1].strip():
            return "格式錯誤。請輸入：查配分 課程名稱\n例如：查配分 統計學（也可輸入：查詢配分 統計學）"

        course_name = parts[1]
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」的配分。"

        grading = course.get("grading", {})
        if not grading:
            return f"課程「{course_name}」目前沒有配分資料。"

        lines = [f"課程「{course_name}」的配分："]
        for item, weight in grading.items():
            lines.append(f"{item}：{weight}%")
        return "\n".join(lines)

    elif command == "配分":
        if len(parts) < 3:
            return "格式錯誤。請輸入：配分 課程名稱 項目配分...\n例如：配分 統計學 作業20 期中考30 期末考40 出席10"

        course_name = parts[1]
        tokens = parts[2:]

        try:
            grading = calc_and_storage.parse_weights(tokens)
        except ValueError as error:
            return (
                f"{error}\n正確格式：配分 課程名稱 項目配分...\n"
                "例如：配分 統計學 作業20 期中考30 期末考40 出席10"
            )

        is_valid, validation_message = calc_and_storage.validate_weights(grading)
        if not is_valid:
            return validation_message

        conflict = _grading_conflict(user_data, course_name, grading)
        if conflict:
            return conflict
        pending_data = {
            "type": "grading",
            "course": course_name,
            "grading": grading,
        }
        set_pending(user_data, pending_data)
        save()

        lines = [f"配分預覽：課程「{course_name}」"]
        for item, weight in grading.items():
            lines.append(f"{item}：{weight}%")
        lines.append(validation_message)

        if course_name in user_data["courses"]:
            lines.append("確認後只更新配分，原有成績、考試及學習目標都會保留。")

        lines.append("請輸入「確認」儲存，或輸入「取消」放棄。")
        return "\n".join(lines)

    elif command == "成績":
        if len(parts) != 4:
            return (
                "格式錯誤。請輸入：成績 課程名稱 項目名稱 分數\n"
                "例如：成績 統計學 期中考 85"
            )

        course_name, item, score_text = parts[1], parts[2], parts[3]
        course = user_data["courses"].get(course_name)
        if course is None:
            return f"找不到課程「{course_name}」。請先建立課程配分。"

        grading = course.get("grading", {})
        if not grading:
            return f"課程「{course_name}」尚未設定配分，請先輸入配分指令。"
        if item not in grading:
            return (
                f"課程「{course_name}」沒有「{item}」這個配分項目。\n"
                f"可輸入項目：{'、'.join(grading)}"
            )

        try:
            # 整數文字保留為 int；其他可解析的數字使用 float。
            if score_text.lstrip("+-").isdigit():
                score = int(score_text)
            else:
                score = float(score_text)
        except ValueError:
            return (
                f"分數格式錯誤：「{score_text}」不是數字。\n"
                "格式：成績 課程名稱 項目名稱 分數\n"
                "例如：成績 統計學 期中考 85 或 成績 統計學 期中考 87.5"
            )

        is_valid, validation_message = calc_and_storage.validate_score(score)
        if not is_valid:
            return f"{validation_message}\n例如：成績 統計學 期中考 85"

        set_pending(
            user_data,
            {
                "type": "grade",
                "course": course_name,
                "item": item,
                "score": score,
            },
        )
        save()

        return "\n".join(
            [
                f"成績預覽：課程「{course_name}」",
                f"項目：{item}",
                f"分數：{score_text} 分",
                validation_message,
                "請輸入「確認」儲存，或輸入「取消」放棄。",
            ]
        )

    else:
        return "無法辨識這個指令。\n" + COMMAND_HELP
