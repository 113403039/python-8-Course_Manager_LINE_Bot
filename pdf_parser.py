"""Text-based PDF extraction for the LINE syllabus import flow."""

from datetime import date
from io import BytesIO

import pymupdf

import gemini_client


def extract_pdf_text(pdf_bytes):
    """Extract selectable text. Scanned/image-only PDFs are rejected for MVP."""
    try:
        document = pymupdf.open(stream=BytesIO(pdf_bytes), filetype="pdf")
    except Exception as error:
        raise ValueError("檔案不是有效的 PDF") from error
    try:
        text = "\n".join(page.get_text("text") for page in document).strip()
    finally:
        document.close()
    if not text:
        raise ValueError("目前只支援可選取文字的 PDF，掃描圖片 PDF 暫不支援")
    return text


def parse_syllabus(file_bytes, mime_type="application/pdf", course_name_override=""):
    if mime_type == "application/pdf":
        result = gemini_client.extract_syllabus(extract_pdf_text(file_bytes))
    elif mime_type in {"image/png", "image/jpeg", "image/jpg", "image/webp"}:
        result = gemini_client.extract_syllabus_image(file_bytes, mime_type)
    else:
        raise ValueError("不支援的檔案格式")
    if not isinstance(result, dict):
        raise ValueError("課綱解析結果不是物件")
    course_name = str(result.get("course_name", "")).strip() or str(course_name_override).strip()
    if not course_name:
        raise ValueError("找不到課程名稱，請改用文字指令建立課程")

    grading = {}
    raw_grading = result.get("grading", [])
    # Gemini may return either the schema's list or a convenient name->weight map.
    if isinstance(raw_grading, dict):
        raw_grading = [{"name": name, "weight": weight} for name, weight in raw_grading.items()]
    for item in raw_grading:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        weight = item.get("weight")
        if not name or name in grading or not isinstance(weight, (int, float)):
            continue
        if not 0 <= float(weight) <= 100:
            raise ValueError(f"配分「{name}」不在 0 到 100 之間")
        grading[name] = float(weight) if float(weight) % 1 else int(weight)
    if not grading:
        raise ValueError("找不到可用的評分項目")
    total = sum(grading.values())
    warning = "" if total == 100 else f"一般配分目前合計 {total:g}%，請確認是否有重複或漏讀項目。"

    exams = []
    for item in result.get("exams", []):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        event_date = str(item.get("date", "")).strip()
        try:
            date.fromisoformat(event_date)
        except ValueError:
            continue
        if name and not any(e["name"] == name and e["date"] == event_date for e in exams):
            exams.append({"name": name, "date": event_date})
    return {"course_name": course_name, "grading": grading, "grading_total": total,
            "grading_warning": warning, "exams": exams}
