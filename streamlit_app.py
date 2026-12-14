"""課程管家個人學習平台（以 Streamlit 執行）。"""
import os

import streamlit as st

import neon_storage
import platform_auth
from pdf_parser import parse_syllabus


st.set_page_config(page_title="課程管家學習平台", page_icon="📚", layout="wide")
st.title("📚 課程管家學習平台")

token = st.query_params.get("token", "")

# Streamlit is a separate Render service, so it must ensure the shared Neon
# tables exist even when the Flask service has not been restarted recently.
if os.getenv("DATABASE_URL"):
    try:
        neon_storage.initialize()
    except Exception:
        st.error("目前無法連線到 Neon 資料庫，請稍後重新開啟連結。")
        st.stop()

if "user_key" not in st.session_state:
    if not token or not os.getenv("DATABASE_URL"):
        st.warning("請從 LINE 重新輸入「學習平台」，再開啟最新的個人連結。")
        st.stop()
    try:
        user_key = platform_auth.consume(token)
    except Exception:
        st.error("登入連結驗證失敗，請回到 LINE 重新輸入「學習平台」。")
        st.stop()
    if not user_key:
        st.error("此登入連結已使用或已過期，請回到 LINE 重新輸入「學習平台」。")
        st.stop()
    st.session_state.user_key = user_key

user_key = st.session_state.user_key
user_data = neon_storage.load(user_key) or {"courses": {}}
courses = user_data.get("courses", {})

tab_dashboard, tab_pdf, tab_notes = st.tabs(["我的學習總覽", "匯入 PDF 課綱", "學習筆記"])

with tab_dashboard:
    st.subheader("我的課程")
    if not courses:
        st.info("目前沒有課程，請先上傳 PDF 或從 LINE 建立課程配分。")
    for name, course in courses.items():
        grades = course.get("grades", {})
        grading = course.get("grading", {})
        weighted = sum(float(grades[item]) * float(weight) / 100 for item, weight in grading.items() if item in grades)
        with st.expander(name, expanded=True):
            st.write(f"目前已知加權累計：**{weighted:.2f} 分**")
            if grading:
                st.bar_chart({"配分比例": grading})
            st.dataframe(
                [{"項目": item, "配分 (%)": weight, "成績": grades.get(item, "尚未輸入")} for item, weight in grading.items()],
                use_container_width=True, hide_index=True,
            )
            exams = course.get("events", [])
            if exams:
                st.write("考試：", "、".join(f"{e.get('date')} {e.get('title', '')}" for e in exams))

with tab_pdf:
    st.subheader("上傳 PDF 或圖片課綱")
    st.caption("支援文字型 PDF、PNG、JPG；圖片會交由 Gemini 辨識。")
    uploaded = st.file_uploader("選擇課綱檔案（建議小於 20 MB）", type=["pdf", "png", "jpg", "jpeg", "webp"])
    image_course_name = st.text_input("若圖片沒有課程名稱，請在此填寫（可留白）")
    if uploaded:
        if uploaded.size > 20 * 1024 * 1024:
            st.error("檔案不可超過 20 MB。")
        elif st.button("請 Gemini 擷取課程資料"):
            with st.spinner("正在辨識並整理課綱…"):
                try:
                    st.session_state.pdf_preview = parse_syllabus(
                        uploaded.getvalue(), uploaded.type, image_course_name
                    )
                except Exception as exc:
                    st.error(f"解析失敗。原因：{exc}")
    preview = st.session_state.get("pdf_preview")
    if preview:
        st.success("解析完成，請確認以下資料")
        st.json(preview)
        course_choices = ["新增課程"] + list(courses)
        selected_course = st.selectbox(
            "要匯入哪一門課？",
            course_choices,
            index=0 if preview.get("course_name") not in courses else course_choices.index(preview["course_name"]),
            help="可選擇既有課程合併資料，或新增一門課。",
        )
        if selected_course == "新增課程":
            import_course_name = st.text_input(
                "新課程名稱",
                value=preview.get("course_name", ""),
                placeholder="例如：資料結構",
            ).strip()
        else:
            import_course_name = selected_course
        if st.button("確認匯入 Neon"):
            if not import_course_name:
                st.warning("請先選擇或輸入課程名稱。")
                st.stop()
            data = neon_storage.load(user_key) or {"courses": {}}
            course = data.setdefault("courses", {}).setdefault(
                import_course_name, {"grading": {}, "grades": {}, "events": []}
            )
            course["grading"] = preview["grading"]
            course.setdefault("grades", {})
            course.setdefault("events", [])
            for exam in preview.get("exams", []):
                if not any(e.get("date") == exam["date"] and e.get("title") == exam["name"] for e in course["events"]):
                    course["events"].append({"date": exam["date"], "title": exam["name"]})
            neon_storage.save(user_key, data)
            st.session_state.pop("pdf_preview", None)
            st.success("已匯入 Neon；課程配分頁面已更新，回到 LINE 即可查詢。")
            st.rerun()

with tab_notes:
    st.subheader("新增學習筆記")
    course_name = st.selectbox("課程", ["（不指定課程）"] + list(courses))
    title = st.text_input("筆記標題")
    content = st.text_area("筆記內容", height=180)
    if st.button("儲存筆記"):
        if not title.strip() or not content.strip():
            st.warning("請填寫標題與內容。")
        else:
            with neon_storage.connection() as db:
                db.execute("INSERT INTO learning_notes (user_key, course_name, title, content) VALUES (%s,%s,%s,%s)",
                           (user_key, None if course_name.startswith("（") else course_name, title.strip(), content.strip()))
            st.success("筆記已儲存。")
    with neon_storage.connection() as db:
        notes = db.execute("SELECT title, course_name, content, updated_at FROM learning_notes WHERE user_key=%s ORDER BY updated_at DESC", (user_key,)).fetchall()
    st.divider()
    st.subheader("我的筆記庫")
    total_words = sum(len(str(note_content).replace(" ", "")) for _, _, note_content, _ in notes)
    stat_a, stat_b, stat_c = st.columns(3)
    stat_a.metric("筆記總數", len(notes))
    stat_b.metric("累積字數", total_words)
    stat_c.metric("最近更新", notes[0][3].strftime("%m/%d") if notes else "尚無")

    note_courses = sorted({note_course for _, note_course, _, _ in notes if note_course})
    filter_a, filter_b = st.columns([2, 1])
    with filter_a:
        note_query = st.text_input("搜尋筆記", placeholder="輸入標題或內容關鍵字…")
    with filter_b:
        note_filter = st.selectbox("課程篩選", ["全部課程"] + note_courses)

    visible_notes = []
    for note in notes:
        note_title, note_course, note_content, updated = note
        haystack = f"{note_title} {note_course or ''} {note_content}".casefold()
        if note_query.strip().casefold() not in haystack:
            continue
        if note_filter != "全部課程" and note_course != note_filter:
            continue
        visible_notes.append(note)

    st.caption(f"顯示 {len(visible_notes)} / {len(notes)} 筆｜點擊標題查看完整內容")
    for note_title, note_course, note_content, updated in visible_notes:
        label = f"{note_title}　｜　{note_course or '未指定課程'}　｜　{updated:%Y-%m-%d}"
        preview = " ".join(str(note_content).split())[:100]
        with st.expander(label, expanded=False):
            st.caption(preview + ("…" if len(str(note_content)) > 100 else ""))
            st.write(note_content)
