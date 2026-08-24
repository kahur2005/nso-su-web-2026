"""
One-shot export: Student / submissions / quiz quest / guidebook quiz -> xlsx.
Excludes admins. Does not export passwords.
Includes an admin Dashboard tab with KPIs and charts.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from dotenv import load_dotenv
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.dataframe import dataframe_to_rows
from openpyxl.worksheet.worksheet import Worksheet

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
OUT_PATH = ROOT / "exports" / "nso-student-quest-export.xlsx"
APP_TZ = ZoneInfo("Asia/Jakarta")

CHAPTER_TITLES = {
    "talking": "How to Talk to People in SU",
    "dos-donts": "Do's and Don'ts as an SU Student",
    "cv-interview": "CV & Interview",
    "ai-apps": "AI & Apps",
    "lms-portal": "LMS / Student Portal",
    "services": "Academic & Non-Academic Services",
    "freshman": "Freshman Tips",
    "transportation": "Transportation",
}

# Submission quest title -> sheet name (order preserved in workbook).
SUBMISSION_SHEETS: list[tuple[str, str]] = [
    ("SWOT Analysis", "SWOT Analysis"),
    ("Dream Roadmap", "Dream Roadmap"),
    ("Bingo!", "Bingo"),
    ("Complete the Scavenger Hunt!", "Scavenger Hunt"),
]

HEADER_FONT = Font(name="Arial", bold=True, color="FFFFFF", size=11)
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
CELL_FONT = Font(name="Arial", size=10)
WRAP = Alignment(wrap_text=True, vertical="top")
NOTE_FONT = Font(name="Arial", size=10, italic=True)
TITLE_FONT = Font(name="Arial", bold=True, size=18, color="1F4E79")
KPI_LABEL_FONT = Font(name="Arial", size=9, color="555555")
KPI_VALUE_FONT = Font(name="Arial", bold=True, size=16, color="1F4E79")
SECTION_FONT = Font(name="Arial", bold=True, size=12, color="1F4E79")
THIN = Border(
    left=Side(style="thin", color="D0D7DE"),
    right=Side(style="thin", color="D0D7DE"),
    top=Side(style="thin", color="D0D7DE"),
    bottom=Side(style="thin", color="D0D7DE"),
)
KPI_FILL = PatternFill("solid", fgColor="E8F1FA")
WARN_FILL = PatternFill("solid", fgColor="FFF4E5")
OK_FILL = PatternFill("solid", fgColor="E7F6EC")

STATUS_ORDER = ("approved", "rejected", "awaiting_approval")
POINT_BUCKETS = [
    ("0-49", 0, 49),
    ("50-99", 50, 99),
    ("100-149", 100, 149),
    ("150-199", 150, 199),
    ("200+", 200, 10**9),
]


def fail(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(1)


def fetch_all(table: str, select: str = "*", filters: dict[str, str] | None = None) -> list[dict]:
    if not SUPABASE_URL or not SERVICE_KEY:
        fail("Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY in .env")

    headers = {
        "apikey": SERVICE_KEY,
        "Authorization": f"Bearer {SERVICE_KEY}",
        "Prefer": "count=exact",
    }
    page_size = 1000
    offset = 0
    rows: list[dict] = []

    while True:
        params = [f"select={quote(select, safe=',():.*')}", f"limit={page_size}", f"offset={offset}"]
        if filters:
            for k, v in filters.items():
                params.append(f"{k}={v}")
        url = f"{SUPABASE_URL}/rest/v1/{table}?{'&'.join(params)}"
        res = requests.get(url, headers=headers, timeout=120)
        if res.status_code >= 400:
            fail(f"Fetch {table} failed ({res.status_code}): {res.text[:500]}")
        batch = res.json()
        if not isinstance(batch, list):
            fail(f"Unexpected response for {table}: {batch}")
        rows.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size

    return rows


def relation_one(value):
    if value is None:
        return None
    if isinstance(value, list):
        return value[0] if value else None
    return value


def style_sheet(ws, df: pd.DataFrame) -> None:
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center")
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=ws.max_column):
        for cell in row:
            cell.font = CELL_FONT
            cell.alignment = WRAP
    for idx, col in enumerate(df.columns, start=1):
        series = df[col].astype(str) if not df.empty else pd.Series([col])
        max_len = max([len(str(col))] + [len(str(v)) for v in series.head(200).tolist()])
        ws.column_dimensions[get_column_letter(idx)].width = min(max(12, max_len + 2), 48)


def write_df(wb: Workbook, title: str, df: pd.DataFrame) -> None:
    ws = wb.create_sheet(title)
    if df.empty:
        df = pd.DataFrame(columns=df.columns if len(df.columns) else ["(no rows)"])
    for r in dataframe_to_rows(df, index=False, header=True):
        ws.append(r)
    style_sheet(ws, df)


def _safe_pct(num: float, den: float) -> float:
    if not den:
        return 0.0
    return round(100.0 * num / den, 1)


def latest_submission_per_student(df: pd.DataFrame) -> pd.DataFrame:
    """One row per student: latest submission (by createdAt / reviewedAt / id)."""
    if df.empty:
        return df
    work = df.copy()
    work = (
        work.sort_values(
            ["createdAt", "reviewedAt", "submissionId", "fileSortOrder"],
            ascending=[True, True, True, True],
            kind="stable",
        )
        .groupby("submissionId", as_index=False)
        .tail(1)
    )
    work = work.sort_values(
        ["createdAt", "reviewedAt", "submissionId"],
        ascending=[True, True, True],
        kind="stable",
    )
    return work.groupby("nsoId", as_index=False).tail(1)


def write_block(
    ws: Worksheet,
    start_row: int,
    start_col: int,
    headers: list[str],
    rows: list[list],
) -> tuple[int, int, int]:
    """Write a small table; returns (header_row, first_data_row, last_data_row)."""
    for i, h in enumerate(headers):
        cell = ws.cell(start_row, start_col + i, h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
    for r_i, row in enumerate(rows):
        for c_i, val in enumerate(row):
            cell = ws.cell(start_row + 1 + r_i, start_col + c_i, val)
            cell.font = CELL_FONT
    last = start_row + len(rows)
    return start_row, start_row + 1, last


def add_clustered_or_stacked_bar(
    dash: Worksheet,
    data_ws: Worksheet,
    *,
    title: str,
    anchor: str,
    header_row: int,
    first_row: int,
    last_row: int,
    cat_col: int,
    data_min_col: int,
    data_max_col: int,
    stacked: bool = False,
    width: float = 14,
    height: float = 9,
    y_title: str | None = None,
) -> None:
    chart = BarChart()
    chart.type = "col"
    chart.grouping = "stacked" if stacked else "clustered"
    chart.overlap = 100 if stacked else 0
    chart.title = title
    chart.y_axis.title = y_title
    chart.style = 10
    if chart.legend is not None:
        chart.legend.position = "b"
    data = Reference(
        data_ws,
        min_col=data_min_col,
        min_row=header_row,
        max_col=data_max_col,
        max_row=last_row,
    )
    cats = Reference(data_ws, min_col=cat_col, min_row=first_row, max_row=last_row)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(cats)
    chart.shape = 4
    chart.width = width
    chart.height = height
    dash.add_chart(chart, anchor)


def put_kpi(
    ws: Worksheet,
    cell_ref: str,
    label: str,
    value,
    fill: PatternFill = KPI_FILL,
) -> None:
    cell = ws[cell_ref]
    col = cell.column
    row = cell.row
    ws.merge_cells(start_row=row, start_column=col, end_row=row + 1, end_column=col + 1)
    top = ws.cell(row, col, value)
    top.font = KPI_VALUE_FONT
    top.fill = fill
    top.alignment = Alignment(horizontal="center", vertical="center")
    top.border = THIN
    for r in range(row, row + 2):
        for c in range(col, col + 2):
            ws.cell(r, c).fill = fill
            ws.cell(r, c).border = THIN
    label_cell = ws.cell(row + 2, col, label)
    ws.merge_cells(start_row=row + 2, start_column=col, end_row=row + 2, end_column=col + 1)
    label_cell.font = KPI_LABEL_FONT
    label_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def build_dashboard(
    wb: Workbook,
    *,
    students_df: pd.DataFrame,
    progress_df: pd.DataFrame,
    submission_splits: list[tuple[str, pd.DataFrame]],
    quest_quiz_df: pd.DataFrame,
    guidebook_df: pd.DataFrame,
) -> None:
    data_ws = wb.create_sheet("DashboardData")
    dash = wb.create_sheet("Dashboard", 0)

    n_students = len(students_df)
    points = (
        pd.to_numeric(students_df.get("points"), errors="coerce").fillna(0)
        if n_students
        else pd.Series(dtype=float)
    )
    avg_points = round(float(points.mean()), 1) if n_students else 0.0
    median_points = round(float(points.median()), 1) if n_students else 0.0

    sub_status_rows: list[list] = []
    completion_kpis: list[tuple[str, float]] = []
    backlog = 0
    for sheet_name, part in submission_splits:
        if sheet_name == "Other Submissions":
            continue
        latest = latest_submission_per_student(part) if not part.empty else part
        counts = {s: 0 for s in STATUS_ORDER}
        if not latest.empty:
            vc = latest["status"].value_counts().to_dict()
            for s in STATUS_ORDER:
                counts[s] = int(vc.get(s, 0))
            backlog += counts["awaiting_approval"]
        approved = counts["approved"]
        completion_kpis.append((sheet_name, _safe_pct(approved, n_students)))
        sub_status_rows.append(
            [sheet_name, counts["approved"], counts["rejected"], counts["awaiting_approval"]]
        )

    progress_rows: list[list] = []
    for qtype in ("qr", "submission", "quiz"):
        subset = (
            progress_df[progress_df["questType"] == qtype]
            if not progress_df.empty
            else progress_df
        )
        completed = int((subset["status"] == "completed").sum()) if not subset.empty else 0
        in_progress = int((subset["status"] == "in_progress").sum()) if not subset.empty else 0
        progress_rows.append([qtype, completed, in_progress])

    hist_rows: list[list] = []
    for label, lo, hi in POINT_BUCKETS:
        count = int(((points >= lo) & (points <= hi)).sum()) if n_students else 0
        hist_rows.append([label, count])

    group_rows: list[list] = []
    if n_students:
        g = students_df["groupName"].fillna("Unassigned").astype(str)
        for name, count in g.value_counts().sort_index().items():
            group_rows.append([name, int(count)])
    else:
        group_rows.append(["Unassigned", 0])

    gb_rows: list[list] = []
    claimed_total = 0
    attempts_total = len(guidebook_df)
    if not guidebook_df.empty:
        for chapter_id, grp in guidebook_df.groupby("chapterId"):
            attempts = len(grp)
            claimed = int(grp["claimedAt"].notna().sum())
            claimed_total += claimed
            title = CHAPTER_TITLES.get(str(chapter_id), str(chapter_id))
            gb_rows.append([title, attempts, claimed])
        gb_rows.sort(key=lambda r: r[0])
    else:
        gb_rows.append(["(none)", 0, 0])

    quiz_rows: list[list] = []
    correct_total = 0
    answers_total = len(quest_quiz_df)
    if not quest_quiz_df.empty:
        for title, grp in quest_quiz_df.groupby("questTitle"):
            total = len(grp)
            correct = int(grp["answerIsCorrect"].fillna(False).astype(bool).sum())
            correct_total += correct
            quiz_rows.append(
                [str(title or "(untitled)"), total, correct, _safe_pct(correct, total)]
            )
        quiz_rows.sort(key=lambda r: r[0])
    else:
        quiz_rows.append(["(none)", 0, 0, 0.0])

    claim_rate = _safe_pct(claimed_total, attempts_total)
    quiz_accuracy = _safe_pct(correct_total, answers_total)

    data_ws["A1"] = "Chart source tables for Dashboard (auto-generated)."
    data_ws["A1"].font = NOTE_FONT

    h1, f1, l1 = write_block(
        data_ws,
        3,
        1,
        ["Quest", "Approved", "Rejected", "Awaiting"],
        sub_status_rows or [["(none)", 0, 0, 0]],
    )
    h2, f2, l2 = write_block(
        data_ws,
        3,
        6,
        ["QuestType", "Completed", "InProgress"],
        progress_rows,
    )
    h3, f3, l3 = write_block(
        data_ws,
        3,
        10,
        ["Bucket", "Students"],
        hist_rows,
    )
    h4, f4, l4 = write_block(
        data_ws,
        12,
        1,
        ["Group", "Students"],
        group_rows,
    )
    h5, f5, l5 = write_block(
        data_ws,
        12,
        4,
        ["Chapter", "Attempts", "Claimed"],
        gb_rows,
    )
    h6, f6, l6 = write_block(
        data_ws,
        12,
        8,
        ["Assessment", "Answers", "Correct", "AccuracyPct"],
        quiz_rows,
    )

    data_ws["A30"] = "KPI snapshot"
    data_ws["A30"].font = SECTION_FONT
    kpi_table = [
        ["Metric", "Value"],
        ["Students", n_students],
        ["AvgPoints", avg_points],
        ["MedianPoints", median_points],
        ["ReviewBacklog", backlog],
        ["GuidebookClaimRatePct", claim_rate],
        ["QuestQuizAccuracyPct", quiz_accuracy],
    ]
    for name, pct in completion_kpis:
        kpi_table.append([f"CompletionPct_{name}", pct])
    for i, row in enumerate(kpi_table):
        for j, val in enumerate(row):
            cell = data_ws.cell(31 + i, 1 + j, val)
            cell.font = HEADER_FONT if i == 0 else CELL_FONT
            if i == 0:
                cell.fill = HEADER_FILL

    for col in range(1, 14):
        data_ws.column_dimensions[get_column_letter(col)].width = 18

    dash.sheet_view.showGridLines = False
    dash["A1"] = "NSO Admin Dashboard"
    dash["A1"].font = TITLE_FONT
    dash.merge_cells("A1:L1")
    stamp = datetime.now(APP_TZ).strftime("%Y-%m-%d %H:%M WIB")
    dash["A2"] = (
        f"Snapshot {stamp} · non-admin students only · re-run export script to refresh"
    )
    dash["A2"].font = NOTE_FONT
    dash.merge_cells("A2:L2")

    put_kpi(dash, "A4", "Students", n_students)
    put_kpi(dash, "C4", "Avg points", avg_points)
    put_kpi(dash, "E4", "Median points", median_points)
    put_kpi(dash, "G4", "Review backlog", backlog, WARN_FILL if backlog else OK_FILL)
    put_kpi(dash, "I4", "Guidebook claim %", f"{claim_rate}%", OK_FILL)
    put_kpi(dash, "K4", "Quest quiz accuracy", f"{quiz_accuracy}%", OK_FILL)

    col_positions = ["A", "C", "E", "G"]
    for i, (name, pct) in enumerate(completion_kpis[:4]):
        fill = OK_FILL if pct >= 50 else WARN_FILL
        put_kpi(dash, f"{col_positions[i]}8", f"{name} approved %", f"{pct}%", fill)

    dash["A12"] = "Charts"
    dash["A12"].font = SECTION_FONT

    add_clustered_or_stacked_bar(
        dash,
        data_ws,
        title="Submission status by quest (unique students, latest)",
        anchor="A13",
        header_row=h1,
        first_row=f1,
        last_row=l1,
        cat_col=1,
        data_min_col=2,
        data_max_col=4,
        stacked=True,
        y_title="Students",
    )
    add_clustered_or_stacked_bar(
        dash,
        data_ws,
        title="Quest progress by type",
        anchor="H13",
        header_row=h2,
        first_row=f2,
        last_row=l2,
        cat_col=6,
        data_min_col=7,
        data_max_col=8,
        stacked=False,
        y_title="Progress rows",
    )
    add_clustered_or_stacked_bar(
        dash,
        data_ws,
        title="Points distribution",
        anchor="A28",
        header_row=h3,
        first_row=f3,
        last_row=l3,
        cat_col=10,
        data_min_col=11,
        data_max_col=11,
        stacked=False,
        y_title="Students",
    )
    add_clustered_or_stacked_bar(
        dash,
        data_ws,
        title="Students per house / group",
        anchor="H28",
        header_row=h4,
        first_row=f4,
        last_row=l4,
        cat_col=1,
        data_min_col=2,
        data_max_col=2,
        stacked=False,
        y_title="Students",
        width=15,
        height=10,
    )
    add_clustered_or_stacked_bar(
        dash,
        data_ws,
        title="Guidebook chapter: attempts vs claimed",
        anchor="A43",
        header_row=h5,
        first_row=f5,
        last_row=l5,
        cat_col=4,
        data_min_col=5,
        data_max_col=6,
        stacked=False,
        y_title="Attempts",
        width=16,
    )
    add_clustered_or_stacked_bar(
        dash,
        data_ws,
        title="Quest quiz answers by assessment",
        anchor="H43",
        header_row=h6,
        first_row=f6,
        last_row=l6,
        cat_col=8,
        data_min_col=9,
        data_max_col=10,
        stacked=False,
        y_title="Answers",
        width=16,
    )

    dash["A58"] = (
        "How to read: Submission charts use each student's latest submission only. "
        "Completion % = approved students / all students. "
        "Quest progress counts QuestProgress rows (a student can appear on multiple quests). "
        "Source tables live on DashboardData (hidden)."
    )
    dash["A58"].font = NOTE_FONT
    dash.merge_cells("A58:L59")
    dash["A58"].alignment = Alignment(wrap_text=True, vertical="top")

    for col in range(1, 13):
        dash.column_dimensions[get_column_letter(col)].width = 12
    for r in range(4, 11):
        dash.row_dimensions[r].height = 18
    dash.row_dimensions[4].height = 22
    dash.row_dimensions[5].height = 22

    data_ws.sheet_state = "hidden"


def main() -> None:
    print("Fetching Students...")
    students_raw = fetch_all(
        "Student",
        "id,studentId,name,email,gender,faculty,major,year,hobby,instagram,medicalNote,pastAchievements,points,level,xp,funFactsCollected,groupId,role,isAdmin,createdAt,group:Group(name)",
    )
    students = [s for s in students_raw if not s.get("isAdmin")]
    student_ids = {s["id"] for s in students}
    student_by_id = {s["id"]: s for s in students}

    print(f"  non-admin students: {len(students)} / {len(students_raw)}")

    students_df = pd.DataFrame(
        [
            {
                "studentDbId": s["id"],
                "nsoId": s.get("studentId"),
                "name": s.get("name"),
                "email": s.get("email"),
                "gender": s.get("gender"),
                "faculty": s.get("faculty"),
                "major": s.get("major"),
                "year": s.get("year"),
                "hobby": s.get("hobby"),
                "instagram": s.get("instagram"),
                "medicalNote": s.get("medicalNote"),
                "pastAchievements": s.get("pastAchievements"),
                "points": s.get("points"),
                "level": s.get("level"),
                "xp": s.get("xp"),
                "funFactsCollected": s.get("funFactsCollected"),
                "role": s.get("role"),
                "groupName": (relation_one(s.get("group")) or {}).get("name")
                if s.get("group") is not None
                else None,
                "groupId": s.get("groupId"),
                "createdAt": s.get("createdAt"),
            }
            for s in students
        ]
    )

    print("Fetching Quests...")
    quests = fetch_all(
        "Quest",
        "id,title,description,type,points,isActive,isDeleted,availableFrom,availableUntil,achievementId",
    )
    quest_by_id = {q["id"]: q for q in quests}

    print("Fetching QuestProgress...")
    progress_raw = fetch_all(
        "QuestProgress",
        "studentId,questId,status,completedAt",
    )
    progress = [p for p in progress_raw if p.get("studentId") in student_ids]
    progress_df = pd.DataFrame(
        [
            {
                "nsoId": student_by_id[p["studentId"]].get("studentId"),
                "studentName": student_by_id[p["studentId"]].get("name"),
                "email": student_by_id[p["studentId"]].get("email"),
                "questTitle": (quest_by_id.get(p["questId"]) or {}).get("title"),
                "questType": (quest_by_id.get(p["questId"]) or {}).get("type"),
                "questPoints": (quest_by_id.get(p["questId"]) or {}).get("points"),
                "status": p.get("status"),
                "completedAt": p.get("completedAt"),
                "studentDbId": p.get("studentId"),
                "questId": p.get("questId"),
            }
            for p in progress
        ]
    )

    print("Fetching QuestSubmission + files...")
    submissions_raw = fetch_all(
        "QuestSubmission",
        "id,studentId,questId,status,createdAt,reviewedAt,reviewedBy,files:QuestSubmissionFile(fileUrl,fileName,mimeType,sortOrder)",
    )
    submissions = [s for s in submissions_raw if s.get("studentId") in student_ids]
    sub_rows = []
    for s in submissions:
        st = student_by_id.get(s["studentId"], {})
        q = quest_by_id.get(s["questId"], {})
        files = s.get("files") or []
        if isinstance(files, dict):
            files = [files]
        files = sorted(files, key=lambda f: f.get("sortOrder") or 0)
        if not files:
            sub_rows.append(
                {
                    "submissionId": s.get("id"),
                    "nsoId": st.get("studentId"),
                    "studentName": st.get("name"),
                    "email": st.get("email"),
                    "questTitle": q.get("title"),
                    "questType": q.get("type"),
                    "questPoints": q.get("points"),
                    "status": s.get("status"),
                    "createdAt": s.get("createdAt"),
                    "reviewedAt": s.get("reviewedAt"),
                    "reviewedBy": s.get("reviewedBy"),
                    "fileName": None,
                    "fileUrl": None,
                    "mimeType": None,
                    "fileSortOrder": None,
                    "studentDbId": s.get("studentId"),
                    "questId": s.get("questId"),
                }
            )
        else:
            for f in files:
                sub_rows.append(
                    {
                        "submissionId": s.get("id"),
                        "nsoId": st.get("studentId"),
                        "studentName": st.get("name"),
                        "email": st.get("email"),
                        "questTitle": q.get("title"),
                        "questType": q.get("type"),
                        "questPoints": q.get("points"),
                        "status": s.get("status"),
                        "createdAt": s.get("createdAt"),
                        "reviewedAt": s.get("reviewedAt"),
                        "reviewedBy": s.get("reviewedBy"),
                        "fileName": f.get("fileName"),
                        "fileUrl": f.get("fileUrl"),
                        "mimeType": f.get("mimeType"),
                        "fileSortOrder": f.get("sortOrder"),
                        "studentDbId": s.get("studentId"),
                        "questId": s.get("questId"),
                    }
                )
    submissions_df = pd.DataFrame(sub_rows)

    print("Fetching quest-type quiz answers...")
    questions = fetch_all(
        "QuestQuestion",
        "id,questId,prompt,points,sortOrder",
    )
    question_by_id = {q["id"]: q for q in questions}
    options = fetch_all(
        "QuestQuestionOption",
        "id,questionId,label,isCorrect,sortOrder",
    )
    option_by_id = {o["id"]: o for o in options}
    answers_raw = fetch_all(
        "QuestAnswer",
        "studentId,questionId,optionId,isCorrect,awardedPoints,answeredAt",
    )
    answers = [a for a in answers_raw if a.get("studentId") in student_ids]
    quiz_rows = []
    for a in answers:
        st = student_by_id.get(a["studentId"], {})
        qq = question_by_id.get(a["questionId"], {})
        quest = quest_by_id.get(qq.get("questId"), {}) if qq else {}
        # Only keep answers tied to quiz-type quests when type is known
        if quest and quest.get("type") and quest.get("type") != "quiz":
            continue
        opt = option_by_id.get(a.get("optionId"), {})
        quiz_rows.append(
            {
                "nsoId": st.get("studentId"),
                "studentName": st.get("name"),
                "email": st.get("email"),
                "questTitle": quest.get("title"),
                "questPoints": quest.get("points"),
                "questionSortOrder": qq.get("sortOrder"),
                "questionPrompt": qq.get("prompt"),
                "questionPoints": qq.get("points"),
                "selectedOption": opt.get("label"),
                "optionIsCorrectKey": opt.get("isCorrect"),
                "answerIsCorrect": a.get("isCorrect"),
                "awardedPoints": a.get("awardedPoints"),
                "answeredAt": a.get("answeredAt"),
                "studentDbId": a.get("studentId"),
                "questId": qq.get("questId"),
                "questionId": a.get("questionId"),
                "optionId": a.get("optionId"),
            }
        )
    quest_quiz_df = pd.DataFrame(quiz_rows)

    print("Fetching GuidebookQuizAttempt...")
    gb_raw = fetch_all(
        "GuidebookQuizAttempt",
        "id,studentId,chapterId,isCorrect,pointsAwarded,submittedAt,claimedAt",
    )
    gb = [g for g in gb_raw if g.get("studentId") in student_ids]
    guidebook_df = pd.DataFrame(
        [
            {
                "nsoId": student_by_id[g["studentId"]].get("studentId"),
                "studentName": student_by_id[g["studentId"]].get("name"),
                "email": student_by_id[g["studentId"]].get("email"),
                "chapterId": g.get("chapterId"),
                "chapterTitle": CHAPTER_TITLES.get(g.get("chapterId") or "", g.get("chapterId")),
                "isCorrect": g.get("isCorrect"),
                "pointsAwarded": g.get("pointsAwarded"),
                "submittedAt": g.get("submittedAt"),
                "claimedAt": g.get("claimedAt"),
                "studentDbId": g.get("studentId"),
                "attemptId": g.get("id"),
            }
            for g in gb
        ]
    )

    # Sort for readability
    if not students_df.empty:
        students_df = students_df.sort_values(["name", "nsoId"], kind="stable")
    if not progress_df.empty:
        progress_df = progress_df.sort_values(["studentName", "questTitle"], kind="stable")
    if not submissions_df.empty:
        submissions_df = submissions_df.sort_values(
            ["createdAt", "submissionId", "fileSortOrder"], ascending=[False, True, True], kind="stable"
        )
    if not quest_quiz_df.empty:
        quest_quiz_df = quest_quiz_df.sort_values(
            ["studentName", "questTitle", "questionSortOrder"], kind="stable"
        )
    if not guidebook_df.empty:
        guidebook_df = guidebook_df.sort_values(["studentName", "chapterId"], kind="stable")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    # Notes sheet
    notes = wb.active
    notes.title = "Notes"
    notes["A1"] = "NSO export — Students, quest submissions, quiz quests, guidebook quizzes"
    notes["A1"].font = Font(name="Arial", bold=True, size=12)
    notes["A3"] = "Assumptions / filters (from export request):"
    notes["A3"].font = Font(name="Arial", bold=True, size=10)
    submission_splits: list[tuple[str, pd.DataFrame]] = []
    remaining = (
        submissions_df.copy()
        if isinstance(submissions_df, pd.DataFrame)
        else pd.DataFrame()
    )
    for quest_title, sheet_name in SUBMISSION_SHEETS:
        if remaining.empty or "questTitle" not in remaining.columns:
            part = remaining.iloc[0:0].copy()
        else:
            mask = remaining["questTitle"] == quest_title
            part = remaining.loc[mask].copy()
            remaining = remaining.loc[~mask].copy()
        submission_splits.append((sheet_name, part))
    if not remaining.empty:
        submission_splits.append(("Other Submissions", remaining))

    split_counts = ", ".join(f"{name}: {len(df)}" for name, df in submission_splits)
    lines = [
        "1. Admins excluded (Student.isAdmin = true).",
        "2. Passwords are NOT exported.",
        "3. Open the Dashboard tab first for KPIs + charts (source tables on hidden DashboardData).",
        "4. Submission quests are split into separate tabs (one row per file; fileUrl included): "
        "SWOT Analysis, Dream Roadmap, Bingo, Scavenger Hunt.",
        "5. QuestQuizAnswers = answers for Quest.type = 'quiz' (per question).",
        "6. GuidebookQuiz = GuidebookQuizAttempt rows (chapter quizzes).",
        "7. QuestProgress = per-student status for all quest types.",
        f"8. Snapshot generated by scripts/export-student-quest-data.py from live Supabase.",
        f"9. Counts — Students: {len(students_df)}; Progress: {len(progress_df)}; "
        f"Submission files: {len(submissions_df)} ({split_counts}); "
        f"Quest quiz answers: {len(quest_quiz_df)}; Guidebook attempts: {len(guidebook_df)}.",
    ]
    for i, line in enumerate(lines, start=4):
        notes[f"A{i}"] = line
        notes[f"A{i}"].font = NOTE_FONT
    notes.column_dimensions["A"].width = 110

    write_df(wb, "Students", students_df)
    write_df(wb, "QuestProgress", progress_df)
    for sheet_name, part in submission_splits:
        write_df(wb, sheet_name, part)
    write_df(wb, "QuestQuizAnswers", quest_quiz_df)
    write_df(wb, "GuidebookQuiz", guidebook_df)

    build_dashboard(
        wb,
        students_df=students_df,
        progress_df=progress_df,
        submission_splits=submission_splits,
        quest_quiz_df=quest_quiz_df,
        guidebook_df=guidebook_df,
    )

    try:
        wb.save(OUT_PATH)
        print(f"Wrote {OUT_PATH}")
    except PermissionError:
        alt = OUT_PATH.with_name(OUT_PATH.stem + "-split.xlsx")
        wb.save(alt)
        print(f"Original file locked; wrote {alt}")
        print("Close Excel and re-run to overwrite the main export file.")


if __name__ == "__main__":
    main()
