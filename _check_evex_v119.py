# -*- coding: utf-8 -*-
"""精确 EVEX/VEX 扫描（按 PE 可执行段起始地址反汇编）。用法: python _check_evex_v119.py <exe>"""
import sys
from pathlib import Path
import pefile
import capstone

exe = Path(sys.argv[1]) if len(sys.argv) > 1 else None
if exe is None or not exe.is_file():
    raise SystemExit("用法: python _check_evex_v119.py <exe路径>")
data = exe.read_bytes()
print("EXE:", exe, "size:", len(data))

pe = pefile.PE(data=data, fast_load=True)
image_base = pe.OPTIONAL_HEADER.ImageBase
print("IMAGE_BASE:", hex(image_base))

md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
md.detail = True
md.skipdata = True

evex = vex = total = 0
evex_samples = []
for section in pe.sections:
    if not (section.Characteristics & 0x20000000):
        continue
    name = section.Name.decode("utf-8", "replace").rstrip("\x00")
    va = image_base + section.VirtualAddress
    code = data[section.PointerToRawData:section.PointerToRawData + section.SizeOfRawData]
    if not code:
        continue
    for insn in md.disasm(code, va):
        total += 1
        b = insn.bytes
        if not b:
            continue
        if b[0] == 0x62 and len(b) >= 2 and (b[1] & 0x03) == 0:
            evex += 1
            if len(evex_samples) < 5:
                evex_samples.append("%s %s %s" % (insn.mnemonic, insn.op_str, b.hex()))
        elif b[0] in (0xC4, 0xC5):
            vex += 1
    print("SECTION:", name, "size:", len(code), "cum_insn:", total)

print("TOTAL_INSN:", total)
print("EVEX_COUNT:", evex)
print("VEX_COUNT:", vex)
print("EVEX_SAMPLES:", evex_samples)
print("VERDICT:", "OK (no AVX-512/EVEX)" if evex == 0 else "WARN (EVEX found)")
