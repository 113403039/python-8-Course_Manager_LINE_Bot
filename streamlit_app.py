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
<div class="hero"><h1>📚 課程管家學習平台</h1><p>把課程、成績、考試與學習筆記集中在一個地方。｜課表管理已啟用</p></div>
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

tab_dashboard, tab_warning, tab_pdf, tab_notes, tab_timetable = st.tabs(["我的學習總覽", "期中預警", "匯入 PDF 課綱", "學習筆記", "課表管理（新）"])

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
                upcoming_exams.append((exam_date, course_name, exam.get("name") or exam.get("title", "考試")))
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
                st.write("考試：", "、".join(f"{e.get('date')} {e.get('name') or e.get('title', '')}" for e in exams))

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

    st.subheader("期中考試日期與提醒")
    st.caption("可在這裡新增、刪除各科考試，並設定提醒；資料會同步回 LINE Bot 使用的 Neon。")
    if courses:
        exam_course = st.selectbox("課程", list(courses), key="warning_exam_course")
        exam_title = st.text_input("考試名稱", placeholder="例如：期中考", key="warning_exam_title")
        exam_date = st.date_input("考試日期", value=date.today(), key="warning_exam_date")
        exam_time = st.time_input("考試時間（可選）", value=datetime.strptime("09:00", "%H:%M").time(), key="warning_exam_time")
        exam_offsets = st.multiselect("提前提醒（天）", [1, 2, 3, 4, 5, 6, 7], default=[1, 3], key="warning_exam_offsets")
        exam_remind_time = st.time_input("提醒時間", value=datetime.strptime("20:00", "%H:%M").time(), key="warning_exam_remind_time")
        if st.button("新增考試與提醒", key="add-warning-exam"):
            if not exam_title.strip():
                st.warning("請輸入考試名稱。")
            else:
                data = neon_storage.load(user_key) or {"courses": {}}
                course = data.setdefault("courses", {}).setdefault(exam_course, {"grading": {}, "grades": [], "events": []})
                events = course.setdefault("events", [])
                events[:] = [e for e in events if not (e.get("date") == exam_date.isoformat() and (e.get("name") or e.get("title")) == exam_title.strip())]
                events.append({"date": exam_date.isoformat(), "name": exam_title.strip(), "time": exam_time.strftime("%H:%M"),
                               "reminder": {"days": exam_offsets, "time": exam_remind_time.strftime("%H:%M")}})
                neon_storage.save(user_key, data)
                st.success("考試與提醒已儲存；之後也可從 LINE 查詢或修改。")
                st.rerun()
        for course_name, course in courses.items():
            for event_index, event in enumerate(course.get("events", [])):
                cols = st.columns([3, 2, 1])
                cols[0].write(f"**{course_name}｜{event.get('name') or event.get('title', '考試')}**\n\n{event.get('date', '')} {event.get('time', '')}")
                reminder = event.get("reminder") or {}
                cols[1].caption("提醒：" + (", ".join(str(x) + "天前" for x in reminder.get("days", [])) or "未設定"))
                if cols[2].button("刪除", key=f"delete-exam-{course_name}-{event_index}"):
                    data = neon_storage.load(user_key) or {"courses": {}}
                    data["courses"].get(course_name, {}).setdefault("events", []).pop(event_index)
                    neon_storage.save(user_key, data)
                    st.rerun()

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
                    data["timetable"] = [
                        row for row in data.get("timetable", [])
                        if str(row.get("name", "")).strip() != impossible_course
                    ]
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
        st.write(f"**辨識到的課程：** {preview.get('course_name', '未命名')}　｜　**配分合計：** {preview.get('grading_total', 0):g}%")
        if preview.get("grading_warning"):
            st.warning(preview["grading_warning"] + " 可先確認下表，再回 LINE 修正配分。")
        grading_rows = [{"評分項目": name, "配分 (%)": weight} for name, weight in preview.get("grading", {}).items()]
        edited_grading_rows = st.data_editor(
            grading_rows, use_container_width=True, hide_index=True,
            disabled=["評分項目"], num_rows="dynamic",
            column_config={"配分 (%)": st.column_config.NumberColumn("配分 (%)", min_value=0, max_value=100, step=1)},
            key="editable-syllabus-grading",
        )
        edited_grading = {str(row.get("評分項目", "")).strip(): float(row.get("配分 (%)", 0) or 0)
                          for row in edited_grading_rows if str(row.get("評分項目", "")).strip()}
        edited_total = sum(edited_grading.values())
        st.caption(f"目前編輯後配分合計：{edited_total:g}%")
        confirm_nonstandard_total = True
        if edited_total != 100:
            st.warning("配分合計不是 100%；你仍可直接匯入，之後可在學習總覽或 LINE 再調整。")
            confirm_nonstandard_total = st.checkbox("我確認要以目前配分匯入", key="confirm-nonstandard-grading")
        if preview.get("exams"):
            st.dataframe(preview["exams"], use_container_width=True, hide_index=True)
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
            if edited_total != 100 and not confirm_nonstandard_total:
                st.error("請先勾選確認，才能匯入非 100% 的配分。")
                st.stop()
            data = neon_storage.load(user_key) or {"courses": {}}
            course = data.setdefault("courses", {}).setdefault(
                import_course_name, {"grading": {}, "grades": {}, "events": []}
            )
            course["grading"] = {name: int(weight) if weight.is_integer() else weight for name, weight in edited_grading.items()}
            course.setdefault("grades", {})
            course.setdefault("events", [])
            for exam in preview.get("exams", []):
                if not any(e.get("date") == exam["date"] and (e.get("name") or e.get("title")) == exam["name"] for e in course["events"]):
                    course["events"].append({"date": exam["date"], "name": exam["name"]})
            neon_storage.save(user_key, data)
            st.session_state.pop("pdf_preview", None)
            st.success("已匯入 Neon；課程配分頁面已更新，回到 LINE 即可查詢。")
            st.rerun()

with tab_notes:
    st.subheader("新增學習筆記")
    course_name = st.selectbox("課程", ["（不指定課程）"] + list(courses), key="note_course")
    title = st.text_input("筆記標題")
    note_date = st.date_input("上課日期", value=date.today())
    chapter = st.text_input("章節／簡報頁", placeholder="例如：第三章、投影片 12–18")
    content = st.text_area("筆記內容", height=160)
    note_files = st.file_uploader("板書或補充圖片（一次最多 10 張）", type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True, key="note_images")
    camera_image = st.camera_input("或使用相機補拍一張")
    images = list(note_files or [])
    if camera_image and len(images) < 10:
        images.append(camera_image)
    if len(images) > 10:
        st.error("每則筆記最多只能儲存 10 張圖片，請減少選取數量。")
        images = images[:10]
    image_checks = st.session_state.get("note_image_checks", {})
    if images and st.button("請 AI 檢查全部圖片"):
        try:
            image_checks = {str(i): gemini_client.inspect_note_image(img.getvalue(), img.type) for i, img in enumerate(images)}
            st.session_state.note_image_checks = image_checks
        except Exception as exc:
            st.error(f"圖片檢查失敗。原因：{exc}")
    force_save = True
    for index, img in enumerate(images):
        result = image_checks.get(str(index))
        if result and (result.get("is_blurry") or not result.get("is_class_content")):
            st.warning(f"第 {index + 1} 張：{result.get('reason', '可能不是清楚的課堂內容。')}")
            force_save = force_save and st.checkbox(f"我確認仍要儲存第 {index + 1} 張", key=f"confirm-note-{index}")
        elif result:
            st.success(f"第 {index + 1} 張圖片看起來適合當課堂筆記。")
        elif images:
            force_save = False
    if st.button("儲存筆記"):
        if not title.strip() and not images:
            st.warning("請填寫標題，或至少上傳一張圖片。")
        elif images and len(image_checks) != len(images):
            st.warning("請先按「請 AI 檢查全部圖片」。")
        elif not force_save:
            st.warning("請確認所有被標記的圖片是否仍要儲存。")
        else:
            with neon_storage.connection() as db:
                row = db.execute("INSERT INTO learning_notes (user_key, course_name, title, content, note_date, chapter) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                                 (user_key, None if course_name.startswith("（") else course_name, title.strip() or "板書筆記", content.strip(), note_date, chapter.strip())).fetchone()
                for img in images:
                    db.execute("INSERT INTO learning_note_images (note_id, image_bytes, image_mime) VALUES (%s,%s,%s)", (row[0], img.getvalue(), img.type))
            st.session_state.pop("note_image_checks", None)
            st.success(f"筆記已儲存，包含 {len(images)} 張圖片。")
            st.rerun()
    with neon_storage.connection() as db:
        notes = db.execute("SELECT id, title, course_name, content, note_date, chapter, reviewed, updated_at FROM learning_notes WHERE user_key=%s ORDER BY COALESCE(note_date, updated_at::date) DESC, updated_at DESC", (user_key,)).fetchall()
    st.divider()
    st.subheader("我的筆記庫")
    note_courses = sorted({note[2] for note in notes if note[2]})
    note_query = st.text_input("搜尋筆記", placeholder="輸入標題或內容關鍵字…")
    note_filter = st.selectbox("課程篩選", ["全部課程"] + note_courses)
    for note_id, note_title, note_course, note_content, saved_date, saved_chapter, reviewed, updated in notes:
        if note_query.strip().casefold() not in f"{note_title} {note_course or ''} {note_content}".casefold():
            continue
        if note_filter != "全部課程" and note_course != note_filter:
            continue
        with st.expander(f"{'✅' if reviewed else '○'} {note_title}｜{note_course or '未指定課程'}｜{saved_date or updated:%Y-%m-%d}"):
            if saved_chapter: st.caption(f"章節：{saved_chapter}")
            if note_content: st.write(note_content)
            with neon_storage.connection() as db:
                note_images = db.execute("SELECT id, image_bytes, image_mime, reviewed FROM learning_note_images WHERE note_id=%s ORDER BY id", (note_id,)).fetchall()
            if note_images:
                st.caption(f"共 {len(note_images)} 張圖片；勾選後可標記為已複習")
                choices = []
                for image_id, image_bytes, image_mime, image_reviewed in note_images:
                    st.image(image_bytes, caption=f"{'✅' if image_reviewed else '○'} 圖片 {image_id}", use_container_width=True)
                    choices.append((str(image_id), image_reviewed))
                selected = st.multiselect("選擇要複習的圖片", [item[0] for item in choices], key=f"select-images-{note_id}")
                if st.button("標記選取圖片已複習", key=f"review-images-{note_id}") and selected:
                    with neon_storage.connection() as db:
                        db.execute("UPDATE learning_note_images SET reviewed=true WHERE note_id=%s AND id = ANY(%s)", (note_id, [int(item) for item in selected]))
                    st.rerun()
            a, b = st.columns(2)
            if a.button("標記整則筆記已複習" if not reviewed else "取消整則複習", key=f"review-note-{note_id}"):
                with neon_storage.connection() as db: db.execute("UPDATE learning_notes SET reviewed=%s, updated_at=now() WHERE id=%s AND user_key=%s", (not reviewed, note_id, user_key))
                st.rerun()
            if b.button("刪除這則筆記", key=f"delete-note-{note_id}"):
                with neon_storage.connection() as db: db.execute("DELETE FROM learning_notes WHERE id=%s AND user_key=%s", (note_id, user_key))
                st.rerun()

with tab_timetable:
    st.subheader("課表管理")
    st.caption("上傳一到多張課表截圖，Gemini 會整理課程；確認後可一次建立，之後也能單獨新增或刪除。")
    timetable_files = st.file_uploader("上傳課表圖片（可多選）", type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True, key="timetable_files")
    if timetable_files and st.button("請 Gemini 辨識課表"):
        try:
            st.session_state.timetable_preview = gemini_client.extract_timetable_images([(f.getvalue(), f.type) for f in timetable_files])
        except Exception as exc:
            st.error(f"課表解析失敗。原因：{exc}")
    timetable_preview = st.session_state.get("timetable_preview", {})
    rows = timetable_preview.get("courses", [])
    if rows:
        edited_timetable_rows = st.data_editor(
            rows, use_container_width=True, hide_index=True, num_rows="dynamic",
            disabled=["name"], key="editable-timetable",
            help="可直接點擊 teacher、room、weekday、period 等欄位輸入或修改。",
        )
        chosen = st.multiselect("選擇要建立的課程", sorted({str(row.get("name", "")).strip() for row in edited_timetable_rows if row.get("name")}), default=sorted({str(row.get("name", "")).strip() for row in edited_timetable_rows if row.get("name")}))
        timetable_mode = st.radio(
            "課表匯入方式",
            ["合併到目前課表", "以這次課表取代目前課表"],
            horizontal=True,
            key="timetable-import-mode",
        )
        if st.button("確認建立選取課程"):
            data = neon_storage.load(user_key) or {"courses": {}}
            for name in chosen:
                data.setdefault("courses", {}).setdefault(name, {"grading": {}, "grades": {}, "events": []})
            imported_rows = [dict(row) for row in edited_timetable_rows if str(row.get("name", "")).strip() in chosen]
            if timetable_mode == "以這次課表取代目前課表":
                data["timetable"] = imported_rows
            else:
                current_rows = data.setdefault("timetable", [])
                existing_keys = {
                    (str(row.get("name", "")).strip(), str(row.get("weekday", "")).strip(),
                     str(row.get("period", "")).strip(), str(row.get("room", "")).strip(),
                     str(row.get("teacher", "")).strip())
                    for row in current_rows
                }
                for row in imported_rows:
                    key = (str(row.get("name", "")).strip(), str(row.get("weekday", "")).strip(),
                           str(row.get("period", "")).strip(), str(row.get("room", "")).strip(),
                           str(row.get("teacher", "")).strip())
                    if key not in existing_keys:
                        current_rows.append(row)
                        existing_keys.add(key)
            neon_storage.save(user_key, data)
            st.success("課程已建立，可在總覽編輯配分與成績，也可回 LINE 使用。")
            st.rerun()
    saved_timetable = user_data.get("timetable", [])
    if saved_timetable:
        st.divider()
        st.subheader("已確認的課表")
        st.caption("課表會保留在這裡；若只想新增部分課程，請在上方勾選後再確認。")
        edited_saved_timetable = st.data_editor(
            saved_timetable, use_container_width=True, hide_index=True, num_rows="dynamic",
            disabled=["name"], key="saved-timetable-editor",
        )
        if st.button("儲存課表欄位修改", key="save-timetable-edits"):
            data = neon_storage.load(user_key) or {"courses": {}}
            data["timetable"] = edited_saved_timetable
            # 課表中的課名必須同步存在於課程清單，避免課表留下孤兒資料。
            data["timetable"] = [
                row for row in data["timetable"]
                if str(row.get("name", "")).strip() in data.get("courses", {})
            ]
            neon_storage.save(user_key, data)
            st.success("課表欄位已更新。")
            st.rerun()
    st.subheader("手動新增／刪除課程")
    new_name = st.text_input("新增課程名稱", key="manual-course-name")
    if st.button("新增課程") and new_name.strip():
        data = neon_storage.load(user_key) or {"courses": {}}
        data.setdefault("courses", {}).setdefault(new_name.strip(), {"grading": {}, "grades": {}, "events": []})
        data.setdefault("timetable", []).append({"name": new_name.strip(), "weekday": "", "period": "", "room": "", "teacher": ""})
        neon_storage.save(user_key, data)
        st.rerun()
    if courses:
        delete_name = st.selectbox("選擇要刪除的課程", list(courses), key="delete-course-name")
        confirm_delete = st.checkbox("我確認要刪除此課程及其成績、考試與目標", key="confirm-delete-course")
        if st.button("刪除課程") and confirm_delete:
            data = neon_storage.load(user_key) or {"courses": {}}
            data.get("courses", {}).pop(delete_name, None)
            # 同步刪除已確認課表中的同名列，避免刪除後仍顯示在課表。
            data["timetable"] = [
                row for row in data.get("timetable", [])
                if str(row.get("name", "")).strip() != delete_name
            ]
            neon_storage.save(user_key, data)
            st.success(f"已刪除「{delete_name}」。")
            st.rerun()
