import hashlib
import json
from datetime import datetime
import math
import os
import re
import tempfile
from pathlib import Path
from threading import Lock


DATA_FILE = Path(__file__).resolve().parent / "data" / "users.json"
PROJECT_DATA_FILE = DATA_FILE
if os.name == "nt":
    _old_data_directory = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
else:
    _old_data_directory = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
EXTERNAL_LEGACY_FILE = _old_data_directory / "CourseManagerLineBot" / "users.json"
_user_write_lock = Lock()


def get_user_path(user_id):
    # 保留 LINE ID 的原始字串，只以雜湊值命名檔案。
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("使用者識別碼必須是非空白字串。")
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
    return Path(DATA_FILE).parent / "users" / f"{digest}.json"


def _validate_user_data(user_data):
    if not isinstance(user_data, dict) or not isinstance(user_data.get("courses"), dict):
        raise ValueError("使用者資料格式錯誤，必須包含課程 dict。")
    for field in ("pending", "flow"):
        value = user_data.get(field)
        if value is not None and not isinstance(value, dict):
            raise ValueError(f"使用者資料的 {field} 必須是 dict 或 null。")


def _reject_json_constant(_value):
    # Python 預設接受 NaN 和 Infinity，這些值不屬於標準 JSON。
    raise ValueError("JSON 包含無效數值。")


def _read_user_file(path):
    try:
        user_data = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
    except ValueError as error:
        raise ValueError("使用者 JSON 格式損壞，原始檔案已保留。") from error
    _validate_user_data(user_data)
    user_data.setdefault("pending", None)
    user_data.setdefault("flow", None)
    return user_data


def load_user_data(user_id):
    # 讀取新使用者時只回傳空資料，等到真的有變更才建立檔案。
    try:
        return _read_user_file(get_user_path(user_id))
    except FileNotFoundError:
        pass
    _check_legacy_account(user_id)
    return {"courses": {}, "pending": None, "flow": None}


def _write_bytes(path, content, *, replace):
    # 在同一個目錄寫完並同步暫存檔，再一次發布完整內容。
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
        temporary_path = Path(file.name)
        try:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
            file.close()
            if replace:
                os.replace(temporary_path, path)
            else:
                # 建立硬連結時若目的檔已存在，系統會拒絕覆蓋。
                os.link(temporary_path, path)
        finally:
            file.close()
            temporary_path.unlink(missing_ok=True)


def _user_json(user_data):
    return json.dumps(user_data, ensure_ascii=False, indent=4, allow_nan=False).encode("utf-8")


def save_user_data(user_id, user_data):
    path = get_user_path(user_id)
    _validate_user_data(user_data)
    user_data = {"pending": None, "flow": None, **user_data}
    content = _user_json(user_data)
    with _user_write_lock:
        try:
            _read_user_file(path)
        except FileNotFoundError:
            _check_legacy_account(user_id)
        _write_bytes(path, content, replace=True)


def _read_legacy_users(content):
    try:
        legacy = json.loads(content.decode("utf-8"), parse_constant=_reject_json_constant)
    except ValueError as error:
        raise ValueError("舊 JSON 格式損壞，原始檔案已保留。") from error
    if not isinstance(legacy, dict) or not isinstance(legacy.get("users"), dict):
        raise ValueError('舊 JSON 必須包含 "users" dict。')
    return legacy["users"]


def _check_legacy_account(user_id):
    # 尚未搬移的舊帳號不能被當作新帳號，以免建立空白紀錄。
    paths = [Path(DATA_FILE)]
    if Path(DATA_FILE) == PROJECT_DATA_FILE:
        paths.append(EXTERNAL_LEGACY_FILE)
    for path in paths:
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            continue
        if user_id in _read_legacy_users(content):
            raise ValueError("此帳號的舊資料尚未搬移，請先執行資料搬移。")


def migrate_legacy_users(source=None):
    # 先保存來源檔的完整副本。重跑時先核對備份，再繼續搬移。
    source = Path(DATA_FILE if source is None else source)
    original = source.read_bytes()
    backup = source.with_suffix(".json.bak")
    try:
        _write_bytes(backup, original, replace=False)
    except FileExistsError:
        if backup.read_bytes() != original:
            raise ValueError("備份與目前的舊 JSON 不同，請先確認來源與備份。")

    legacy_users = _read_legacy_users(original)
    records = {}
    for user_id, user_data in legacy_users.items():
        _validate_user_data(user_data)
        path = get_user_path(user_id)
        user_data = {"pending": None, "flow": None, **user_data}
        records[path] = (user_data, _user_json(user_data))

    with _user_write_lock:
        # 先檢查既有檔案，讓一般的資料衝突在建立新檔前就能回報。
        for path, (user_data, _) in records.items():
            try:
                existing = _read_user_file(path)
            except FileNotFoundError:
                continue
            if existing != user_data:
                raise ValueError("既有使用者檔案與舊資料不同，已保留兩份資料。")

        created = 0
        for path, (_, content) in records.items():
            try:
                _write_bytes(path, content, replace=False)
            except FileExistsError:
                continue
            created += 1

        # 逐一重讀來源對應的帳號，排除與本次搬移無關的個別檔案。
        actual_users = 0
        actual_courses = 0
        expected_courses = 0
        for path, (user_data, _) in records.items():
            expected_courses += len(user_data["courses"])
            actual = _read_user_file(path)
            if actual != user_data:
                raise ValueError("搬移後的使用者資料與舊資料不同，已保留兩份資料。")
            actual_users += 1
            actual_courses += len(actual["courses"])
        if actual_users != len(legacy_users) or actual_courses != expected_courses:
            raise ValueError("搬移後的使用者或課程數量不符，已保留舊資料。")

    return {"users": actual_users, "courses": actual_courses, "created": created}


def load_data():
    # 讀取使用者資料；檔案不存在時建立空的 users 結構。
    if not os.path.exists(DATA_FILE):
        data = {"users": {}}
        save_data(data)
        return data

    with open(DATA_FILE, "r", encoding="utf-8") as file:
        try:
            data = json.load(file)
        except json.JSONDecodeError as error:
            raise ValueError("data/users.json 的 JSON 格式損壞，未覆蓋原始資料。") from error

    if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
        raise ValueError('data/users.json 格式錯誤，最外層必須包含 "users" dict。')
    return data


def save_data(data):
    # 確認資料結構後，以暫存檔取代正式檔，降低寫入中斷造成損壞的風險。
    if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
        raise ValueError('資料格式錯誤：最外層必須包含 "users" dict。')

    content = json.dumps(data, ensure_ascii=False, indent=4).encode("utf-8")
    _write_bytes(Path(DATA_FILE), content, replace=True)


def parse_weights(tokens):
    # 將「項目名稱+整數配分」解析成 dict；格式不符時以 ValueError 說明原因。
    if not isinstance(tokens, list) or not tokens:
        raise ValueError("配分項目必須是非空的清單。")

    grading = {}
    for token in tokens:
        if not isinstance(token, str):
            raise ValueError("每個配分項目都必須是文字，例如「作業20」。")

        if re.search(r"\d\.\d", token):
            raise ValueError(f"配分必須是整數：「{token}」不是有效的整數配分。")

        match = re.fullmatch(r"(.+?)(-?\d+)", token)
        if match is None:
            raise ValueError(f"配分格式錯誤：「{token}」，請使用項目名稱加整數，例如「作業20」。")

        name = match.group(1)
        number_text = match.group(2)
        if not name.strip() or any(character.isspace() for character in name):
            raise ValueError("配分項目名稱不可為空，也不可包含空白。")

        weight = int(number_text)
        if weight < 0:
            raise ValueError(f"「{name}」的配分不可為負數。")
        if name in grading:
            raise ValueError(f"配分項目「{name}」重複，請移除重複項目。")

        grading[name] = weight

    return grading


def validate_weights(grading):
    # 檢查各項配分與總和；超過 100% 時保留原值並回傳確認警告。
    if not isinstance(grading, dict) or not grading:
        return False, "配分資料必須是非空的 dict。"

    total = 0
    for name, weight in grading.items():
        if not isinstance(name, str) or not name.strip():
            return False, "配分項目名稱不可為空。"
        if any(character.isspace() for character in name):
            return False, f"「{name}」的配分項目名稱不可包含空白。"
        if isinstance(weight, bool) or not isinstance(weight, int):
            return False, f"「{name}」的配分必須是整數。"
        if weight < 0 or weight > 100:
            return False, f"「{name}」的配分必須介於 0% 到 100%。"
        total += weight

    if total < 100:
        return False, f"配分總和不足 100%，目前為 {total}%，請補齊配分。"
    if total > 100:
        return (
            True,
            f"警告：目前配分總和為 {total}%，超過 100%。請確認是否包含額外加分項目。",
        )
    return True, "配分總和為 100%，格式正確"


def _is_finite_number(value):
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and (not isinstance(value, float) or math.isfinite(value))
    )


def validate_score(score):
    # 超過 100 分只警告，不修改原始分數。
    if not _is_finite_number(score):
        return False, "成績必須是有限的數字。"
    if score < 0:
        return False, "成績不可為負數。"
    if score > 100:
        return True, f"警告：成績為 {score}，超過 100 分，請確認是否為額外加分。"
    return True, "成績格式正確"


def validate_target_score(score):
    # 學期目標不可超過 100；與單項成績不同，不接受超額目標。
    valid, message = validate_score(score)
    if not valid:
        return False, message
    if score > 100:
        return False, "學期目標必須介於 0 到 100 分。"
    return True, "目標分數格式正確。"


def weighted_total(grading, grades):
    # 只累計已輸入的成績，不把未知項目當作零分或完整總分。
    if not isinstance(grading, dict) or not grading:
        raise ValueError("配分資料必須是非空的 dict。")
    if not isinstance(grades, dict):
        raise ValueError("成績資料必須是 dict。")

    for name, weight in grading.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("配分項目名稱不可為空。")
        if any(character.isspace() for character in name):
            raise ValueError(f"「{name}」的配分項目名稱不可包含空白。")
        if isinstance(weight, bool) or not isinstance(weight, int):
            raise ValueError(f"「{name}」的配分必須是整數。")
        if weight < 0 or weight > 100:
            raise ValueError(f"「{name}」的配分必須介於 0% 到 100%。")

    total = 0.0
    for item, score in grades.items():
        if item not in grading:
            raise ValueError(f"成績項目「{item}」不在配分中。")
        valid, message = validate_score(score)
        if not valid:
            raise ValueError(f"「{item}」的{message}")
        weight_ratio = grading[item] / 100
        try:
            contribution = score * weight_ratio
            updated_total = total + contribution
        except OverflowError as error:
            raise ValueError(f"「{item}」的加權成績超出可計算範圍。") from error
        if not math.isfinite(contribution) or not math.isfinite(updated_total):
            raise ValueError("加權總分超出可計算範圍。")
        total = updated_total
    return total


def final_total(raw_total):
    if not _is_finite_number(raw_total) or raw_total < 0:
        raise ValueError("原始總分必須是非負的有限數字。")
    return min(raw_total, 100)


def required_score(grading, grades, target_item, target_score, assumptions=None):
    valid, message = validate_weights(grading)
    if not valid:
        raise ValueError(message)
    if not isinstance(grades, dict):
        raise ValueError("成績資料必須是 dict。")
    if not isinstance(target_item, str) or target_item not in grading:
        raise ValueError("目標項目不在配分中。")
    if grading[target_item] == 0:
        raise ValueError(f"目標項目「{target_item}」的配分為 0，無法反推需求分數。")

    valid, message = validate_score(target_score)
    if not valid:
        raise ValueError(f"目標總分無效：{message}")
    if target_score > 100:
        raise ValueError("目標學期成績不可超過 100 分。")

    if assumptions is None:
        assumptions = {}
    if not isinstance(assumptions, dict):
        raise ValueError("假設分數必須是 dict。")

    for item, score in grades.items():
        if item not in grading:
            raise ValueError(f"成績項目「{item}」不在配分中。")
        valid, message = validate_score(score)
        if not valid:
            raise ValueError(f"「{item}」的{message}")

    unknown_items = [
        item for item in grading if item != target_item and item not in grades
    ]
    for item in assumptions:
        if item not in unknown_items:
            raise ValueError(f"假設項目「{item}」不是其他未知的配分項目。")
        valid, message = validate_score(assumptions[item])
        if not valid:
            raise ValueError(f"假設成績「{item}」無效：{message}")

    missing_items = [item for item in unknown_items if item not in assumptions]
    if missing_items:
        raise ValueError(
            "其他未知項目須提供假設分數：" + "、".join(missing_items)
        )

    trial_grades = {
        item: score for item, score in grades.items() if item != target_item
    }
    trial_grades.update(assumptions)
    other_contribution = weighted_total(grading, trial_grades)
    # 其他項目已達標時，目標項目最低只需 0 分。
    remaining_score = max(target_score - other_contribution, 0.0)
    return remaining_score / (grading[target_item] / 100)





def valid_date(date_text):
    """Validate a strict YYYY-MM-DD date and return (is_valid, message)."""
    if not isinstance(date_text, str):
        return False, "日期必須使用 YYYY-MM-DD 格式，例如 2026-12-25。"
    try:
        parsed_date = datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError:
        return False, "日期無效，請使用 YYYY-MM-DD 格式，例如 2026-12-25。"
    if parsed_date.strftime("%Y-%m-%d") != date_text:
        return False, "日期格式錯誤，請使用 YYYY-MM-DD 格式，例如 2026-12-25。"
    return True, "日期格式正確。"


def add_event(course_data, exam_name, event_date):
    """Add one exam event to a course; return (success, message)."""
    valid, message = valid_date(event_date)
    if not valid:
        return False, message
    if not isinstance(exam_name, str) or not exam_name.strip():
        return False, "考試名稱不可空白。"
    events = course_data.setdefault("events", [])
    if not isinstance(events, list):
        return False, "課程考試資料格式不正確。"
    if any(
        isinstance(event, dict)
        and event.get("date") == event_date
        for event in events
    ):
        return False, f"{event_date} 已有「{exam_name}」考試，不能重複新增。"
    events.append({"name": exam_name, "date": event_date})
    return True, f"已新增「{exam_name}」考試日期 {event_date}。"


def query_events_by_date(user_data, event_date):
    """Return exams for one date from this user's own course records."""
    valid, message = valid_date(event_date)
    if not valid:
        raise ValueError(message)
    matches = []
    for course_name, course_data in user_data.get("courses", {}).items():
        for event in course_data.get("events", []):
            if isinstance(event, dict) and event.get("date") == event_date:
                matches.append(
                    {
                        "course": course_name,
                        "name": event.get("name", ""),
                        "date": event_date,
                    }
                )
    return matches


def list_all_exams(user_data):
    """Return this user's valid exams ordered by date, then course name."""
    if not isinstance(user_data, dict):
        raise ValueError("使用者資料必須是 dict。")

    courses = user_data.get("courses", {})
    if not isinstance(courses, dict):
        raise ValueError("課程資料必須是 dict。")

    exams = []
    for course_name, course_data in courses.items():
        if not isinstance(course_name, str) or not course_name.strip():
            continue
        if not isinstance(course_data, dict):
            continue

        events = course_data.get("events", [])
        if not isinstance(events, list):
            continue

        for event in events:
            if not isinstance(event, dict):
                continue

            exam_name = event.get("name")
            event_date = event.get("date")
            if not isinstance(exam_name, str) or not exam_name.strip():
                continue
            is_valid, _ = valid_date(event_date)
            if not is_valid:
                continue

            exams.append(
                {
                    "course": course_name.strip(),
                    "name": exam_name.strip(),
                    "date": event_date,
                }
            )

    return sorted(exams, key=lambda exam: (exam["date"], exam["course"]))
