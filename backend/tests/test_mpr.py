"""Monthly Progress Report: input checks, the workbook and the API.

All data here is made up. The repo is public: never use real ERP exports in tests.
Run: python -m unittest discover -s tests
"""
import os
import re
import shutil
import tempfile
import unittest
from datetime import date, datetime
from io import BytesIO

from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import AuthUser, MprReport, PmActivity, PmHindrance, PmProgressEntry, Project
from app.main_api import app
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.modules import MODULE_REPORT_TRANSFORMER
from app.services.project_service import delete_project
from processing.mpr import MPRValidationError, build_mpr, generate_mpr, validate_mpr_inputs
from processing.mpr_sheets import planned_percent

PROJECT = "Test Tower"

RECON_HEADERS = ["Sr", "Project Name", "Sub Project", "Parent WBS Name", "Activity Code",
                 "Activity Name", "Activity Unit", "Total Qty", "Item Group", "Item Desc",
                 "Resource Unit", "Est Qty", "Est Rate", "Est Amt", "Theoritical Qty", "Actual Qty",
                 "Difference Qty", "Theoritical Amt", "Actual Amt", "Difference Amt"]
REQ_HEADERS = ["Sr", "Activity Code", "Activity Name", "Resource Type", "Resource Group",
               "Resource Name", "Units", "Qty", "Rate", "Amount", "Percent", "Per SqFt Amt"]
STOCK_HEADERS = ["Sr", "Project Name", "Item Group", "Item Desc", "Item Code", "Unit",
                 "Opening Stock Qty (A)", "Opening Stock Value", "Stock Received Qty (B)",
                 "Stock Received Value", "Total Stock Qty (C=A B)", "Stock Issue Qty (D)",
                 "Project Transfer Qty (E)", "Goods Return Qty (F)", "Total Issued Qty (G=D E F)",
                 "Total Issued Value", "Closing Stock Qty (CG)", "Closing Stock Value"]
SRN_HEADERS = ["Sr", "SRN Date", "SRN No.", "Name of Company", "Project Name", "Sub Project",
               "Contractor Name", "Work Order No.", "Activity Code", "Group", "Particulars", "Unit",
               "Work Order Qty.", "SRN Qty", "Rate", "SRN Amount", "Created on"]

# (WBS, code, activity, unit, total qty, resource type, item group, item, item unit,
#  est qty, est rate, theoretical qty, actual qty)
ROWS = [
    ("BRICK MASONRY", "TT-Test Tower-ALL-BM9", "Brick Masonry 9in", "sqft", 1000, "Service",
     "Labour-Civil-Masonry Work", "Masonry Labour 9in", "sqft", 1000, 20, 400, 390),
    ("BRICK MASONRY", "TT-Test Tower-ALL-BM9", "Brick Masonry 9in", "sqft", 1000, "Material",
     "Civil Raw Material-Bricks", "Red Bricks", "nos", 11000, 8, 4400, 4500),
    ("BRICK MASONRY", "TT-Test Tower-ALL-BM9", "Brick Masonry 9in", "sqft", 1000, "Material",
     "Civil Raw Material-Cement", "Cement Bags", "bags", 120, 380, 48, 50),
    ("INTERNAL PLASTER", "TT-Test Tower-ALL-IP", "Plaster Internal", "sqft", 5000, "Service",
     "Labour-Civil-Plaster Work", "Plaster Labour", "sqft", 5000, 15, 2500, 2500),
    ("INTERNAL PLASTER", "TT-Test Tower-ALL-IP", "Plaster Internal", "sqft", 5000, "Material",
     "Civil Raw Material-Cement", "Cement Bags", "bags", 200, 380, 100, 95),
]
STOCK = [("Civil Raw Material-Bricks", "Red Bricks", "nos", 5000, 4500, 0, 500),
         ("Civil Raw Material-Cement", "Cement Bags", "bags", 160, 145, 5, 10)]
# (date, contractor, group, particulars, unit, qty, rate)
SRN = [(datetime(2026, 4, 28), "Alpha Builders", "Labour-Civil-Masonry Work", "Masonry Labour 9in", "sqft", 200, 20),
       (datetime(2026, 5, 20), "Alpha Builders", "Labour-Civil-Masonry Work", "Masonry Labour 9in", "sqft", 190, 20),
       (datetime(2026, 5, 25), "Beta Plasterers", "Labour-Civil-Plaster Work", "Plaster Labour", "sqft", 2500, 15)]


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(list(row))
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def recon_file(rows=ROWS, project=PROJECT):
    data = [["Pivot Summary Table"], RECON_HEADERS]
    for i, (wbs, code, act, aunit, tq, _rt, grp, item, iunit, eq, er, thq, aq) in enumerate(rows, 1):
        data.append([i, project, project, wbs, code, act, aunit, tq, grp, item, iunit, eq, er, eq * er,
                     thq, aq, thq - aq, thq * er, aq * er, (thq - aq) * er])
    return xlsx(data)


def req_file(rows=ROWS):
    data = [["Pivot Summary Table"], REQ_HEADERS]
    for i, (_w, code, act, _au, _tq, rtype, grp, item, iunit, eq, er, _t, _a) in enumerate(rows, 1):
        data.append([i, code, act, rtype, grp, item, iunit, eq, er, eq * er, 1.0, 0])
    return xlsx(data)


def stock_file(project=PROJECT):
    data = [["Pivot Summary Table"], STOCK_HEADERS]
    for i, (grp, item, unit, recv, issue, transfer, closing) in enumerate(STOCK, 1):
        data.append([i, project, grp, item, f"C{i}", unit, 0, 0, recv, recv * 10, recv, issue,
                     transfer, 0, issue + transfer, 0, closing, closing * 10])
    return xlsx(data)


def srn_file(rows=SRN, project=PROJECT):
    data = [["Example Company Pvt. Ltd."], ["1 Example Road"], ["SRN Report"],
            ["Printed By: Tester on Date: 01/06/2026"], ["Start Date: 01/04/2026 End Date: 31/03/2027"],
            [""], SRN_HEADERS]
    for i, (date, contractor, grp, part, unit, qty, rate) in enumerate(rows, 1):
        data.append([i, date, f"SRN-{i}", "Example Company", project, project, contractor, f"WO-{i}",
                     "", grp, part, unit, qty, qty, rate, qty * rate, date])
    return xlsx(data)


def files(recon=None, req=None, stock=None, srn=None):
    return [("recon.xlsx", recon or recon_file()), ("req.xlsx", req or req_file()),
            ("stock.xlsx", stock or stock_file()), ("srn.xlsx", srn or srn_file())]


def codes(errors):
    return {(e["slot"], e["code"]) for e in errors}


class MPRValidationTests(unittest.TestCase):
    def check(self, upload, month="2026-05", confirmed=True):
        _inputs, errors, _warnings = validate_mpr_inputs(upload, month, confirmed)
        return errors

    def test_valid_inputs_pass(self):
        self.assertEqual(self.check(files()), [])

    def test_month_must_be_picked_and_confirmed(self):
        self.assertEqual(codes(self.check(files(), month=None, confirmed=False)),
                         {(0, "invalid_month"), (0, "month_not_confirmed")})

    def test_swapped_files_are_named(self):
        upload = files()
        upload[1], upload[2] = upload[2], upload[1]
        errors = self.check(upload)
        self.assertEqual(codes(errors), {(2, "wrong_file"), (3, "wrong_file")})
        self.assertIn("looks like the Stock Report", errors[0]["message"])

    def test_not_an_excel_file(self):
        upload = files()
        upload[0] = ("notes.xlsx", b"not a spreadsheet")
        self.assertIn((1, "unreadable"), codes(self.check(upload)))

    def test_different_projects(self):
        self.assertIn((0, "different_projects"),
                      codes(self.check(files(stock=stock_file(project="Other Park")))))

    def test_project_names_compared_without_case_or_spacing(self):
        self.assertEqual(self.check(files(stock=stock_file(project="  test   TOWER "))), [])

    def test_more_than_one_project_in_a_file(self):
        rows = SRN + [(datetime(2026, 5, 26), "Alpha Builders", "Labour-Civil-Masonry Work",
                       "Masonry Labour 9in", "sqft", 10, 20)]
        two_projects = xlsx([[""]] * 6 + [SRN_HEADERS] + [
            [i, d, f"S{i}", "Co", PROJECT if i < 4 else "Other Park", "", c, "", "", g, p, u, q, q, r, q * r, d]
            for i, (d, c, g, p, u, q, r) in enumerate(rows, 1)])
        self.assertIn((4, "many_projects"), codes(self.check(files(srn=two_projects))))

    def test_requirement_from_another_project(self):
        other = [r[:1] + (r[1].replace("TT-Test Tower", "OP-Other Park"),) + r[2:] for r in ROWS]
        self.assertIn((2, "requirement_other_project"), codes(self.check(files(req=req_file(other)))))

    def test_srn_with_bills_after_the_month(self):
        errors = self.check(files(), month="2026-04")
        self.assertIn((4, "srn_after_month"), codes(errors))

    def test_srn_with_no_bills_in_the_month(self):
        self.assertIn((4, "srn_no_bills_in_month"), codes(self.check(files(), month="2026-06")))

    def test_unmatched_rows_warn_but_do_not_block(self):
        inputs, errors, warnings = validate_mpr_inputs(files(req=req_file(ROWS[:-1])), "2026-05", True)
        self.assertEqual(errors, [])
        self.assertEqual(codes(warnings), {(1, "unmatched_rows")})
        self.assertIn("row 7: Plaster Internal / Cement Bags", warnings[0]["message"])
        self.assertEqual(inputs["unmatched"]["Excel Row"].tolist(), [7])

    def test_no_warning_when_every_row_matches(self):
        _inputs, _errors, warnings = validate_mpr_inputs(files(), "2026-05", True)
        self.assertEqual(warnings, [])

    def test_text_in_a_number_column(self):
        wb = load_workbook(BytesIO(recon_file()))
        wb.active.cell(row=3, column=RECON_HEADERS.index("Actual Qty") + 1).value = "about 390"
        buf = BytesIO()
        wb.save(buf)
        errors = self.check(files(recon=buf.getvalue()))
        self.assertEqual(codes(errors), {(1, "not_a_number")})
        self.assertIn("“Actual Qty” row 3", errors[0]["message"])

    def test_every_problem_is_reported_at_once(self):
        upload = files(stock=stock_file(project="Other Park"))
        upload[3] = ("notes.xlsx", b"junk")
        self.assertTrue({(0, "month_not_confirmed"), (0, "different_projects"), (4, "unreadable")}
                        <= codes(self.check(upload, confirmed=False)))


class MPRWorkbookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        [path], warnings = generate_mpr(files(), "2026-05", True, cls.tmp)
        assert warnings == []
        cls.path = path
        cls.wb = load_workbook(path)

    @staticmethod
    def headers(ws, row=5):
        return [c.value for c in ws[row] if c.value is not None]

    def test_file_name_and_sheets(self):
        self.assertRegex(self.path, r"MPR_Test_Tower_May-2026_\d{8}_\d{6}\.xlsx$")
        self.assertEqual(self.wb.sheetnames, [
            "Summary", "Monthly Progress", "Labour Report", "Material Reconciliation Report",
            "Theoretical Consumption Report", "Bill Master", "Schedule Progress", "Hindrances"])
        for ws in self.wb.worksheets:
            self.assertEqual(ws["A2"].value, f"Project Name : {PROJECT}")
            self.assertEqual(ws["A3"].value, "Month : May 2026")

    def test_no_cost_figures_except_bill_master(self):
        money = re.compile(r"\b(rates?|amt|amounts?|costs?|values?)\b|₹", re.IGNORECASE)
        for ws in self.wb.worksheets:
            if ws.title == "Bill Master":
                continue
            for row in ws.iter_rows(values_only=True):
                for v in row:
                    if isinstance(v, str) and "the only sheet with rates and amounts" not in v:
                        self.assertIsNone(money.search(v), f"{ws.title}: {v}")

    def test_labour_sheet(self):
        ws = self.wb["Labour Report"]
        self.assertEqual(self.headers(ws)[-3:], ["DPR Work Qty", "SRN Billed Qty", "Difference Qty"])
        rows = [[c.value for c in r] for r in ws.iter_rows(min_row=6, values_only=False)]
        self.assertEqual([r[4] for r in rows], ["Masonry Labour 9in", "Plaster Labour"])
        self.assertEqual(rows[0][7:10], [400, 390, 10])

    def test_material_sheet_has_no_total_row(self):
        ws = self.wb["Material Reconciliation Report"]
        items = [ws.cell(r, 2).value for r in range(6, ws.max_row + 1)]
        self.assertEqual(items, ["Red Bricks", "Cement Bags"])  # by Item Group, then Item Desc
        self.assertNotIn("Total", [ws.cell(r, 1).value for r in range(6, ws.max_row + 1)])
        cement = next(r for r in range(6, ws.max_row + 1) if ws.cell(r, 2).value == "Cement Bags")
        h = self.headers(ws)
        row = {h[i]: ws.cell(cement, i + 1).value for i in range(len(h))}
        self.assertEqual((row["Theoritical Qty"], row["Actual Qty"], row["Wastage"]), (148, 145, -3))
        self.assertEqual(row["Stock Issue Qty (D)"], 145)
        self.assertEqual(row["Actual - Tag Issue Qty Difference"], 0)

    def test_theoretical_summary_has_formulas(self):
        ws = self.wb["Theoretical Consumption Report"]
        formulas = [c.value for c in ws["C"] if isinstance(c.value, str) and c.value.startswith("=SUMIF")]
        self.assertEqual(len(formulas), 2)  # one per material
        self.assertIn("$E$6:", formulas[0])  # detail data starts under the header on row 5

    def test_unmatched_rows_sheet_only_when_needed(self):
        self.assertNotIn("Unmatched Rows", self.wb.sheetnames)
        [path], warnings = generate_mpr(files(req=req_file(ROWS[:-1])), "2026-05", True, self.tmp)
        wb = load_workbook(path)
        self.assertEqual(wb.sheetnames[-1], "Unmatched Rows")
        ws = wb["Unmatched Rows"]
        self.assertEqual(self.headers(ws)[:3], ["Excel Row", "Parent WBS Name", "Activity Name"])
        self.assertEqual([c.value for c in ws[6]][:5],
                         [7, "INTERNAL PLASTER", "Plaster Internal", "Civil Raw Material-Cement", "Cement Bags"])
        # The unmatched row is not on the Material sheet: Cement Bags only has the masonry quantities.
        mat = wb["Material Reconciliation Report"]
        h = self.headers(mat)
        cement = next(r for r in range(6, mat.max_row + 1) if mat.cell(r, 2).value == "Cement Bags")
        self.assertEqual(mat.cell(cement, h.index("Theoritical Qty") + 1).value, 48)

    def test_bill_master_keeps_all_srn_rows_and_amounts(self):
        ws = self.wb["Bill Master"]
        self.assertEqual(ws.cell(6, 4).value, "Alpha Builders")
        self.assertEqual(ws.cell(7, 4).value, "Billed Qty")
        totals = [c.value for c in ws[ws.max_row] if isinstance(c.value, (int, float))]
        self.assertEqual(max(totals), 200 * 20 + 190 * 20 + 2500 * 15)  # April bills included


def cells(ws):
    return [[c for c in row] for row in ws.iter_rows(values_only=True)]


def find_row(ws, *values):
    """The first row that starts with `values`."""
    for row in ws.iter_rows(values_only=True):
        if list(row[:len(values)]) == list(values):
            return list(row)
    raise AssertionError(f"{ws.title}: no row starting {values}")


def summary_value(ws, label):
    for row in ws.iter_rows(values_only=True):
        if row[0] == label:
            return row[1]
    raise AssertionError(f"Summary: no row {label!r}")


class MPRExtraSheetTests(unittest.TestCase):
    """The sheets around the ERP report sheets, built from plain data (no database)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.inputs, errors, _w = validate_mpr_inputs(files(), "2026-05", True)
        assert not errors, errors

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def build(self, extras=None):
        path, figures = build_mpr(self.inputs, self.tmp, extras)
        return load_workbook(path), figures

    def test_without_previous_mpr_the_month_columns_are_blank(self):
        wb, figures = self.build()
        ws = wb["Monthly Progress"]
        self.assertIn("No earlier MPR", ws["A6"].value)
        row = find_row(ws, "BRICK MASONRY", "Brick Masonry 9in", "Masonry Labour 9in")
        self.assertEqual(row[4:11], [1000, None, None, 400, None, None, 390])
        self.assertEqual(figures["labour"][0],
                         {"key": ["BRICK MASONRY", "Brick Masonry 9in", "Masonry Labour 9in", "sqft"],
                          "est": 1000, "dpr": 400, "srn": 390})

    def test_this_month_is_cumulative_minus_previous_mpr(self):
        _wb, figures = self.build()
        before = {"labour": [dict(figures["labour"][0], dpr=300, srn=200)],  # plaster line is new
                  "material": [dict(m, actual=m["actual"] - 10) for m in figures["material"]]}
        wb, _ = self.build({"app_project": PROJECT, "previous": {
            "month_label": "April 2026", "generated": "05-May-2026 10:00", "figures": before}})
        ws = wb["Monthly Progress"]
        self.assertIn("Compared with the MPR for April 2026", ws["A6"].value)
        self.assertEqual(find_row(ws, "BRICK MASONRY", "Brick Masonry 9in", "Masonry Labour 9in")[5:11],
                         [300, 100, 400, 200, 190, 390])
        self.assertEqual(find_row(ws, "INTERNAL PLASTER", "Plaster Internal", "Plaster Labour")[5:8],
                         [0, 2500, 2500])
        bricks = find_row(ws, "Civil Raw Material-Bricks", "Red Bricks", "nos")
        self.assertEqual(bricks[4:7], [4490, 10, 4500])
        self.assertEqual(summary_value(wb["Summary"], "Worked on this month (DPR Work Qty went up)"), 2)

    def test_existing_sheets_do_not_change(self):
        plain, _ = self.build()
        linked, _ = self.build({"app_project": PROJECT, "previous": None, "schedule": [], "hindrances": []})
        for name in ["Labour Report", "Material Reconciliation Report",
                     "Theoretical Consumption Report", "Bill Master"]:
            a, b = cells(plain[name]), cells(linked[name])
            self.assertEqual(a[4:], b[4:], name)  # row 4 is the "Generated on" time

    def test_schedule_progress(self):
        acts = [
            {"code": "A0001", "name": "Masonry L1", "group": "Civil", "floor": "GF",
             "planned_start": date(2026, 4, 1), "planned_finish": date(2026, 5, 31),
             "actual_start": date(2026, 4, 3), "actual_finish": None, "pct_start": 30.0, "pct_end": 60.0},
            {"code": "A0002", "name": "Plaster L1", "group": None, "floor": None,
             "planned_start": date(2026, 5, 1), "planned_finish": date(2026, 5, 10),
             "actual_start": date(2026, 5, 2), "actual_finish": date(2026, 5, 9), "pct_start": 0.0, "pct_end": 100.0},
        ]
        wb, _ = self.build({"app_project": PROJECT, "schedule": acts, "hindrances": []})
        ws = wb["Schedule Progress"]
        masonry = find_row(ws, "A0001")
        self.assertEqual(masonry[6], 100.0)          # planned % by 31 May
        self.assertEqual(masonry[9:14], [30.0, 60.0, 30.0, -40.0, "Behind plan"])
        self.assertEqual(find_row(ws, "A0002")[13], "Completed")
        summary = wb["Summary"]
        self.assertEqual(summary_value(summary, "Behind plan"), 1)
        self.assertEqual(summary_value(summary, "Progressed this month"), 2)

    def test_hindrances(self):
        rows = [{"raised_on": date(2026, 5, 10), "type": "Material", "activity": "A0001 – Masonry L1",
                 "description": "Bricks short", "start_date": date(2026, 5, 10), "end_date": None,
                 "delay_days": 4, "status": "open", "remarks": None, "raised_by": "Site"}]
        wb, _ = self.build({"app_project": PROJECT, "schedule": [], "hindrances": rows})
        ws = wb["Hindrances"]
        self.assertEqual(find_row(ws, datetime(2026, 5, 10))[1:4],
                         ["Material", "A0001 – Masonry L1", "Bricks short"])
        self.assertEqual(summary_value(wb["Summary"], "Raised this month"), 1)
        self.assertEqual(summary_value(wb["Summary"], "Delay days (sum)"), 4)

    def test_not_linked_says_so(self):
        wb, _ = self.build()
        self.assertIn("isn't linked", wb["Schedule Progress"]["A6"].value)
        self.assertIn("isn't linked", wb["Hindrances"]["A6"].value)

    def test_summary(self):
        wb, _ = self.build({"app_project": PROJECT, "schedule": [], "hindrances": []})
        ws = wb["Summary"]
        self.assertEqual(wb.sheetnames[0], "Summary")
        self.assertEqual(summary_value(ws, "Project (app)"), PROJECT)
        self.assertEqual(summary_value(ws, "Labour lines (one labour item of one activity)"), 2)
        self.assertEqual(summary_value(ws, "In progress"), 2)
        self.assertEqual(summary_value(ws, "SRNs this month"), 2)  # the April bill is not this month
        self.assertEqual(summary_value(ws, "SRNs to date"), 3)
        self.assertEqual(summary_value(ws, "Contractors billed this month"), 2)
        self.assertEqual(find_row(ws, "Alpha Builders"), ["Alpha Builders", 1, 2, None, None, None])

    def test_planned_percent(self):
        start, finish = date(2026, 5, 1), date(2026, 5, 10)
        self.assertEqual(planned_percent(start, finish, date(2026, 4, 30)), 0.0)
        self.assertEqual(planned_percent(start, finish, date(2026, 5, 5)), 50.0)
        self.assertEqual(planned_percent(start, finish, date(2026, 5, 10)), 100.0)


class MPRApiTests(unittest.TestCase):
    """Generating through the API: the app project, history and month-on-month figures."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls._old_dir = os.environ.get("MPR_DIR")
        os.environ["MPR_DIR"] = os.path.join(cls.tmp, "mpr")
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        user = AuthUser(id=1, email="tester@example.com", display_name="Tester", role_id=1)
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_current_user_modules] = lambda: [MODULE_REPORT_TRANSFORMER]
        cls.client = TestClient(app)
        cls.next_project = 1

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        if cls._old_dir is None:
            os.environ.pop("MPR_DIR", None)
        else:
            os.environ["MPR_DIR"] = cls._old_dir
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.pid = type(self).next_project
        type(self).next_project += 1
        with self.Session() as s:
            s.add(Project(id=self.pid, name=PROJECT if self.pid == 1 else f"{PROJECT} {self.pid}"))
            s.commit()

    def post(self, upload, project_id=None, **fields):
        data = {"report_type_id": "monthly_progress_report", **fields}
        if project_id is not None:
            data["project_id"] = str(project_id)
        return self.client.post("/api/reports/generate", data=data,
                                files=[("files", (name, content)) for name, content in upload])

    def generate(self, upload, month, project_id=None):
        res = self.post(upload, project_id or self.pid, report_month=month, month_confirmed="true")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def workbook(self, body):
        [out] = body["output_files"]
        res = self.client.get(out["download_url"])
        self.assertEqual(res.status_code, 200)
        return load_workbook(BytesIO(res.content))

    def test_listed_with_month_and_project(self):
        types = self.client.get("/api/report-types").json()["report_types"]
        mpr = next(t for t in types if t["id"] == "monthly_progress_report")
        self.assertTrue(mpr["requires_month"])
        self.assertTrue(mpr["requires_project"])
        self.assertEqual(mpr["required_files_count"], 4)

    def test_generates_one_file(self):
        body = self.generate(files(), "2026-05", project_id=1)
        [out] = body["output_files"]
        self.assertEqual(out["report_label"], "Monthly Progress Report")
        self.assertEqual(body["warnings"], [])
        self.assertEqual(self.workbook(body)["Summary"]["A2"].value, f"Project Name : {PROJECT}")

    def test_project_must_be_chosen(self):
        res = self.post(files(), report_month="2026-05", month_confirmed="true")
        self.assertEqual(res.status_code, 422)
        self.assertEqual(codes(res.json()["detail"]["errors"]), {(0, "no_project")})

    def test_problems_come_back_as_a_list(self):
        upload = files()
        upload[1], upload[2] = upload[2], upload[1]
        res = self.post(upload, self.pid, report_month="2026-05")
        self.assertEqual(res.status_code, 422)
        errors = res.json()["detail"]["errors"]
        self.assertEqual(codes(errors), {(0, "month_not_confirmed"), (2, "wrong_file"), (3, "wrong_file")})

    def test_unmatched_rows_come_back_as_a_warning(self):
        body = self.generate(files(req=req_file(ROWS[:-1])), "2026-05", project_id=1)
        self.assertTrue(any("Unmatched Rows sheet" in w for w in body["warnings"]))

    def test_other_project_name_is_a_warning(self):
        body = self.generate(files(), "2026-05")  # app project "Test Tower N" vs files "Test Tower"
        self.assertIn("but the MPR is saved under the app project", body["warnings"][0])

    def test_history_and_month_on_month(self):
        april_rows = [r[:11] + (r[11] - 100, r[12] - 100) if r[5] == "Service" else r for r in ROWS]
        april = files(recon=recon_file(april_rows), srn=srn_file(SRN[:1]))
        self.generate(april, "2026-04")
        body = self.generate(files(), "2026-05")

        ws = self.workbook(body)["Monthly Progress"]
        self.assertIn("Compared with the MPR for April 2026", ws["A6"].value)
        self.assertEqual(find_row(ws, "BRICK MASONRY", "Brick Masonry 9in", "Masonry Labour 9in")[5:8],
                         [300, 100, 400])

        reports = self.client.get(f"/api/reports/mpr?project_id={self.pid}").json()["reports"]
        self.assertEqual([r["report_month"] for r in reports], ["2026-05", "2026-04"])
        self.assertEqual(reports[0]["month_label"], "May 2026")
        old = self.client.get(reports[1]["download_url"])
        self.assertEqual(old.status_code, 200)
        self.assertIn("Monthly Progress", load_workbook(BytesIO(old.content)).sheetnames)

    def test_schedule_and_hindrances_come_from_the_app(self):
        with self.Session() as s:
            act = PmActivity(project_id=self.pid, name="Masonry L1", code="A0001", duration_days=61,
                             start_date=date(2026, 4, 1), finish_date=date(2026, 5, 31), sort_order=1)
            s.add(act)
            s.flush()
            s.add_all([
                PmProgressEntry(project_id=self.pid, activity_id=act.id, as_of_date=date(2026, 4, 30),
                                percent_complete=30),
                PmProgressEntry(project_id=self.pid, activity_id=act.id, as_of_date=date(2026, 5, 20),
                                percent_complete=60),
                PmProgressEntry(project_id=self.pid, activity_id=act.id, as_of_date=date(2026, 6, 5),
                                percent_complete=80),  # after the month: ignored
                PmHindrance(project_id=self.pid, activity_id=act.id, raised_on=date(2026, 5, 10),
                            type="Material", description="Bricks short", status="open", delay_days=4),
                PmHindrance(project_id=self.pid, raised_on=date(2026, 3, 1), type="Drawing",
                            description="Closed in March", status="closed", end_date=date(2026, 3, 20)),
            ])
            s.commit()
        wb = self.workbook(self.generate(files(), "2026-05"))
        self.assertEqual(find_row(wb["Schedule Progress"], "A0001")[9:14],
                         [30.0, 60.0, 30.0, -40.0, "Behind plan"])
        hind = cells(wb["Hindrances"])
        self.assertTrue(any(r[3] == "Bricks short" for r in hind))
        self.assertFalse(any(r[3] == "Closed in March" for r in hind))

    # Project name from the files, confirmed by the user ----------------------

    def files_for(self, name, recon_rows=ROWS, srn_rows=SRN):
        return files(recon=recon_file(recon_rows, project=name), stock=stock_file(project=name),
                     srn=srn_file(srn_rows, project=name))

    def generate_named(self, upload, month, name, status=200):
        res = self.client.post("/api/reports/generate", data={
            "report_type_id": "monthly_progress_report", "report_month": month,
            "month_confirmed": "true", "project_name": name,
        }, files=[("files", (n, c)) for n, c in upload])
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def add_project(self, name):
        pid = 1000 + type(self).next_project  # clear of the ids setUp gives out
        type(self).next_project += 1
        with self.Session() as s:
            s.add(Project(id=pid, name=name))
            s.commit()
        return pid

    def test_project_name_is_read_from_a_file(self):
        pid = self.add_project("Detect Tower")
        res = self.client.post("/api/reports/mpr/project-name",
                               files={"file": ("recon.xlsx", recon_file(project="detect  tower"))})
        self.assertEqual(res.json(), {"file_type": "Resource Reconciliation",
                                      "project_names": ["detect tower"],
                                      "project": {"id": pid, "name": "Detect Tower"}})
        res = self.client.post("/api/reports/mpr/project-name",
                               files={"file": ("recon.xlsx", recon_file(project="Harbour View"))})
        self.assertEqual((res.json()["project_names"], res.json()["project"]), (["Harbour View"], None))
        res = self.client.post("/api/reports/mpr/project-name", files={"file": ("x.xlsx", b"junk")})
        self.assertEqual(res.json(), {"file_type": None, "project_names": [], "project": None})

    def test_project_not_in_the_app_is_saved_under_its_file_name(self):
        body = self.generate_named(self.files_for("Harbour View"), "2026-05", "Harbour View")
        self.assertEqual(body["warnings"], [])
        wb = self.workbook(body)
        self.assertIn("isn't linked", wb["Schedule Progress"]["A6"].value)
        reports = self.client.get("/api/reports/mpr", params={"project_name": "harbour view"}).json()["reports"]
        self.assertEqual([(r["report_month"], r["project_id"]) for r in reports], [("2026-05", None)])

    def test_confirmed_name_must_be_the_one_in_the_files(self):
        body = self.generate_named(self.files_for("Harbour View"), "2026-05", "Harbour", status=422)
        self.assertEqual(codes(body["detail"]["errors"]), {(0, "project_not_confirmed")})

    def test_confirmed_name_links_to_the_app_project_of_that_name(self):
        pid = self.add_project("Linked Tower")
        with self.Session() as s:
            s.add(PmHindrance(project_id=pid, raised_on=date(2026, 5, 3), type="Drawing",
                              description="GFC awaited", status="open"))
            s.commit()
        body = self.generate_named(self.files_for("Linked Tower"), "2026-05", "Linked Tower")
        hind = cells(self.workbook(body)["Hindrances"])
        self.assertTrue(any(r[3] == "GFC awaited" for r in hind))
        reports = self.client.get(f"/api/reports/mpr?project_id={pid}").json()["reports"]
        self.assertEqual([r["project_name"] for r in reports], ["Linked Tower"])

    def test_history_carries_over_when_the_project_is_added_later(self):
        april_rows = [r[:11] + (r[11] - 100, r[12] - 100) if r[5] == "Service" else r for r in ROWS]
        self.generate_named(self.files_for("Later Tower", april_rows, SRN[:1]), "2026-04", "Later Tower")
        pid = self.add_project("Later Tower")
        body = self.generate_named(self.files_for("Later Tower"), "2026-05", "Later Tower")
        ws = self.workbook(body)["Monthly Progress"]
        self.assertIn("Compared with the MPR for April 2026", ws["A6"].value)
        reports = self.client.get(f"/api/reports/mpr?project_id={pid}").json()["reports"]
        self.assertEqual([(r["report_month"], r["project_id"]) for r in reports],
                         [("2026-05", pid), ("2026-04", None)])

    def test_history_needs_a_real_project(self):
        self.assertEqual(self.client.get("/api/reports/mpr?project_id=9999").status_code, 404)
        self.assertEqual(self.client.get("/api/reports/mpr/9999/download").status_code, 404)
        self.assertEqual(self.client.get("/api/reports/mpr").status_code, 422)

    def test_project_with_mprs_cannot_be_deleted(self):
        self.generate(files(), "2026-05")
        with self.Session() as s:
            self.assertEqual(s.query(MprReport).filter_by(project_id=self.pid).count(), 1)
            with self.assertRaises(HTTPException) as ctx:
                delete_project(s, self.pid)
            self.assertEqual(ctx.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
