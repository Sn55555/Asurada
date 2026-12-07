"""Install the local Mac pairing key over USB without printing the key."""
import os
from pathlib import Path
import secrets
import sys
import time
import serial

path = Path.home() / ".asurada" / "head-device.key"
path.parent.mkdir(mode=0o700, exist_ok=True)
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    pass
else:
    with os.fdopen(fd, "wb") as file:
        file.write(secrets.token_bytes(32))
key = path.read_bytes()
if len(key) != 32:
    sys.exit("Mac 配对文件损坏。")

deadline = time.monotonic() + 16
while time.monotonic() < deadline:
    devices = sorted(Path("/dev").glob("cu.usbmodem*"))
    port = sys.argv[1] if Path(sys.argv[1]).exists() or len(devices) != 1 else str(devices[0])
    try:
        with serial.Serial(port, 115200, timeout=.25) as device:
            device.write(b"PAIR\t" + key.hex().encode("ascii") + b"\n")
            for _ in range(5):
                reply = device.readline().strip()
                if reply == b"PAIRED":
                    print("ESP 配对成功，日常启动无需 USB。")
                    sys.exit(0)
                if reply == b"PAIR_FAILED":
                    sys.exit("ESP 无法保存配对。")
    except serial.SerialException:
        time.sleep(.4)
sys.exit("未收到 ESP 配对确认。确认已刷入新版，再运行 head-local.sh --pair。")
