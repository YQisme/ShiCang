"""Selected favorites database key verification.
Adapted from weflow-cli 1.35.0 (https://github.com/zhuobichen/weflow-cli), MIT.

MIT License

Copyright (c) 2026

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import hmac
import re
import struct
import time

# 4.1.11+ 内存布局里那段 blob 的异或掩码（40 字节；来自公开实现，我们只按它还原字节）
CIPHER_NAME = b'com.Tencent.WCDB.Config.Cipher'
XOR_MASK = bytes.fromhex(
    'd2c7442458020000004889442450488b'
    '450048844c2448488944254048584c24'
)
LITERAL_RE = re.compile(rb"[xX]'([0-9a-fA-F]{64,192})'")
MAX_ADDR = 0x0000_7FFF_FFFF_FFFF
PAGE = 4096
CHUNK = 4 * 1024 * 1024
OVERLAP = 4096          # 跨块边界的字面量
NEAR_WINDOW = 256 * 1024
MASKED_PREFIXES = None  # 首次使用时算（依赖 XOR_MASK）  # 在 Cipher 字符串附近找 blob 的半径

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
READABLE = {0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80}


class MBI(ctypes.Structure):
    _fields_ = [
        ('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
        ('AllocationProtect', wt.DWORD), ('PartitionId', wt.WORD),
        ('RegionSize', ctypes.c_size_t), ('State', wt.DWORD),
        ('Protect', wt.DWORD), ('Type', wt.DWORD),
    ]


def _setup_api():
    k = kernel32
    k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k.OpenProcess.restype = wt.HANDLE
    k.ReadProcessMemory.argtypes = [wt.HANDLE, wt.LPCVOID, wt.LPVOID,
                                    ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k.ReadProcessMemory.restype = wt.BOOL
    k.VirtualQueryEx.argtypes = [wt.HANDLE, wt.LPCVOID, ctypes.c_void_p, ctypes.c_size_t]
    k.VirtualQueryEx.restype = ctypes.c_size_t
    k.CloseHandle.argtypes = [wt.HANDLE]


def _decode_console_bytes(raw: bytes) -> str:
    """把控制台程序（tasklist 等）的输出按 OEM 码页解码。

    不能靠 `subprocess(text=True)` 的 locale 解码：`PYTHONUTF8=1` 会把它改成 UTF-8，
    而中文 Windows 的 tasklist 表头是 GBK，解码失败会让取 pid 链路报错（issue #24）。
    这里按 OEM 码页（中文 Windows=cp936）`errors='replace'` 解码——我们只解析 ASCII
    字段（映像名/PID），表头乱码不影响；再兜底 utf-8 与 None。
    """
    raw = raw or b''
    try:
        cp = 'cp%d' % ctypes.windll.kernel32.GetOEMCP()
        return raw.decode(cp, errors='replace')
    except Exception:
        return raw.decode('utf-8', errors='replace')


def find_weixin_pids():
    """按工作集从大到小返回 Weixin.exe 的 pid（主进程通常最大）。"""
    import subprocess
    try:
        raw = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq Weixin.exe', '/FO', 'CSV'],
                             capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except Exception:
        return []
    out = _decode_console_bytes(raw)
    pids = []
    for line in out.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) >= 5 and parts[0].lower() == 'weixin.exe':
            try:
                pids.append((int(parts[1]), int(parts[4].replace(',', '').replace(' K', '').replace(' ', '') or 0)))
            except ValueError:
                continue
    return [p for p, _ in sorted(pids, key=lambda x: x[1], reverse=True)]


def xor_unmask(blob: bytes, phase: int = 0) -> bytes:
    """按相位解掩码。phase 必须等于该字面量在缓冲区里的起始相位。"""
    n = len(XOR_MASK)
    return bytes(b ^ XOR_MASK[(phase + i) % n] for i, b in enumerate(blob))


def candidates_from_literal(run: str):
    """一段 64~192 hex 里滑窗切 (key_hex, salt_hex)。"""
    out = []
    starts = [0]
    if len(run) > 96:
        starts.extend(range(0, len(run) - 63, 32))
        starts.append(len(run) - 64)
    for st in dict.fromkeys(starts):
        if st < 0 or st + 64 > len(run):
            continue
        key_hex = run[st:st + 64].lower()
        try:
            raw = bytes.fromhex(key_hex)
        except ValueError:
            continue
        if len(set(raw)) < 15:
            continue
        salt_hex = run[st + 64:st + 96].lower() if st + 96 <= len(run) else ''
        out.append((key_hex, salt_hex))
    return out


def candidates_from_blob(blob: bytes):
    """把一段字节按 40 种对齐各解一次，找还原后的 x'…' 字面量。

    为什么要对齐：掩码是 `mask[i % 40]`，只对"blob 起点"成立。窗口起点只要偏 1 字节，
    后面全部解错——第一版就是这么漏掉的（0 候选）。
    """
    if not blob:
        return []
    hits = []
    seen_keys = set()
    for align in range(len(XOR_MASK)):
        decoded = xor_unmask(blob[align:])
        for m in LITERAL_RE.finditer(decoded):
            for key_hex, salt_hex in candidates_from_literal(m.group(1).decode('ascii')):
                if (key_hex, salt_hex) in seen_keys:
                    continue
                seen_keys.add((key_hex, salt_hex))
                hits.append((key_hex, salt_hex))
    return hits


def masked_prefixes():
    """40 种相位下，`x'` 被掩码后的两字节形态。"""
    out = []
    for align in range(len(XOR_MASK)):
        raw = b"x'"
        out.append(bytes(b ^ XOR_MASK[(align + i) % len(XOR_MASK)] for i, b in enumerate(raw)))
    return out


def _ensure_prefixes():
    """惰性初始化：常量依赖 XOR_MASK，且单测会直接调 candidates_from_masked。"""
    global MASKED_PREFIXES
    if MASKED_PREFIXES is None:
        MASKED_PREFIXES = masked_prefixes()
    return MASKED_PREFIXES


def candidates_from_masked(data: bytes, max_hits_per_chunk: int = 64):
    """在任意相位上找被掩码的 x'…' 字面量。"""
    hits = []
    budget = max_hits_per_chunk
    for phase, prefix in enumerate(_ensure_prefixes()):
        if budget <= 0:
            break
        pos = data.find(prefix)
        while pos >= 0 and budget > 0:
            budget -= 1
            # 只解命中处的前 1KB：2 字节前缀误命中很多，解整块 4MB 会退化成平方级。
            # 相位必须用 phase：掩码从缓冲区起点算，字面量不一定落在 0 相位上。
            decoded = xor_unmask(data[pos:pos + 1024], phase)
            m = LITERAL_RE.match(decoded)
            if m:
                hits.extend(candidates_from_literal(m.group(1).decode('ascii')))
            pos = data.find(prefix, pos + 1)
    return hits


def read_mem(handle, addr, size):
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t(0)
    ok = kernel32.ReadProcessMemory(handle, ctypes.c_void_p(addr), buf, size, ctypes.byref(got))
    return buf.raw[:got.value] if ok else b''


def regions(handle):
    """可读的已提交区域。"""
    addr = 0x10000
    mbi = MBI()
    while addr < MAX_ADDR:
        if not kernel32.VirtualQueryEx(handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base = mbi.BaseAddress or 0
        size = mbi.RegionSize or 0
        if size == 0:
            break
        if mbi.State == MEM_COMMIT and not (mbi.Protect & 0x100) and (mbi.Protect & 0xFF) in READABLE:
            yield base, size
        addr = base + size


def favorite_key(database, progress=None):
    """Return only the verified key for the explicitly selected favorites file."""
    _setup_api()
    with database.open('rb') as handle:
        page = handle.read(4096)
    if len(page) != 4096:
        raise ValueError('收藏数据库文件不完整。')
    salt = page[:16]
    salt_hex = salt.hex()
    mac_salt = bytes(byte ^ 0x3a for byte in salt)

    def verified(candidates):
        for key_hex, candidate_salt in candidates:
            if candidate_salt != salt_hex:
                continue
            key = bytes.fromhex(key_hex)
            mac_key = hashlib.pbkdf2_hmac('sha512', key, mac_salt, 2, 32)
            mac = hmac.new(mac_key, page[16:4032], hashlib.sha512)
            mac.update(struct.pack('<I', 1))
            if hmac.compare_digest(mac.digest(), page[4032:4096]):
                return key_hex, salt_hex
        return None

    pids = find_weixin_pids()
    if not pids:
        raise ValueError('请先打开并登录电脑版微信。')
    deadline = time.monotonic() + 90
    for pid in pids:
        handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not handle:
            continue
        try:
            for base, size in regions(handle):
                if time.monotonic() >= deadline:
                    break
                for offset in range(0, size, CHUNK):
                    if time.monotonic() >= deadline:
                        break
                    data = read_mem(handle, base + offset, min(CHUNK + OVERLAP, size - offset))
                    for match in LITERAL_RE.finditer(data):
                        hit = verified(candidates_from_literal(match.group(1).decode('ascii')))
                        if hit:
                            return hit
                    hit = verified(candidates_from_masked(data))
                    if hit:
                        return hit
                    at = data.find(CIPHER_NAME)
                    if at >= 0:
                        window = read_mem(handle, max(0, base + offset + at - NEAR_WINDOW), NEAR_WINDOW * 2)
                        hit = verified(candidates_from_blob(window))
                        if hit:
                            return hit
        finally:
            kernel32.CloseHandle(handle)
    raise ValueError('未能验证选定收藏库的密钥，请确认微信已登录并打开过收藏；必要时以同等权限运行拾藏。')
