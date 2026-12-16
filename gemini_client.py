"""Small Gemini REST client used for syllabus extraction.

The API key is read from GEMINI_API_KEY and is never included in logs or
stored in user data.  The caller validates the returned JSON before saving it.
"""

import json
import os
import base64

import requests


API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"

DISTRIBUTION_SCHEMA = {
    "type": "object",
    "properties": {"distribution": {"type": "array", "items": {
        "type": "object", "properties": {
            "range": {"type": "string"}, "percentage": {"type": "number"}
        }, "required": ["range", "percentage"]
    }}},
    "required": ["distribution"],
}

NOTE_IMAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "is_class_content": {"type": "boolean"},
        "is_blurry": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["is_class_content", "is_blurry", "reason"],
}

TIMETABLE_SCHEMA = {
    "type": "object",
    "properties": {"courses": {"type": "array", "items": {
        "type": "object", "properties": {
            "name": {"type": "string"}, "weekday": {"type": "string"},
            "period": {"type": "string"}, "room": {"type": "string"},
            "teacher": {"type": "string"}
        }, "required": ["name", "weekday", "period", "room", "teacher"]
    }}},
    "required": ["courses"],
}


SYLLABUS_SCHEMA = {
    "type": "object",
    "properties": {
        "course_name": {"type": "string"},
        "grading": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "weight": {"type": "number"},
                },
                "required": ["name", "weight"],
            },
        },
        "exams": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "date": {"type": "string"},
                },
                "required": ["name", "date"],
            },
        },
    },
    "required": ["course_name", "grading", "exams"],
}


def extract_syllabus(text):
    """Ask Gemini to turn syllabus text into the small JSON shape we validate."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")

    model = (os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()
    prompt = """你是課程資料整理助手。請只根據下面的課程大綱文字擷取資料。
回傳符合指定 JSON schema 的結果，不要加入 Markdown 或額外說明。
course_name 是課程名稱。
grading 只放一般評分項目，weight 使用 0 到 100 的百分比數字。
exams 只放文字中明確出現的考試日期，日期統一為 YYYY-MM-DD；無法確定的日期不要猜，直接省略。
不要自行補齊配分，也不要把不同學期的日期混在一起。

課程大綱文字：
""" + text[:60000]
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": SYLLABUS_SCHEMA,
            "temperature": 0,
        },
    }
    response = requests.post(
        API_URL.format(model=model),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json=payload,
        timeout=45,
    )
    response.raise_for_status()
    data = response.json()
    try:
        output = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(output)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("Gemini 回傳的課綱資料格式無法解析") from error


def extract_syllabus_image(image_bytes, mime_type):
    """Ask Gemini to read a syllabus screenshot/photo and return structured data."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")
    model = (os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()
    prompt = """你是課程資料整理助手。請讀取這張課程大綱圖片，擷取看得清楚且明確的資料。
只回傳符合指定 JSON schema 的結果，不要 Markdown 或額外說明。
course_name 是圖片中的課程名稱；grading 放評分項目與百分比；exams 只放明確的考試日期。
日期統一為 YYYY-MM-DD；看不清楚或沒有日期就省略，不要猜測。不要自行補齊配分。"""
    payload = {
        "contents": [{"parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image_bytes).decode("ascii")}},
        ]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": SYLLABUS_SCHEMA,
            "temperature": 0,
        },
    }
    response = requests.post(
        API_URL.format(model=model),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json=payload,
        timeout=60,
    )
    response.raise_for_status()
    try:
        output = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(output)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("Gemini 回傳的圖片課綱格式無法解析") from error


def explain_course(course_name, course):
    """Ask Gemini for an explanation while keeping calculations in Python."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")
    model = (os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()
    safe_data = json.dumps(course, ensure_ascii=False)
    prompt = (
        "請用繁體中文，用 120 字以內說明這位學生目前的課程進度。"
        "只能根據提供的資料，不要捏造分數或日期。"
        "加權總分與期末試算已由 Python 計算，請把它們當成參考資料並清楚說明。\n"
        f"課程：{course_name}\n資料：{safe_data}"
    )
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    response = requests.post(
        API_URL.format(model=model),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json=payload,
        timeout=30,
    )
    response.raise_for_status()
    try:
        return response.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("Gemini 沒有回傳可讀取的分析結果") from error


def extract_score_distribution_image(image_bytes, mime_type):
    """Read score ranges and percentages from a chart/photo."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")
    prompt = ("請讀取這張成績分布圖，只擷取看得清楚的分數區間與百分比。"
              "百分比請用 0 到 100 的數字；不要猜測，回傳 JSON。")
    payload = {"contents": [{"parts": [
        {"text": prompt}, {"inline_data": {"mime_type": mime_type,
        "data": base64.b64encode(image_bytes).decode("ascii")}}
    ]}], "generationConfig": {"responseMimeType": "application/json",
    "responseJsonSchema": DISTRIBUTION_SCHEMA, "temperature": 0}}
    response = requests.post(API_URL.format(model=(os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()),
                             headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                             json=payload, timeout=60)
    response.raise_for_status()
    try:
        output = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(output)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("Gemini 回傳的成績分布格式無法解析") from error


def inspect_note_image(image_bytes, mime_type):
    """Check whether a note photo is readable classroom material."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")
    prompt = ("請檢查這張學習筆記照片。判斷是否像課堂板書、投影片、講義或補充教材，"
              "以及是否太模糊而不適合保存。若是商店、食物、風景或無關照片，"
              "is_class_content 請回傳 false；只回傳 JSON。")
    payload = {"contents": [{"parts": [
        {"text": prompt}, {"inline_data": {"mime_type": mime_type,
        "data": base64.b64encode(image_bytes).decode("ascii")}}
    ]}], "generationConfig": {"responseMimeType": "application/json",
    "responseJsonSchema": NOTE_IMAGE_SCHEMA, "temperature": 0}}
    response = requests.post(API_URL.format(model=(os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()),
                             headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                             json=payload, timeout=60)
    response.raise_for_status()
    try:
        output = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(output)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("Gemini 回傳的圖片檢查格式無法解析") from error


def extract_timetable_images(images):
    """Read one or more timetable screenshots and return normalized course rows."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")
    prompt = ("請從這些課表截圖整理所有課程。相同課程只回傳一次；看不清楚的欄位留空，"
              "不要猜測。weekday 請用星期一到星期日，period 保留節次或時間，"
              "只回傳 JSON，不要 Markdown。")
    parts = [{"text": prompt}]
    for image_bytes, mime_type in images:
        parts.append({"inline_data": {"mime_type": mime_type,
                                       "data": base64.b64encode(image_bytes).decode("ascii")}})
    response = requests.post(
        API_URL.format(model=(os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json={"contents": [{"parts": parts}], "generationConfig": {
            "responseMimeType": "application/json", "responseJsonSchema": TIMETABLE_SCHEMA,
            "temperature": 0}}, timeout=90)
    response.raise_for_status()
    try:
        output = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(output)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("Gemini 回傳的課表格式無法解析") from error


def analyze_midterm_risk(course_name, summary):
    """Explain a Python-calculated risk summary; Gemini does not calculate grades."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")
    prompt = ("請用繁體中文分析期中停修風險，限 180 字。只能根據資料，"
              "說明達標可行性、剩餘配分與班級分布；不要直接替學生決定停修，"
              "最後給出需要關注的理由。\n課程：" + course_name + "\n資料：" +
              json.dumps(summary, ensure_ascii=False))
    response = requests.post(API_URL.format(model=(os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()),
                             headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                             json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=45)
    response.raise_for_status()
    try:
        return response.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("Gemini 沒有回傳風險分析") from error


def analyze_midterm_risks(summaries):
    """Analyze several selected courses in one Gemini request."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("尚未設定 GEMINI_API_KEY")
    prompt = ("請用繁體中文一次分析以下多門課程的期中停修風險，限 300 字。"
              "依風險由高到低排序，說明每門課的達標可行性與原因。"
              "只能根據資料，不要直接替學生決定停修。\n" +
              json.dumps(summaries, ensure_ascii=False))
    response = requests.post(API_URL.format(model=(os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()),
                             headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                             json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=60)
    response.raise_for_status()
    try:
        return response.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("Gemini 沒有回傳多課程風險分析") from error
