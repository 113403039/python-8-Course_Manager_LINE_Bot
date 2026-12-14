"""Small Gemini REST client used for syllabus extraction.

The API key is read from GEMINI_API_KEY and is never included in logs or
stored in user data.  The caller validates the returned JSON before saving it.
"""

import json
import os

import requests


API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"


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
