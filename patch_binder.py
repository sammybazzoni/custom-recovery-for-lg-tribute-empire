#!/usr/bin/env python3
"""Stop fastbootd and recovery using binder.

usage: patch_binder.py <lineage tree>

The phone's 3.18 kernel speaks binder protocol 7 and Android 17 needs 8, so any
program that opens binder aborts. fastbootd used it at startup, and recovery's
battery check uses it too. Neither has a helper service to talk to on this phone:
fastbootd runs without them, and recovery reads the battery from sysfs.
"""
import os, re, sys

BATTERY = '''BatteryInfo GetBatteryInfo() {
  // No binder on this kernel: read the battery driver directly.
  const std::string dir = "/sys/class/power_supply/battery/";
  std::string text;
  int capacity = 100;  // as upstream does when the battery cannot be read
  if (!android::base::ReadFileToString(dir + "capacity", &text) ||
      !android::base::ParseInt(android::base::Trim(text), &capacity, 0, 100)) {
    LOG(WARNING) << "Using fake battery capacity 100.";
    capacity = 100;
  }
  bool charging = true;  // an unreadable status counts as on charger, as upstream
  if (android::base::ReadFileToString(dir + "status", &text)) {
    const std::string status = android::base::Trim(text);
    charging = status != "Discharging" && status != "Not charging";
  }
  LOG(INFO) << "GetBatteryInfo() reporting charging " << charging << ", capacity " << capacity;
  return BatteryInfo{ charging, capacity };
}
'''

def edit(path, pattern, replacement):
    with open(path) as f:
        text = f.read()
    text, count = re.subn(pattern, lambda _: replacement, text, flags=re.M)
    if count != 1:
        sys.exit(f"patch_binder: expected one match in {path}, found {count}: {pattern}")
    with open(path, "w") as f:
        f.write(text)

def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    tree = sys.argv[1]
    device = os.path.join(tree, "system/core/fastboot/device")
    battery = os.path.join(tree, "bootable/recovery/recovery_utils/battery_utils.cpp")
    with open(battery) as f:
        if "No binder on this kernel" in f.read():
            print("patch_binder: already applied")
            return
    main_cpp = os.path.join(device, "main.cpp")
    edit(main_cpp, r"^ *ABinderProcess_setThreadPoolMaxThreadCount\(0\);\n", "")
    edit(main_cpp, r"^ *ABinderProcess_startThreadPool\(\);\n", "")
    fastboot = os.path.join(device, "fastboot_device.cpp")
    for call, member in (("BootControlClient::WaitForService()", "boot_control_hal_"),
                         ("get_health_service()", "health_hal_"),
                         ("get_fastboot_service()", "fastboot_hal_")):
        edit(fastboot, rf"\b{member}\({re.escape(call)}\)", f"{member}(nullptr)")
    # GetBatteryInfo() is the last thing in the file.
    edit(battery, r"^BatteryInfo GetBatteryInfo\(\) \{\n(?s:.*)\Z", BATTERY)
    edit(battery, r"^#include <android-base/logging\.h>\n",
         "#include <android-base/file.h>\n#include <android-base/logging.h>\n"
         "#include <android-base/parseint.h>\n#include <android-base/strings.h>\n")
    print("patch_binder: applied")

if __name__ == "__main__":
    main()
