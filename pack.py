#!/usr/bin/env python3
"""Pack the built ramdisk as legacy LZ4 (the only format this kernel supports)."""
import io, json, lzma, os, struct, subprocess, sys, tempfile
from PIL import Image
top = sys.argv[1]
img = sys.argv[2] if len(sys.argv) > 2 else "lineage-recovery-mcv1s-UNTESTED.img"
out = top + "/out/target/product/mcv1s"
rd = out + "/ramdisk-recovery.lz4"

# Cuts that make the ramdisk fit the recovery partition. fastbootd is kept.
# The phone's partitions are ext4, so the EROFS and F2FS tools are left out.
# liblz4 is only used by those tools; the ncurses and terminfo files only by nano.
REMOVE = ("system/bin/mkfs.erofs", "system/bin/fsck.erofs", "system/bin/dump.erofs",
          "system/bin/make_f2fs", "system/bin/sload_f2fs", "system/lib/liblz4.so",
          "system/bin/nano", "system/lib/libncurses_recovery.so",
          "system/etc/nano", "system/etc/terminfo")

def removed(name):
    # One frame of the spinner is enough for recovery. The rest make room for the
    # stock battery program that add_battery.py puts in.
    if name.startswith("res/images/loop") and name != "res/images/loop00000.png":
        return True
    return any(name == r or name.startswith(r + "/") for r in REMOVE)

def needed(elf):
    """Library names a 32-bit program loads."""
    start = struct.unpack_from("<I", elf, 28)[0]
    size, count = struct.unpack_from("<HH", elf, 42)
    headers = [struct.unpack_from("<8I", elf, start + k * size) for k in range(count)]
    tags = []
    for h in headers:
        if h[0] == 2:  # dynamic section
            for k in range(0, h[4], 8):
                tag, value = struct.unpack_from("<II", elf, h[1] + k)
                if tag == 0:
                    break
                tags.append((tag, value))
    table = None
    for tag, value in tags:
        if tag == 5:  # string table address
            table = next(h[1] + value - h[2] for h in headers if h[0] == 1 and h[2] <= value < h[2] + h[4])
    if table is None:
        return []
    return [elf[table + v:elf.index(b"\0", table + v)].decode() for t, v in tags if t == 1]

def strip(elf):
    """Remove symbol tables and debug data. None of it is loaded when a program runs."""
    with tempfile.TemporaryDirectory() as tmp:
        source, result = tmp + "/in", tmp + "/out"
        with open(source, "wb") as f:
            f.write(elf)
        subprocess.check_call(["llvm-strip", "--strip-all", "--remove-section=.gnu_debugdata",
                               "--remove-section=.debug_frame", "-o", result, source])
        with open(result, "rb") as f:
            return f.read()

def english_only(png):
    """Cut a translated-text picture down to its plain "en" block, which recovery
    also falls back to for any language it cannot find."""
    image = Image.open(io.BytesIO(png))
    if image.mode != "L":
        sys.exit("Unexpected text picture format. Nothing packed.")
    width, height = image.size
    pixels, y = image.tobytes(), 0
    while y < height:
        row = pixels[y * width:(y + 1) * width]
        rows = row[2] | row[3] << 8
        if row[5:row.index(0, 5)] == b"en":
            out = io.BytesIO()
            block = pixels[y * width:(y + 1 + rows) * width]
            Image.frombytes("L", (width, rows + 1), block).save(out, "PNG", optimize=True)
            return out.getvalue()
        y += 1 + rows
    sys.exit("A text picture has no English block. Nothing packed.")

def rule_table(policy, start):
    """Read the access rule table whose rule count is at start.
    Returns (end, rules) with rules as (offset, size, kind), or None."""
    count = struct.unpack_from("<I", policy, start)[0]
    if not 1000 <= count <= (len(policy) - start) // 12:
        return None
    i, rules = start + 4, []
    for _ in range(count):
        if i + 12 > len(policy):
            return None
        source, target, cls, specified = struct.unpack_from("<4H", policy, i)
        if not (source and target and 0 < cls < 256 and
                specified & 0x7fff in (1, 2, 4, 0x10, 0x20, 0x40, 0x100, 0x200, 0x400)):
            return None
        extended = specified & 0x700
        size = 42 if extended else 12
        rules.append((i, size, policy[i + 8] if extended else 0))
        i += size
    return i, rules

def compatible_policy(policy):
    """Drop the netlink message rules (extended permission format 3). The 3.18
    kernel cannot read them and rejects the whole policy, so init reboots. The
    ordinary allow rules they narrow down stay, so removing them only loosens."""
    for start in range(len(policy) - 16):
        table = rule_table(policy, start)
        # The list of conditional rules follows and is empty in this policy.
        if table and policy[table[0]:table[0] + 4] == b"\0\0\0\0":
            break
    else:
        sys.exit("BUILD FAILED: no rule table found in sepolicy. Nothing packed.")
    end, rules = table
    unknown = sorted({kind for _, _, kind in rules} - {0, 1, 2, 3})
    if unknown:
        sys.exit("BUILD FAILED: sepolicy has unknown rule formats %s. Nothing packed." % unknown)
    keep = [policy[o:o + n] for o, n, kind in rules if kind != 3]
    print("sepolicy: removed %d netlink message rules of %d rules" % (len(rules) - len(keep), len(rules)))
    return policy[:start] + struct.pack("<I", len(keep)) + b"".join(keep) + policy[end:]

def stand_in_cgroups(text):
    """Android 17 needs cgroup v2, which the 3.18 kernel does not have. Init then
    cannot make a process group for any service and reboots. Point v2 at a plain
    directory in /dev and mark it optional: the mount still fails, but init carries
    on, and its process group files are ordinary files. Recovery gets no real
    process grouping this way; init still kills each service's Unix process group."""
    config = json.loads(text)
    if set(config) != {"Cgroups2"} or config["Cgroups2"].get("Controllers"):
        sys.exit("BUILD FAILED: cgroups.json is not the expected recovery file. Nothing packed.")
    config["Cgroups2"].update(Path="/dev/cg2_stub", Optional=True)
    return json.dumps(config, separators=(",", ":")).encode()

def trim(path):
    """Shrink the ramdisk cpio."""
    data = open(path, "rb").read()
    i, kept, dropped = 0, bytearray(), 0
    libraries, wanted = set(), set()
    cgroups_replaced = False
    while data[i:i + 6] == b"070701":
        header = [data[i + 6 + 8 * j:i + 14 + 8 * j] for j in range(13)]
        h = [int(x, 16) for x in header]
        name = data[i + 110:i + 110 + h[11] - 1].decode()
        start = (i + 110 + h[11] + 3) & ~3
        end = (start + h[6] + 3) & ~3
        body = data[start:start + h[6]]
        regular = h[1] & 0o170000 == 0o100000
        link = h[1] & 0o170000 == 0o120000
        # Links that point at a removed program go too.
        if removed(name) or (link and any(body.decode().split("/")[-1] == r.split("/")[-1] for r in REMOVE)):
            dropped += 1
        else:
            old = body
            if regular and body[:5] == b"\x7fELF\x01":
                wanted.update(needed(body))
                body = strip(body)
            elif regular and name.startswith("res/images/") and name.endswith("_text.png"):
                body = english_only(body)
            elif regular and name == "sepolicy":
                body = compatible_policy(body)
            elif regular and name == "system/etc/cgroups.json":
                body = stand_in_cgroups(body)
                cgroups_replaced = True
            if name.startswith("system/lib/"):
                libraries.add(name.split("/")[-1])
            if body == old:
                kept += data[i:end]
            else:
                header[6] = b"%08x" % len(body)
                entry = b"070701" + b"".join(header) + data[i + 110:start] + body
                kept += entry + b"\0" * (-len(entry) % 4)
        i = end
        if name == "TRAILER!!!":
            break
    else:
        sys.exit("Unexpected cpio format. Nothing packed.")
    if not cgroups_replaced:
        sys.exit("BUILD FAILED: system/etc/cgroups.json is missing. Nothing packed.")
    broken = sorted(wanted & {r.split("/")[-1] for r in REMOVE if r.endswith(".so")})
    missing = sorted(wanted - libraries)
    if broken or missing:
        sys.exit("BUILD FAILED: a program still needs: %s. Nothing packed." % ", ".join(broken or missing))
    kept += b"\0" * (-len(kept) % 512)
    new = path + ".trimmed"
    open(new, "wb").write(kept)
    print("removed entries:", dropped, "cpio bytes:", len(data), "->", len(kept))
    return new

def lz4_size(data):
    return len(subprocess.run(["lz4", "-l", "-12", "-c"], input=data, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout)

def report(path):
    """List the ramdisk's biggest files as GitHub notes and keep a copy of the ramdisk."""
    data = open(path, "rb").read()
    i, files, links = 0, [], 0
    while data[i:i + 6] == b"070701":
        h = [int(data[i + 6 + 8 * j:i + 14 + 8 * j], 16) for j in range(13)]
        name = data[i + 110:i + 110 + h[11] - 1].decode()
        body = (i + 110 + h[11] + 3) & ~3
        i = (body + h[6] + 3) & ~3
        if name == "TRAILER!!!":
            break
        if h[1] & 0o170000 == 0o100000:
            files.append((h[6], name, data[body:body + h[6]]))
        elif h[1] & 0o170000 == 0o120000:
            links += 1
    files.sort(key=lambda f: (-f[0], f[1]))
    # Each line: size, size when compressed on its own, path.
    lines = ["%d %d %s" % (size, lz4_size(body), name) for size, name, body in files[:150]]
    rest = files[150:]
    lines.append("other files: %d, %d bytes; links: %d" % (len(rest), sum(f[0] for f in rest), links))
    pages, page = [], ""
    for line in lines:
        if page and len(page) + len(line) > 3600:
            pages.append(page)
            page = ""
        page += line + "\n"
    pages.append(page)
    for n, page in enumerate(pages[:8], 1):
        text = page.rstrip().replace("%", "%25").replace("\n", "%0A")
        print("::notice title=Ramdisk sizes %d of %d::%s" % (n, len(pages), text), flush=True)
    with lzma.open("ramdisk-DO-NOT-FLASH.cpio.xz", "wb", preset=9) as f:
        f.write(data)

cpio = trim(out + "/ramdisk-recovery.cpio")
subprocess.check_call(["lz4", "-l", "-12", "-f", cpio, rd])
mkbootimg = next((p for p in (top + "/system/tools/mkbootimg/mkbootimg.py",
                              top + "/system/core/mkbootimg/mkbootimg") if os.path.exists(p)), None)
if not mkbootimg:
    sys.exit("mkbootimg was not found in the source tree.")
subprocess.check_call([sys.executable, mkbootimg,
    "--kernel", "device/lge/mcv1s/prebuilt/zImage-dtb", "--ramdisk", rd,
    "--base", "0x40000000", "--pagesize", "2048",
    "--kernel_offset", "0x00008000", "--ramdisk_offset", "0x05000000",
    "--second_offset", "0x00f00000", "--tags_offset", "0x04000000",
    "--os_version", "8.1.0", "--os_patch_level", "2020-11-01",
    "--cmdline", "bootopt=64S3,32N2,32N2 androidboot.hardware=mcv1s buildvariant=user androidboot.selinux=permissive",
    "-o", img])
with open(img, "rb") as f:
    version_word = int.from_bytes(f.read(48)[44:48], "little")
if version_word != 0x1004014B:  # 8.1.0, 2020-11, as in the stock header
    os.remove(img)
    sys.exit("Wrong OS version/patch level in header; image deleted.")
size, limit = os.path.getsize(img), 22020096
print("ramdisk:", os.path.getsize(rd), "image:", size, "limit:", limit)
if size > limit:
    os.remove(img)
    report(cpio)
    sys.exit("BUILD FAILED: TOO BIG by %d bytes; image deleted. Do not flash anything." % (size - limit))
