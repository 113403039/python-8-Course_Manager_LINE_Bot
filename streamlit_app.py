"""課程管家個人學習平台（以 Streamlit 執行）。"""
import os
from datetime import date, datetime

import streamlit as st

import neon_storage
import platform_auth
import gemini_client
from pdf_parser import parse_syllabus


st.set_page_config(page_title="課程管家學習平台", page_icon="📚", layout="wide")
st.markdown("""
<style>
.stApp { background: #f7f3ec; color: #29332f; }
.hero { padding: 1.35rem 1.6rem; border: 1px solid #d8cdbd; border-radius: 5px; background: #eee7da; color: #29332f; margin-bottom: 1.2rem; box-shadow: 0 3px 0 #d8cdbd; }
.hero h1 { margin: 0; font-size: 2rem; letter-spacing: .04em; font-family: Georgia, "Times New Roman", serif; }
.hero p { margin: .45rem 0 0; color: #68736b; letter-spacing: .05em; }
[data-testid="stMetric"] { border: 1px solid #d8cdbd; border-radius: 5px; padding: .7rem; background: #fffdf8; box-shadow: 2px 3px 0 #e5dccf; }
[data-testid="stMetricLabel"] { color: #68736b; }
[data-testid="stTabs"] button { color: #68736b; letter-spacing: .04em; }
[data-testid="stTabs"] button[aria-selected="true"] { color: #9b4b3f; border-bottom-color: #9b4b3f; }
div.stButton > button { border: 1px solid #9b4b3f; border-radius: 5px; background: #fffdf8; color: #874238; padding: .45rem 1rem; letter-spacing: .04em; transition: .2s ease; }
div.stButton > button:hover { border-color: #315f55; color: #315f55; background: #edf2ed; transform: translateY(-1px); }
div[data-testid="stExpander"] { border: 1px solid #d8cdbd; border-radius: 5px; background: #fffdf8; }
</style>
<div class="hero"><h1>📚 課程管家學習平台</h1><p>把課程、成績、考試與學習筆記集中在一個地方。</p></div>
""", unsafe_allow_html=True)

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

tab_dashboard, tab_warning, tab_pdf, tab_notes = st.tabs(["我的學習總覽", "期中預警", "匯入 PDF 課綱", "學習筆記"])

with tab_dashboard:
    today = date.today()
    upcoming_exams = []
    missing_total = 0
    weighted_totals = []
    for course_name, course in courses.items():
        grades = course.get("grades", {})
        grading = course.get("grading", {})
        weighted_totals.append(sum(float(grades[item]) * float(weight) / 100 for item, weight in grading.items() if item in grades))
        missing_total += sum(1 for item in grading if item not in grades)
        for exam in course.get("events", []):
            try:
                exam_date = date.fromisoformat(str(exam.get("date", "")))
            except ValueError:
                continue
            if exam_date >= today:
                upcoming_exams.append((exam_date, course_name, exam.get("title", "考試")))
    upcoming_exams.sort()
    metric_a, metric_b, metric_c, metric_d = st.columns(4)
    metric_a.metric("📘 課程", len(courses))
    metric_b.metric("📈 平均已知加權", f"{(sum(weighted_totals) / len(weighted_totals)):.1f} 分" if weighted_totals else "—")
    metric_c.metric("📝 待輸入項目", missing_total)
    metric_d.metric("⏰ 即將到來考試", len(upcoming_exams))

    if upcoming_exams:
        st.subheader("⏰ 最近考試倒數")
        exam_cols = st.columns(min(3, len(upcoming_exams)))
        for index, (exam_date, course_name, title) in enumerate(upcoming_exams[:3]):
            days_left = (exam_date - today).days
            with exam_cols[index % len(exam_cols)]:
                st.info(f"**{title}**\n\n{course_name}\n\n📅 {exam_date}　**{('今天' if days_left == 0 else f'{days_left} 天後')}**")

    st.subheader("我的課程")
    if not courses:
        st.info("目前沒有課程，請先上傳 PDF 或從 LINE 建立課程配分。")
    for name, course in courses.items():
        grades = course.get("grades", {})
        grading = course.get("grading", {})
        weighted = sum(float(grades[item]) * float(weight) / 100 for item, weight in grading.items() if item in grades)
        with st.expander(name, expanded=True):
            target = float(course.get("target_score", 100) or 100)
            st.write(f"目前已知加權累計：**{weighted:.2f} 分**　｜　目標：**{target:g} 分**")
            st.progress(min(max(weighted / target, 0), 1), text=f"學習進度 {min(weighted / target * 100, 100):.0f}%")
            if grading:
                st.bar_chart({"配分比例": grading})
            st.dataframe(
                [{"項目": item, "配分 (%)": f"{weight:g}%", "成績": str(grades.get(item, "尚未輸入"))} for item, weight in grading.items()],
                use_container_width=True, hide_index=True,
            )
            with st.form(f"edit-course-{name}"):
                st.markdown("**直接編輯目標與成績**")
                edited_target = st.number_input("學期目標分數", min_value=0.0, max_value=100.0,
                                                value=target, step=1.0,
                                                key=f"target-{name}")
                edited_grades = {}
                grade_cols = st.columns(2)
                for index, item in enumerate(grading):
                    current = grades.get(item)
                    with grade_cols[index % 2]:
                        edited_grades[item] = st.number_input(
                            item, min_value=0.0, max_value=100.0,
                            value=float(current) if isinstance(current, (int, float)) else 0.0,
                            step=1.0, key=f"grade-{name}-{item}",
                        )
                save_course = st.form_submit_button("儲存目標與成績")
            if save_course:
                data = neon_storage.load(user_key) or {"courses": {}}
                edited_course = data.setdefault("courses", {}).setdefault(name, course)
                edited_course["target_score"] = float(edited_target)
                edited_course["grades"] = {item: score for item, score in edited_grades.items()
                                            if item in grades or score != 0}
                neon_storage.save(user_key, data)
                st.success(f"「{name}」的目標與成績已更新。")
                st.rerun()
            exams = course.get("events", [])
            if exams:
                st.write("考試：", "、".join(f"{e.get('date')} {e.get('title', '')}" for e in exams))

with tab_warning:
    st.subheader("📣 期中停修預警")
    st.caption("預警只提供分析與提醒，不會代替你送出學校停修申請。")
    warning = user_data.get("midterm_warning", {})
    def _stored_date(value, fallback):
        try:
            return date.fromisoformat(str(value))
        except (TypeError, ValueError):
            return fallback
    default_start = _stored_date(warning.get("start_date"), date.today())
    default_end = _stored_date(warning.get("end_date"), date.today())
    st.info("未設定學校日期時，請先依中央大學教務處公告填入停修區間；之後可再改日期。")
    date_a, date_b = st.columns(2)
    with date_a:
        warning_start = st.date_input("停修／預警開始日", value=default_start, key="warning_start")
    with date_b:
        warning_end = st.date_input("停修截止日", value=default_end, key="warning_end")
    reminder_mode = st.selectbox("提醒方式", ["每天提醒", "只提醒開始日", "截止日前提醒"],
                                 index=["每天提醒", "只提醒開始日", "截止日前提醒"].index(warning.get("mode", "每天提醒")))
    reminder_days = st.multiselect("截止日前幾天提醒（可複選）", [7, 3, 2, 1],
                                   default=warning.get("days", [7, 3, 1]))
    reminder_time = st.time_input("每日提醒時間", value=datetime.strptime(warning.get("time", "20:00"), "%H:%M").time())
    if st.button("儲存預警設定"):
        data = neon_storage.load(user_key) or {"courses": {}}
        data["midterm_warning"] = {"start_date": warning_start.isoformat(), "end_date": warning_end.isoformat(),
                                    "mode": reminder_mode, "days": reminder_days, "time": reminder_time.strftime("%H:%M")}
        neon_storage.save(user_key, data)
        st.success("期中預警設定已儲存。")

    st.subheader("課程風險分析")
    if courses:
        risk_rows = []
        for course_name, course in courses.items():
            grading = course.get("grading", {})
            grades = course.get("grades", {})
            known = sum(float(grades[item]) * float(weight) / 100 for item, weight in grading.items() if item in grades)
            remaining = sum(float(weight) for item, weight in grading.items() if item not in grades)
            target = float(course.get("target_score", 60) or 60)
            needed = (target - known) / (remaining / 100) if remaining else 999
            risk = "高" if needed > 85 else "中" if needed > 70 else "低"
            risk_rows.append({"課程": course_name, "目前加權": f"{known:.1f}", "剩餘配分": f"{remaining:.0f}%",
                              "剩餘平均需得": "—" if remaining == 0 else f"{needed:.1f}", "風險": risk})
        st.dataframe(risk_rows, use_container_width=True, hide_index=True)
        impossible = []
        for course_name, course in courses.items():
            grading, grades = course.get("grading", {}), course.get("grades", {})
            known = sum(float(grades[item]) * float(weight) / 100 for item, weight in grading.items() if item in grades)
            remaining = sum(float(weight) for item, weight in grading.items() if item not in grades)
            if known + remaining < 60:
                impossible.append(course_name)
        if impossible:
            st.error("⚠️ 以下課程即使剩餘配分全部拿滿，總成績仍低於 60 分：")
            for impossible_course in impossible:
                warn_a, warn_b = st.columns([4, 1])
                warn_a.write(f"**{impossible_course}**")
                if warn_b.button("刪除課程", key=f"remove-risk-{impossible_course}"):
                    data = neon_storage.load(user_key) or {"courses": {}}
                    data.get("courses", {}).pop(impossible_course, None)
                    neon_storage.save(user_key, data)
                    st.rerun()
        selected_risks = st.multiselect("選擇要一次分析的課程", list(courses), default=list(courses))
        if st.button("請 Gemini 一次分析所選課程"):
            summaries = {}
            for selected_risk in selected_risks:
                selected_course = courses[selected_risk]
                grading = selected_course.get("grading", {})
                grades = selected_course.get("grades", {})
                known = sum(float(grades[item]) * float(weight) / 100 for item, weight in grading.items() if item in grades)
                remaining = sum(float(weight) for item, weight in grading.items() if item not in grades)
                summaries[selected_risk] = {"target": selected_course.get("target_score"), "known_weighted": known,
                       "remaining_weight": remaining, "max_possible": known + remaining,
                       "grades": grades, "grading": grading,
                       "distribution": selected_course.get("score_distribution", [])}
            try:
                if not summaries:
                    st.warning("請至少選擇一門課程。")
                else:
                    st.info(gemini_client.analyze_midterm_risks(summaries))
            except Exception as exc:
                st.error(f"AI 分析失敗。原因：{exc}")

        st.subheader("上傳成績分布照片")
        selected_risk = st.selectbox("要儲存分布的課程", list(courses))
        st.caption("Gemini 會依照片中的實際分數區間辨識，不強制五個區間。")
        distribution_file = st.file_uploader("成績分布圖", type=["png", "jpg", "jpeg", "webp"], key="distribution_file")
        if distribution_file and st.button("辨識並儲存成績分布"):
            try:
                parsed_distribution = gemini_client.extract_score_distribution_image(distribution_file.getvalue(), distribution_file.type)
                data = neon_storage.load(user_key) or {"courses": {}}
                data["courses"][selected_risk]["score_distribution"] = parsed_distribution.get("distribution", [])
                neon_storage.save(user_key, data)
                st.success("成績分布已儲存。")
            except Exception as exc:
                st.error(f"辨識失敗。原因：{exc}")
    else:
        st.info("請先建立課程，才能進行期中預警分析。")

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
    note_date = st.date_input("上課日期", value=date.today())
    chapter = st.text_input("章節／簡報頁", placeholder="例如：第三章、投影片 12–18")
    content = st.text_area("筆記內容", height=180)
    note_image = st.file_uploader("板書或補充圖片（可選）", type=["png", "jpg", "jpeg", "webp"], key="note_image")
    camera_image = st.camera_input("或使用相機拍攝板書／補充資料")
    selected_note_image = camera_image or note_image
    image_check = st.session_state.get("note_image_check")
    if selected_note_image and st.button("請 AI 檢查圖片是否清楚且為課堂內容"):
        try:
            image_check = gemini_client.inspect_note_image(selected_note_image.getvalue(), selected_note_image.type)
            st.session_state.note_image_check = image_check
        except Exception as exc:
            st.error(f"圖片檢查失敗。原因：{exc}")
    if image_check and selected_note_image:
        if image_check.get("is_blurry") or not image_check.get("is_class_content"):
            st.warning(f"圖片檢查提醒：{image_check.get('reason', '圖片可能不適合當作課堂筆記。')}" )
            confirm_image = st.checkbox("我確認仍要儲存這張圖片", key="confirm_note_image")
        else:
            st.success("圖片清楚，且看起來是板書、投影片或課堂補充內容。")
            confirm_image = True
    else:
        confirm_image = not selected_note_image
    if st.button("儲存筆記"):
        if not title.strip() and not selected_note_image:
            st.warning("請填寫標題，或至少上傳一張圖片。")
        elif selected_note_image and not image_check:
            st.warning("請先按「請 AI 檢查圖片」；確認圖片後才能儲存。")
        elif selected_note_image and not confirm_image:
            st.warning("請確認是否仍要儲存這張圖片。")
        else:
            with neon_storage.connection() as db:
                db.execute("INSERT INTO learning_notes (user_key, course_name, title, content, note_date, chapter, image_bytes, image_mime) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                           (user_key, None if course_name.startswith("（") else course_name, title.strip() or "板書筆記",
                            content.strip(), note_date, chapter.strip(), selected_note_image.getvalue() if selected_note_image else None,
                            selected_note_image.type if selected_note_image else None))
            st.session_state.pop("note_image_check", None)
            st.success("筆記已儲存。")
    with neon_storage.connection() as db:
        notes = db.execute("SELECT id, title, course_name, content, note_date, chapter, image_bytes, image_mime, reviewed, updated_at FROM learning_notes WHERE user_key=%s ORDER BY COALESCE(note_date, updated_at::date) DESC, updated_at DESC", (user_key,)).fetchall()
    st.divider()
    st.subheader("我的筆記庫")
    total_words = sum(len(str(note[3]).replace(" ", "")) for note in notes)
    stat_a, stat_b, stat_c = st.columns(3)
    stat_a.metric("筆記總數", len(notes))
    stat_b.metric("累積字數", total_words)
    stat_c.metric("最近更新", notes[0][9].strftime("%m/%d") if notes else "尚無")

    note_courses = sorted({note[2] for note in notes if note[2]})
    filter_a, filter_b = st.columns([2, 1])
    with filter_a:
        note_query = st.text_input("搜尋筆記", placeholder="輸入標題或內容關鍵字…")
    with filter_b:
        note_filter = st.selectbox("課程篩選", ["全部課程"] + note_courses)
    review_filter = st.selectbox("複習狀態", ["全部", "尚未複習", "已複習"])

    visible_notes = []
    for note in notes:
        note_id, note_title, note_course, note_content, saved_date, saved_chapter, image_bytes, image_mime, reviewed, updated = note
        haystack = f"{note_title} {note_course or ''} {note_content}".casefold()
        if note_query.strip().casefold() not in haystack:
            continue
        if note_filter != "全部課程" and note_course != note_filter:
            continue
        if review_filter == "尚未複習" and reviewed:
            continue
        if review_filter == "已複習" and not reviewed:
            continue
        visible_notes.append(note)

    st.caption(f"顯示 {len(visible_notes)} / {len(notes)} 筆｜點擊標題查看完整內容")
    for note_id, note_title, note_course, note_content, saved_date, saved_chapter, image_bytes, image_mime, reviewed, updated in visible_notes:
        label = f"{'✅' if reviewed else '○'} {note_title}　｜　{note_course or '未指定課程'}　｜　{saved_date or updated:%Y-%m-%d}"
        preview = " ".join(str(note_content).split())[:100]
        with st.expander(label, expanded=False):
            if saved_chapter:
                st.caption(f"章節：{saved_chapter}")
            st.caption(preview + ("…" if len(str(note_content)) > 100 else ""))
            if note_content:
                st.write(note_content)
            if image_bytes and image_mime:
                st.image(image_bytes, caption="板書／補充資料")
            action_a, action_b = st.columns(2)
            with action_a:
                if st.button("取消複習標記" if reviewed else "標記為已複習", key=f"review-{note_id}"):
                    with neon_storage.connection() as db:
                        db.execute("UPDATE learning_notes SET reviewed=%s, updated_at=now() WHERE id=%s AND user_key=%s", (not reviewed, note_id, user_key))
                    st.rerun()
            with action_b:
                if st.button("刪除這則筆記", key=f"delete-{note_id}"):
                    with neon_storage.connection() as db:
                        db.execute("DELETE FROM learning_notes WHERE id=%s AND user_key=%s", (note_id, user_key))
                    st.rerun()
