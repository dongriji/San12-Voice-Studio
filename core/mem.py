# -*- coding: utf-8 -*-
"""进程附着 / 内存读写 / 线程挂起。

写内存前挂起目标进程全部线程，避免目标线程正好执行到被改指令中间几个字节
而取到半新半旧的指令流（外部写代码段的经典崩法）。
"""
import ctypes
import ctypes.wintypes as wt

from . import config

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
psapi = ctypes.WinDLL('psapi', use_last_error=True)

k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.VirtualProtectEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                 wt.DWORD, ctypes.POINTER(wt.DWORD)]
k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
k32.OpenThread.restype = wt.HANDLE
k32.OpenThread.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.Thread32First.argtypes = [wt.HANDLE, ctypes.c_void_p]
k32.Thread32Next.argtypes = [wt.HANDLE, ctypes.c_void_p]
k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR,
                                           ctypes.POINTER(wt.DWORD)]

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
FULL_ACCESS = 0x1F0FFF
TH32CS_SNAPPROCESS = 0x0002
TH32CS_SNAPTHREAD = 0x0004
THREAD_SUSPEND_RESUME = 0x0002
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_RWX = 0x40
READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}


class MBI(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                ('AllocationProtect', wt.DWORD), ('__a1', wt.DWORD),
                ('RegionSize', ctypes.c_size_t), ('State', wt.DWORD),
                ('Protect', wt.DWORD), ('Type', wt.DWORD), ('__a2', wt.DWORD)]


class TE32(ctypes.Structure):
    _fields_ = [('dwSize', wt.DWORD), ('cntUsage', wt.DWORD),
                ('th32ThreadID', wt.DWORD), ('th32OwnerProcessID', wt.DWORD),
                ('tpBasePri', ctypes.c_long), ('tpDeltaPri', ctypes.c_long),
                ('dwFlags', wt.DWORD)]


class PE32(ctypes.Structure):
    _fields_ = [('dwSize', wt.DWORD), ('cntUsage', wt.DWORD),
                ('th32ProcessID', wt.DWORD),
                ('th32DefaultHeapID', ctypes.POINTER(ctypes.c_ulong)),
                ('th32ModuleID', wt.DWORD), ('cntThreads', wt.DWORD),
                ('th32ParentProcessID', wt.DWORD),
                ('pcPriClassBase', ctypes.c_long), ('dwFlags', wt.DWORD),
                ('szExeFile', wt.WCHAR * 260)]


class GameNotRunning(Exception):
    pass


def find_pid(exe_name=None):
    """按进程名找 pid，找不到返回 None。"""
    name = (exe_name or config.EXE_NAME).lower()
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == -1:
        return None
    e = PE32()
    e.dwSize = ctypes.sizeof(PE32)
    ok = k32.Process32FirstW(snap, ctypes.byref(e))
    pid = None
    while ok:
        if e.szExeFile.lower() == name:
            pid = e.th32ProcessID
            break
        ok = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return pid


class Proc(object):
    """已附着的游戏进程。读写都带边界检查，失败返回 None 而不是抛异常。"""

    def __init__(self, pid=None, readonly=False):
        self.pid = pid or find_pid()
        if not self.pid:
            raise GameNotRunning(
                '没有找到 %s 进程。\n请先启动游戏并进入游戏内（剧本或编辑武将），'
                '再回到本工具刷新。' % config.EXE_NAME)
        access = FULL_ACCESS if not readonly else (PROCESS_VM_READ | PROCESS_QUERY_INFORMATION)
        self.h = k32.OpenProcess(access, False, self.pid)
        if not self.h:
            err = ctypes.get_last_error()
            raise OSError(err, '打开游戏进程失败（错误码 %d）。请以管理员身份运行本工具。' % err)

    # ---------- 读 ----------
    def read(self, addr, n):
        if addr is None or addr < 0 or n <= 0:
            return None
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.h, ctypes.c_void_p(addr), buf, n,
                                     ctypes.byref(got)):
            return None
        return buf.raw[:got.value]

    def read_span(self, addr, n, step=0x400000):
        """跨不可读区域也能拿到整段（不可读处补 0）。"""
        out = bytearray()
        while len(out) < n:
            chunk = self.read(addr + len(out), min(step, n - len(out)))
            if not chunk:
                out += b'\x00' * min(step, n - len(out))
            else:
                out += chunk
        return bytes(out[:n])

    def u8(self, addr):
        d = self.read(addr, 1)
        return d[0] if d else None

    def u16(self, addr):
        d = self.read(addr, 2)
        return int.from_bytes(d, 'little') if d and len(d) == 2 else None

    def u32(self, addr):
        d = self.read(addr, 4)
        return int.from_bytes(d, 'little') if d and len(d) == 4 else None

    def i32(self, addr):
        d = self.read(addr, 4)
        return int.from_bytes(d, 'little', signed=True) if d and len(d) == 4 else None

    def strings(self, addr, n):
        d = self.read(addr, n)
        return d.split(b'\x00')[0] if d else b''

    # ---------- 写 ----------
    def write(self, addr, data):
        old = wt.DWORD()
        k32.VirtualProtectEx(self.h, ctypes.c_void_p(addr), len(data), PAGE_RWX,
                             ctypes.byref(old))
        got = ctypes.c_size_t()
        ok = k32.WriteProcessMemory(self.h, ctypes.c_void_p(addr), bytes(data),
                                    len(data), ctypes.byref(got))
        k32.VirtualProtectEx(self.h, ctypes.c_void_p(addr), len(data), old.value,
                             ctypes.byref(old))
        return bool(ok) and got.value == len(data)

    def write_verified(self, addr, data):
        if not self.write(addr, data):
            return False
        return self.read(addr, len(data)) == bytes(data)

    def write_i32(self, addr, value):
        return self.write_verified(addr, int(value).to_bytes(4, 'little', signed=True))

    # ---------- 分配 ----------
    def alloc(self, size, protect=PAGE_RWX):
        """在目标进程里分配一块 RWX 内存，返回地址。

        补丁要新建「1024 行」的扩展表，只能放进目标进程自己的地址空间；
        read/write 都是外部操作，必须靠 VirtualAllocEx。
        """
        k32.VirtualAllocEx.restype = ctypes.c_void_p
        k32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                       wt.DWORD, wt.DWORD]
        a = k32.VirtualAllocEx(self.h, None, size, MEM_COMMIT | 0x2000, protect)
        if not a:
            raise MemoryError('在游戏进程里申请 %d 字节失败（错误码 %d）'
                              % (size, ctypes.get_last_error()))
        return int(a)

    def free(self, addr):
        k32.VirtualFreeEx.restype = wt.BOOL
        k32.VirtualFreeEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
        return bool(k32.VirtualFreeEx(self.h, ctypes.c_void_p(addr), 0, 0x8000))

    # ---------- 线程 ----------
    def suspend_all(self):
        handles = []
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
        if not snap or snap == -1:
            return handles
        te = TE32()
        te.dwSize = ctypes.sizeof(TE32)
        ok = k32.Thread32First(snap, ctypes.byref(te))
        while ok:
            if te.th32OwnerProcessID == self.pid:
                h = k32.OpenThread(THREAD_SUSPEND_RESUME, False, te.th32ThreadID)
                if h:
                    if k32.SuspendThread(h) != 0xFFFFFFFF:
                        handles.append(h)
                    else:
                        k32.CloseHandle(h)
            ok = k32.Thread32Next(snap, ctypes.byref(te))
        k32.CloseHandle(snap)
        return handles

    @staticmethod
    def resume_all(handles):
        for h in handles:
            k32.ResumeThread(h)
            k32.CloseHandle(h)


def list_readable_regions(proc):
    """遍历可读区域，给「找表」用。"""
    addr = 0
    while addr < 0x7FFFFFFF0000:
        mbi = MBI()
        if not k32.VirtualQueryEx(proc.h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                  ctypes.sizeof(mbi)):
            break
        base = mbi.BaseAddress or 0
        size = mbi.RegionSize
        if not size:
            break
        if mbi.State == MEM_COMMIT and not (mbi.Protect & PAGE_GUARD) \
                and (mbi.Protect & 0xFF) in READABLE:
            yield base, size
        addr = base + size


def process_exe(pid):
    """取进程的完整路径，用来确认装的到底是哪个版本。"""
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return None
    buf = ctypes.create_unicode_buffer(1024)
    n = wt.DWORD(1024)
    ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
    k32.CloseHandle(h)
    return buf.value if ok else None
