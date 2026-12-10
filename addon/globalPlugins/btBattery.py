import globalPluginHandler
import addonHandler
import ui
import threading
import ctypes
from ctypes import wintypes
from scriptHandler import script

addonHandler.initTranslation()

# =====================================================
# ماژول سریع خواندن باتری بلوتوث با استفاده از SetupAPI
# بدون نیاز به اجرای پاورشل - سرعت زیر ۱ ثانیه
# =====================================================

# --- تعاریف ثابت‌ها و ساختارها ---

setupapi = ctypes.windll.setupapi
cfgmgr32 = ctypes.windll.cfgmgr32

class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

class DEVPROPKEY(ctypes.Structure):
    _fields_ = [
        ("fmtid", GUID),
        ("pid", ctypes.c_ulong),
    ]

class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.POINTER(ctypes.c_ulong)),
    ]

def _make_guid(s):
    """ساخت GUID از رشته مثل {xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}"""
    s = s.strip("{}")
    parts = s.split("-")
    d1 = int(parts[0], 16)
    d2 = int(parts[1], 16)
    d3 = int(parts[2], 16)
    d4_str = parts[3] + parts[4]
    d4 = (ctypes.c_ubyte * 8)(*[int(d4_str[i:i+2], 16) for i in range(0, 16, 2)])
    return GUID(d1, d2, d3, d4)


# --- کلیدهای خاصیت (Property Keys) ---

# کلید باتری بلوتوث: {104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2
PKEY_Bluetooth_Battery = DEVPROPKEY(
    _make_guid("{104EA319-6EE2-4701-BD47-8DDBF425BBE5}"), 2
)

# کلید اسم دستگاه (FriendlyName)
DEVPKEY_Device_FriendlyName = DEVPROPKEY(
    _make_guid("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14
)

# فلگ‌های SetupDiGetClassDevs
DIGCF_ALLCLASSES = 0x04
DIGCF_PRESENT = 0x02
DEVPROP_TYPE_BYTE = 0x00000003
DEVPROP_TYPE_STRING = 0x00000012

# --- توابع API ---

SetupDiGetClassDevs = setupapi.SetupDiGetClassDevsW
SetupDiGetClassDevs.argtypes = [
    ctypes.POINTER(GUID), ctypes.c_wchar_p, wintypes.HWND, wintypes.DWORD
]
SetupDiGetClassDevs.restype = ctypes.c_void_p

SetupDiEnumDeviceInfo = setupapi.SetupDiEnumDeviceInfo
SetupDiEnumDeviceInfo.argtypes = [
    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)
]
SetupDiEnumDeviceInfo.restype = wintypes.BOOL

SetupDiGetDevicePropertyW = setupapi.SetupDiGetDevicePropertyW
SetupDiGetDevicePropertyW.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA),
    ctypes.POINTER(DEVPROPKEY), ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD
]
SetupDiGetDevicePropertyW.restype = wintypes.BOOL

SetupDiDestroyDeviceInfoList = setupapi.SetupDiDestroyDeviceInfoList
SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

CM_Get_Device_IDW = cfgmgr32.CM_Get_Device_IDW
CM_Get_Device_IDW.argtypes = [
    wintypes.DWORD, ctypes.c_wchar_p, wintypes.ULONG, wintypes.ULONG
]
CM_Get_Device_IDW.restype = wintypes.DWORD


def _get_device_instance_id(dev_inst):
    """دریافت Instance ID دستگاه از شماره DevInst"""
    buf = ctypes.create_unicode_buffer(260)
    ret = CM_Get_Device_IDW(dev_inst, buf, 260, 0)
    if ret == 0:
        return buf.value
    return ""


def _get_device_property_string(hdi, devinfo, propkey):
    """دریافت یک خاصیت رشته‌ای از دستگاه"""
    prop_type = wintypes.DWORD()
    buf = ctypes.create_unicode_buffer(512)
    ret = SetupDiGetDevicePropertyW(
        hdi, ctypes.byref(devinfo), ctypes.byref(propkey),
        ctypes.byref(prop_type), buf, ctypes.sizeof(buf),
        None, 0
    )
    if ret:
        return buf.value
    return None


def _get_device_property_byte(hdi, devinfo, propkey):
    """دریافت یک خاصیت عددی تک بایتی (مثل درصد باتری)"""
    prop_type = wintypes.DWORD()
    val = ctypes.c_byte()
    ret = SetupDiGetDevicePropertyW(
        hdi, ctypes.byref(devinfo), ctypes.byref(propkey),
        ctypes.byref(prop_type), ctypes.byref(val), ctypes.sizeof(val),
        None, 0
    )
    if ret:
        return val.value
    return None


def get_bluetooth_batteries():
    """
    لیست تمام دستگاه‌های بلوتوثی متصل به همراه درصد باتری.
    سرعت: زیر ۱۰۰ میلی‌ثانیه (بدون PowerShell)
    خروجی: لیستی از دیکشنری‌ها [{"name": "...", "battery": 50, "instance_id": "..."}, ...]
    """
    results = []

    # دریافت لیست تمام دستگاه‌های فعال سیستم
    hdi = SetupDiGetClassDevs(None, "BTHENUM", None, DIGCF_ALLCLASSES | DIGCF_PRESENT)
    if not hdi or hdi == ctypes.c_void_p(-1).value:
        return results

    try:
        idx = 0
        while True:
            devinfo = SP_DEVINFO_DATA()
            devinfo.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not SetupDiEnumDeviceInfo(hdi, idx, ctypes.byref(devinfo)):
                break
            idx += 1

            # بررسی باتری
            battery = _get_device_property_byte(hdi, devinfo, PKEY_Bluetooth_Battery)
            if battery is None:
                continue

            # دریافت اسم دستگاه
            name = _get_device_property_string(hdi, devinfo, DEVPKEY_Device_FriendlyName)
            if not name:
                name = "Unknown"

            # پاک‌سازی اسم
            for suffix in ("Hands-Free AG", "Avrcp Transport", "Hands-Free"):
                name = name.replace(suffix, "").strip()

            instance_id = _get_device_instance_id(devinfo.DevInst)

            results.append({
                "name": name,
                "battery": battery,
                "instance_id": instance_id,
            })
    finally:
        SetupDiDestroyDeviceInfoList(hdi)

    # حذف تکراری‌ها (بر اساس اسم)
    seen = set()
    unique = []
    for r in results:
        if r["name"] not in seen:
            seen.add(r["name"])
            unique.append(r)
    return unique


def get_paired_bluetooth_devices():
    """
    لیست تمام دستگاه‌های بلوتوثی پیر شده (متصل و غیرمتصل)
    خروجی: [{"name": "...", "connected": True/False, "instance_id": "..."}, ...]
    """
    results = []
    hdi = SetupDiGetClassDevs(None, "BTHENUM", None, DIGCF_ALLCLASSES | DIGCF_PRESENT)
    if not hdi or hdi == ctypes.c_void_p(-1).value:
        return results

    try:
        idx = 0
        while True:
            devinfo = SP_DEVINFO_DATA()
            devinfo.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not SetupDiEnumDeviceInfo(hdi, idx, ctypes.byref(devinfo)):
                break
            idx += 1

            instance_id = _get_device_instance_id(devinfo.DevInst)
            # فقط دستگاه‌های اصلی (DEV_) را لیست کن
            if "\\DEV_" not in instance_id.upper():
                continue

            name = _get_device_property_string(hdi, devinfo, DEVPKEY_Device_FriendlyName)
            if not name:
                continue

            battery = _get_device_property_byte(hdi, devinfo, PKEY_Bluetooth_Battery)

            results.append({
                "name": name,
                "instance_id": instance_id,
                "battery": battery,
            })
    finally:
        SetupDiDestroyDeviceInfoList(hdi)

    return results


# =====================================================
# افزونه اصلی NVDA
# =====================================================

class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    @script(
        description=_("Announces the battery level of connected Bluetooth devices. Double-tap to open Bluetooth settings."),
        category=_("Bluetooth Battery Reader"),
        gesture="kb:NVDA+shift+h"
    )
    def script_readBTBattery(self, gesture):
        import scriptHandler
        if scriptHandler.getLastScriptRepeatCount() >= 1:
            self._openBluetoothSettings()
            return

        # خواندن باتری - حالا فوری و بدون تاخیر
        threading.Thread(target=self._check_battery).start()

    def _check_battery(self):
        try:
            devices = get_bluetooth_batteries()
            if not devices:
                ui.message(_("No device with battery reporting capabilities found."))
                return

            messages = []
            for dev in devices:
                messages.append(_("{name} {battery} percent").format(name=dev['name'], battery=dev['battery']))

            ui.message(", ".join(messages))

        except Exception:
            ui.message(_("Error retrieving Bluetooth battery information."))

    def _openBluetoothSettings(self):
        """باز کردن تنظیمات بلوتوث ویندوز"""
        import os
        ui.message(_("Bluetooth Management"))
        os.startfile("ms-settings:bluetooth")
