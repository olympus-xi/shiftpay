#!/usr/bin/env bash
# ตัวติดตั้ง shiftpay สำหรับ Termux (ใช้บน Linux ทั่วไปได้ด้วย)
set -e

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$SRC_DIR/shiftpay.py"

if ! command -v python3 >/dev/null 2>&1; then
  echo "✖ ไม่พบ python3 กรุณาติดตั้งก่อนด้วย: pkg install -y python"
  exit 1
fi

chmod +x "$SCRIPT"

# เลือกโฟลเดอร์ปลายทาง: Termux ใช้ $PREFIX/bin, เครื่องอื่นใช้ ~/.local/bin
if [ -n "$PREFIX" ] && [ -d "$PREFIX/bin" ] && echo "$PREFIX" | grep -q "com.termux"; then
  BIN_DIR="$PREFIX/bin"
elif [ -n "$PREFIX" ] && [ -d "$PREFIX/bin" ] && [ -w "$PREFIX/bin" ]; then
  BIN_DIR="$PREFIX/bin"
else
  BIN_DIR="$HOME/.local/bin"
  mkdir -p "$BIN_DIR"
fi

if [ ! -w "$BIN_DIR" ]; then
  echo "✖ เขียนลง $BIN_DIR ไม่ได้"
  exit 1
fi

install_cmd() {
  local name="$1"
  local target="$BIN_DIR/$name"
  if [ -e "$target" ] && [ ! -L "$target" ]; then
    # มีไฟล์ชื่อเดียวกันที่ไม่ใช่ลิงก์ของเรา ให้สำรองไว้ก่อน
    if ! grep -q "shiftpay" "$target" 2>/dev/null; then
      mv "$target" "$target.bak-before-shiftpay"
      echo "ℹ สำรองคำสั่งเดิม $name ไว้ที่ $target.bak-before-shiftpay"
    fi
  fi
  rm -f "$target"
  ln -s "$SCRIPT" "$target"
}

install_cmd pay
install_cmd shiftpay

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    echo "ℹ $BIN_DIR ยังไม่อยู่ใน PATH ให้เพิ่มบรรทัดนี้ใน ~/.bashrc:"
    echo "   export PATH=\"$BIN_DIR:\$PATH\""
    ;;
esac

cat <<MSG

✔ ติดตั้ง shiftpay เรียบร้อยแล้ว!
  คำสั่ง: pay  (หรือ shiftpay)  →  $BIN_DIR/pay
  ข้อมูลจะเก็บไว้ที่ ~/.shiftpay/

ลองเริ่มใช้งาน:
  pay shift เช้า              บันทึกกะเช้าวันนี้
  pay shift ด -d 2026-12-25   บันทึกกะดึกย้อนหลัง
  pay ot 2                    เพิ่ม OT 2 ชั่วโมง
  pay off                     บันทึกวันหยุด
  pay holiday                 มาทำงานวันหยุดนักขัตฤกษ์
  pay bonus 500 -n เบี้ยขยัน   รายรับเพิ่ม
  pay sum                     สรุปเงินเดือนรอบนี้
  pay log                     ดูบันทึกทั้งหมดของรอบนี้
  pay config                  ดู/แก้ค่าตั้ง เช่น ค่ากะดึก วันตัดรอบ
  pay --help                  ดูคำสั่งทั้งหมด

ค่าเริ่มต้น: ฐานเงินเดือน 12,700 บาท | ค่ากะดึก 50 บาท/กะ | OT ×1.5
แก้ได้ทุกเมื่อ เช่น:  pay config --set night_shift_allowance=60

MSG
