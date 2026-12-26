#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shiftpay (คำสั่ง pay) — บันทึกกะงาน OT วันหยุด และสรุปเงินเดือนบน Termux

ใช้ Python 3 มาตรฐานล้วน ไม่ต้องติดตั้งไลบรารีเพิ่ม
ข้อมูลเก็บที่ ~/.shiftpay/ (เปลี่ยนได้ด้วยตัวแปร SHIFTPAY_DIR)
"""
import argparse
import calendar
import csv
import json
import os
import sys
import unicodedata
from datetime import date, datetime, timedelta

VERSION = "1.0.0"

DEFAULT_CONFIG = {
    "base_salary": 12700.0,
    "days_per_month": 30,
    "hours_per_day": 8,
    "night_shift_allowance": 50.0,
    "ot_multiplier": 1.5,
    "holiday_extra_multiplier": 1.0,
    "holiday_ot_multiplier": 3.0,
    "social_security_rate": 0.05,
    "social_security_cap": 750.0,
    "cutoff_day": 0,
}

CONFIG_INFO = {
    "base_salary": ("บาท/เดือน", "ฐานเงินเดือน"),
    "days_per_month": ("วัน", "จำนวนวันต่อเดือนที่ใช้คิดค่าแรงรายวัน (กฎหมายแรงงานไทยใช้ 30)"),
    "hours_per_day": ("ชั่วโมง", "ชั่วโมงทำงานปกติต่อวัน"),
    "night_shift_allowance": ("บาท/กะ", "ค่ากะดึก ต่อ 1 กะดึก"),
    "ot_multiplier": ("เท่า", "ตัวคูณค่า OT วันทำงานปกติ"),
    "holiday_extra_multiplier": ("เท่า/วัน", "เงินเพิ่มเมื่อมาทำงานวันหยุดนักขัตฤกษ์ (พนักงานรายเดือนได้เพิ่มอีก 1 เท่า)"),
    "holiday_ot_multiplier": ("เท่า", "ตัวคูณค่า OT ในวันหยุดนักขัตฤกษ์"),
    "social_security_rate": ("สัดส่วน", "อัตราหักประกันสังคม (0.05 = 5%)"),
    "social_security_cap": ("บาท", "เพดานเงินสมทบประกันสังคมต่อเดือน"),
    "cutoff_day": ("วัน", "วันตัดรอบเงินเดือน (0 = เดือนปฏิทินวันที่ 1 ถึงสิ้นเดือน, 1-28 = รอบสิ้นสุดวันนั้น)"),
}

INT_KEYS = {"cutoff_day"}

SHIFT_ALIASES = {
    "เช้า": "morning", "ช": "morning", "morning": "morning", "m": "morning",
    "บ่าย": "afternoon", "บ": "afternoon", "afternoon": "afternoon", "a": "afternoon",
    "ดึก": "night", "ด": "night", "night": "night", "n": "night",
}
SHIFT_TH = {"morning": "เช้า", "afternoon": "บ่าย", "night": "ดึก"}
KIND_TH = {"work": "ทำงาน", "off": "หยุด", "holiday": "นักขัตฤกษ์"}

THAI_MONTHS = ["", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
               "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]


class ShiftPayError(Exception):
    """ข้อผิดพลาดที่แสดงให้ผู้ใช้เห็นเป็นภาษาไทย"""


# ---------------------------------------------------------------- storage

def data_dir():
    env = os.environ.get("SHIFTPAY_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), ".shiftpay")


def config_path():
    return os.path.join(data_dir(), "config.json")


def data_path():
    return os.path.join(data_dir(), "data.json")


def _read_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, OSError) as e:
        raise ShiftPayError("อ่านไฟล์ %s ไม่ได้: %s" % (path, e))


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    stored = _read_json(config_path(), {})
    if isinstance(stored, dict):
        for k, v in stored.items():
            if k in DEFAULT_CONFIG:
                cfg[k] = v
    return cfg


def save_config(cfg):
    _write_json(config_path(), cfg)


def load_data():
    d = _read_json(data_path(), {})
    if not isinstance(d, dict):
        d = {}
    d.setdefault("days", {})
    return d


def save_data(d):
    _write_json(data_path(), d)


def get_day(d, key):
    return d["days"].setdefault(key, {
        "kind": None, "shift": None, "ot": 0.0, "ot_holiday": 0.0,
        "bonus": 0.0, "deduct": 0.0, "notes": [],
    })


def cleanup_day(d, key):
    e = d["days"].get(key)
    if e is None:
        return
    if (not e.get("kind") and not e.get("shift") and not e.get("ot")
            and not e.get("ot_holiday") and not e.get("bonus")
            and not e.get("deduct") and not e.get("notes")):
        del d["days"][key]


# ---------------------------------------------------------------- parsing

def parse_date(s):
    if s is None:
        return date.today()
    s = s.strip()
    low = s.lower()
    if low in ("today", "วันนี้"):
        return date.today()
    if low in ("yesterday", "เมื่อวาน"):
        return date.today() - timedelta(days=1)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ShiftPayError("รูปแบบวันที่ไม่ถูกต้อง: '%s' (ใช้แบบ YYYY-MM-DD เช่น %s)"
                        % (s, date.today().isoformat()))


def parse_month(s):
    if s is None:
        return None
    try:
        dt = datetime.strptime(s.strip(), "%Y-%m")
        return dt.year, dt.month
    except ValueError:
        raise ShiftPayError("รูปแบบเดือนไม่ถูกต้อง: '%s' (ใช้แบบ YYYY-MM เช่น %s)"
                            % (s, date.today().strftime("%Y-%m")))


def parse_number(s, label):
    try:
        v = float(str(s).replace(",", ""))
    except ValueError:
        raise ShiftPayError("%s ต้องเป็นตัวเลข (ได้รับ '%s')" % (label, s))
    if v != v or v in (float("inf"), float("-inf")):
        raise ShiftPayError("%s ต้องเป็นตัวเลขปกติ" % label)
    return v


def parse_shift(s):
    key = s.strip().lower()
    if key in SHIFT_ALIASES:
        return SHIFT_ALIASES[key]
    raise ShiftPayError("ไม่รู้จักกะ '%s' (ใช้ เช้า/บ่าย/ดึก หรือ ช/บ/ด)" % s)


# ---------------------------------------------------------------- periods

def _add_month(y, m, delta):
    idx = y * 12 + (m - 1) + delta
    return idx // 12, idx % 12 + 1


def period_for_month(y, m, cutoff):
    """คืน (วันเริ่ม, วันสิ้นสุด) ของรอบเงินเดือนที่ชื่อรอบเป็นเดือน y-m"""
    if not cutoff:
        last = calendar.monthrange(y, m)[1]
        return date(y, m, 1), date(y, m, last)
    py, pm = _add_month(y, m, -1)
    return date(py, pm, cutoff + 1), date(y, m, cutoff)


def period_for_date(d, cutoff):
    if not cutoff or d.day <= cutoff:
        return period_for_month(d.year, d.month, cutoff)
    ny, nm = _add_month(d.year, d.month, 1)
    return period_for_month(ny, nm, cutoff)


def resolve_period(month_arg, cfg):
    cutoff = int(cfg.get("cutoff_day", 0) or 0)
    ym = parse_month(month_arg)
    if ym is None:
        start, end = period_for_date(date.today(), cutoff)
    else:
        start, end = period_for_month(ym[0], ym[1], cutoff)
    return start, end


def entries_in_period(data, start, end):
    out = []
    for key in sorted(data["days"].keys()):
        try:
            d = datetime.strptime(key, "%Y-%m-%d").date()
        except ValueError:
            continue
        if start <= d <= end:
            out.append((key, data["days"][key]))
    return out


# ---------------------------------------------------------------- calc

def rates(cfg):
    daily = cfg["base_salary"] / cfg["days_per_month"]
    hourly = daily / cfg["hours_per_day"]
    return daily, hourly


def summarize(entries, cfg):
    daily, hourly = rates(cfg)
    s = {
        "morning": 0, "afternoon": 0, "night": 0, "off": 0, "holiday": 0,
        "work_days": 0,
        "ot_hours": 0.0, "holiday_ot_hours": 0.0,
        "bonus": 0.0, "deduct_other": 0.0,
    }
    for _, e in entries:
        sh = e.get("shift")
        if sh in ("morning", "afternoon", "night"):
            s[sh] += 1
        if e.get("kind") == "off":
            s["off"] += 1
        elif e.get("kind") == "holiday":
            s["holiday"] += 1
        if e.get("kind") in ("work", "holiday") or sh:
            if e.get("kind") != "off":
                s["work_days"] += 1
        s["ot_hours"] += float(e.get("ot") or 0)
        s["holiday_ot_hours"] += float(e.get("ot_holiday") or 0)
        s["bonus"] += float(e.get("bonus") or 0)
        s["deduct_other"] += float(e.get("deduct") or 0)

    s["daily_rate"] = daily
    s["hourly_rate"] = hourly
    s["base"] = float(cfg["base_salary"])
    s["night_pay"] = s["night"] * cfg["night_shift_allowance"]
    s["ot_pay"] = s["ot_hours"] * hourly * cfg["ot_multiplier"]
    s["holiday_ot_pay"] = s["holiday_ot_hours"] * hourly * cfg["holiday_ot_multiplier"]
    s["holiday_pay"] = s["holiday"] * daily * cfg["holiday_extra_multiplier"]
    s["gross"] = s["base"] + s["night_pay"] + s["ot_pay"] + s["holiday_ot_pay"] + s["holiday_pay"] + s["bonus"]
    s["sso"] = min(cfg["base_salary"] * cfg["social_security_rate"], cfg["social_security_cap"])
    s["sso"] = max(s["sso"], 0.0)
    s["total_deduct"] = s["sso"] + s["deduct_other"]
    s["net"] = s["gross"] - s["total_deduct"]
    return s


# ---------------------------------------------------------------- display

def dw(text):
    """ความกว้างที่แสดงผลบนเทอร์มินัล (สระ/วรรณยุกต์ไทยไม่กินช่อง)"""
    w = 0
    for ch in str(text):
        if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def pad(text, width, align="left"):
    text = str(text)
    gap = max(width - dw(text), 0)
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def money(v):
    return "{:,.2f}".format(v)


def num(v):
    if float(v).is_integer():
        return str(int(v))
    return ("%.2f" % v).rstrip("0").rstrip(".")


def thai_date(d):
    return "%d %s %d" % (d.day, THAI_MONTHS[d.month], d.year + 543)


BOX_W = 44  # ความกว้างด้านในกรอบ


def box_top(title=None):
    if title is None:
        return "┌" + "─" * BOX_W + "┐"
    t = " " + title + " "
    rest = BOX_W - dw(t) - 1
    if rest < 0:
        return "┌" + pad(t, BOX_W) + "┐"
    return "┌─" + t + "─" * rest + "┐"


def box_sep():
    return "├" + "─" * BOX_W + "┤"


def box_bottom():
    return "└" + "─" * BOX_W + "┘"


def box_line(text="", align="left"):
    return "│" + pad(" " + str(text), BOX_W) if align == "left" else "│" + pad(str(text), BOX_W, align)


def box_row(label, value):
    inner = BOX_W - 2
    lw = dw(label)
    vw = dw(value)
    gap = max(inner - lw - vw, 1)
    return "│ " + label + " " * gap + value + " │"


def bl(text=""):
    return "│" + pad(" " + text, BOX_W) + "│"


# ---------------------------------------------------------------- commands

def add_note(e, note):
    if note:
        e.setdefault("notes", []).append(note.strip())


def fmt_day_desc(e):
    parts = []
    if e.get("kind") == "off":
        parts.append("หยุด")
    elif e.get("kind") == "holiday":
        parts.append("ทำงานวันนักขัตฤกษ์")
    if e.get("shift"):
        parts.append("กะ" + SHIFT_TH[e["shift"]])
    if e.get("ot"):
        parts.append("OT %s ชม." % num(e["ot"]))
    if e.get("ot_holiday"):
        parts.append("OT วันหยุด %s ชม." % num(e["ot_holiday"]))
    if e.get("bonus"):
        parts.append("รายรับเพิ่ม %s" % money(e["bonus"]))
    if e.get("deduct"):
        parts.append("หัก %s" % money(e["deduct"]))
    return " · ".join(parts) if parts else "-"


def cmd_shift(args):
    shift = parse_shift(args.shift)
    d = parse_date(args.date)
    key = d.isoformat()
    data = load_data()
    e = get_day(data, key)
    e["shift"] = shift
    if e.get("kind") in (None, "off"):
        e["kind"] = "work"
    add_note(e, args.note)
    save_data(data)
    print("✔ บันทึกกะ%s วันที่ %s (%s)" % (SHIFT_TH[shift], thai_date(d), key))
    if e.get("kind") == "holiday":
        print("  (วันนี้บันทึกเป็นวันทำงานนักขัตฤกษ์ไว้ด้วย)")


def cmd_ot(args):
    hours = parse_number(args.hours, "จำนวนชั่วโมง OT")
    if hours <= 0:
        raise ShiftPayError("จำนวนชั่วโมง OT ต้องมากกว่า 0")
    if hours > 24:
        raise ShiftPayError("จำนวนชั่วโมง OT ต้องไม่เกิน 24 ชั่วโมงต่อวัน")
    d = parse_date(args.date)
    key = d.isoformat()
    data = load_data()
    e = get_day(data, key)
    holiday = bool(args.holiday) or e.get("kind") == "holiday"
    field = "ot_holiday" if holiday else "ot"
    e[field] = round(float(e.get(field) or 0) + hours, 4)
    if e.get("kind") is None:
        e["kind"] = "holiday" if holiday else "work"
    add_note(e, args.note)
    save_data(data)
    label = "OT วันหยุดนักขัตฤกษ์" if holiday else "OT"
    print("✔ เพิ่ม %s %s ชม. วันที่ %s (%s) — รวมวันนี้ %s ชม."
          % (label, num(hours), thai_date(d), key, num(e[field])))


def cmd_off(args):
    d = parse_date(args.date)
    key = d.isoformat()
    data = load_data()
    e = get_day(data, key)
    e["kind"] = "off"
    e["shift"] = None
    add_note(e, args.note)
    save_data(data)
    print("✔ บันทึกวันหยุด วันที่ %s (%s)" % (thai_date(d), key))


def cmd_holiday(args):
    d = parse_date(args.date)
    key = d.isoformat()
    data = load_data()
    e = get_day(data, key)
    e["kind"] = "holiday"
    # OT ปกติที่เคยลงไว้ในวันนี้ ให้ย้ายเป็น OT วันหยุด
    if e.get("ot"):
        e["ot_holiday"] = round(float(e.get("ot_holiday") or 0) + float(e["ot"]), 4)
        e["ot"] = 0.0
    add_note(e, args.note)
    save_data(data)
    cfg = load_config()
    daily, _ = rates(cfg)
    print("✔ บันทึกทำงานวันหยุดนักขัตฤกษ์ วันที่ %s (%s)" % (thai_date(d), key))
    print("  ได้เงินเพิ่ม %s บาท (ค่าแรงรายวัน %s × %s)"
          % (money(daily * cfg["holiday_extra_multiplier"]), money(daily), num(cfg["holiday_extra_multiplier"])))


def _amount_cmd(args, field, label):
    amount = parse_number(args.amount, label)
    if amount <= 0:
        raise ShiftPayError("%s ต้องมากกว่า 0" % label)
    d = parse_date(args.date)
    key = d.isoformat()
    data = load_data()
    e = get_day(data, key)
    e[field] = round(float(e.get(field) or 0) + amount, 2)
    add_note(e, args.note)
    save_data(data)
    print("✔ บันทึก%s %s บาท วันที่ %s (%s) — รวมวันนี้ %s บาท"
          % (label, money(amount), thai_date(d), key, money(e[field])))


def cmd_bonus(args):
    _amount_cmd(args, "bonus", "รายรับเพิ่ม")


def cmd_deduct(args):
    _amount_cmd(args, "deduct", "รายการหัก")


def cmd_log(args):
    cfg = load_config()
    data = load_data()
    start, end = resolve_period(args.month, cfg)
    entries = entries_in_period(data, start, end)
    print(box_top("บันทึกกะงาน"))
    print(bl("รอบ %s ถึง %s" % (thai_date(start), thai_date(end))))
    print(box_bottom())
    if not entries:
        print("ยังไม่มีบันทึกในรอบนี้ ลองเริ่มด้วย: pay shift เช้า")
        return
    for key, e in entries:
        d = datetime.strptime(key, "%Y-%m-%d").date()
        wd = ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."][d.weekday()]
        print("%s %s  %s" % (key, wd, fmt_day_desc(e)))
        for n in e.get("notes") or []:
            print(" " * 15 + "หมายเหตุ: " + n)
    print("─" * 40)
    print("รวม %d รายการ" % len(entries))


def cmd_del(args):
    d = parse_date(args.date)
    key = d.isoformat()
    data = load_data()
    if key not in data["days"]:
        raise ShiftPayError("ไม่พบบันทึกของวันที่ %s" % key)
    old = data["days"].pop(key)
    save_data(data)
    print("✔ ลบบันทึกวันที่ %s (%s) แล้ว: %s" % (thai_date(d), key, fmt_day_desc(old)))


def cmd_sum(args):
    cfg = load_config()
    data = load_data()
    start, end = resolve_period(args.month, cfg)
    entries = entries_in_period(data, start, end)
    s = summarize(entries, cfg)
    cutoff = int(cfg.get("cutoff_day", 0) or 0)

    lines = [box_top("SHIFTPAY // สรุปเงินเดือน")]
    lines.append(bl("รอบ %s – %s" % (thai_date(start), thai_date(end))))
    lines.append(bl("(%s ถึง %s)%s" % (start.isoformat(), end.isoformat(),
                                     "" if not cutoff else "  ตัดรอบวันที่ %d" % cutoff)))
    lines.append(box_sep())
    lines.append(bl("[ กะงาน ]"))
    lines.append(box_row("กะเช้า", "%d วัน" % s["morning"]))
    lines.append(box_row("กะบ่าย", "%d วัน" % s["afternoon"]))
    lines.append(box_row("กะดึก", "%d วัน" % s["night"]))
    lines.append(box_row("วันหยุด", "%d วัน" % s["off"]))
    lines.append(box_row("ทำงานวันนักขัตฤกษ์", "%d วัน" % s["holiday"]))
    lines.append(box_row("วันทำงานที่บันทึก", "%d วัน" % s["work_days"]))
    lines.append(box_row("OT วันปกติ", "%s ชม." % num(s["ot_hours"])))
    lines.append(box_row("OT วันนักขัตฤกษ์", "%s ชม." % num(s["holiday_ot_hours"])))
    lines.append(box_sep())
    lines.append(bl("[ รายรับ ]"))
    lines.append(box_row("ฐานเงินเดือน", money(s["base"])))
    lines.append(box_row("ค่ากะดึก (%d × %s)" % (s["night"], num(cfg["night_shift_allowance"])), money(s["night_pay"])))
    lines.append(box_row("ค่า OT (%s ชม. × %s)" % (num(s["ot_hours"]), num(cfg["ot_multiplier"])), money(s["ot_pay"])))
    if s["holiday_ot_hours"]:
        lines.append(box_row("ค่า OT วันนักขัตฤกษ์ (%s ชม. × %s)" % (num(s["holiday_ot_hours"]), num(cfg["holiday_ot_multiplier"])),
                             money(s["holiday_ot_pay"])))
    lines.append(box_row("ค่าทำงานวันนักขัตฤกษ์ (%d วัน)" % s["holiday"], money(s["holiday_pay"])))
    lines.append(box_row("รายรับเพิ่ม", money(s["bonus"])))
    lines.append(box_row("รวมรายรับ", money(s["gross"])))
    lines.append(box_sep())
    lines.append(bl("[ รายการหัก ]"))
    lines.append(box_row("ประกันสังคม %s%% (สูงสุด %s)" % (num(cfg["social_security_rate"] * 100), num(cfg["social_security_cap"])),
                         money(s["sso"])))
    lines.append(box_row("รายการหักอื่นๆ", money(s["deduct_other"])))
    lines.append(box_row("รวมรายการหัก", money(s["total_deduct"])))
    lines.append(box_sep())
    lines.append(box_row("▶ ยอดสุทธิ (บาท)", money(s["net"])))
    lines.append(box_bottom())
    lines.append("ค่าแรงรายวัน %s | ค่าแรงรายชั่วโมง %s บาท" % (money(s["daily_rate"]), money(s["hourly_rate"])))
    lines.append("หมายเหตุ: วันนักขัตฤกษ์คิดเงินเพิ่มอีก %s เท่าของค่าแรงรายวัน"
                 % num(cfg["holiday_extra_multiplier"]))
    lines.append("ประกันสังคมคิดจากฐานเงินเดือนเท่านั้น ไม่รวม OT และค่ากะ")
    if not entries:
        lines.append("ยังไม่มีบันทึกในรอบนี้ จึงแสดงเฉพาะฐานเงินเดือนและประกันสังคม")
    print("\n".join(lines))


def _coerce_config(key, raw):
    if key not in DEFAULT_CONFIG:
        raise ShiftPayError("ไม่รู้จักค่าตั้ง '%s' (ดูรายชื่อได้ด้วย pay config)" % key)
    v = parse_number(raw, key)
    if key in INT_KEYS:
        if not float(v).is_integer():
            raise ShiftPayError("%s ต้องเป็นจำนวนเต็ม" % key)
        v = int(v)
    if key == "cutoff_day":
        if v < 0 or v > 28:
            raise ShiftPayError("cutoff_day ต้องอยู่ระหว่าง 0 ถึง 28")
    elif key in ("days_per_month", "hours_per_day"):
        if v <= 0:
            raise ShiftPayError("%s ต้องมากกว่า 0" % key)
    elif key == "social_security_rate":
        if v < 0 or v > 1:
            raise ShiftPayError("social_security_rate ต้องอยู่ระหว่าง 0 ถึง 1 (เช่น 0.05)")
    elif v < 0:
        raise ShiftPayError("%s ต้องไม่ติดลบ" % key)
    return v


def print_config(cfg):
    print(box_top("SHIFTPAY // ค่าตั้ง"))
    for k in DEFAULT_CONFIG:
        v = cfg[k]
        unit = CONFIG_INFO[k][0]
        print(box_row(k, "%s %s" % (num(v) if k != "base_salary" else money(v), unit)))
    print(box_bottom())
    daily, hourly = rates(cfg)
    print("ค่าแรงรายวัน = %s / %s = %s บาท" % (money(cfg["base_salary"]), num(cfg["days_per_month"]), money(daily)))
    print("ค่าแรงรายชั่วโมง = %s / %s = %s บาท" % (money(daily), num(cfg["hours_per_day"]), money(hourly)))
    cutoff = int(cfg["cutoff_day"])
    if cutoff:
        print("รอบเงินเดือน: วันที่ %d ของเดือนก่อน ถึงวันที่ %d ของเดือนนี้" % (cutoff + 1, cutoff))
    else:
        print("รอบเงินเดือน: วันที่ 1 ถึงสิ้นเดือน (เดือนปฏิทิน)")
    print()
    print("ความหมายของแต่ละค่า:")
    for k in DEFAULT_CONFIG:
        print("  %-24s %s" % (k, CONFIG_INFO[k][1]))
    print()
    print("แก้ไข: pay config --set night_shift_allowance=60 cutoff_day=20")
    print("คืนค่าเริ่มต้น: pay config --reset")
    print("ไฟล์ค่าตั้ง: %s" % config_path())


def cmd_config(args):
    if args.reset:
        save_config(dict(DEFAULT_CONFIG))
        print("✔ คืนค่าตั้งเริ่มต้นแล้ว")
        print_config(load_config())
        return
    if args.set:
        cfg = load_config()
        changes = []
        for item in args.set:
            if "=" not in item:
                raise ShiftPayError("รูปแบบไม่ถูกต้อง: '%s' (ใช้ key=value เช่น night_shift_allowance=60)" % item)
            k, raw = item.split("=", 1)
            k = k.strip()
            v = _coerce_config(k, raw.strip())
            cfg[k] = v
            changes.append((k, v))
        save_config(cfg)
        for k, v in changes:
            print("✔ ตั้ง %s = %s" % (k, num(v)))
        print()
    print_config(load_config())


CSV_HEADER = ["วันที่", "ประเภท", "กะ", "OT วันปกติ (ชม.)", "OT วันนักขัตฤกษ์ (ชม.)",
              "รายรับเพิ่ม (บาท)", "รายการหัก (บาท)", "หมายเหตุ"]


def cmd_export(args):
    cfg = load_config()
    data = load_data()
    start, end = resolve_period(args.month, cfg)
    entries = entries_in_period(data, start, end)
    out = args.output or "shiftpay_%s.csv" % end.strftime("%Y-%m")
    out = os.path.abspath(os.path.expanduser(out))
    parent = os.path.dirname(out)
    if parent and not os.path.isdir(parent):
        raise ShiftPayError("ไม่พบโฟลเดอร์ปลายทาง: %s" % parent)
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for key, e in entries:
            kind = KIND_TH.get(e.get("kind") or "", "")
            shift = SHIFT_TH.get(e.get("shift") or "", "")
            w.writerow([
                key, kind, shift,
                num(e.get("ot") or 0), num(e.get("ot_holiday") or 0),
                "%.2f" % float(e.get("bonus") or 0), "%.2f" % float(e.get("deduct") or 0),
                " | ".join(e.get("notes") or []),
            ])
        s = summarize(entries, cfg)
        w.writerow([])
        w.writerow(["สรุป", "%s ถึง %s" % (start.isoformat(), end.isoformat())])
        for label, val in (
            ("ฐานเงินเดือน", s["base"]), ("ค่ากะดึก", s["night_pay"]),
            ("ค่า OT", s["ot_pay"]), ("ค่า OT วันนักขัตฤกษ์", s["holiday_ot_pay"]),
            ("ค่าทำงานวันนักขัตฤกษ์", s["holiday_pay"]), ("รายรับเพิ่ม", s["bonus"]),
            ("รวมรายรับ", s["gross"]), ("ประกันสังคม", s["sso"]),
            ("รายการหักอื่นๆ", s["deduct_other"]), ("ยอดสุทธิ", s["net"]),
        ):
            w.writerow([label, "%.2f" % val])
    print("✔ ส่งออก %d รายการ ไปที่ %s" % (len(entries), out))
    print("  (ไฟล์ UTF-8 BOM เปิดใน Excel / Google Sheets แล้วภาษาไทยไม่เพี้ยน)")


# ---------------------------------------------------------------- CLI

class ThaiParser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(self.format_usage().replace("usage: ", "วิธีใช้: ").replace("DATE", "วันที่").replace("NOTE", "ข้อความ").replace("MONTH", "เดือน").replace("FILENAME", "ไฟล์"))
        message = message.replace("invalid choice", "ไม่มีตัวเลือกนี้").replace("choose from", "เลือกได้จาก")
        message = message.replace("the following arguments are required", "ต้องระบุ").replace("unrecognized arguments", "ไม่รู้จักตัวเลือก")
        message = message.replace("expected one argument", "ต้องใส่ค่าต่อท้าย")
        sys.stderr.write("ผิดพลาด: คำสั่งไม่ถูกต้อง — %s\n" % message)
        sys.stderr.write("ดูวิธีใช้ทั้งหมด: pay --help\n")
        sys.exit(2)

    def format_help(self):
        text = super().format_help()
        for en, th in (("usage: ", "วิธีใช้: "), ("positional arguments:", "คำสั่งและค่าที่ต้องใส่:"),
                       ("options:", "ตัวเลือก:"), ("DATE", "วันที่"), ("NOTE", "ข้อความ"),
                       ("MONTH", "เดือน"), ("FILENAME", "ไฟล์"), ("show this help message and exit", "แสดงวิธีใช้")):
            text = text.replace(en, th)
        return text


def _date_opts(p):
    p.add_argument("-d", "--date", help="วันที่ YYYY-MM-DD (ค่าเริ่มต้น = วันนี้, ใช้ 'เมื่อวาน' ได้)")
    p.add_argument("-n", "--note", help="หมายเหตุ")


def build_parser():
    p = ThaiParser(
        prog="pay",
        description="shiftpay — บันทึกกะงาน OT วันหยุด และสรุปเงินเดือนบน Termux",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""ตัวอย่าง:
  pay shift เช้า            บันทึกกะเช้าวันนี้
  pay shift ด -d 2026-12-25 บันทึกกะดึกย้อนหลัง
  pay ot 2                  เพิ่ม OT 2 ชั่วโมงวันนี้
  pay ot 1.5 --holiday      OT 1.5 ชั่วโมงในวันนักขัตฤกษ์
  pay off                   บันทึกวันหยุดวันนี้
  pay holiday               บันทึกว่ามาทำงานวันหยุดนักขัตฤกษ์
  pay bonus 500 -n เบี้ยขยัน
  pay deduct 100            บันทึกรายการหัก
  pay log                   ดูบันทึกของรอบนี้
  pay sum                   สรุปเงินเดือนรอบนี้
  pay sum -m 2026-11        สรุปเงินเดือนรอบเดือนที่ระบุ
  pay del 2026-12-25        ลบบันทึกของวันนั้น
  pay export                ส่งออกเป็นไฟล์ CSV
  pay config                ดูค่าตั้ง
""",
        add_help=False,
    )
    p.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    p.add_argument("-v", "--version", action="version", version="shiftpay " + VERSION, help="แสดงเวอร์ชัน")
    sub = p.add_subparsers(dest="cmd", metavar="คำสั่ง", parser_class=ThaiParser)

    sp = sub.add_parser("shift", help="บันทึกกะ เช้า/บ่าย/ดึก", add_help=False)
    sp.add_argument("shift", help="เช้า บ่าย ดึก (หรือ ช บ ด)")
    _date_opts(sp)
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_shift)

    sp = sub.add_parser("ot", help="เพิ่มชั่วโมง OT", add_help=False)
    sp.add_argument("hours", help="จำนวนชั่วโมง เช่น 2 หรือ 1.5")
    _date_opts(sp)
    sp.add_argument("--holiday", action="store_true", help="คิดเป็น OT วันหยุดนักขัตฤกษ์ (เรท holiday_ot_multiplier)")
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_ot)

    sp = sub.add_parser("off", help="บันทึกวันหยุดประจำสัปดาห์", add_help=False)
    _date_opts(sp)
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_off)

    sp = sub.add_parser("holiday", help="บันทึกว่ามาทำงานวันหยุดนักขัตฤกษ์", add_help=False)
    _date_opts(sp)
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_holiday)

    sp = sub.add_parser("bonus", help="บันทึกรายรับเพิ่ม เช่น เบี้ยขยัน", add_help=False)
    sp.add_argument("amount", help="จำนวนเงิน (บาท)")
    _date_opts(sp)
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_bonus)

    sp = sub.add_parser("deduct", help="บันทึกรายการหักอื่นๆ", add_help=False)
    sp.add_argument("amount", help="จำนวนเงิน (บาท)")
    _date_opts(sp)
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_deduct)

    sp = sub.add_parser("log", help="ดูบันทึกของรอบเงินเดือน", add_help=False)
    sp.add_argument("-m", "--month", help="รอบเดือน YYYY-MM")
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_log)

    sp = sub.add_parser("del", help="ลบบันทึกของวันที่ระบุ", add_help=False)
    sp.add_argument("date", help="วันที่ YYYY-MM-DD")
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_del)

    sp = sub.add_parser("sum", aliases=["summary"], help="สรุปเงินเดือนของรอบ", add_help=False)
    sp.add_argument("-m", "--month", help="รอบเดือน YYYY-MM")
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_sum)

    sp = sub.add_parser("config", help="ดูหรือแก้ไขค่าตั้ง", add_help=False)
    sp.add_argument("--set", nargs="+", metavar="key=value", help="แก้ไขค่าตั้ง เช่น night_shift_allowance=60")
    sp.add_argument("--reset", action="store_true", help="คืนค่าตั้งเริ่มต้น")
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_config)

    sp = sub.add_parser("export", help="ส่งออกบันทึกเป็นไฟล์ CSV", add_help=False)
    sp.add_argument("-m", "--month", help="รอบเดือน YYYY-MM")
    sp.add_argument("-o", "--output", help="ชื่อไฟล์ปลายทาง")
    sp.add_argument("-h", "--help", action="help", help="แสดงวิธีใช้")
    sp.set_defaults(func=cmd_export)
    return p


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        # --help / --version / คำสั่งผิด จบด้วยรหัสออกตามปกติ
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    try:
        args.func(args)
    except ShiftPayError as e:
        sys.stderr.write("ผิดพลาด: %s\n" % e)
        return 1
    except KeyboardInterrupt:
        sys.stderr.write("\nยกเลิกแล้ว\n")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
