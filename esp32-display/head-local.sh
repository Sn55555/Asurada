#!/bin/bash
# Run in macOS Terminal with the Asurada ESP connected.
set -euo pipefail
cd "$(dirname "$0")"
esptool="$HOME/.platformio/penv/bin/esptool"
python="$HOME/.platformio/penv/bin/python"
image="firmware/.pio/build/amoled175c/firmware.bin"
port=""
host=""
flash=no
pair=no
serial_ip=no
while [ "${#}" -gt 0 ]; do
  case "$1" in
    --flash) flash=yes; pair=yes; shift ;;
    --pair) pair=yes; shift ;;
    --port) port="${2:?Specify a serial port}"; shift 2 ;;
    --host) host="${2:?Specify the ESP IP}"; shift 2 ;;
    --serial-ip) serial_ip=yes; shift ;;
    *) echo "Usage: bash head-local.sh [--flash | --pair] [--port /dev/cu.usbmodem…] [--host DEVICE_IP | --serial-ip]" >&2; exit 2 ;;
  esac
done

if [ -z "$port" ] && { [ "$pair" = yes ] || [ "$serial_ip" = yes ]; }; then
  candidates=(/dev/cu.usbmodem*)
  if [ "${#candidates[@]}" -ne 1 ] || [ ! -c "${candidates[0]}" ]; then
    echo '无法唯一确认 USB 串口，请指定 --port。' >&2
    exit 1
  fi
  port="${candidates[0]}"
fi

if [ "$flash" = yes ]; then
  test -r "$image" || { echo "找不到已编译固件 $image" >&2; exit 1; }
  chip=$("$esptool" --chip esp32s3 --port "$port" --after watchdog-reset --connect-attempts 2 read-mac)
  printf '%s\n' "$chip" | grep -qi 'a0:f2:62:e3:0a:04' || {
    echo '不是上次的 Asurada ESP，未写入。' >&2
    exit 1
  }
  "$esptool" --chip esp32s3 --port "$port" --baud 460800 --after watchdog-reset \
    write-flash 0x20000 "$image"
fi

if [ "$pair" = yes ]; then
  "$python" pair_head.py "$port"
fi

if [ -z "$host" ] && [ "$serial_ip" = yes ]; then
  host=$("$python" - "$port" <<'PY'
import re
import sys
import time
from pathlib import Path
import serial

deadline = time.monotonic() + 25
while time.monotonic() < deadline:
    candidates = sorted(Path("/dev").glob("cu.usbmodem*"))
    path = sys.argv[1] if Path(sys.argv[1]).exists() or len(candidates) != 1 else str(candidates[0])
    try:
        with serial.Serial(path, 115200, timeout=.25) as device:
            for _ in range(8):
                device.write(b"STATUS\n")
                line = device.readline().decode("utf-8", "replace").strip()
                match = re.match(r"STATUS ip=([\d.]+)\b", line)
                if match and match[1] != "0.0.0.0":
                    if "page=1" not in line or "mic=" not in line:
                        sys.exit("还没有运行机械头版固件，请先用 --flash 启动。")
                    print(line, file=sys.stderr)
                    print(match[1])
                    sys.exit(0)
    except serial.SerialException:
        time.sleep(.3)
sys.exit("未读到设备 Wi-Fi IP。若已连 Asurada-Display 热点，可追加 --host 192.168.4.1。")
PY
  )
fi

if ! ollama list | awk '$1 == "qwen3:8b" {found=1} END {exit !found}'; then
  echo '先启动 Ollama，并确认本机已安装 qwen3:8b。' >&2
  exit 1
fi
bash build-apple-speech.sh
if [ -n "$host" ]; then
  exec node stream.mjs --head-voice --host "$host"
fi
exec node stream.mjs --head-voice
