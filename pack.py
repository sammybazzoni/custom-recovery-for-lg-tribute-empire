#!/usr/bin/env python3
"""Pack the built ramdisk as legacy LZ4 (the only format this kernel supports)."""
import lzma, subprocess, sys, os
top = sys.argv[1]
img = sys.argv[2] if len(sys.argv) > 2 else "lineage-recovery-mcv1s-UNTESTED.img"
out = top + "/out/target/product/mcv1s"
rd = out + "/ramdisk-recovery.lz4"

def trim(path):
    """Drop Python and non-English languages from the cpio to save space."""
    data = open(path, "rb").read()
    i, kept, dropped = 0, bytearray(), 0
    while data[i:i + 6] == b"070701":
        h = [int(data[i + 6 + 8 * j:i + 14 + 8 * j], 16) for j in range(13)]
        name = data[i + 110:i + 110 + h[11] - 1].decode()
        start = (i + 110 + h[11] + 3) & ~3
        end = (start + h[6] + 3) & ~3
        lang = "twres/languages/" in name and not name.endswith(("/en.xml", "languages/"))
        if "python" in name or lang:
            dropped += 1
        else:
            kept += data[i:end]
        i = end
        if name == "TRAILER!!!":
            break
    else:
        sys.exit("Unexpected cpio format. Nothing packed.")
    kept += b"\0" * (-len(kept) % 512)
    new = path + ".trimmed"
    open(new, "wb").write(kept)
    print("trimmed entries:", dropped)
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
    "--cmdline", "bootopt=64S3,32N2,32N2 androidboot.hardware=mcv1s buildvariant=user",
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
