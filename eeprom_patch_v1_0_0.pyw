"""
EEPROM Patch Tool  v1.0.0  (2026-05-18)
DUT에 잘못 기록된 EEPROM 일부를 선택적으로 수정하는 GUI.
CP2112 USB-HID I2C 브릿지 기반 (SLABHIDtoSMBus.dll).
지원 표준: SFF-8472 / SFF-8636 / CMIS 5.2
"""
import tkinter as tk
from tkinter import ttk, messagebox
import threading, time, os, sys, logging, ctypes, csv, copy, json
from datetime import datetime

APP_NAME    = "EEPROM Patch Tool"
APP_VERSION = "1.0.0"
APP_DATE    = "2026-05-18"

# ── 경로 ──────────────────────────────────────────────────
def _app_dir():
    return os.path.dirname(os.path.abspath(
        sys.executable if getattr(sys, "frozen", False) else __file__))

SETTINGS_FILE = os.path.join(_app_dir(), "patch_settings.json")

def _read_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _write_settings(data):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logging.warning("설정 저장 실패: %s", e)

# ── Crash log ─────────────────────────────────────────────
def _setup_crash_log():
    p = os.path.join(_app_dir(), "patch_crash.log")
    h = logging.FileHandler(p, encoding="utf-8", mode="a")
    h.setLevel(logging.DEBUG)
    h.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    logging.getLogger().addHandler(h)
    logging.getLogger().setLevel(logging.DEBUG)

# ── Theme ─────────────────────────────────────────────────
T = {
    "bg1": "#f2f4f7",   # 메인 배경   - 연한 청회색
    "bg2": "#e4e7ec",   # 패널 배경   - 연한 회색
    "bg3": "#ffffff",   # 입력 필드   - 흰색
    "acc": "#1d6fa4",   # 액센트     - 중간 파랑
    "t1":  "#1a1f2e",   # 기본 텍스트 - 거의 검정
    "t2":  "#3a4560",   # 보조 텍스트 - 짙은 청회색
    "t3":  "#7c8594",   # 흐린 텍스트 - 중간 회색
    "red": "#b02020",   # 오류       - 진한 빨강
    "grn": "#1a7a3e",   # 성공       - 진한 초록
    "amb": "#b06810",   # 주의       - 진한 주황
}

# ── DLL ───────────────────────────────────────────────────
CP2112_VID = 0x10C4
CP2112_PID = 0xEA90

def _load_slab_dll():
    dirs = [_app_dir(),
            os.path.join(os.environ.get("SYSTEMROOT", "C:\\Windows"), "System32")]
    for d in dirs:
        p = os.path.join(d, "SLABHIDtoSMBus.dll")
        if os.path.exists(p):
            try:
                return True, ctypes.CDLL(p)
            except Exception:
                pass
    return False, None

HID_OK, _SLAB_DLL = _load_slab_dll()

# ── CP2112I2C ─────────────────────────────────────────────
class CP2112I2C:
    HID_SMBUS_SUCCESS              = 0x00
    HID_SMBUS_DEVICE_ALREADY_OPENED = 0x14
    XFER_COMPLETE = 0x02
    XFER_ERROR    = 0x03

    def __init__(self, device_index):
        if not HID_OK or _SLAB_DLL is None:
            raise RuntimeError("SLABHIDtoSMBus.dll 없음. 스크립트와 같은 폴더에 복사하세요.")
        self._dll    = _SLAB_DLL
        self._handle = ctypes.c_void_p(0)
        self._is_open = False
        status = self._dll.HidSmbus_Open(
            ctypes.byref(self._handle),
            ctypes.c_uint32(device_index),
            ctypes.c_uint16(CP2112_VID),
            ctypes.c_uint16(CP2112_PID))
        if status == self.HID_SMBUS_DEVICE_ALREADY_OPENED:
            for _ in range(3):
                time.sleep(0.05)
                status = self._dll.HidSmbus_Open(
                    ctypes.byref(self._handle),
                    ctypes.c_uint32(device_index),
                    ctypes.c_uint16(CP2112_VID),
                    ctypes.c_uint16(CP2112_PID))
                if status == self.HID_SMBUS_SUCCESS:
                    break
        if status != self.HID_SMBUS_SUCCESS:
            raise IOError(f"HidSmbus_Open 실패 (0x{status:02X})")
        self._is_open = True
        self._configure()

    def _configure(self):
        self._dll.HidSmbus_SetSmbusConfig(
            self._handle,
            ctypes.c_uint32(400000), ctypes.c_uint8(0x02),
            ctypes.c_int(0), ctypes.c_uint16(1000), ctypes.c_uint16(1000),
            ctypes.c_int(1), ctypes.c_uint16(3))

    def _check_open(self):
        if not self._is_open:
            raise IOError("CP2112 연결 안 됨. 재연결하세요.")

    def _wait_complete(self, timeout_ms=2000):
        self._check_open()
        deadline = time.time() + timeout_ms / 1000.0
        ts = ctypes.c_uint8(0); ds = ctypes.c_uint8(0)
        nr = ctypes.c_uint16(0); br = ctypes.c_uint16(0)
        while time.time() < deadline:
            self._dll.HidSmbus_TransferStatusRequest(self._handle)
            st = self._dll.HidSmbus_GetTransferStatusResponse(
                self._handle, ctypes.byref(ts), ctypes.byref(ds),
                ctypes.byref(nr), ctypes.byref(br))
            if st != self.HID_SMBUS_SUCCESS:
                raise IOError(f"GetTransferStatusResponse 실패 (0x{st:02X})")
            v = ts.value
            if v == self.XFER_COMPLETE: return br.value
            if v == self.XFER_ERROR:
                raise IOError(f"I2C 전송 오류 (S1=0x{ds.value:02X})")
            time.sleep(0.002)
        raise IOError(f"CP2112 타임아웃 ({timeout_ms}ms)")

    def close(self):
        self._is_open = False
        try: self._dll.HidSmbus_Close(self._handle)
        except Exception: pass

    def write_byte(self, i2c_8bit, reg, value):
        """바이트 1개 쓰기. EEPROM 쓰기 사이클 대기를 위한 ACK polling 포함."""
        self._check_open()
        buf = (ctypes.c_uint8 * 2)(reg & 0xFF, value & 0xFF)
        for attempt in range(10):   # 최대 10회 재시도 (100ms)
            st = self._dll.HidSmbus_WriteRequest(
                self._handle, ctypes.c_uint8(i2c_8bit & 0xFE),
                buf, ctypes.c_uint8(2))
            if st != self.HID_SMBUS_SUCCESS:
                raise IOError(f"WriteRequest 실패 (0x{st:02X})")
            try:
                self._wait_complete()
                return
            except IOError as e:
                if "S1=0x00" in str(e) and attempt < 9:
                    time.sleep(0.010)   # EEPROM 쓰기 사이클 대기 (10ms)
                    continue
                raise

    def write_burst(self, i2c_8bit, start_reg, data_list):
        for i, val in enumerate(data_list):
            self.write_byte(i2c_8bit, (start_reg + i) & 0xFF, val)

    def read_page(self, i2c_8bit, start_reg, num_bytes=128):
        self._check_open()
        target_addr = (ctypes.c_uint8 * 16)(start_reg & 0xFF)
        for attempt in range(10):   # EEPROM 쓰기 사이클 완료 대기 ACK polling
            st = self._dll.HidSmbus_AddressReadRequest(
                self._handle, ctypes.c_uint8(i2c_8bit & 0xFE),
                ctypes.c_uint16(num_bytes), ctypes.c_uint8(1), target_addr)
            if st != self.HID_SMBUS_SUCCESS:
                raise IOError(f"AddressReadRequest 실패 (0x{st:02X})")
            try:
                self._wait_complete()
                break
            except IOError as e:
                if "S1=0x00" in str(e) and attempt < 9:
                    time.sleep(0.010)
                    continue
                raise
        remaining = num_bytes; result = []
        while remaining > 0:
            chunk = min(remaining, 61)
            st_f = self._dll.HidSmbus_ForceReadResponse(
                self._handle, ctypes.c_uint16(chunk))
            if st_f != self.HID_SMBUS_SUCCESS: break
            rs  = ctypes.c_uint8(0)
            buf = (ctypes.c_uint8 * 61)()
            nr  = ctypes.c_uint8(0)
            st2 = self._dll.HidSmbus_GetReadResponse(
                self._handle, ctypes.byref(rs), buf,
                ctypes.c_uint8(61), ctypes.byref(nr))
            if st2 != self.HID_SMBUS_SUCCESS or nr.value == 0: break
            result.extend(buf[j] for j in range(nr.value))
            remaining -= nr.value
        while len(result) < num_bytes: result.append(0)
        return result[:num_bytes]

    def set_page(self, page_num):
        self.write_byte(0xA0, 0x7F, page_num)
        time.sleep(0.01)

    def set_gpio_config(self, direction, mode, function=0x00, clk_div=0x00):
        self._check_open()
        st = self._dll.HidSmbus_SetGpioConfig(
            self._handle,
            ctypes.c_uint8(direction),
            ctypes.c_uint8(mode),
            ctypes.c_uint8(function),
            ctypes.c_uint8(clk_div))
        if st != self.HID_SMBUS_SUCCESS:
            raise IOError(f"HidSmbus_SetGpioConfig 실패 (0x{st:02X})")

    def write_latch(self, latch_value, latch_mask=0xFF):
        self._check_open()
        st = self._dll.HidSmbus_WriteLatch(
            self._handle,
            ctypes.c_uint8(latch_value),
            ctypes.c_uint8(latch_mask))
        if st != self.HID_SMBUS_SUCCESS:
            raise IOError(f"HidSmbus_WriteLatch 실패 (0x{st:02X})")

    @staticmethod
    def list_devices():
        if not HID_OK or _SLAB_DLL is None: return []
        num = ctypes.c_uint32(0)
        _SLAB_DLL.HidSmbus_GetNumDevices(
            ctypes.byref(num),
            ctypes.c_uint16(CP2112_VID), ctypes.c_uint16(CP2112_PID))
        result = []
        for i in range(num.value):
            sn_buf = ctypes.create_string_buffer(260)
            _SLAB_DLL.HidSmbus_GetString(
                ctypes.c_uint32(i),
                ctypes.c_uint16(CP2112_VID), ctypes.c_uint16(CP2112_PID),
                sn_buf, ctypes.c_uint32(0x04))
            sn = sn_buf.value.decode("ascii", "ignore").strip()
            label = f"[{i}] CP2112"
            if sn: label += f"  S/N:{sn}"
            result.append({"label": label, "index": i})
        return result

# ── 표준별 페이지 설정 ────────────────────────────────────
# {key: (i2c_8bit, page_num_or_None, base_reg, display_label)}
# page_num=None → 페이지 선택 없이 직접 접근
SFF8472_PAGES = {
    "a0": (0xA0, None, 0x00, "A0h"),
    "a2": (0xA2, None, 0x00, "A2h"),
}
SFF8636_PAGES = {
    "lower": (0xA0, None, 0x00, "Lower"),
    "p00":   (0xA0, 0x00, 0x80, "P00h"),
    "p01":   (0xA0, 0x01, 0x80, "P01h"),
    "p02":   (0xA0, 0x02, 0x80, "P02h"),
    "p03":   (0xA0, 0x03, 0x80, "P03h"),
}
CMIS_PAGES = {
    "a0":  (0xA0, None, 0x00, "Lower(A0h)"),
    "p00": (0xA0, 0x00, 0x80, "P00h"),
    "p01": (0xA0, 0x01, 0x80, "P01h"),
    "p02": (0xA0, 0x02, 0x80, "P02h"),
    "p03": (0xA0, 0x03, 0x80, "P03h"),
    "p10": (0xA0, 0x10, 0x80, "P10h"),
    "p11": (0xA0, 0x11, 0x80, "P11h"),
}

# ── 필드 정의 ─────────────────────────────────────────────
# (표시명, page_key, start_idx(페이지 내), num_bytes, val_type)
# val_type: "ascii" | "hex"
SFF8472_FIELDS = [
    ("A0h - Vendor Name",    "a0",  20, 16, "ascii"),
    ("A0h - Vendor PN",      "a0",  40, 16, "ascii"),
    ("A0h - Vendor Rev",     "a0",  56,  4, "ascii"),
    ("A0h - Vendor SN",      "a0",  68, 16, "ascii"),
    ("A0h - Date Code",      "a0",  84,  8, "ascii"),
    ("A0h - Identifier",     "a0",   0,  1, "hex"),
    ("A0h - Connector",      "a0",   2,  1, "hex"),
    ("A0h - Wavelength",     "a0",  60,  2, "hex"),
    ("A0h - Rate Nom",       "a0",  12,  1, "hex"),
    ("A0h - Diag Mon Type",  "a0",  92,  1, "hex"),
    ("A0h - SFF-8472 Comp",  "a0",  94,  1, "hex"),
    ("A2h - Vendor Spec",    "a2", 120,  8, "hex"),
]
SFF8636_FIELDS = [
    ("P00h - Vendor Name",   "p00", 20, 16, "ascii"),
    ("P00h - Vendor PN",     "p00", 40, 16, "ascii"),
    ("P00h - Vendor Rev",    "p00", 56,  2, "ascii"),
    ("P00h - Vendor SN",     "p00", 68, 16, "ascii"),
    ("P00h - Date Code",     "p00", 84,  8, "ascii"),
    ("P00h - Identifier",    "p00",  0,  1, "hex"),
    ("P00h - Connector",     "p00", 19,  1, "hex"),
    ("P00h - Wavelength",    "p00", 66,  2, "hex"),
    ("Lower - Vendor Spec",  "lower", 120, 8, "hex"),
]
CMIS_FIELDS = [
    ("P00h - Vendor Name",   "p00",  1, 16, "ascii"),
    ("P00h - Vendor PN",     "p00", 20, 16, "ascii"),
    ("P00h - Vendor Rev",    "p00", 36,  2, "ascii"),
    ("P00h - Vendor SN",     "p00", 38, 16, "ascii"),
    ("P00h - Date Code",     "p00", 54,  8, "ascii"),
    ("P00h - CLEI Code",     "p00", 62, 10, "ascii"),
    ("P00h - Identifier",    "p00",  0,  1, "hex"),
    ("P00h - Connector",     "p00", 75,  1, "hex"),
]

# ── S/N 위치 ──────────────────────────────────────────────
# (page_key, start_idx, num_bytes)
SFF8472_SN = ("a0",  68, 16)
SFF8636_SN = ("p00", 68, 16)
CMIS_SN    = ("p00", 38, 16)

# ── Password 주소 ─────────────────────────────────────────
# 빛과전자 기본 PW 값 (4C 54 44 4B = "LTDK")
LTDK_PW = [0x4C, 0x54, 0x44, 0x4B]
# PW 레지스터 주소 / I2C (표준별 고정값)
# SFF-8472: A2h 공간, reg 7B~7E  (확인됨)
# SFF-8636: A0h 공간, reg 7B~7E
# CMIS:     A0h 공간, reg 7A~7D
SFF8472_PW_ADDRS = [0x7B, 0x7C, 0x7D, 0x7E];  SFF8472_PW_I2C = 0xA2
SFF8636_PW_ADDRS = [0x7B, 0x7C, 0x7D, 0x7E];  SFF8636_PW_I2C = 0xA0
CMIS_PW_ADDRS    = [0x7A, 0x7B, 0x7C, 0x7D];  CMIS_PW_I2C    = 0xA0

# ── 체크섬 계산 ────────────────────────────────────────────
def _calc_cc_8472(page_cache):
    """SFF-8472 A0h CC 재계산. 반환: {(pk, idx): new_val}"""
    updates = {}
    a0 = page_cache.get("a0")
    if a0 and len(a0) >= 96:
        cb = sum(a0[0:63]) & 0xFF
        ce = sum(a0[64:95]) & 0xFF
        if a0[63] != cb: updates[("a0", 63)] = cb
        if a0[95] != ce: updates[("a0", 95)] = ce
    return updates

def _calc_cc_8636(page_cache):
    """SFF-8636 P00h CC 재계산."""
    updates = {}
    p00 = page_cache.get("p00")
    if p00 and len(p00) >= 96:
        cb = sum(p00[0:63]) & 0xFF
        ce = sum(p00[64:95]) & 0xFF
        if p00[63] != cb: updates[("p00", 63)] = cb
        if p00[95] != ce: updates[("p00", 95)] = ce
    return updates

def _calc_cc_cmis(page_cache):
    """CMIS P01h/P02h 체크섬 재계산. P00h는 모듈이 자체 계산하므로 제외."""
    updates = {}
    p01 = page_cache.get("p01")
    if p01 and len(p01) >= 128:
        cs = sum(p01[2:127]) & 0xFF
        if p01[127] != cs: updates[("p01", 127)] = cs
    p02 = page_cache.get("p02")
    if p02 and len(p02) >= 128:
        cs = sum(p02[0:127]) & 0xFF
        if p02[127] != cs: updates[("p02", 127)] = cs
    return updates

# ── 로그 기록 ──────────────────────────────────────────────
def write_patch_log(std_name, sn, entries):
    """entries: list of (page_key, addr, field_name, old_str, new_str)"""
    log_path = os.path.join(_app_dir(), "eeprom_patch_log.csv")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = ["DateTime", "Standard", "S/N", "Page", "Address", "Field", "OldValue", "NewValue"]
    try:
        write_header = not os.path.exists(log_path)
        with open(log_path, "a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if write_header:
                w.writerow(header)
            for pk, addr, fname, old_s, new_s in entries:
                w.writerow([now, std_name, sn, pk, f"0x{addr:02X}", fname, old_s, new_s])
    except Exception as e:
        logging.error(f"Log 기록 오류: {e}")

# ── 유틸 ──────────────────────────────────────────────────
def _parse_hex_str(s):
    """'4C 54 44 4B' 또는 '4C544B' 형식 파싱. 실패 시 None."""
    s = s.strip()
    if not s: return None
    parts = s.split() if " " in s else [s[i:i+2] for i in range(0, len(s), 2)]
    try:
        return [int(b, 16) & 0xFF for b in parts if b]
    except ValueError:
        return None

def _bytes_to_hex_str(data):
    return " ".join(f"{b:02X}" for b in data)

def _bytes_to_disp(data, val_type):
    h = _bytes_to_hex_str(data)
    if val_type == "ascii":
        asc = "".join(chr(b) if 0x20 <= b <= 0x7E else "." for b in data).rstrip()
        return f"{h}  [{asc}]"
    return h

def _page_key_from_label(label, pages_cfg):
    for k, (_, _, _, lbl) in pages_cfg.items():
        if lbl == label:
            return k
    return list(pages_cfg.keys())[0]

# ── PatchRow ───────────────────────────────────────────────
class PatchRow:
    """패치 테이블의 한 행."""

    def __init__(self, parent, std_cfg, on_delete_cb, bg_color):
        self.std    = std_cfg
        self._del   = on_delete_cb
        self.bg     = bg_color
        self.frame  = tk.Frame(parent, bg=bg_color, pady=1)
        self.frame.pack(fill="x", padx=2, pady=1)

        fnt = ("Consolas", 9)
        entry_bg = T["bg3"]; fg = T["t1"]

        # ── 순번 ──
        self.num_lbl = tk.Label(self.frame, text="", bg=bg_color,
                                fg=T["t3"], font=fnt, width=3, anchor="e")
        self.num_lbl.pack(side="left", padx=(2, 4))

        # ── Type 선택 ──
        self.type_var = tk.StringVar(value="Hex")
        self.type_cb  = ttk.Combobox(self.frame, textvariable=self.type_var,
                                      values=["Hex", "Field"],
                                      state="readonly", width=6, font=fnt)
        self.type_cb.pack(side="left", padx=(2, 0))
        self.type_cb.bind("<<ComboboxSelected>>", lambda e: self._switch_type())

        # ── Hex 설정 프레임 ──
        self.hex_fr  = tk.Frame(self.frame, bg=bg_color)
        page_labels  = [cfg[3] for cfg in std_cfg["pages"].values()]
        self.page_var = tk.StringVar(value=page_labels[0])
        ttk.Combobox(self.hex_fr, textvariable=self.page_var,
                     values=page_labels, state="readonly",
                     width=11, font=fnt).pack(side="left", padx=2)
        tk.Label(self.hex_fr, text="0x", bg=bg_color,
                 fg=T["t3"], font=fnt).pack(side="left")
        self.addr_var = tk.StringVar(value="00")
        tk.Entry(self.hex_fr, textvariable=self.addr_var, width=4,
                 bg=entry_bg, fg=fg, font=fnt,
                 insertbackground=fg).pack(side="left", padx=(0, 2))

        # ── Field 설정 프레임 ──
        self.fld_fr  = tk.Frame(self.frame, bg=bg_color)
        fld_names    = [f[0] for f in std_cfg["fields"]]
        self.fld_var = tk.StringVar(value=fld_names[0] if fld_names else "")
        ttk.Combobox(self.fld_fr, textvariable=self.fld_var,
                     values=fld_names, state="readonly",
                     width=28, font=fnt).pack(side="left", padx=2)

        # ── 현재값 ──
        tk.Label(self.frame, text="현재:", bg=bg_color,
                 fg=T["t3"], font=fnt).pack(side="left", padx=(6, 0))
        self.cur_var = tk.StringVar(value="-")
        self.cur_lbl = tk.Label(self.frame, textvariable=self.cur_var,
                                bg=bg_color, fg=T["amb"],
                                font=fnt, width=30, anchor="w")
        self.cur_lbl.pack(side="left", padx=2)

        # ── 수정값 ──
        tk.Label(self.frame, text="→", bg=bg_color,
                 fg=T["t3"], font=fnt).pack(side="left", padx=2)
        self.new_var = tk.StringVar(value="")
        tk.Entry(self.frame, textvariable=self.new_var, width=30,
                 bg=entry_bg, fg=fg, font=fnt,
                 insertbackground=fg).pack(side="left", padx=2)

        # ── 삭제 버튼 ──
        tk.Button(self.frame, text="✕", command=self._del,
                  bg=T["bg3"], fg=T["red"], font=fnt,
                  relief="flat", cursor="hand2",
                  width=2).pack(side="left", padx=(4, 2))

        self._switch_type()

    def _switch_type(self):
        t = self.type_var.get()
        self.hex_fr.pack_forget()
        self.fld_fr.pack_forget()
        if t == "Hex":
            self.hex_fr.pack(side="left", after=self.type_cb)
        else:
            self.fld_fr.pack(side="left", after=self.type_cb)

    def get_spec(self):
        """(type, page_key, start_idx, num_bytes, val_type) 반환. 오류 시 None."""
        t = self.type_var.get()
        if t == "Field":
            name = self.fld_var.get()
            for fd in self.std["fields"]:
                if fd[0] == name:
                    return ("field", fd[1], fd[2], fd[3], fd[4])
            return None
        else:
            pk = _page_key_from_label(self.page_var.get(), self.std["pages"])
            try:
                addr = int(self.addr_var.get().strip().lstrip("0x").rstrip("hH") or "0", 16)
            except ValueError:
                return None
            new_s = self.new_var.get().strip()
            parsed = _parse_hex_str(new_s)
            length = len(parsed) if parsed else 1
            return ("hex", pk, addr, length, "hex")

    def set_current(self, data_bytes, val_type):
        self.cur_var.set(_bytes_to_disp(data_bytes, val_type) if data_bytes else "-")

    def get_new_bytes(self):
        """입력된 수정값을 bytes list로 변환. 오류 시 None."""
        spec = self.get_spec()
        if spec is None:
            return None
        t, pk, start, length, vtype = spec
        s = self.new_var.get().strip()
        if not s:
            return None
        if vtype == "ascii" and self.type_var.get() == "Field":
            # ASCII 텍스트 → 패딩
            encoded = [ord(c) & 0xFF for c in s[:length]]
            while len(encoded) < length:
                encoded.append(0x20)  # 공백 패딩
            return encoded
        else:
            return _parse_hex_str(s)

    def set_num(self, n: int):
        self.num_lbl.config(text=str(n))

    def destroy(self):
        self.frame.destroy()


# ── I2C 페이지 읽기 헬퍼 ──────────────────────────────────
def _read_i2c_range(conn, pages_cfg, page_key, start_idx, num_bytes):
    """pages_cfg에서 page_key에 해당하는 range 읽기. 반환: bytes list."""
    i2c, page_num, base_reg, _ = pages_cfg[page_key]
    if page_num is not None:
        conn.set_page(page_num)
        raw = conn.read_page(0xA0, base_reg + start_idx, num_bytes)
    else:
        raw = conn.read_page(i2c, base_reg + start_idx, num_bytes)
    return raw

def _read_full_page(conn, pages_cfg, page_key):
    """페이지 전체(128 or 256 bytes) 읽기."""
    i2c, page_num, base_reg, _ = pages_cfg[page_key]
    size = 256 if page_num is None and i2c in (0xA0, 0xA2) and base_reg == 0x00 else 128
    # SFF-8472 A0h/A2h는 256, 나머지(SFF-8636 lower, CMIS a0 포함)는 128
    if page_key in ("a0", "a2") and i2c != 0xA0:
        # SFF-8472 A2h
        size = 256
    if page_key == "a2":
        size = 256
    if page_num is not None:
        conn.set_page(page_num)
        return conn.read_page(0xA0, 0x80, 128)
    else:
        return conn.read_page(i2c, 0x00, size)


# ── StandardTab ────────────────────────────────────────────
class StandardTab(tk.Frame):
    """SFF-8472 / SFF-8636 / CMIS 공통 탭 클래스."""

    def __init__(self, parent, std_name, pages_cfg, fields,
                 pw_addrs, pw_i2c, sn_loc, calc_cc_fn):
        super().__init__(parent, bg=T["bg1"])
        self.std_name  = std_name
        self.pages_cfg = pages_cfg
        self.fields    = fields
        self.pw_addrs  = pw_addrs   # list of 4 reg addrs
        self.pw_i2c    = pw_i2c     # 8-bit I2C address for PW write
        self.sn_loc    = sn_loc     # (page_key, start, length)
        self.calc_cc   = calc_cc_fn

        self._std_cfg = {"pages": pages_cfg, "fields": fields}
        self._rows: list[PatchRow] = []
        self._device_index = -1
        self._busy = False

        self._build()

    # ── UI 구성 ────────────────────────────────────────────
    def _build(self):
        fnt   = ("Consolas", 10)
        fnt_s = ("Consolas",  9)
        bg1   = T["bg1"]; bg2 = T["bg2"]; bg3 = T["bg3"]
        acc   = T["acc"];  t1  = T["t1"];  t3  = T["t3"]

        # ── 연결 영역 ──
        conn_fr = tk.LabelFrame(self, text=" 연결 ", font=fnt,
                                bg=bg1, fg=acc, padx=8, pady=6)
        conn_fr.pack(fill="x", padx=10, pady=(8, 4))

        tk.Label(conn_fr, text="장치:", bg=bg1, fg=t1, font=fnt_s).pack(side="left")
        self.dev_var = tk.StringVar()
        self.dev_cb  = ttk.Combobox(conn_fr, textvariable=self.dev_var,
                                     state="readonly", width=28, font=fnt_s)
        self.dev_cb.pack(side="left", padx=4)
        tk.Button(conn_fr, text="새로고침", command=self._refresh_devices,
                  bg=bg3, fg=t1, font=fnt_s, relief="flat",
                  cursor="hand2").pack(side="left", padx=2)

        self.conn_btn = tk.Button(conn_fr, text="연결", command=self._toggle_connect,
                                   bg=T["grn"], fg="#ffffff", font=fnt_s,
                                   relief="flat", cursor="hand2", width=6)
        self.conn_btn.pack(side="left", padx=6)

        tk.Label(conn_fr, text="I2C:", bg=bg1, fg=t3, font=fnt_s).pack(side="left")
        self.i2c_var = tk.StringVar(value="50")
        tk.Entry(conn_fr, textvariable=self.i2c_var, width=4,
                 bg=bg3, fg=t1, font=fnt_s, insertbackground=t1).pack(side="left")
        tk.Label(conn_fr, text="h (7-bit)", bg=bg1,
                 fg=t3, font=fnt_s).pack(side="left", padx=(0, 8))

        self.conn_status = tk.Label(conn_fr, text="● 연결 안 됨",
                                     bg=bg1, fg=T["red"], font=fnt_s)
        self.conn_status.pack(side="left", padx=8)

        tk.Label(conn_fr, text="|", bg=bg1, fg=t3, font=fnt_s).pack(side="left", padx=4)
        self.evb_status = tk.Label(conn_fr, text="● EVB Not Ready",
                                    bg=bg1, fg=T["t3"], font=fnt_s)
        self.evb_status.pack(side="left")

        # ── Password 영역 ──
        pw_fr = tk.LabelFrame(self, text=" Password ", font=fnt,
                               bg=bg1, fg=acc, padx=8, pady=6)
        pw_fr.pack(fill="x", padx=10, pady=4)

        self.pw_type_var = tk.StringVar(value="ltdk")
        tk.Radiobutton(pw_fr, text="빛과전자 (4C 54 44 4B)",
                       variable=self.pw_type_var, value="ltdk",
                       command=self._on_pw_type,
                       bg=bg1, fg=t1, selectcolor=bg3, font=fnt_s,
                       activebackground=bg1).pack(side="left", padx=4)
        tk.Radiobutton(pw_fr, text="ODM:",
                       variable=self.pw_type_var, value="odm",
                       command=self._on_pw_type,
                       bg=bg1, fg=t1, selectcolor=bg3, font=fnt_s,
                       activebackground=bg1).pack(side="left", padx=(12, 2))

        self.odm_fr = tk.Frame(pw_fr, bg=bg1)
        self.odm_fr.pack(side="left")
        self._odm_vars = []
        for _ in range(4):
            v = tk.StringVar(value="00")
            self._odm_vars.append(v)
            tk.Entry(self.odm_fr, textvariable=v, width=4,
                     bg=bg3, fg=t1, font=fnt_s,
                     insertbackground=t1).pack(side="left", padx=1)

        tk.Label(pw_fr, text="  ", bg=bg1).pack(side="left")
        self.pw_use_var = tk.BooleanVar(value=True)
        tk.Checkbutton(pw_fr, text="Write 시 PW Unlock 실행",
                       variable=self.pw_use_var,
                       bg=bg1, fg=t1, selectcolor=bg3, font=fnt_s,
                       activebackground=bg1).pack(side="left", padx=4)

        self._on_pw_type()

        # ── 테이블 헤더 ──
        hdr_fr = tk.Frame(self, bg=bg2, pady=2)
        hdr_fr.pack(fill="x", padx=10, pady=(6, 0))
        for text, w in [("#", 3), ("유형", 7), ("페이지 / 필드", 32),
                         ("현재값", 30), ("수정값", 30)]:
            tk.Label(hdr_fr, text=text, bg=bg2, fg=acc,
                     font=("Consolas", 9, "bold"),
                     width=w, anchor="w").pack(side="left", padx=2)

        # ── 스크롤 가능 행 영역 ──
        self.canvas_fr = tk.Frame(self, bg=bg1)
        self.canvas_fr.pack(fill="both", expand=True, padx=10)

        self.canvas = tk.Canvas(self.canvas_fr, bg=bg1, highlightthickness=0,
                                 height=280)
        vsb = ttk.Scrollbar(self.canvas_fr, orient="vertical",
                             command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.rows_fr = tk.Frame(self.canvas, bg=bg1)
        self._canvas_win = self.canvas.create_window(
            (0, 0), window=self.rows_fr, anchor="nw")
        self.rows_fr.bind("<Configure>", self._on_rows_resize)
        self.canvas.bind("<Configure>",
                         lambda e: self.canvas.itemconfig(
                             self._canvas_win, width=e.width))
        self.canvas.bind("<MouseWheel>",
                         lambda e: self.canvas.yview_scroll(
                             -1 * (e.delta // 120), "units"))

        # ── 추가 버튼 ──
        add_fr = tk.Frame(self, bg=bg1)
        add_fr.pack(fill="x", padx=10, pady=4)
        tk.Button(add_fr, text="＋ 항목 추가", command=self._add_row,
                  bg=T["acc"], fg="#ffffff", font=fnt_s, relief="flat",
                  cursor="hand2", padx=8).pack(side="left")

        # ── 작업 버튼 ──
        act_fr = tk.Frame(self, bg=bg1)
        act_fr.pack(fill="x", padx=10, pady=(2, 8))

        self.read_btn = tk.Button(act_fr, text="▼ Read All",
                                   command=self._read_all,
                                   bg=bg3, fg=t1, font=fnt,
                                   relief="flat", cursor="hand2",
                                   padx=12, pady=4)
        self.read_btn.pack(side="left", padx=(0, 6))

        self.write_btn = tk.Button(act_fr, text="▲ Write All",
                                    command=self._write_all,
                                    bg=T["acc"], fg="#ffffff", font=fnt,
                                    relief="flat", cursor="hand2",
                                    padx=12, pady=4)
        self.write_btn.pack(side="left")

        self.status_lbl = tk.Label(act_fr, text="", bg=bg1,
                                    fg=T["t2"], font=fnt_s)
        self.status_lbl.pack(side="left", padx=12)

        # 마지막 설정 복원 후 변경 시 자동 저장
        self._load_settings()
        self.pw_type_var.trace_add("write", self._save_settings)
        self.pw_use_var.trace_add("write", self._save_settings)
        for v in self._odm_vars:
            v.trace_add("write", self._save_settings)
        self.i2c_var.trace_add("write", self._save_settings)

        self._refresh_devices()
        self._add_row()   # 기본 1행

    def _on_rows_resize(self, _=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    # ── 장치 관리 ──────────────────────────────────────────
    def _refresh_devices(self):
        devs = CP2112I2C.list_devices()
        labels = [d["label"] for d in devs]
        self._devices = devs
        self.dev_cb["values"] = labels
        if labels:
            self.dev_cb.current(0)
        self._status("")

    # ── GPIO 상수 (기존 3종 GUI와 동일) ─────────────────────
    _GPIO_DIRECTION = 0x76   # GPIO 0,3,7=Input/OD  |  1,2,4,5,6=Output/PP
    _GPIO_MODE      = 0x76
    _GPIO_FUNCTION  = 0x00
    _GPIO_CLKDIV    = 0x00
    _GPIO_LATCH     = 0xB1   # ModseL=Low(active), LPMode=High

    def _toggle_connect(self):
        if self._device_index >= 0:
            self._device_index = -1
            self.conn_btn.config(text="연결", bg=T["grn"], fg="#ffffff")
            self.conn_status.config(text="● 연결 안 됨", fg=T["red"])
            self.evb_status.config(text="● EVB Not Ready", fg=T["t3"])
            self._status("")
        else:
            self._connect()

    def _connect(self):
        sel = self.dev_cb.current()
        if sel < 0 or not self._devices:
            messagebox.showwarning("장치 없음", "장치를 선택하세요.", parent=self)
            return
        idx = self._devices[sel]["index"]
        try:
            conn = CP2112I2C(idx)
            # EVB Ready: GPIO 설정 (연결 즉시 자동 적용)
            conn.set_gpio_config(
                self._GPIO_DIRECTION,
                self._GPIO_MODE,
                self._GPIO_FUNCTION,
                self._GPIO_CLKDIV)
            conn.write_latch(self._GPIO_LATCH, 0xFF)
            conn.close()
            self._device_index = idx
            self.conn_btn.config(text="연결 해제", bg=T["red"], fg="#ffffff")
            self.conn_status.config(
                text=f"● 연결됨  [{self.dev_cb.get()}]", fg=T["grn"])
            self.evb_status.config(text="● EVB Ready", fg=T["acc"])
        except Exception as e:
            messagebox.showerror("연결 오류", str(e), parent=self)
            self._device_index = -1
            self.evb_status.config(text="● EVB 설정 실패", fg=T["red"])

    def _open_conn(self):
        return CP2112I2C(self._device_index)

    def _close_conn(self, conn):
        if conn:
            try: conn.close()
            except: pass

    # ── PW 관련 ────────────────────────────────────────────
    def _on_pw_type(self):
        t = self.pw_type_var.get()
        state = "normal" if t == "odm" else "disabled"
        for child in self.odm_fr.winfo_children():
            try: child.config(state=state)
            except: pass

    def _save_settings(self, *_):
        data = _read_settings()
        data[self.std_name] = {
            "pw_type": self.pw_type_var.get(),
            "odm_pw":  [v.get() for v in self._odm_vars],
            "i2c_addr": self.i2c_var.get(),
            "pw_use":  self.pw_use_var.get(),
        }
        _write_settings(data)

    def _load_settings(self):
        cfg = _read_settings().get(self.std_name, {})
        if "pw_type" in cfg:
            self.pw_type_var.set(cfg["pw_type"])
            self._on_pw_type()
        if "odm_pw" in cfg:
            for var, val in zip(self._odm_vars, cfg["odm_pw"]):
                var.set(val)
        if "i2c_addr" in cfg:
            self.i2c_var.set(cfg["i2c_addr"])
        if "pw_use" in cfg:
            self.pw_use_var.set(cfg["pw_use"])

    def _get_pw_bytes(self):
        if self.pw_type_var.get() == "ltdk":
            return LTDK_PW[:]
        vals = []
        for v in self._odm_vars:
            try:
                vals.append(int(v.get().strip(), 16) & 0xFF)
            except ValueError:
                raise ValueError(f"ODM PW 입력 오류: {v.get()!r}")
        return vals

    def _pw_unlock(self, conn):
        pw_vals  = self._get_pw_bytes()
        pw_hex   = " ".join(f"{v:02X}" for v in pw_vals)
        addr_hex = " ".join(f"{a:02X}" for a in self.pw_addrs)
        logging.info("PW Unlock: I2C=0x%02X  reg=[%s]  val=[%s]",
                     self.pw_i2c, addr_hex, pw_hex)
        for addr, val in zip(self.pw_addrs, pw_vals):
            conn.write_byte(self.pw_i2c, addr, val)
        time.sleep(0.01)

    def _get_i2c_7bit(self):
        try:
            return int(self.i2c_var.get().strip().rstrip("hH"), 16)
        except ValueError:
            return 0x50

    # ── 행 관리 ────────────────────────────────────────────
    def _renumber(self):
        for i, r in enumerate(self._rows, 1):
            r.set_num(i)

    def _add_row(self):
        idx = len(self._rows)
        bg = T["bg2"] if idx % 2 == 0 else T["bg3"]
        row = PatchRow(self.rows_fr, self._std_cfg, None, bg)
        row._del = lambda r=row: self._delete_row(r)
        # 삭제 버튼 재연결
        for child in row.frame.winfo_children():
            if isinstance(child, tk.Button) and child["text"] == "✕":
                child.config(command=row._del)
        self._rows.append(row)
        self._renumber()
        self.after(50, self._on_rows_resize)

    def _delete_row(self, row):
        if row in self._rows:
            self._rows.remove(row)
        row.destroy()
        self._renumber()
        self._on_rows_resize()

    # ── 상태 표시 ──────────────────────────────────────────
    def _status(self, msg, color=None):
        self.status_lbl.config(text=msg, fg=color or T["t2"])

    def _set_busy(self, busy):
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.read_btn.config(state=state)
        self.write_btn.config(state=state)

    # ── Read All ───────────────────────────────────────────
    def _read_all(self):
        if self._device_index < 0:
            messagebox.showwarning("연결 필요", "먼저 연결하세요.", parent=self)
            return
        if not self._rows:
            self._status("항목이 없습니다."); return
        if self._busy: return
        self._set_busy(True)
        self._status("읽는 중...", T["amb"])

        rows_snapshot = list(self._rows)

        def task():
            conn = None
            try:
                conn = self._open_conn()
                # 필요한 페이지 수집
                needed = {}  # {page_key: page_data}
                for row in rows_snapshot:
                    spec = row.get_spec()
                    if spec is None: continue
                    _, pk, start, length, vtype = spec
                    if pk not in needed:
                        data = _read_full_page(conn, self.pages_cfg, pk)
                        needed[pk] = data

                def update_ui():
                    for row in rows_snapshot:
                        spec = row.get_spec()
                        if spec is None:
                            row.set_current(None, "hex"); continue
                        _, pk, start, length, vtype = spec
                        data = needed.get(pk)
                        if data:
                            row.set_current(data[start:start + length], vtype)
                        else:
                            row.set_current(None, "hex")
                    self._status("Read 완료", T["grn"])
                    self._set_busy(False)

                self.after(0, update_ui)

            except Exception as e:
                _msg = str(e)
                logging.error("Read All 오류", exc_info=True)
                self.after(0, lambda m=_msg: (
                    self._status(f"Read 오류: {m}", T["red"]),
                    self._set_busy(False),
                    messagebox.showerror("Read 오류", m, parent=self)
                ))
            finally:
                self._close_conn(conn)

        threading.Thread(target=task, daemon=True).start()

    # ── Write All ──────────────────────────────────────────
    def _write_all(self):
        if self._device_index < 0:
            messagebox.showwarning("연결 필요", "먼저 연결하세요.", parent=self)
            return
        if not self._rows:
            self._status("항목이 없습니다."); return
        if self._busy: return

        # 유효성 검사
        write_items = []  # (pk, start, bytes_list, val_type, row)
        errors = []
        for i, row in enumerate(self._rows):
            spec = row.get_spec()
            if spec is None:
                errors.append(f"행 {i+1}: 설정 오류"); continue
            _, pk, start, length, vtype = spec
            new_bytes = row.get_new_bytes()
            if new_bytes is None:
                errors.append(f"행 {i+1}: 수정값 입력 오류"); continue
            write_items.append((pk, start, new_bytes, vtype, row))

        if errors:
            messagebox.showerror("입력 오류", "\n".join(errors), parent=self)
            return
        if not write_items:
            self._status("수정할 항목이 없습니다."); return

        # 확인 다이얼로그
        preview = f"[{self.std_name}] {len(write_items)}개 항목 수정\n\n"
        for pk, start, new_bytes, vtype, row in write_items[:8]:
            _, _, _, label = self.pages_cfg[pk]
            preview += f"  {label}  0x{start:02X}  ← {_bytes_to_hex_str(new_bytes)}\n"
        if len(write_items) > 8:
            preview += f"  ... 외 {len(write_items)-8}개\n"
        preview += "\n※ Password 자동 입력 후 쓰기를 진행합니다.\n되돌릴 수 없습니다. 계속하시겠습니까?"

        if not messagebox.askyesno("쓰기 확인", preview, parent=self):
            return

        self._set_busy(True)
        self._status("쓰는 중...", T["amb"])
        items_snapshot = list(write_items)

        def task():
            conn = None
            try:
                conn = self._open_conn()

                # ── 1. 체크섬 계산을 위해 변경 대상 페이지 읽기 (언락 전) ──
                affected_pks = {pk for pk, _, _, _, _ in items_snapshot}
                page_cache = {}
                for pk in affected_pks:
                    page_cache[pk] = list(_read_full_page(conn, self.pages_cfg, pk))

                # ── 2. 변경 적용 ──
                orig_cache = copy.deepcopy(page_cache)
                for pk, start, new_bytes, vtype, row in items_snapshot:
                    data = page_cache[pk]
                    for i, b in enumerate(new_bytes):
                        if start + i < len(data):
                            data[start + i] = b

                # ── 3. 체크섬 재계산 ──
                cc_updates = self.calc_cc(page_cache)
                for (pk, idx), val in cc_updates.items():
                    if pk in page_cache:
                        page_cache[pk][idx] = val

                # ── 4. Password Unlock (체크박스 선택 시에만) ──
                if self.pw_use_var.get():
                    try:
                        self._pw_unlock(conn)
                    except OSError as _pw_err:
                        logging.warning("PW unlock 실패 (계속 진행): %s", _pw_err)

                # ── 5. 쓰기 ──
                log_entries = []

                for pk, start, new_bytes, vtype, row in items_snapshot:
                    i2c, page_num, base_reg, label = self.pages_cfg[pk]
                    if page_num is not None:
                        conn.set_page(page_num)

                    orig = orig_cache.get(pk, [])
                    old_bytes = orig[start:start + len(new_bytes)]
                    old_str = _bytes_to_hex_str(old_bytes)
                    new_str = _bytes_to_hex_str(new_bytes)

                    eff_i2c = i2c if page_num is None else 0xA0
                    conn.write_burst(eff_i2c,
                                     base_reg + start,
                                     new_bytes)

                    # 필드명 결정
                    if row.type_var.get() == "Field":
                        fname = row.fld_var.get()
                    else:
                        fname = f"0x{start:02X}"

                    log_entries.append((pk, start + base_reg, fname, old_str, new_str))

                # CC 바이트 쓰기 (모듈이 자체 계산하면 NACK → 무시)
                for (pk, idx), val in cc_updates.items():
                    i2c, page_num, base_reg, _ = self.pages_cfg[pk]
                    if page_num is not None:
                        conn.set_page(page_num)
                    eff_i2c = i2c if page_num is None else 0xA0
                    try:
                        conn.write_byte(eff_i2c, base_reg + idx, val)
                    except OSError:
                        logging.warning("CC 0x%02X 쓰기 NACK (모듈 자체 계산)", base_reg + idx)

                # 페이지 복원
                conn.set_page(0) if any(
                    self.pages_cfg[pk][1] is not None
                    for pk in affected_pks) else None

                # ── 6. S/N 읽기 ──
                sn_pk, sn_start, sn_len = self.sn_loc
                sn_data = _read_i2c_range(conn, self.pages_cfg,
                                           sn_pk, sn_start, sn_len)
                sn_str = "".join(
                    chr(b) if 0x20 <= b <= 0x7E else "."
                    for b in sn_data).strip()

                # ── 7. 로그 기록 ──
                write_patch_log(self.std_name, sn_str, log_entries)

                def done():
                    self._status(f"✓ 쓰기 완료  S/N:{sn_str}  "
                                 f"(log 저장됨)", T["grn"])
                    self._set_busy(False)
                    # 현재값 갱신
                    for pk, start, new_bytes, vtype, row in items_snapshot:
                        row.set_current(new_bytes, vtype)

                self.after(0, done)

            except Exception as e:
                _msg = str(e)
                logging.error("Write All 오류", exc_info=True)
                self.after(0, lambda m=_msg: (
                    self._status(f"쓰기 오류: {m}", T["red"]),
                    self._set_busy(False),
                    messagebox.showerror("쓰기 오류", m, parent=self)
                ))
            finally:
                self._close_conn(conn)

        threading.Thread(target=task, daemon=True).start()


# ── 메인 App ────────────────────────────────────────────────
class EEPROMPatchApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME}  v{APP_VERSION}")
        self.configure(bg=T["bg1"])
        self.minsize(960, 600)
        self.geometry("1100x680")

        # 스타일
        style = ttk.Style(self)
        style.theme_use("default")
        style.configure("TNotebook",
                         background=T["bg1"], borderwidth=0)
        style.configure("TNotebook.Tab",
                         background=T["bg3"], foreground=T["t2"],
                         font=("Consolas", 10), padding=(12, 4))
        style.map("TNotebook.Tab",
                  background=[("selected", T["acc"])],
                  foreground=[("selected", T["bg1"])])
        style.configure("TCombobox",
                         fieldbackground=T["bg3"],
                         background=T["bg3"],
                         foreground=T["t1"],
                         arrowcolor=T["t1"],
                         selectbackground=T["acc"])
        style.map("TCombobox",
                  fieldbackground=[("readonly", T["bg3"])],
                  foreground=[("readonly", T["t1"])])
        style.configure("TScrollbar",
                         background=T["bg2"], troughcolor=T["bg1"],
                         arrowcolor=T["t3"])

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=6, pady=6)

        # ── SFF-8472 탭 ──
        tab_8472 = StandardTab(
            nb,
            std_name="SFF-8472",
            pages_cfg=SFF8472_PAGES,
            fields=SFF8472_FIELDS,
            pw_addrs=SFF8472_PW_ADDRS,
            pw_i2c=SFF8472_PW_I2C,
            sn_loc=SFF8472_SN,
            calc_cc_fn=_calc_cc_8472,
        )
        nb.add(tab_8472, text="  SFF-8472  ")

        # ── SFF-8636 탭 ──
        tab_8636 = StandardTab(
            nb,
            std_name="SFF-8636",
            pages_cfg=SFF8636_PAGES,
            fields=SFF8636_FIELDS,
            pw_addrs=SFF8636_PW_ADDRS,
            pw_i2c=SFF8636_PW_I2C,
            sn_loc=SFF8636_SN,
            calc_cc_fn=_calc_cc_8636,
        )
        nb.add(tab_8636, text="  SFF-8636  ")

        # ── CMIS 탭 ──
        tab_cmis = StandardTab(
            nb,
            std_name="CMIS",
            pages_cfg=CMIS_PAGES,
            fields=CMIS_FIELDS,
            pw_addrs=CMIS_PW_ADDRS,
            pw_i2c=CMIS_PW_I2C,
            sn_loc=CMIS_SN,
            calc_cc_fn=_calc_cc_cmis,
        )
        nb.add(tab_cmis, text="  CMIS  ")

        # ── 하단 상태바 ──
        bar = tk.Frame(self, bg=T["bg2"], height=22)
        bar.pack(fill="x", side="bottom")
        if not HID_OK:
            tk.Label(bar, text="⚠ SLABHIDtoSMBus.dll 없음",
                     bg=T["bg2"], fg=T["red"],
                     font=("Consolas", 8)).pack(side="left", padx=8)
        tk.Label(bar,
                 text=f"{APP_NAME}  v{APP_VERSION}  ({APP_DATE})  |  log: eeprom_patch_log.csv",
                 bg=T["bg2"], fg=T["t3"],
                 font=("Consolas", 8)).pack(side="right", padx=8)


# ── Entry Point ─────────────────────────────────────────────
if __name__ == "__main__":
    _setup_crash_log()
    app = EEPROMPatchApp()
    app.mainloop()
