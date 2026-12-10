"""Isolated Windows Job Object process manager using ctypes.

Implements secure suspended process creation, Job Object association,
association validation, identity tracking, active process querying with
truncation detection, controlled termination verification, and leak-free
handle management.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, List, Mapping, Optional

logger = logging.getLogger(__name__)

# Serializa alterações temporárias de HANDLE_FLAG_INHERIT no processo pai
# para evitar condições de corrida entre lançamentos concorrentes.
_HANDLE_INHERITANCE_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Win32 Constants
# ---------------------------------------------------------------------------

CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
STARTF_USESTDHANDLES = 0x00000100
HANDLE_FLAG_INHERIT = 0x00000001
STD_INPUT_HANDLE = -10
STD_OUTPUT_HANDLE = -11
STD_ERROR_HANDLE = -12

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK = 0x00001000

FORBIDDEN_BREAKAWAY_FLAGS = (
    JOB_OBJECT_LIMIT_BREAKAWAY_OK | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK
)

JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

ERROR_MORE_DATA = 234
ERROR_ACCESS_DENIED = 5
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
WAIT_FAILED = 0xFFFFFFFF
STILL_ACTIVE = 259


# ---------------------------------------------------------------------------
# Win32 Structures
# ---------------------------------------------------------------------------

class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [
        ("StartupInfo", STARTUPINFOW),
        ("lpAttributeList", wintypes.LPVOID),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


def _make_process_id_list_struct(capacity: int) -> type[ctypes.Structure]:
    """Build a JOBOBJECT_BASIC_PROCESS_ID_LIST structure for `capacity` PIDs."""

    class JOBOBJECT_BASIC_PROCESS_ID_LIST(ctypes.Structure):
        _fields_ = [
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * capacity),
        ]

    return JOBOBJECT_BASIC_PROCESS_ID_LIST


# ---------------------------------------------------------------------------
# Enums & Data Models
# ---------------------------------------------------------------------------

class LauncherState(str, Enum):
    INIT = "INIT"
    JOB_CREATED = "JOB_CREATED"
    JOB_CONFIGURED = "JOB_CONFIGURED"
    CREATED_SUSPENDED = "CREATED_SUSPENDED"
    ASSOCIATED = "ASSOCIATED"
    VALIDATED = "VALIDATED"
    RUNNING = "RUNNING"
    ABORTED = "ABORTED"
    TERMINATED = "TERMINATED"


class TerminationStatus(str, Enum):
    TREE_TERMINATED = "TREE_TERMINATED"
    INCONCLUSIVE = "INCONCLUSIVE"


@dataclass(frozen=True)
class JobObjectError:
    """Structured error returned on launch or operation failure."""

    stage: str
    code: str
    message: str
    winerror: Optional[int] = None
    aborted_cleanly: bool = True


@dataclass
class ProcessIdentity:
    """Immutable-intent identity record to prevent PID reuse confusion."""

    pid: int
    process_handle: Optional[int]
    thread_handle: Optional[int]
    process_creation_time: Optional[int]
    job_handle: Optional[int]
    process_name: str
    command_line: str
    created_at: float
    state: LauncherState = LauncherState.INIT


@dataclass(frozen=True)
class BasicAccountingInfo:
    active_processes: int
    total_processes: int
    total_terminated_processes: int


@dataclass(frozen=True)
class ProcessIdListResult:
    ok: bool
    pids: List[int] = field(default_factory=list)
    assigned_count: int = 0
    returned_count: int = 0
    truncated: bool = False
    error_code: Optional[int] = None
    error_message: Optional[str] = None


@dataclass(frozen=True)
class TerminationResult:
    status: TerminationStatus
    active_processes: Optional[int] = None
    pids: Optional[List[int]] = None
    truncated: bool = False
    reason: str = ""
    error: Optional[JobObjectError] = None


# ---------------------------------------------------------------------------
# Win32 API Wrapper (injectable for unit tests)
# ---------------------------------------------------------------------------

class Win32Api:
    """Thin ctypes wrapper around kernel32 Job Object and Process APIs."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Win32Api is only available on Windows")
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._configure_signatures()
        self._unconfirmed_lock = threading.Lock()
        self._unconfirmed_terminations: Dict[int, Dict[str, Any]] = {}

    def get_unconfirmed_terminations(self) -> Dict[int, Dict[str, Any]]:
        """Retorna cópia das entradas em estado de contenção inconclusiva."""
        with self._unconfirmed_lock:
            return {pid: dict(info) for pid, info in self._unconfirmed_terminations.items()}

    def _close_process_and_thread_handles(self, p_handle: int, t_handle: int) -> tuple[bool, bool]:
        """Fecha hProcess e hThread com isolamento de erros e retorna evidência individual de fechamento."""
        p_closed = not bool(p_handle)
        if p_handle:
            try:
                if self.close_handle(p_handle):
                    p_closed = True
                else:
                    err = self.get_last_error()
                    logger.error(
                        "Falha ao fechar hProcess após falha de restauração (hProcess=%s, winerr=%s)",
                        p_handle,
                        err,
                    )
            except Exception as exc:
                err = self.get_last_error()
                logger.error(
                    "Exceção ao fechar hProcess após falha de restauração (hProcess=%s, winerr=%s, err=%s)",
                    p_handle,
                    err,
                    exc,
                )

        t_closed = not bool(t_handle)
        if t_handle:
            try:
                if self.close_handle(t_handle):
                    t_closed = True
                else:
                    err = self.get_last_error()
                    logger.error(
                        "Falha ao fechar hThread após falha de restauração (hThread=%s, winerr=%s)",
                        t_handle,
                        err,
                    )
            except Exception as exc:
                err = self.get_last_error()
                logger.error(
                    "Exceção ao fechar hThread após falha de restauração (hThread=%s, winerr=%s, err=%s)",
                    t_handle,
                    err,
                    exc,
                )

        return p_closed, t_closed

    def reconcile_unconfirmed_termination(self, pid: int, timeout_ms: int = 5000) -> bool:
        """
        Tenta confirmar ou concluir a terminação de um processo em contenção inconclusiva.
        Só fecha os handles e remove a responsabilidade quando WAIT_OBJECT_0 for confirmado.
        """
        with self._unconfirmed_lock:
            entry = self._unconfirmed_terminations.get(pid)
            if entry is None:
                return True
            if entry.get("reconciling", False):
                return False
            entry["reconciling"] = True
            p_handle = int(entry["hProcess"])
            t_handle = int(entry["hThread"])
            process_terminated = bool(entry.get("process_terminated", False))

        try:
            term_ok = False
            if p_handle and not process_terminated:
                try:
                    term_ok = self.terminate_process(p_handle, 1)
                    if not term_ok:
                        err = self.get_last_error()
                        logger.error(
                            "Reconciliação: falha ao encerrar processo em contenção inconclusiva (pid=%s, hProcess=%s, winerr=%s)",
                            pid,
                            p_handle,
                            err,
                        )
                except Exception as exc:
                    err = self.get_last_error()
                    logger.error(
                        "Reconciliação: exceção ao encerrar processo em contenção inconclusiva (pid=%s, hProcess=%s, winerr=%s, err=%s)",
                        pid,
                        p_handle,
                        err,
                        exc,
                    )

                wait_res = None
                try:
                    wait_res = self.wait_for_single_object(p_handle, timeout_ms)
                except Exception as exc:
                    err = self.get_last_error()
                    logger.error(
                        "Reconciliação: exceção em WaitForSingleObject (pid=%s, hProcess=%s, winerr=%s, err=%s)",
                        pid,
                        p_handle,
                        err,
                        exc,
                    )
                    return False

                if wait_res != WAIT_OBJECT_0:
                    logger.error(
                        "Reconciliação: terminação ainda não confirmada (pid=%s, hProcess=%s, wait_res=%s)",
                        pid,
                        p_handle,
                        wait_res,
                    )
                    return False
                process_terminated = True

            p_closed, t_closed = self._close_process_and_thread_handles(p_handle, t_handle)
            if not (p_closed and t_closed):
                with self._unconfirmed_lock:
                    current = self._unconfirmed_terminations.get(pid)
                    if current is entry:
                        current["process_terminated"] = process_terminated
                        if p_closed:
                            current["hProcess"] = 0
                        if t_closed:
                            current["hThread"] = 0
                logger.error(
                    "Reconciliação: fechamento de handles incompleto; pendência preservada (pid=%s, p_closed=%s, t_closed=%s)",
                    pid,
                    p_closed,
                    t_closed,
                )
                return False

            with self._unconfirmed_lock:
                current = self._unconfirmed_terminations.get(pid)
                if current is entry:
                    self._unconfirmed_terminations.pop(pid, None)
            return True
        finally:
            with self._unconfirmed_lock:
                current = self._unconfirmed_terminations.get(pid)
                if current is entry:
                    current["reconciling"] = False

    def _configure_signatures(self) -> None:
        k32 = self._kernel32

        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE

        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        k32.SetInformationJobObject.restype = wintypes.BOOL

        k32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.LPCWSTR,
            wintypes.LPVOID,
            ctypes.POINTER(PROCESS_INFORMATION),
        ]
        k32.CreateProcessW.restype = wintypes.BOOL

        k32.InitializeProcThreadAttributeList.argtypes = [
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL

        k32.UpdateProcThreadAttribute.argtypes = [
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.c_size_t,
            wintypes.LPVOID,
            ctypes.c_size_t,
            wintypes.LPVOID,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.UpdateProcThreadAttribute.restype = wintypes.BOOL

        k32.DeleteProcThreadAttributeList.argtypes = [wintypes.LPVOID]
        k32.DeleteProcThreadAttributeList.restype = None

        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL

        k32.IsProcessInJob.argtypes = [
            wintypes.HANDLE,
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.BOOL),
        ]
        k32.IsProcessInJob.restype = wintypes.BOOL

        k32.ResumeThread.argtypes = [wintypes.HANDLE]
        k32.ResumeThread.restype = wintypes.DWORD

        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateProcess.restype = wintypes.BOOL

        k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateJobObject.restype = wintypes.BOOL

        k32.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k32.QueryInformationJobObject.restype = wintypes.BOOL

        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        k32.GetHandleInformation.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetHandleInformation.restype = wintypes.BOOL

        k32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
        k32.SetHandleInformation.restype = wintypes.BOOL

        k32.GetStdHandle.argtypes = [wintypes.DWORD]
        k32.GetStdHandle.restype = wintypes.HANDLE

        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE

        k32.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.OpenJobObjectW.restype = wintypes.HANDLE

        k32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k32.GetProcessTimes.restype = wintypes.BOOL

        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD

        k32.GetExitCodeProcess.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k32.GetExitCodeProcess.restype = wintypes.BOOL

    def get_last_error(self) -> int:
        return ctypes.get_last_error()

    def create_job_object(self, name: Optional[str] = None) -> Optional[int]:
        handle = self._kernel32.CreateJobObjectW(None, name)
        return int(handle) if handle else None

    def set_information_job_object(
        self, job_handle: int, info_class: int, info_struct: ctypes.Structure
    ) -> bool:
        return bool(
            self._kernel32.SetInformationJobObject(
                wintypes.HANDLE(job_handle),
                info_class,
                ctypes.byref(info_struct),
                ctypes.sizeof(info_struct),
            )
        )

    def get_handle_inheritable(self, handle: int) -> tuple[bool, bool]:
        flags = wintypes.DWORD(0)
        ok = bool(
            self._kernel32.GetHandleInformation(
                wintypes.HANDLE(handle), ctypes.byref(flags)
            )
        )
        return ok, bool(flags.value & HANDLE_FLAG_INHERIT)

    def set_handle_inheritable(self, handle: int, inheritable: bool) -> bool:
        flags = HANDLE_FLAG_INHERIT if inheritable else 0
        return bool(
            self._kernel32.SetHandleInformation(
                wintypes.HANDLE(handle), HANDLE_FLAG_INHERIT, flags
            )
        )

    def create_process_suspended(
        self,
        command_line: str,
        working_dir: Optional[str] = None,
        creation_flags: int = 0,
        env: Optional[Mapping[str, str]] = None,
        stdout_handle: Optional[int] = None,
        stderr_handle: Optional[int] = None,
        stdin_handle: Optional[int] = None,
    ) -> Optional[PROCESS_INFORMATION]:
        if creation_flags & CREATE_BREAKAWAY_FROM_JOB:
            raise ValueError("CREATE_BREAKAWAY_FROM_JOB is forbidden in creation_flags.")

        proc_info = PROCESS_INFORMATION()
        cmd_buf = ctypes.create_unicode_buffer(command_line)
        flags = creation_flags | CREATE_SUSPENDED
        env_buf = None
        if env is not None:
            flags |= CREATE_UNICODE_ENVIRONMENT
            sorted_items = sorted(env.items(), key=lambda kv: kv[0].casefold())
            block = "\0".join(f"{k}={v}" for k, v in sorted_items) + "\0\0"
            env_buf = ctypes.create_unicode_buffer(block)

        explicit_handles: List[int] = []
        for h in (stdin_handle, stdout_handle, stderr_handle):
            if h is not None and h not in explicit_handles:
                explicit_handles.append(h)

        if not explicit_handles:
            startup_info = STARTUPINFOW()
            startup_info.cb = ctypes.sizeof(STARTUPINFOW)
            ok = self._kernel32.CreateProcessW(
                None,
                cmd_buf,
                None,
                None,
                False,
                flags,
                env_buf,
                working_dir,
                ctypes.byref(startup_info),
                ctypes.byref(proc_info),
            )
            return proc_info if ok else None

        # Herança estritamente restrita via STARTUPINFOEXW + PROC_THREAD_ATTRIBUTE_HANDLE_LIST.
        # Sincronizado para evitar race conditions em HANDLE_FLAG_INHERIT entre lançamentos concorrentes.
        with _HANDLE_INHERITANCE_LOCK:
            original_states: List[tuple[int, bool]] = []
            attr_list_ptr: Optional[wintypes.LPVOID] = None
            process_created = False
            restore_failed = False
            try:
                for h in explicit_handles:
                    ok_info, was_inheritable = self.get_handle_inheritable(h)
                    if not ok_info:
                        return None
                    original_states.append((h, was_inheritable))
                    if not was_inheritable:
                        if not self.set_handle_inheritable(h, True):
                            return None

                attr_size = ctypes.c_size_t(0)
                self._kernel32.InitializeProcThreadAttributeList(
                    None, 1, 0, ctypes.byref(attr_size)
                )
                if attr_size.value == 0:
                    return None

                attr_buf = ctypes.create_string_buffer(attr_size.value)
                attr_list_ptr = ctypes.cast(attr_buf, wintypes.LPVOID)
                if not self._kernel32.InitializeProcThreadAttributeList(
                    attr_list_ptr, 1, 0, ctypes.byref(attr_size)
                ):
                    attr_list_ptr = None
                    return None

                handles_array = (wintypes.HANDLE * len(explicit_handles))(
                    *[wintypes.HANDLE(h) for h in explicit_handles]
                )
                if not self._kernel32.UpdateProcThreadAttribute(
                    attr_list_ptr,
                    0,
                    PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                    handles_array,
                    ctypes.sizeof(handles_array),
                    None,
                    None,
                ):
                    return None

                startup_info_ex = STARTUPINFOEXW()
                startup_info_ex.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
                startup_info_ex.StartupInfo.dwFlags |= STARTF_USESTDHANDLES
                startup_info_ex.StartupInfo.hStdInput = (
                    wintypes.HANDLE(stdin_handle) if stdin_handle is not None else None
                )
                startup_info_ex.StartupInfo.hStdOutput = (
                    wintypes.HANDLE(stdout_handle) if stdout_handle is not None else None
                )
                startup_info_ex.StartupInfo.hStdError = (
                    wintypes.HANDLE(stderr_handle) if stderr_handle is not None else None
                )
                startup_info_ex.lpAttributeList = attr_list_ptr

                flags |= EXTENDED_STARTUPINFO_PRESENT

                ok = self._kernel32.CreateProcessW(
                    None,
                    cmd_buf,
                    None,
                    None,
                    True,
                    flags,
                    env_buf,
                    working_dir,
                    ctypes.byref(startup_info_ex),
                    ctypes.byref(proc_info),
                )
                process_created = bool(ok)
            finally:
                if attr_list_ptr is not None:
                    self._kernel32.DeleteProcThreadAttributeList(attr_list_ptr)
                for h, was_inheritable in reversed(original_states):
                    # Não restaurar handles que tenham sido fechados ou invalidados;
                    # isolar exceções por handle para não interromper os demais.
                    try:
                        still_valid, _ = self.get_handle_inheritable(h)
                        if still_valid:
                            if not self.set_handle_inheritable(h, was_inheritable):
                                err = self.get_last_error()
                                restore_failed = True
                                logger.error(
                                    "Falha ao restaurar HANDLE_FLAG_INHERIT para handle=%s (was_inheritable=%s, winerr=%s)",
                                    h,
                                    was_inheritable,
                                    err,
                                )
                    except Exception as exc:
                        err = self.get_last_error()
                        restore_failed = True
                        logger.error(
                            "Exceção ao restaurar HANDLE_FLAG_INHERIT para handle=%s (was_inheritable=%s, winerr=%s, err=%s)",
                            h,
                            was_inheritable,
                            err,
                            exc,
                        )

                if restore_failed and process_created:
                    p_handle = int(proc_info.hProcess)
                    t_handle = int(proc_info.hThread)
                    pid = int(proc_info.dwProcessId)
                    term_ok = False
                    wait_res: Optional[int] = None
                    termination_confirmed = False

                    if p_handle:
                        try:
                            term_ok = self.terminate_process(p_handle, 1)
                            if not term_ok:
                                err = self.get_last_error()
                                logger.error(
                                    "Falha ao encerrar processo suspenso após falha de restauração (pid=%s, hProcess=%s, winerr=%s)",
                                    pid,
                                    p_handle,
                                    err,
                                )
                        except Exception as exc:
                            err = self.get_last_error()
                            logger.error(
                                "Exceção ao encerrar processo suspenso após falha de restauração (pid=%s, hProcess=%s, winerr=%s, err=%s)",
                                pid,
                                p_handle,
                                err,
                                exc,
                            )

                        try:
                            wait_res = self.wait_for_single_object(p_handle, 5000)
                            if wait_res == WAIT_OBJECT_0:
                                termination_confirmed = True
                            elif wait_res == WAIT_TIMEOUT:
                                logger.error(
                                    "Timeout ao aguardar encerramento do processo suspenso após falha de restauração (pid=%s, hProcess=%s, wait_res=WAIT_TIMEOUT)",
                                    pid,
                                    p_handle,
                                )
                            else:
                                err = self.get_last_error()
                                logger.error(
                                    "WaitForSingleObject retornou resultado inesperado após falha de restauração (pid=%s, hProcess=%s, wait_res=%s, winerr=%s)",
                                    pid,
                                    p_handle,
                                    wait_res,
                                    err,
                                )
                        except Exception as exc:
                            err = self.get_last_error()
                            logger.error(
                                "Exceção ao aguardar encerramento do processo suspenso (pid=%s, hProcess=%s, winerr=%s, err=%s)",
                                pid,
                                p_handle,
                                err,
                                exc,
                            )

                    if termination_confirmed:
                        p_closed, t_closed = self._close_process_and_thread_handles(p_handle, t_handle)
                        if not (p_closed and t_closed):
                            with self._unconfirmed_lock:
                                self._unconfirmed_terminations[pid] = {
                                    "pid": pid,
                                    "hProcess": 0 if p_closed else p_handle,
                                    "hThread": 0 if t_closed else t_handle,
                                    "state": "handle_close_pending",
                                    "process_terminated": True,
                                    "terminate_ok": term_ok,
                                    "wait_res": wait_res,
                                }
                            logger.error(
                                "Terminação confirmada, mas fechamento de handles incompleto; pendência preservada (pid=%s, p_closed=%s, t_closed=%s)",
                                pid,
                                p_closed,
                                t_closed,
                            )
                    else:
                        with self._unconfirmed_lock:
                            self._unconfirmed_terminations[pid] = {
                                "pid": pid,
                                "hProcess": p_handle,
                                "hThread": t_handle,
                                "state": "inconclusive_containment",
                                "terminate_ok": term_ok,
                                "wait_res": wait_res,
                            }
                        logger.error(
                            "Contenção inconclusiva: terminação não confirmada; handles preservados para monitoramento posterior (pid=%s, hProcess=%s, hThread=%s, wait_res=%s)",
                            pid,
                            p_handle,
                            t_handle,
                            wait_res,
                        )

            if restore_failed or not process_created:
                return None
            return proc_info

    def assign_process_to_job_object(
        self, job_handle: int, process_handle: int
    ) -> bool:
        return bool(
            self._kernel32.AssignProcessToJobObject(
                wintypes.HANDLE(job_handle), wintypes.HANDLE(process_handle)
            )
        )

    def is_process_in_job(
        self, process_handle: int, job_handle: int
    ) -> tuple[bool, bool]:
        in_job = wintypes.BOOL(False)
        ok = self._kernel32.IsProcessInJob(
            wintypes.HANDLE(process_handle),
            wintypes.HANDLE(job_handle),
            ctypes.byref(in_job),
        )
        return bool(ok), bool(in_job.value)

    def resume_thread(self, thread_handle: int) -> int:
        return int(self._kernel32.ResumeThread(wintypes.HANDLE(thread_handle)))

    def terminate_process(self, process_handle: int, exit_code: int = 1) -> bool:
        return bool(
            self._kernel32.TerminateProcess(
                wintypes.HANDLE(process_handle), exit_code
            )
        )

    def terminate_job_object(self, job_handle: int, exit_code: int = 1) -> bool:
        return bool(
            self._kernel32.TerminateJobObject(wintypes.HANDLE(job_handle), exit_code)
        )

    def query_basic_accounting(
        self, job_handle: int
    ) -> tuple[bool, Optional[JOBOBJECT_BASIC_ACCOUNTING_INFORMATION], int]:
        info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
        ret_len = wintypes.DWORD(0)
        ok = bool(
            self._kernel32.QueryInformationJobObject(
                wintypes.HANDLE(job_handle),
                JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
                ctypes.byref(ret_len),
            )
        )
        err = 0 if ok else self.get_last_error()
        return ok, (info if ok else None), err

    def query_process_id_list(
        self, job_handle: int, capacity: int = 64
    ) -> tuple[bool, Any, int]:
        struct_cls = _make_process_id_list_struct(capacity)
        info = struct_cls()
        ret_len = wintypes.DWORD(0)
        ok = bool(
            self._kernel32.QueryInformationJobObject(
                wintypes.HANDLE(job_handle),
                JOB_OBJECT_BASIC_PROCESS_ID_LIST,
                ctypes.byref(info),
                ctypes.sizeof(info),
                ctypes.byref(ret_len),
            )
        )
        err = 0 if ok else self.get_last_error()
        return ok, info, err

    def get_process_creation_time(self, process_handle: int) -> Optional[int]:
        creation = wintypes.FILETIME()
        exit_t = wintypes.FILETIME()
        kernel_t = wintypes.FILETIME()
        user_t = wintypes.FILETIME()
        ok = self._kernel32.GetProcessTimes(
            wintypes.HANDLE(process_handle),
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel_t),
            ctypes.byref(user_t),
        )
        if not ok:
            return None
        return (creation.dwHighDateTime << 32) | creation.dwLowDateTime

    def wait_for_single_object(self, handle: int, timeout_ms: int) -> int:
        return int(
            self._kernel32.WaitForSingleObject(wintypes.HANDLE(handle), timeout_ms)
        )

    def get_exit_code_process(self, process_handle: int) -> tuple[bool, int]:
        code = wintypes.DWORD(0)
        ok = bool(
            self._kernel32.GetExitCodeProcess(
                wintypes.HANDLE(process_handle), ctypes.byref(code)
            )
        )
        return ok, int(code.value)

    def close_handle(self, handle: int) -> bool:
        return bool(self._kernel32.CloseHandle(wintypes.HANDLE(handle)))


# ---------------------------------------------------------------------------
# Managed Process & Result
# ---------------------------------------------------------------------------

class ManagedJobProcess:
    """Represents a process launched and isolated inside a Windows Job Object."""

    def __init__(self, api: Win32Api, identity: ProcessIdentity) -> None:
        self._api = api
        self.identity = identity
        self._closed = False

    @property
    def pid(self) -> int:
        return self.identity.pid

    @property
    def state(self) -> LauncherState:
        return self.identity.state

    @property
    def is_closed(self) -> bool:
        return self._closed

    def verify_identity(self) -> bool:
        """Verify that the process handle still refers to the original process."""
        if self._closed or not self.identity.process_handle:
            return False
        if self.identity.process_creation_time is None:
            return False
        current_ct = self._api.get_process_creation_time(
            self.identity.process_handle
        )
        if current_ct is None:
            return False
        return current_ct == self.identity.process_creation_time

    def query_basic_accounting(self) -> tuple[Optional[BasicAccountingInfo], Optional[JobObjectError]]:
        if self._closed or not self.identity.job_handle:
            return None, JobObjectError(
                stage="query_basic_accounting",
                code="JOB_HANDLE_CLOSED",
                message="Job handle is closed or unavailable.",
            )
        ok, info, err = self._api.query_basic_accounting(self.identity.job_handle)
        if not ok or info is None:
            return None, JobObjectError(
                stage="query_basic_accounting",
                code="QUERY_FAILED",
                message="QueryInformationJobObject(BasicAccountingInformation) failed.",
                winerror=err,
            )
        return (
            BasicAccountingInfo(
                active_processes=int(info.ActiveProcesses),
                total_processes=int(info.TotalProcesses),
                total_terminated_processes=int(info.TotalTerminatedProcesses),
            ),
            None,
        )

    def query_process_id_list(
        self, capacity: int = 64, max_retries: int = 3
    ) -> ProcessIdListResult:
        if self._closed or not self.identity.job_handle:
            return ProcessIdListResult(
                ok=False,
                truncated=False,
                error_message="Job handle is closed or unavailable.",
            )

        current_capacity = max(1, capacity)
        attempts = 0
        last_pids: List[int] = []
        last_assigned = 0
        last_returned = 0

        while attempts <= max_retries:
            attempts += 1
            ok, info, err = self._api.query_process_id_list(
                self.identity.job_handle, capacity=current_capacity
            )
            if not ok:
                if err == ERROR_MORE_DATA:
                    current_capacity *= 2
                    continue
                return ProcessIdListResult(
                    ok=False,
                    truncated=False,
                    error_code=err,
                    error_message=f"QueryInformationJobObject failed with error {err}.",
                )

            assigned = int(info.NumberOfAssignedProcesses)
            returned = int(info.NumberOfProcessIdsInList)
            pids = [int(info.ProcessIdList[i]) for i in range(returned)]
            last_pids = pids
            last_assigned = assigned
            last_returned = returned

            if assigned > returned:
                current_capacity = max(assigned, current_capacity * 2)
                continue

            return ProcessIdListResult(
                ok=True,
                pids=pids,
                assigned_count=assigned,
                returned_count=returned,
                truncated=False,
            )

        return ProcessIdListResult(
            ok=False,
            pids=last_pids,
            assigned_count=last_assigned,
            returned_count=last_returned,
            truncated=True,
            error_code=ERROR_MORE_DATA if last_assigned == 0 else None,
            error_message=(
                f"Truncated PID list after {attempts} attempts: "
                f"assigned={last_assigned}, returned={last_returned}."
            ),
        )

    def terminate_job(
        self,
        timeout_ms: int = 5000,
        poll_interval_ms: int = 50,
        exit_code: int = 1,
    ) -> TerminationResult:
        """Terminate the entire Job Object and independently verify termination."""
        if self._closed or not self.identity.job_handle:
            return TerminationResult(
                status=TerminationStatus.INCONCLUSIVE,
                reason="Job handle is closed or unavailable.",
                error=JobObjectError(
                    stage="terminate_job",
                    code="JOB_HANDLE_CLOSED",
                    message="Cannot terminate: job handle is closed.",
                ),
            )

        try:
            ok = self._api.terminate_job_object(
                self.identity.job_handle, exit_code=exit_code
            )
            if not ok:
                err = self._api.get_last_error()
                return TerminationResult(
                    status=TerminationStatus.INCONCLUSIVE,
                    reason="TerminateJobObject failed.",
                    error=JobObjectError(
                        stage="terminate_job",
                        code="TERMINATE_JOB_FAILED",
                        message="TerminateJobObject returned False.",
                        winerror=err,
                    ),
                )

            deadline = time.monotonic() + (timeout_ms / 1000.0)
            last_acct: Optional[BasicAccountingInfo] = None
            last_pids: Optional[ProcessIdListResult] = None

            while True:
                acct, acct_err = self.query_basic_accounting()
                if acct_err is not None or acct is None:
                    return TerminationResult(
                        status=TerminationStatus.INCONCLUSIVE,
                        reason="Failed to query BasicAccountingInformation after TerminateJobObject.",
                        error=acct_err,
                    )
                last_acct = acct

                pid_res = self.query_process_id_list()
                last_pids = pid_res
                if pid_res.truncated or not pid_res.ok:
                    return TerminationResult(
                        status=TerminationStatus.INCONCLUSIVE,
                        active_processes=acct.active_processes,
                        pids=pid_res.pids,
                        truncated=pid_res.truncated,
                        reason=pid_res.error_message or "PID list query failed or truncated.",
                    )

                if acct.active_processes == 0 and len(pid_res.pids) == 0:
                    self.identity.state = LauncherState.TERMINATED
                    return TerminationResult(
                        status=TerminationStatus.TREE_TERMINATED,
                        active_processes=0,
                        pids=[],
                        truncated=False,
                        reason="Verified ActiveProcesses == 0 and empty PID list.",
                    )

                if time.monotonic() >= deadline:
                    return TerminationResult(
                        status=TerminationStatus.INCONCLUSIVE,
                        active_processes=last_acct.active_processes if last_acct else None,
                        pids=last_pids.pids if last_pids else None,
                        truncated=last_pids.truncated if last_pids else False,
                        reason="Timeout waiting for Job Object processes to terminate.",
                    )

                time.sleep(poll_interval_ms / 1000.0)
        except Exception as exc:
            return TerminationResult(
                status=TerminationStatus.INCONCLUSIVE,
                reason=f"Unexpected exception during termination: {exc}",
                error=JobObjectError(
                    stage="terminate_job",
                    code="UNEXPECTED_EXCEPTION",
                    message=str(exc),
                ),
            )

    def close(self) -> None:
        """Close all open handles safely without double-close."""
        if self._closed:
            return
        first_exc: Optional[BaseException] = None
        has_pending_handles = False
        for attr in ("thread_handle", "process_handle", "job_handle"):
            handle = getattr(self.identity, attr, None)
            if handle:
                try:
                    ok = self._api.close_handle(handle)
                except Exception as exc:
                    # Preserve handle reference on failure; Win32 CloseHandle
                    # failure leaves handle state indeterminate.
                    has_pending_handles = True
                    if first_exc is None:
                        first_exc = exc
                else:
                    if ok:
                        setattr(self.identity, attr, None)
                    else:
                        has_pending_handles = True
                        get_err = getattr(self._api, "get_last_error", None)
                        err = get_err() if callable(get_err) else None
                        logger.warning(
                            "CloseHandle returned False for %s (handle=%s, win32_err=%s)",
                            attr,
                            handle,
                            err,
                        )
        if first_exc is not None:
            raise first_exc
        if not has_pending_handles:
            self._closed = True

    def __enter__(self) -> ManagedJobProcess:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


@dataclass(frozen=True)
class LaunchResult:
    ok: bool
    process: Optional[ManagedJobProcess] = None
    error: Optional[JobObjectError] = None


# ---------------------------------------------------------------------------
# JobObjectProcessManager
# ---------------------------------------------------------------------------

class JobObjectProcessManager:
    """Launches and manages Windows processes inside isolated Job Objects."""

    def __init__(self, api: Optional[Win32Api] = None) -> None:
        self._api = api if api is not None else Win32Api()

    @staticmethod
    def build_limit_flags() -> int:
        """Return the enforced Job Object limit flags (no breakaway allowed)."""
        flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        assert (flags & FORBIDDEN_BREAKAWAY_FLAGS) == 0
        return flags

    def _safe_abort(
        self,
        job_handle: Optional[int],
        process_handle: Optional[int],
        thread_handle: Optional[int],
        pid: Optional[int] = None,
    ) -> bool:
        """Terminate suspended process if created, confirm exit, and close all handles."""
        aborted_cleanly = True
        termination_confirmed = True
        wait_res = None
        terminated = False
        try:
            if process_handle:
                termination_confirmed = False
                try:
                    terminated = self._api.terminate_process(process_handle, 1)
                    wait_timeout = 3000 if terminated else 0
                    wait_res = self._api.wait_for_single_object(
                        process_handle, wait_timeout
                    )
                    if wait_res == WAIT_OBJECT_0:
                        termination_confirmed = True
                    else:
                        aborted_cleanly = False
                except Exception:
                    aborted_cleanly = False
        finally:
            if termination_confirmed:
                for h in (thread_handle, process_handle, job_handle):
                    if h:
                        try:
                            if not self._api.close_handle(h):
                                aborted_cleanly = False
                        except Exception:
                            aborted_cleanly = False
            else:
                if job_handle:
                    try:
                        if not self._api.close_handle(job_handle):
                            aborted_cleanly = False
                    except Exception:
                        aborted_cleanly = False
                if pid is not None and hasattr(self._api, "_unconfirmed_terminations"):
                    lock = getattr(self._api, "_unconfirmed_lock", None)
                    entry = {
                        "pid": int(pid),
                        "hProcess": int(process_handle) if process_handle else 0,
                        "hThread": int(thread_handle) if thread_handle else 0,
                        "state": "inconclusive_containment",
                        "terminate_ok": terminated,
                        "wait_res": wait_res,
                    }
                    if lock is not None:
                        with lock:
                            self._api._unconfirmed_terminations[int(pid)] = entry
                    else:
                        self._api._unconfirmed_terminations[int(pid)] = entry
        return aborted_cleanly

    def launch(
        self,
        command_line: str,
        working_dir: Optional[str] = None,
        creation_flags: int = 0,
        process_name: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        pre_resume_hook: Optional[Callable[[ProcessIdentity], None]] = None,
    ) -> LaunchResult:
        """Execute the mandatory 8-step secure Job Object launch sequence."""
        if creation_flags & CREATE_BREAKAWAY_FROM_JOB:
            raise ValueError("CREATE_BREAKAWAY_FROM_JOB is forbidden in creation_flags.")

        job_handle: Optional[int] = None
        process_handle: Optional[int] = None
        thread_handle: Optional[int] = None
        stage = "create_job"

        try:
            # 1. Create Job Object
            job_handle = self._api.create_job_object(None)
            if not job_handle:
                err = self._api.get_last_error()
                return LaunchResult(
                    ok=False,
                    error=JobObjectError(
                        stage=stage,
                        code="CREATE_JOB_FAILED",
                        message="CreateJobObjectW failed.",
                        winerror=err,
                        aborted_cleanly=True,
                    ),
                )

            # 2. Configure Job Object (KILL_ON_JOB_CLOSE, no breakaway)
            stage = "configure_job"
            limit_info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            limit_info.BasicLimitInformation.LimitFlags = self.build_limit_flags()
            if not self._api.set_information_job_object(
                job_handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, limit_info
            ):
                err = self._api.get_last_error()
                clean = self._safe_abort(job_handle, None, None)
                return LaunchResult(
                    ok=False,
                    error=JobObjectError(
                        stage=stage,
                        code="SET_JOB_LIMITS_FAILED",
                        message="SetInformationJobObject failed.",
                        winerror=err,
                        aborted_cleanly=clean,
                    ),
                )

            # 3. Create process with CREATE_SUSPENDED
            stage = "create_process_suspended"
            proc_info = self._api.create_process_suspended(
                command_line=command_line,
                working_dir=working_dir,
                creation_flags=creation_flags,
                env=env,
            )
            if proc_info is None:
                err = self._api.get_last_error()
                clean = self._safe_abort(job_handle, None, None)
                return LaunchResult(
                    ok=False,
                    error=JobObjectError(
                        stage=stage,
                        code="CREATE_PROCESS_FAILED",
                        message="CreateProcessW(CREATE_SUSPENDED) failed.",
                        winerror=err,
                        aborted_cleanly=clean,
                    ),
                )

            process_handle = int(proc_info.hProcess)
            thread_handle = int(proc_info.hThread)
            pid = int(proc_info.dwProcessId)

            # 4. Associate process to Job Object
            stage = "assign_process_to_job"
            if not self._api.assign_process_to_job_object(
                job_handle, process_handle
            ):
                err = self._api.get_last_error()
                clean = self._safe_abort(job_handle, process_handle, thread_handle, pid=pid)
                return LaunchResult(
                    ok=False,
                    error=JobObjectError(
                        stage=stage,
                        code="ASSIGN_JOB_FAILED",
                        message="AssignProcessToJobObject failed; aborting without fallback.",
                        winerror=err,
                        aborted_cleanly=clean,
                    ),
                )

            # 5. Validate association using IsProcessInJob
            stage = "validate_is_process_in_job"
            ok_check, in_job = self._api.is_process_in_job(
                process_handle, job_handle
            )
            if not ok_check or not in_job:
                err = self._api.get_last_error() if not ok_check else None
                clean = self._safe_abort(job_handle, process_handle, thread_handle, pid=pid)
                return LaunchResult(
                    ok=False,
                    error=JobObjectError(
                        stage=stage,
                        code="PROCESS_NOT_IN_JOB",
                        message="IsProcessInJob failed or returned False.",
                        winerror=err,
                        aborted_cleanly=clean,
                    ),
                )

            # 6. Confirm process identity
            stage = "confirm_identity"
            creation_time = self._api.get_process_creation_time(process_handle)
            if creation_time is None:
                err = self._api.get_last_error()
                clean = self._safe_abort(job_handle, process_handle, thread_handle, pid=pid)
                return LaunchResult(
                    ok=False,
                    error=JobObjectError(
                        stage=stage,
                        code="IDENTITY_CONFIRMATION_FAILED",
                        message="GetProcessTimes failed while confirming process identity.",
                        winerror=err,
                        aborted_cleanly=clean,
                    ),
                )

            # 7. Pre-resume hook (while thread is still suspended)
            inferred_name = process_name or os.path.basename(
                command_line.strip().split()[0].strip('"')
            )
            if pre_resume_hook is not None:
                stage = "pre_resume_hook"
                suspended_identity = ProcessIdentity(
                    pid=pid,
                    process_handle=process_handle,
                    thread_handle=thread_handle,
                    process_creation_time=creation_time,
                    job_handle=job_handle,
                    process_name=inferred_name,
                    command_line=command_line,
                    created_at=time.time(),
                    state=LauncherState.VALIDATED,
                )
                try:
                    pre_resume_hook(suspended_identity)
                except Exception as exc:
                    clean = self._safe_abort(job_handle, process_handle, thread_handle, pid=pid)
                    return LaunchResult(
                        ok=False,
                        error=JobObjectError(
                            stage=stage,
                            code="PRE_RESUME_HOOK_FAILED",
                            message=f"pre_resume_hook failed: {exc}",
                            aborted_cleanly=clean,
                        ),
                    )

            # 8. Resume thread
            stage = "resume_thread"
            suspend_count = self._api.resume_thread(thread_handle)
            if suspend_count == 0xFFFFFFFF or suspend_count < 0:
                err = self._api.get_last_error()
                clean = self._safe_abort(job_handle, process_handle, thread_handle, pid=pid)
                return LaunchResult(
                    ok=False,
                    error=JobObjectError(
                        stage=stage,
                        code="RESUME_THREAD_FAILED",
                        message="ResumeThread failed.",
                        winerror=err,
                        aborted_cleanly=clean,
                    ),
                )

            # 8. Return managed object
            inferred_name = process_name or os.path.basename(
                command_line.strip().split()[0].strip('"')
            )
            identity = ProcessIdentity(
                pid=pid,
                process_handle=process_handle,
                thread_handle=thread_handle,
                process_creation_time=creation_time,
                job_handle=job_handle,
                process_name=inferred_name,
                command_line=command_line,
                created_at=time.time(),
                state=LauncherState.RUNNING,
            )
            return LaunchResult(
                ok=True,
                process=ManagedJobProcess(self._api, identity),
            )

        except Exception as exc:
            clean = self._safe_abort(job_handle, process_handle, thread_handle)
            return LaunchResult(
                ok=False,
                error=JobObjectError(
                    stage=stage,
                    code="UNEXPECTED_EXCEPTION",
                    message=str(exc),
                    aborted_cleanly=clean,
                ),
            )
