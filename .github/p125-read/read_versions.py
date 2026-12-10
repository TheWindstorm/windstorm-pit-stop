"""One read for row P125 (G4.70): each entry in Claude Code's native versions folder, with the answer the helper
gives it (whole / not whole / could not be read). Reads only; the two functions are copied from the rows branch."""
import os, re, stat, sys

def _program_whole(f, size):
    """(answer, why) for an open program file of SIZE bytes, read from its own header: every part its header names
    (ELF section and program tables and loaded segments; Mach-O load commands and segments, or each slice of a fat
    file; PE sections) must lie inside the file. G4.70."""
    import struct
    h = f.read(64)
    short = ("not whole", f"{size} bytes: shorter than its own header says")
    if size == 0:
        return "not whole", "0 bytes: the name is there before the program"
    if h[:4] == b"\x7fELF" and len(h) >= 52 and h[4] in (1, 2) and h[5] in (1, 2):
        e = "<" if h[5] == 1 else ">"
        if h[4] == 2:
            if len(h) < 64:
                return short
            phoff, shoff = struct.unpack_from(e + "QQ", h, 0x20)
            phent, phnum, shent, shnum = struct.unpack_from(e + "HHHH", h, 0x36)
            ph_fmt, off_at = e + "IIQQQQ", (8, 32)
        else:
            phoff, shoff = struct.unpack_from(e + "II", h, 0x1C)
            phent, phnum, shent, shnum = struct.unpack_from(e + "HHHH", h, 0x2A)
            ph_fmt, off_at = e + "IIIIII", (4, 16)
        if shoff + shent * shnum > size or phoff + phent * phnum > size:
            return short
        f.seek(phoff)
        ph = f.read(phent * phnum)
        for i in range(phnum):
            row = ph[i * phent:(i + 1) * phent]
            if len(row) < struct.calcsize(ph_fmt):
                return short
            if struct.unpack_from(e + "I", row, 0)[0] == 1:   # PT_LOAD
                off = struct.unpack_from(e + ("Q" if h[4] == 2 else "I"), row, off_at[0])[0]
                fsz = struct.unpack_from(e + ("Q" if h[4] == 2 else "I"), row, off_at[1])[0]
                if off + fsz > size:
                    return short
        return "whole", f"{size} bytes, every part its ELF header names is inside the file"
    magic_be = struct.unpack_from(">I", h, 0)[0] if len(h) >= 4 else None
    if magic_be in (0xCAFEBABE, 0xCAFEBABF) and len(h) >= 8:
        n = struct.unpack_from(">I", h, 4)[0]
        if not 0 < n <= 64:
            return "could not be read", "a fat header with an arch count no program has"
        wide = magic_be == 0xCAFEBABF
        f.seek(8)
        rows = f.read(n * (32 if wide else 20))
        for i in range(n):
            if wide:
                if len(rows) < (i + 1) * 32:
                    return short
                off, sz = struct.unpack_from(">QQ", rows, i * 32 + 8)
            else:
                if len(rows) < (i + 1) * 20:
                    return short
                off, sz = struct.unpack_from(">II", rows, i * 20 + 8)
            if off + sz > size:
                return short
        return "whole", f"{size} bytes, every slice its fat header names is inside the file"
    if h[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe") and len(h) >= 28:
        wide = h[0] == 0xCF
        ncmds, sizeofcmds = struct.unpack_from("<II", h, 16)
        head = 32 if wide else 28
        if head + sizeofcmds > size:
            return short
        f.seek(head)
        cmds = f.read(sizeofcmds)
        at = 0
        for _ in range(ncmds):
            if at + 8 > len(cmds):
                return short
            cmd, csize = struct.unpack_from("<II", cmds, at)
            if csize < 8:
                return "could not be read", "a load command of no size"
            if wide and cmd == 0x19 and at + 56 <= len(cmds):
                off, sz = struct.unpack_from("<QQ", cmds, at + 40)
            elif not wide and cmd == 0x1 and at + 40 <= len(cmds):
                off, sz = struct.unpack_from("<II", cmds, at + 32)
            else:
                off = sz = 0
            if off + sz > size:
                return short
            at += csize
        return "whole", f"{size} bytes, every segment its Mach-O header names is inside the file"
    if h[:2] == b"MZ" and len(h) >= 64:
        pe = struct.unpack_from("<I", h, 0x3C)[0]
        f.seek(pe)
        coff = f.read(24)
        if len(coff) < 24 or coff[:4] != b"PE\0\0":
            return short if pe + 24 > size else ("could not be read", "an MZ file with no PE header")
        nsec, opt = struct.unpack_from("<H", coff, 6)[0], struct.unpack_from("<H", coff, 20)[0]
        f.seek(pe + 24 + opt)
        table = f.read(40 * nsec)
        if len(table) < 40 * nsec:
            return short
        for i in range(nsec):
            raw, ptr = struct.unpack_from("<II", table, i * 40 + 16)
            if ptr + raw > size:
                return short
        return "whole", f"{size} bytes, every section its PE header names is inside the file"
    return "could not be read", "not a program form Pit Stop knows (ELF, Mach-O, PE)"


def version_file_state(path):
    """G4.70 (row P125): ("whole" | "not whole" | "could not be read", why) for one file in the versions folder."""
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            return "could not be read", "not a file"
        with open(path, "rb") as f:
            return _program_whole(f, st.st_size)
    except OSError as e:
        return "could not be read", f"{type(e).__name__}"
    except Exception as e:   # a header that does not parse is never "whole"
        return "could not be read", f"its header could not be read ({type(e).__name__})"


def main():
    d = os.path.join(os.path.expanduser("~"), ".local", "share", "claude", "versions")
    print("folder:", d, "there" if os.path.isdir(d) else "not there")
    if not os.path.isdir(d):
        return 1
    names = sorted(os.listdir(d))
    if not names:
        print("the folder is empty")
    for v in names:
        a, why = version_file_state(os.path.join(d, v))
        named = "a version name" if re.fullmatch(r"\d+\.\d+\.\d+", v) else "NOT a version name the helper lists"
        print(f"{v}\t{named}\t{a}\t{why}")
    return 0

sys.exit(main())
