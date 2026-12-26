#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ชุดทดสอบของ shiftpay — รันด้วย: python3 -m unittest -v"""
import csv
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shiftpay  # noqa: E402

DAILY = 12700.0 / 30
HOURLY = DAILY / 8


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="shiftpay-test-")
        self._old = os.environ.get("SHIFTPAY_DIR")
        os.environ["SHIFTPAY_DIR"] = self.tmp

    def tearDown(self):
        if self._old is None:
            os.environ.pop("SHIFTPAY_DIR", None)
        else:
            os.environ["SHIFTPAY_DIR"] = self._old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = shiftpay.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def ok(self, *args):
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0, "คำสั่ง %s ล้มเหลว: %s%s" % (args, out, err))
        return out

    def data(self):
        with open(os.path.join(self.tmp, "data.json"), encoding="utf-8") as f:
            return json.load(f)

    def config(self):
        with open(os.path.join(self.tmp, "config.json"), encoding="utf-8") as f:
            return json.load(f)

    def summary(self, month=None):
        cfg = shiftpay.load_config()
        data = shiftpay.load_data()
        start, end = shiftpay.resolve_period(month, cfg)
        return shiftpay.summarize(shiftpay.entries_in_period(data, start, end), cfg)


class TestStorage(Base):
    def test_uses_shiftpay_dir_env(self):
        self.assertEqual(shiftpay.data_dir(), os.path.abspath(self.tmp))

    def test_default_dir_is_home(self):
        os.environ.pop("SHIFTPAY_DIR")
        self.assertEqual(shiftpay.data_dir(), os.path.join(os.path.expanduser("~"), ".shiftpay"))

    def test_files_created(self):
        self.ok("shift", "เช้า", "-d", "2026-12-01")
        self.ok("config", "--set", "night_shift_allowance=60")
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "data.json")))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "config.json")))

    def test_default_config_values(self):
        cfg = shiftpay.load_config()
        self.assertEqual(cfg["base_salary"], 12700.0)
        self.assertEqual(cfg["days_per_month"], 30)
        self.assertEqual(cfg["hours_per_day"], 8)
        self.assertEqual(cfg["night_shift_allowance"], 50.0)
        self.assertEqual(cfg["ot_multiplier"], 1.5)
        self.assertEqual(cfg["holiday_extra_multiplier"], 1.0)
        self.assertEqual(cfg["holiday_ot_multiplier"], 3.0)
        self.assertEqual(cfg["social_security_rate"], 0.05)
        self.assertEqual(cfg["social_security_cap"], 750.0)
        self.assertEqual(cfg["cutoff_day"], 0)


class TestShift(Base):
    def test_shift_aliases(self):
        cases = [("เช้า", "morning"), ("ช", "morning"), ("morning", "morning"),
                 ("บ่าย", "afternoon"), ("บ", "afternoon"), ("afternoon", "afternoon"),
                 ("ดึก", "night"), ("ด", "night"), ("night", "night"), ("NIGHT", "night")]
        for i, (alias, expect) in enumerate(cases, start=1):
            day = "2026-12-%02d" % i
            self.ok("shift", alias, "-d", day)
            self.assertEqual(self.data()["days"][day]["shift"], expect, alias)

    def test_shift_defaults_to_today(self):
        self.ok("shift", "เช้า")
        self.assertIn(date.today().isoformat(), self.data()["days"])

    def test_yesterday_keyword(self):
        self.ok("shift", "บ่าย", "-d", "เมื่อวาน")
        from datetime import timedelta
        self.assertIn((date.today() - timedelta(days=1)).isoformat(), self.data()["days"])

    def test_shift_overwrite_same_day(self):
        self.ok("shift", "เช้า", "-d", "2026-12-01")
        self.ok("shift", "ดึก", "-d", "2026-12-01")
        self.assertEqual(self.data()["days"]["2026-12-01"]["shift"], "night")

    def test_note_saved(self):
        self.ok("shift", "ดึก", "-d", "2026-12-02", "-n", "ฝนตก")
        self.assertEqual(self.data()["days"]["2026-12-02"]["notes"], ["ฝนตก"])

    def test_unknown_shift(self):
        code, _, err = self.run_cli("shift", "สาย")
        self.assertEqual(code, 1)
        self.assertIn("ไม่รู้จักกะ", err)

    def test_bad_date(self):
        code, _, err = self.run_cli("shift", "เช้า", "-d", "31-31-2026")
        self.assertEqual(code, 1)
        self.assertIn("รูปแบบวันที่", err)

    def test_shift_after_off_becomes_work(self):
        self.ok("off", "-d", "2026-12-03")
        self.ok("shift", "เช้า", "-d", "2026-12-03")
        e = self.data()["days"]["2026-12-03"]
        self.assertEqual(e["kind"], "work")
        self.assertEqual(e["shift"], "morning")


class TestOtOffHoliday(Base):
    def test_ot_accumulates_and_decimal(self):
        self.ok("ot", "2", "-d", "2026-12-02")
        self.ok("ot", "1.5", "-d", "2026-12-02")
        self.assertAlmostEqual(self.data()["days"]["2026-12-02"]["ot"], 3.5)

    def test_ot_holiday_flag(self):
        self.ok("ot", "1.5", "--holiday", "-d", "2026-12-05")
        e = self.data()["days"]["2026-12-05"]
        self.assertAlmostEqual(e["ot_holiday"], 1.5)
        self.assertAlmostEqual(e["ot"], 0)

    def test_ot_on_holiday_day_counts_as_holiday_ot(self):
        self.ok("holiday", "-d", "2026-12-05")
        self.ok("ot", "2", "-d", "2026-12-05")
        e = self.data()["days"]["2026-12-05"]
        self.assertAlmostEqual(e["ot_holiday"], 2)
        self.assertAlmostEqual(e["ot"], 0)

    def test_holiday_moves_existing_ot(self):
        self.ok("ot", "2", "-d", "2026-12-05")
        self.ok("holiday", "-d", "2026-12-05")
        e = self.data()["days"]["2026-12-05"]
        self.assertAlmostEqual(e["ot_holiday"], 2)
        self.assertAlmostEqual(e["ot"], 0)

    def test_ot_invalid(self):
        for bad in ("0", "-1", "abc", "25"):
            code, _, err = self.run_cli("ot", bad)
            self.assertEqual(code, 1, bad)
            self.assertIn("ผิดพลาด", err)

    def test_off_clears_shift(self):
        self.ok("shift", "เช้า", "-d", "2026-12-03")
        self.ok("off", "-d", "2026-12-03")
        e = self.data()["days"]["2026-12-03"]
        self.assertEqual(e["kind"], "off")
        self.assertIsNone(e["shift"])

    def test_holiday_keeps_night_shift(self):
        self.ok("shift", "ดึก", "-d", "2026-12-05")
        self.ok("holiday", "-d", "2026-12-05")
        e = self.data()["days"]["2026-12-05"]
        self.assertEqual(e["kind"], "holiday")
        self.assertEqual(e["shift"], "night")


class TestBonusDeduct(Base):
    def test_bonus_accumulates(self):
        self.ok("bonus", "500", "-d", "2026-12-10", "-n", "เบี้ยขยัน")
        self.ok("bonus", "200", "-d", "2026-12-10")
        e = self.data()["days"]["2026-12-10"]
        self.assertAlmostEqual(e["bonus"], 700)
        self.assertEqual(e["notes"], ["เบี้ยขยัน"])

    def test_deduct(self):
        self.ok("deduct", "100", "-d", "2026-12-11")
        self.assertAlmostEqual(self.data()["days"]["2026-12-11"]["deduct"], 100)

    def test_negative_rejected(self):
        for cmd in ("bonus", "deduct"):
            code, _, _ = self.run_cli(cmd, "-5")
            self.assertEqual(code, 1)


class TestCalculations(Base):
    def seed(self):
        self.ok("shift", "เช้า", "-d", "2026-12-01")
        self.ok("shift", "ดึก", "-d", "2026-12-02")
        self.ok("shift", "ด", "-d", "2026-12-04")
        self.ok("ot", "2", "-d", "2026-12-02")
        self.ok("off", "-d", "2026-12-03")
        self.ok("holiday", "-d", "2026-12-05")
        self.ok("ot", "1.5", "--holiday", "-d", "2026-12-05")
        self.ok("bonus", "500", "-d", "2026-12-10")
        self.ok("deduct", "100", "-d", "2026-12-11")
        self.ok("shift", "บ่าย", "-d", "2026-12-25")

    def test_counts(self):
        self.seed()
        s = self.summary("2026-12")
        self.assertEqual(s["morning"], 1)
        self.assertEqual(s["afternoon"], 1)
        self.assertEqual(s["night"], 2)
        self.assertEqual(s["off"], 1)
        self.assertEqual(s["holiday"], 1)
        self.assertAlmostEqual(s["ot_hours"], 2)
        self.assertAlmostEqual(s["holiday_ot_hours"], 1.5)

    def test_money(self):
        self.seed()
        s = self.summary("2026-12")
        self.assertAlmostEqual(s["daily_rate"], DAILY)
        self.assertAlmostEqual(s["hourly_rate"], HOURLY)
        self.assertAlmostEqual(s["night_pay"], 100.0)
        self.assertAlmostEqual(s["ot_pay"], 2 * HOURLY * 1.5)
        self.assertAlmostEqual(s["holiday_ot_pay"], 1.5 * HOURLY * 3.0)
        self.assertAlmostEqual(s["holiday_pay"], DAILY * 1.0)
        self.assertAlmostEqual(s["bonus"], 500)
        gross = 12700 + 100 + 2 * HOURLY * 1.5 + 1.5 * HOURLY * 3 + DAILY + 500
        self.assertAlmostEqual(s["gross"], gross)
        self.assertAlmostEqual(s["sso"], 635.0)
        self.assertAlmostEqual(s["deduct_other"], 100)
        self.assertAlmostEqual(s["net"], gross - 635 - 100)

    def test_empty_month_base_minus_sso(self):
        s = self.summary("2026-12")
        self.assertAlmostEqual(s["net"], 12700 - 635)

    def test_social_security_cap(self):
        self.ok("config", "--set", "base_salary=20000")
        s = self.summary("2026-12")
        self.assertAlmostEqual(s["sso"], 750.0)

    def test_social_security_custom_rate(self):
        self.ok("config", "--set", "social_security_rate=0", "social_security_cap=0")
        s = self.summary("2026-12")
        self.assertAlmostEqual(s["sso"], 0.0)
        self.assertAlmostEqual(s["net"], 12700.0)

    def test_night_allowance_change(self):
        self.ok("shift", "ดึก", "-d", "2026-12-02")
        self.ok("config", "--set", "night_shift_allowance=80")
        self.assertAlmostEqual(self.summary("2026-12")["night_pay"], 80.0)

    def test_sum_output_thai(self):
        self.seed()
        out = self.ok("sum", "-m", "2026-12")
        for word in ("สรุปเงินเดือน", "ฐานเงินเดือน", "ค่ากะดึก", "ค่า OT",
                     "ค่าทำงานวันนักขัตฤกษ์", "ประกันสังคม", "ยอดสุทธิ", "12,700.00"):
            self.assertIn(word, out)
        s = self.summary("2026-12")
        self.assertIn(shiftpay.money(s["net"]), out)

    def test_sum_box_alignment(self):
        self.seed()
        out = self.ok("sum", "-m", "2026-12")
        widths = {shiftpay.dw(l) for l in out.splitlines() if l[:1] in "┌│├└"}
        self.assertEqual(len(widths), 1, widths)


class TestPeriods(Base):
    def test_calendar_month(self):
        start, end = shiftpay.period_for_month(2026, 2, 0)
        self.assertEqual((start, end), (date(2026, 2, 1), date(2026, 2, 28)))
        start, end = shiftpay.period_for_month(2028, 2, 0)
        self.assertEqual(end, date(2028, 2, 29))

    def test_custom_cutoff_range(self):
        start, end = shiftpay.period_for_month(2026, 12, 20)
        self.assertEqual((start, end), (date(2026, 11, 21), date(2026, 12, 20)))
        start, end = shiftpay.period_for_month(2027, 1, 20)
        self.assertEqual((start, end), (date(2026, 12, 21), date(2027, 1, 20)))

    def test_period_for_date_custom(self):
        self.assertEqual(shiftpay.period_for_date(date(2026, 12, 20), 20)[1], date(2026, 12, 20))
        self.assertEqual(shiftpay.period_for_date(date(2026, 12, 21), 20)[1], date(2027, 1, 20))
        self.assertEqual(shiftpay.period_for_date(date(2026, 12, 21), 0)[1], date(2026, 12, 31))

    def test_cutoff_filters_entries(self):
        self.ok("config", "--set", "cutoff_day=20")
        self.ok("shift", "ดึก", "-d", "2026-11-20")  # รอบ พ.ย.
        self.ok("shift", "ดึก", "-d", "2026-11-21")  # รอบ ธ.ค.
        self.ok("shift", "ดึก", "-d", "2026-12-20")  # รอบ ธ.ค.
        self.ok("shift", "ดึก", "-d", "2026-12-21")  # รอบ ม.ค.
        self.ok("ot", "3", "-d", "2026-12-21")
        dec = self.summary("2026-12")
        self.assertEqual(dec["night"], 2)
        self.assertAlmostEqual(dec["ot_hours"], 0)
        jan = self.summary("2027-01")
        self.assertEqual(jan["night"], 1)
        self.assertAlmostEqual(jan["ot_hours"], 3)
        nov = self.summary("2026-11")
        self.assertEqual(nov["night"], 1)

    def test_log_respects_month(self):
        self.ok("shift", "เช้า", "-d", "2026-11-30")
        self.ok("shift", "บ่าย", "-d", "2026-12-01")
        out = self.ok("log", "-m", "2026-12")
        self.assertIn("2026-12-01", out)
        self.assertNotIn("2026-11-30", out)

    def test_bad_month(self):
        code, _, err = self.run_cli("sum", "-m", "ธันวาคม")
        self.assertEqual(code, 1)
        self.assertIn("รูปแบบเดือน", err)

    def test_log_empty(self):
        out = self.ok("log", "-m", "2026-12")
        self.assertIn("ยังไม่มีบันทึก", out)

    def test_log_chronological(self):
        self.ok("shift", "เช้า", "-d", "2026-12-09")
        self.ok("shift", "เช้า", "-d", "2026-12-02")
        out = self.ok("log", "-m", "2026-12")
        self.assertLess(out.index("2026-12-02"), out.index("2026-12-09"))


class TestDelete(Base):
    def test_delete(self):
        self.ok("shift", "เช้า", "-d", "2026-12-01")
        self.ok("ot", "2", "-d", "2026-12-01")
        out = self.ok("del", "2026-12-01")
        self.assertIn("ลบบันทึก", out)
        self.assertNotIn("2026-12-01", self.data()["days"])

    def test_delete_missing(self):
        code, _, err = self.run_cli("del", "2026-12-01")
        self.assertEqual(code, 1)
        self.assertIn("ไม่พบบันทึก", err)


class TestConfig(Base):
    def test_show(self):
        out = self.ok("config")
        self.assertIn("base_salary", out)
        self.assertIn("12,700.00", out)
        self.assertIn("cutoff_day", out)

    def test_set_multiple(self):
        self.ok("config", "--set", "night_shift_allowance=60", "cutoff_day=20", "base_salary=13000")
        cfg = self.config()
        self.assertEqual(cfg["night_shift_allowance"], 60.0)
        self.assertEqual(cfg["cutoff_day"], 20)
        self.assertIsInstance(cfg["cutoff_day"], int)
        self.assertEqual(cfg["base_salary"], 13000.0)

    def test_set_invalid(self):
        for item in ("cutoff_day=29", "cutoff_day=-1", "cutoff_day=1.5", "unknown=1",
                     "base_salary=abc", "days_per_month=0", "social_security_rate=5",
                     "night_shift_allowance=-1", "noequals"):
            code, _, err = self.run_cli("config", "--set", item)
            self.assertEqual(code, 1, item)
            self.assertIn("ผิดพลาด", err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "config.json")))

    def test_reset(self):
        self.ok("config", "--set", "base_salary=9999")
        self.ok("config", "--reset")
        self.assertEqual(self.config()["base_salary"], 12700.0)

    def test_reset_keeps_data(self):
        self.ok("shift", "เช้า", "-d", "2026-12-01")
        self.ok("config", "--reset")
        self.assertIn("2026-12-01", self.data()["days"])


class TestExport(Base):
    def test_export_bom_and_rows(self):
        self.ok("shift", "ดึก", "-d", "2026-12-02", "-n", "ฝนตก")
        self.ok("ot", "2", "-d", "2026-12-02")
        self.ok("off", "-d", "2026-12-03")
        self.ok("shift", "เช้า", "-d", "2026-11-15")
        path = os.path.join(self.tmp, "out.csv")
        out = self.ok("export", "-m", "2026-12", "-o", path)
        self.assertIn("ส่งออก 2 รายการ", out)
        with open(path, "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0][0], "วันที่")
        self.assertEqual(rows[1][:4], ["2026-12-02", "ทำงาน", "ดึก", "2"])
        self.assertEqual(rows[1][-1], "ฝนตก")
        self.assertEqual(rows[2][1], "หยุด")
        flat = [c for r in rows for c in r]
        self.assertIn("ยอดสุทธิ", flat)
        self.assertNotIn("2026-11-15", flat)

    def test_export_default_name(self):
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            self.ok("export", "-m", "2026-12")
            self.assertTrue(os.path.exists(os.path.join(self.tmp, "shiftpay_2026-12.csv")))
        finally:
            os.chdir(cwd)

    def test_export_missing_dir(self):
        code, _, err = self.run_cli("export", "-o", os.path.join(self.tmp, "nope", "x.csv"))
        self.assertEqual(code, 1)
        self.assertIn("ไม่พบโฟลเดอร์", err)


class TestHelp(Base):
    def test_no_args_shows_help(self):
        out = self.ok()
        self.assertIn("วิธีใช้", out)
        self.assertIn("shift", out)

    def test_help_thai(self):
        out = self.ok("--help")
        self.assertIn("สรุปเงินเดือน", out)
        self.assertNotIn("positional arguments", out)

    def test_version(self):
        out = self.ok("--version")
        self.assertIn("shiftpay", out)

    def test_unknown_command(self):
        code, _, err = self.run_cli("dance")
        self.assertEqual(code, 2)
        self.assertIn("คำสั่งไม่ถูกต้อง", err)

    def test_shebang_and_executable(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shiftpay.py")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.readline().strip(), "#!/usr/bin/env python3")


if __name__ == "__main__":
    unittest.main()
