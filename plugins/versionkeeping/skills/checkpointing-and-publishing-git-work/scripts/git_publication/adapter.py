"""Git adapter for deterministic publication planning.

Remote graph observation may fetch bounded objects and create target-local
temporary refs. The refs are removed with exact-value checks; fetched objects
may persist. Callers must not use this planner for read-only Git tasks.
"""

import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import tempfile
import urllib.parse
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, IO, Iterator, List, Optional, Sequence, Tuple

from .core import (
    AbsentTarget,
    CreationBase,
    PresentTarget,
    PublicationRequest,
    RepositorySnapshot,
    planner_effects,
    plan_publication,
    request_document,
)
from .host_trust import (
    HostExecutable,
    bind_host_executable,
    is_host_namespace_anchor,
    recheck_host_executable,
)


SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
OBJECT_FORMAT_WIDTHS = {"sha1": 40, "sha256": 64}
EXPECTED_KEYS = {
    "schema_version",
    "start_head",
    "source_sha",
    "task_owned_commits",
    "adopted_commits",
    "removal_authorized_commits",
    "explicit_destination",
    "default_branch_policy",
    "allow_create",
    "creation_base_ref",
}
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
SCP_ENDPOINT_RE = re.compile(
    r"(?:(?P<user>[^/@:\s]+)@)?"
    r"(?P<host>\[[0-9A-Fa-f:.]+\]|[^/:\s]+):"
    r"(?P<path>[^:\s][^\s]*)"
)
DEFAULT_GIT_TIMEOUT_SECONDS = 30
TRUSTED_SYSTEM_EXECUTABLES = {
    "git": Path("/usr/bin/git"),
    "ssh": Path("/usr/bin/ssh"),
}
TRUSTED_COMMAND_PATH = "/usr/bin:/bin"
DISABLED_HOOK_EVENTS = (
    "applypatch-msg",
    "pre-applypatch",
    "post-applypatch",
    "pre-commit",
    "pre-merge-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "pre-rebase",
    "post-checkout",
    "post-merge",
    "pre-push",
    "pre-receive",
    "update",
    "proc-receive",
    "post-receive",
    "post-update",
    "reference-transaction",
    "receive-report",
    "push-to-checkout",
    "pre-auto-gc",
    "post-rewrite",
    "sendemail-validate",
    "fsmonitor-watchman",
    "p4-changelist",
    "p4-prepare-changelist",
    "p4-post-changelist",
    "p4-pre-submit",
    "post-index-change",
)
DISABLED_HOOK_EVENT_SET = frozenset(DISABLED_HOOK_EVENTS)
HOOK_EVENT_CONFIG_KEYS = frozenset(("enabled", "jobs"))
MACOS_CREDENTIAL_HELPER = "git-credential-osxkeychain"
MACOS_CODESIGN = Path("/usr/bin/codesign")
MACOS_CREDENTIAL_REQUIREMENT = (
    '=identifier "com.apple.git-credential-osxkeychain" and anchor apple'
)
MACOS_SYSTEM_CREDENTIAL_HELPERS = (
    Path(
        "/Library/Developer/CommandLineTools/usr/libexec/git-core/"
        + MACOS_CREDENTIAL_HELPER
    ),
    Path("/usr/libexec/git-core") / MACOS_CREDENTIAL_HELPER,
)
LINUX_CREDENTIAL_HELPER = "git-credential-cache"
GIT_CONFIG_PROFILE_ENV = "VERSIONKEEPING_GIT_CONFIG_PROFILE"
GIT_CONFIG_PROFILES = frozenset(("host-compatible", "hardened"))
GITHUB_GH_EXECUTABLE = Path("/usr/bin/gh")
GITHUB_ASKPASS_EXECUTABLE = Path("/usr/bin/false")
GITHUB_CREDENTIAL_POLICY = "github-gh-environment-v1"
WINDOWS_GCM_HELPERS = (
    Path("ucrt64/bin/git-credential-manager.exe"),
    Path("ucrt64/bin/git-credential-manager-core.exe"),
    Path("mingw64/bin/git-credential-manager.exe"),
    Path("mingw64/bin/git-credential-manager-core.exe"),
)
WINDOWS_GIT_TOOLCHAIN_BIN_DIRECTORIES = (
    Path("ucrt64/bin"),
    Path("mingw64/bin"),
)
WINDOWS_GIT_RUNTIME = {
    "git": Path("cmd/git.exe"),
    "ssh": Path("usr/bin/ssh.exe"),
    "false": Path("usr/bin/false.exe"),
    "shell": Path("usr/bin/sh.exe"),
}
WINDOWS_REPLACEMENT_RIGHTS = (
    "DeleteSubdirectoriesAndFiles",
    "Delete",
    "ChangePermissions",
    "TakeOwnership",
)
WINDOWS_MUTATION_RIGHTS = (
    "WriteData",
    "AppendData",
    "WriteExtendedAttributes",
    "WriteAttributes",
    *WINDOWS_REPLACEMENT_RIGHTS,
)
WINDOWS_TRUSTED_SIDS = frozenset(
    {
        "S-1-5-18",  # LocalSystem
        "S-1-5-32-544",  # BUILTIN\Administrators
        # NT SERVICE\TrustedInstaller
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
    }
)
WINDOWS_ACCESS_ALLOWED_ACE_TYPE = 0
WINDOWS_ACCESS_ALLOWED_COMPOUND_ACE_TYPE = 4
WINDOWS_ACCESS_ALLOWED_OBJECT_ACE_TYPE = 5
WINDOWS_ACCESS_ALLOWED_CALLBACK_ACE_TYPE = 9
WINDOWS_ACCESS_ALLOWED_CALLBACK_OBJECT_ACE_TYPE = 11
WINDOWS_ACCESS_ALLOWED_ACE_TYPES = frozenset(
    {
        WINDOWS_ACCESS_ALLOWED_ACE_TYPE,
        WINDOWS_ACCESS_ALLOWED_COMPOUND_ACE_TYPE,
        WINDOWS_ACCESS_ALLOWED_OBJECT_ACE_TYPE,
        WINDOWS_ACCESS_ALLOWED_CALLBACK_ACE_TYPE,
        WINDOWS_ACCESS_ALLOWED_CALLBACK_OBJECT_ACE_TYPE,
    }
)
WINDOWS_NON_ALLOW_ACE_TYPES = frozenset(
    {1, 2, 3, 6, 7, 8, 10, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21}
)
WINDOWS_INHERIT_ONLY_ACE = 0x08
WINDOWS_WRITE_DATA = 0x00000002
WINDOWS_GENERIC_ALL = 0x10000000
WINDOWS_GENERIC_WRITE = 0x40000000
WINDOWS_GENERIC_MUTATION_MASK = WINDOWS_GENERIC_ALL | WINDOWS_GENERIC_WRITE
WINDOWS_REPLACEMENT_MASK = 0x000D0040 | WINDOWS_GENERIC_MUTATION_MASK
WINDOWS_MUTATION_MASK = 0x000D0156 | WINDOWS_GENERIC_MUTATION_MASK
TRUSTED_HELPER_PATH_RE = re.compile(r"^/[A-Za-z0-9_./+:-]+$")
TRUSTED_WINDOWS_BUNDLE_PATH_RE = re.compile(
    r"^(?:[A-Za-z]:[\\/]|/)[A-Za-z0-9_./\\+(): -]*$"
)
GIT_SUBPROCESS_ENV_ALLOWLIST = {
    "ALL_PROXY",
    "COMSPEC",
    "HOME",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "LOGNAME",
    "NO_PROXY",
    "SSH_AUTH_SOCK",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "USER",
    "XDG_CONFIG_HOME",
    "all_proxy",
    "https_proxy",
    "http_proxy",
    "no_proxy",
}


def _github_credential_authority(endpoint: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(endpoint)
        return (parsed.scheme == "https" and parsed.hostname == "github.com"
                and parsed.port in (None, 443) and parsed.username is None
                and parsed.password is None and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


def _trusted_root_owned_executable(
    path: Path,
    *,
    allowed_path: re.Pattern[str] | None = None,
    reject_set_id: bool = False,
    allow_root_owned_symlink: bool = False,
) -> str:
    if allowed_path is not None and allowed_path.fullmatch(str(path)) is None:
        raise OSError("executable path is not closed")
    resolved = path.resolve(strict=True)
    redirected = resolved != path
    if redirected:
        link_metadata = path.lstat()
        if (
            not allow_root_owned_symlink
            or not stat.S_ISLNK(link_metadata.st_mode)
            or link_metadata.st_uid != 0
        ):
            raise OSError("executable path is redirected")
    ancestry = set(resolved.parents)
    if redirected:
        ancestry.update(path.parents)
    for parent in ancestry:
        metadata = parent.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != 0
            or stat.S_IMODE(metadata.st_mode) & 0o022
        ):
            raise OSError("executable ancestry is mutable")
    metadata = resolved.lstat()
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != 0
        or stat.S_IMODE(metadata.st_mode) & 0o022
        or stat.S_IMODE(metadata.st_mode) & 0o111 == 0
        or reject_set_id and metadata.st_mode & (stat.S_ISUID | stat.S_ISGID)
    ):
        raise OSError("executable file is not trusted")
    return str(path if redirected else resolved)


def _trusted_system_executable(name: str) -> str:
    try:
        return _trusted_root_owned_executable(TRUSTED_SYSTEM_EXECUTABLES[name])
    except OSError as error:
        raise PolicyGate(
            f"TRUSTED_{name.upper()}_EXECUTABLE_UNAVAILABLE"
        ) from error


def _require_trusted_credential_helper(path: Path) -> str:
    try:
        if not path.is_absolute():
            raise OSError("credential helper path is not absolute")
        codesign = _trusted_root_owned_executable(MACOS_CODESIGN)
        candidates = dict.fromkeys((path, *MACOS_SYSTEM_CREDENTIAL_HELPERS))
        for candidate in candidates:
            try:
                helper = _trusted_root_owned_executable(
                    candidate,
                    allowed_path=TRUSTED_HELPER_PATH_RE,
                    reject_set_id=True,
                )
            except OSError:
                continue
            completed = subprocess.run(
                [
                    codesign,
                    "--verify",
                    "--strict",
                    "--test-requirement",
                    MACOS_CREDENTIAL_REQUIREMENT,
                    helper,
                ],
                env={"PATH": TRUSTED_COMMAND_PATH},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if completed.returncode == 0:
                return helper
        raise OSError("credential helper is not trusted")
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PolicyGate(
            "HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE",
            provider="macos-osxkeychain",
        ) from error


def _require_linux_credential_provider(
    exec_path: Path,
) -> str:
    candidates = (
        exec_path / LINUX_CREDENTIAL_HELPER,
        Path("/usr/bin") / LINUX_CREDENTIAL_HELPER,
    )
    for candidate in candidates:
        try:
            return _trusted_root_owned_executable(
                candidate,
                allowed_path=TRUSTED_HELPER_PATH_RE,
                reject_set_id=True,
                allow_root_owned_symlink=True,
            )
        except OSError:
            continue
    raise PolicyGate(
        "HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE",
        provider="linux-credential-cache",
    )


def _windows_bundle_acl_requests(
    path: Path,
    root: Path,
) -> tuple[tuple[Path, bool], ...]:
    requests = []
    current = path
    while True:
        requests.append((current, False))
        if current == root:
            break
        if current == current.parent:
            raise OSError("Windows Git trust root is unavailable")
        current = current.parent
    program_files_root = root.parent
    requests.append((program_files_root, False))
    anchor = Path(root.anchor)
    current = program_files_root.parent
    while True:
        requests.append((current, True))
        if current == anchor:
            break
        if current == current.parent:
            raise OSError("Windows filesystem trust anchor is unavailable")
        current = current.parent
    return tuple(requests)


def _trusted_windows_bundled_executable(
    path: Path,
    root: Path,
    *,
    check_acls: bool = True,
) -> str:
    if (
        not path.is_absolute()
        or not root.is_absolute()
        or TRUSTED_WINDOWS_BUNDLE_PATH_RE.fullmatch(str(path)) is None
        or TRUSTED_WINDOWS_BUNDLE_PATH_RE.fullmatch(str(root)) is None
    ):
        raise OSError("executable path is not closed")
    resolved_root = root.resolve(strict=True)
    resolved = path.resolve(strict=True)
    if resolved_root not in resolved.parents or resolved != path.absolute():
        raise OSError("executable path is outside the trusted Git installation")
    metadata = path.lstat()
    if path.is_symlink() or not stat.S_ISREG(metadata.st_mode):
        raise OSError("executable file is not trusted")
    if check_acls:
        _windows_paths_have_protected_acls(
            _windows_bundle_acl_requests(resolved, resolved_root)
        )
    return str(resolved)


def _windows_sid_string(
    advapi32: Any,
    kernel32: Any,
    sid: Any,
) -> str:
    import ctypes

    rendered = ctypes.c_void_p()
    if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(rendered)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.wstring_at(rendered.value)
    finally:
        kernel32.LocalFree(rendered)


def _windows_acl_snapshot(
    path: Path,
) -> tuple[str, tuple[tuple[int, int, int, str], ...]]:
    import ctypes
    from ctypes import wintypes

    class _Acl(ctypes.Structure):
        _fields_ = (
            ("AclRevision", wintypes.BYTE),
            ("Sbz1", wintypes.BYTE),
            ("AclSize", wintypes.WORD),
            ("AceCount", wintypes.WORD),
            ("Sbz2", wintypes.WORD),
        )

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.POINTER(ctypes.c_void_p)
    advapi32.GetNamedSecurityInfoW.argtypes = (
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        pointer,
        pointer,
        pointer,
        pointer,
        pointer,
    )
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetAce.argtypes = (
        ctypes.c_void_p,
        wintypes.DWORD,
        pointer,
    )
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, pointer)
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel32.LocalFree.restype = ctypes.c_void_p

    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    status = advapi32.GetNamedSecurityInfoW(
        str(path),
        1,  # SE_FILE_OBJECT
        0x00000001 | 0x00000004,  # OWNER and DACL security information
        ctypes.byref(owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if status != 0:
        raise ctypes.WinError(status)
    try:
        if owner.value is None or dacl.value is None:
            raise OSError("Windows path has an unbounded security descriptor")
        owner_sid = _windows_sid_string(advapi32, kernel32, owner)
        acl = ctypes.cast(dacl, ctypes.POINTER(_Acl)).contents
        aces = []
        for index in range(acl.AceCount):
            ace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                raise ctypes.WinError(ctypes.get_last_error())
            header = ctypes.string_at(ace, 4)
            ace_type = header[0]
            ace_flags = header[1]
            ace_size = int.from_bytes(header[2:4], "little")
            if ace_size < 8:
                raise OSError("Windows path ACL contains a malformed ACE")
            if ace_type in WINDOWS_NON_ALLOW_ACE_TYPES:
                continue
            if ace_type not in WINDOWS_ACCESS_ALLOWED_ACE_TYPES:
                raise OSError("Windows path ACL contains an unknown ACE")
            raw = ctypes.string_at(ace, ace_size)
            access_mask = int.from_bytes(raw[4:8], "little")
            if ace_type in {
                WINDOWS_ACCESS_ALLOWED_ACE_TYPE,
                WINDOWS_ACCESS_ALLOWED_CALLBACK_ACE_TYPE,
            }:
                sid_offset = 8
            elif ace_type == WINDOWS_ACCESS_ALLOWED_COMPOUND_ACE_TYPE:
                sid_offset = 12
            else:
                if ace_size < 12:
                    raise OSError("Windows path ACL contains a malformed ACE")
                object_flags = int.from_bytes(raw[8:12], "little")
                sid_offset = 12
                if object_flags & 0x1:  # ACE_OBJECT_TYPE_PRESENT
                    sid_offset += 16
                if object_flags & 0x2:  # ACE_INHERITED_OBJECT_TYPE_PRESENT
                    sid_offset += 16
            if sid_offset >= ace_size:
                raise OSError("Windows path ACL contains a malformed ACE")
            sid = ctypes.c_void_p(ace.value + sid_offset)
            aces.append(
                (
                    ace_type,
                    ace_flags,
                    access_mask,
                    _windows_sid_string(advapi32, kernel32, sid),
                )
            )
        return owner_sid, tuple(aces)
    finally:
        if descriptor.value is not None:
            kernel32.LocalFree(descriptor)


def _require_windows_acl_trust(
    owner_sid: str,
    aces: Sequence[tuple[int, int, int, str]],
    *,
    replacement_only: bool,
) -> None:
    if owner_sid not in WINDOWS_TRUSTED_SIDS:
        raise OSError("Windows path ACL owner is mutable")
    mutation_mask = (
        WINDOWS_REPLACEMENT_MASK if replacement_only else WINDOWS_MUTATION_MASK
    )
    for ace_type, ace_flags, access_mask, sid in aces:
        if ace_type not in WINDOWS_ACCESS_ALLOWED_ACE_TYPES:
            raise OSError("Windows path ACL contains an unknown allow ACE")
        if ace_flags & WINDOWS_INHERIT_ONLY_ACE:
            continue
        if access_mask & mutation_mask and sid not in WINDOWS_TRUSTED_SIDS:
            raise OSError("Windows path ACL grants mutation rights")


def _windows_paths_have_protected_acls(
    requests: Sequence[tuple[Path, bool]],
) -> None:
    if os.name != "nt":
        return
    try:
        merged_requests: dict[Path, bool] = {}
        for path, replacement_only in requests:
            previous = merged_requests.get(path)
            merged_requests[path] = (
                replacement_only
                if previous is None
                else previous and replacement_only
            )
        closed_requests = tuple(merged_requests.items())
        if not closed_requests:
            raise OSError("Windows ACL request is empty")
        if any(
            not path.is_absolute()
            or TRUSTED_WINDOWS_BUNDLE_PATH_RE.fullmatch(str(path)) is None
            for path, _replacement_only in closed_requests
        ):
            raise OSError("Windows ACL request is not closed")
        for path, replacement_only in closed_requests:
            owner_sid, aces = _windows_acl_snapshot(path)
            _require_windows_acl_trust(
                owner_sid,
                aces,
                replacement_only=replacement_only,
            )
    except OSError as error:
        raise OSError("Windows path ACL is not trusted") from error


def _windows_path_has_protected_acl(
    path: Path,
    *,
    replacement_only: bool = False,
) -> None:
    _windows_paths_have_protected_acls(((path, replacement_only),))


def _windows_path_identity(path: Path) -> tuple[int, ...]:
    resolved = path.resolve(strict=True)
    if resolved != path.absolute():
        raise OSError("Windows runtime path is redirected")
    metadata = resolved.lstat()
    if stat.S_ISDIR(metadata.st_mode):
        # Ancestor directory-content metadata is not runtime object identity.
        return (metadata.st_dev, metadata.st_ino, metadata.st_mode)
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _windows_git_install_roots() -> tuple[Path, ...]:
    if os.name == "nt":
        candidates = _windows_registered_git_roots()
        program_files_roots = _windows_machine_program_files_roots()
    else:
        candidates = []
        program_files_roots = []
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            if value := os.environ.get(variable):
                program_files_roots.append(Path(value))
                candidates.append(Path(value) / "Git")
    allowed_roots = []
    for program_files_root in program_files_roots:
        candidate = program_files_root / "Git"
        if (
            not candidate.is_absolute()
            or TRUSTED_WINDOWS_BUNDLE_PATH_RE.fullmatch(str(candidate)) is None
        ):
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if resolved == candidate.absolute() and resolved not in allowed_roots:
            allowed_roots.append(resolved)
    roots = []
    for candidate in candidates:
        if (
            not candidate.is_absolute()
            or TRUSTED_WINDOWS_BUNDLE_PATH_RE.fullmatch(str(candidate)) is None
        ):
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            continue
        if resolved != candidate.absolute() or resolved not in allowed_roots:
            continue
        if resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


def _windows_registered_git_roots() -> list[Path]:
    try:
        import winreg
    except ImportError:
        return []
    candidates = []
    locations = (
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
    )
    for hive, view in locations:
        try:
            with winreg.OpenKey(
                hive,
                r"SOFTWARE\GitForWindows",
                0,
                winreg.KEY_READ | view,
            ) as key:
                value, value_type = winreg.QueryValueEx(key, "InstallPath")
        except OSError:
            continue
        if value_type == winreg.REG_SZ and isinstance(value, str):
            candidates.append(Path(value))
    return candidates


def _windows_machine_program_files_roots() -> tuple[Path, ...]:
    try:
        import winreg
    except ImportError:
        return ()
    candidates = []
    values = (
        ("ProgramFilesDir", winreg.KEY_WOW64_64KEY),
        ("ProgramFilesDir (x86)", winreg.KEY_WOW64_64KEY),
        ("ProgramFilesDir", winreg.KEY_WOW64_32KEY),
    )
    for name, view in values:
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion",
                0,
                winreg.KEY_READ | view,
            ) as key:
                value, value_type = winreg.QueryValueEx(key, name)
        except OSError:
            continue
        if value_type == winreg.REG_SZ and isinstance(value, str):
            candidate = Path(value)
            if candidate not in candidates:
                candidates.append(candidate)
    return tuple(candidates)


def _windows_trusted_command_path(
    git_root: Path,
    *,
    check_acls: bool = True,
) -> str:
    directories = []
    directory_candidates = (
        (Path("cmd"),),
        WINDOWS_GIT_TOOLCHAIN_BIN_DIRECTORIES,
        (Path("usr/bin"),),
    )
    for candidates in directory_candidates:
        for relative in candidates:
            path = git_root / relative
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            resolved = path.resolve(strict=True)
            if (
                git_root not in resolved.parents
                or resolved != path.absolute()
                or not resolved.is_dir()
            ):
                raise OSError(
                    "trusted command directory is unavailable"
                )
            directories.append(resolved)
            break
        else:
            raise OSError("trusted command directory is unavailable")
    if check_acls:
        _windows_paths_have_protected_acls(
            tuple(
                request
                for directory in directories
                for request in _windows_bundle_acl_requests(
                    directory,
                    git_root,
                )
            )
        )
    return ";".join(str(directory) for directory in directories)


def _require_windows_credential_provider(git_root: Path | None) -> str:
    if git_root is None:
        raise PolicyGate(
            "HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE",
            provider="windows-gcm",
        )
    for relative in WINDOWS_GCM_HELPERS:
        candidate = git_root / relative
        try:
            candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError as error:
            raise PolicyGate(
                "HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE",
                provider="windows-gcm",
            ) from error
        try:
            return _trusted_windows_bundled_executable(
                candidate,
                git_root,
            )
        except OSError as error:
            raise PolicyGate(
                "HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE",
                provider="windows-gcm",
            ) from error
    raise PolicyGate(
        "HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE",
        provider="windows-gcm",
    )


@dataclass(frozen=True)
class _TrustedGitRuntime:
    git_executable: str
    ssh_executable: str
    askpass: str
    shell: str
    command_path: str
    windows_root: Path | None
    host_executables: tuple[HostExecutable, ...] = ()


def _trusted_git_runtime(
    *, config_profile: str, repository_root: Path
) -> _TrustedGitRuntime:
    if sys.platform != "win32":
        host_executables = []
        executables = {}
        for name, path in TRUSTED_SYSTEM_EXECUTABLES.items():
            if config_profile == "host-compatible":
                try:
                    bound = bind_host_executable(
                        path, excluded_roots=(repository_root,)
                    )
                except OSError as error:
                    raise PolicyGate(
                        f"TRUSTED_{name.upper()}_EXECUTABLE_UNAVAILABLE"
                    ) from error
                host_executables.append(bound)
                executables[name] = bound.path
            else:
                executables[name] = _trusted_system_executable(name)
        return _TrustedGitRuntime(
            git_executable=executables["git"],
            ssh_executable=executables["ssh"],
            askpass="false",
            shell="/bin/sh",
            command_path=TRUSTED_COMMAND_PATH,
            windows_root=None,
            host_executables=tuple(host_executables),
        )

    for root in _windows_git_install_roots():
        try:
            executable_paths = {
                name: root / relative
                for name, relative in WINDOWS_GIT_RUNTIME.items()
            }
            executables = {
                name: _trusted_windows_bundled_executable(
                    path,
                    root,
                    check_acls=False,
                )
                for name, path in executable_paths.items()
            }
            command_path = _windows_trusted_command_path(
                root,
                check_acls=False,
            )
            command_directories = tuple(
                Path(directory) for directory in command_path.split(";")
            )
            _windows_paths_have_protected_acls(
                tuple(
                    request
                    for path in (*executable_paths.values(), *command_directories)
                    for request in _windows_bundle_acl_requests(path, root)
                )
            )
        except OSError:
            continue
        return _TrustedGitRuntime(
            git_executable=executables["git"],
            ssh_executable=executables["ssh"],
            askpass=executables["false"],
            shell=executables["shell"],
            command_path=command_path,
            windows_root=root,
        )
    raise PolicyGate("TRUSTED_WINDOWS_RUNTIME_UNAVAILABLE")


def _credential_helper_config(path: str) -> str:
    return re.sub(r"([\t ()])", r"\\\1", Path(path).as_posix())


def _is_hook_setting_key(key: str) -> bool:
    normalized = key.lower()
    if not normalized.startswith("hook."):
        return False
    _name, separator, variable = normalized[len("hook.") :].rpartition(".")
    return bool(separator and variable)


def _unsafe_hook_event_config_class(key: str) -> str | None:
    normalized = key.lower()
    if not normalized.startswith("hook."):
        return None
    name, separator, variable = normalized[len("hook.") :].rpartition(".")
    if (
        separator
        and name in DISABLED_HOOK_EVENT_SET
        and variable not in HOOK_EVENT_CONFIG_KEYS
    ):
        return "hook.<event>.*"
    return None


def _unsafe_git_config_class(key: str) -> str | None:
    normalized = key.lower()
    exact = {
        "core.alternaterefscommand": "core.alternateRefsCommand",
        "core.askpass": "core.askPass",
        "core.attributesfile": "core.attributesFile",
        "core.fsmonitor": "core.fsmonitor",
        "core.gitproxy": "core.gitProxy",
        "core.hookspath": "core.hooksPath",
        "core.sshcommand": "core.sshCommand",
        "core.worktree": "core.worktree",
        "diff.external": "diff.external",
        "gpg.program": "gpg.program",
        "gpg.ssh.defaultkeycommand": "gpg.ssh.defaultKeyCommand",
        "interactive.difffilter": "interactive.diffFilter",
    }
    if normalized in exact:
        return exact[normalized]
    if normalized.startswith("include.") or normalized.startswith("includeif."):
        return "include*.path"
    if re.fullmatch(r"protocol(?:\..*)?\.allow", normalized, re.DOTALL):
        return "protocol.*.allow"
    if re.fullmatch(r"filter\..*\.(?:clean|smudge|process)", normalized, re.DOTALL):
        return "filter.*.(clean|smudge|process)"
    if re.fullmatch(r"hook\..*\.command", normalized, re.DOTALL):
        return "hook.*.command"
    hook_event_class = _unsafe_hook_event_config_class(normalized)
    if hook_event_class is not None:
        return hook_event_class
    if re.fullmatch(r"gpg\..*\.program", normalized, re.DOTALL):
        return "gpg.*.program"
    if re.fullmatch(r"credential(?:\..*)?\.helper", normalized, re.DOTALL):
        return "credential.*.helper"
    if re.fullmatch(r"diff\..*\.(?:command|textconv)", normalized, re.DOTALL):
        return "diff.*.(command|textconv)"
    if re.fullmatch(r"difftool\..*\.cmd", normalized, re.DOTALL):
        return "difftool.*.cmd"
    if re.fullmatch(r"merge\..*\.driver", normalized, re.DOTALL):
        return "merge.*.driver"
    if re.fullmatch(r"mergetool\..*\.cmd", normalized, re.DOTALL):
        return "mergetool.*.cmd"
    if re.fullmatch(
        r"remote\..*\.(?:vcs|uploadpack|receivepack)", normalized, re.DOTALL
    ):
        return "remote.*.(vcs|uploadpack|receivepack)"
    if re.fullmatch(r"url\..*\.(?:insteadof|pushinsteadof)", normalized, re.DOTALL):
        return "url.*.(insteadOf|pushInsteadOf)"
    if re.fullmatch(r"submodule\..*\.update", normalized, re.DOTALL):
        return "submodule.*.update"
    return None


def _unsafe_https_git_config_class(key: str) -> str | None:
    normalized = key.lower()
    if re.fullmatch(r"credential(?:\..+)?\..+", normalized, re.DOTALL):
        return "credential.*"
    if normalized.startswith("http."):
        return "http.*"
    return None


class MalformedRequest(ValueError):
    """The request does not conform to schema version 2."""


def _strict_object(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise MalformedRequest(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str):
    raise MalformedRequest(f"non-finite JSON value: {value}")


def load_request_json(stream: IO[str]) -> Any:
    """Decode strict planner request JSON."""
    return json.load(
        stream,
        object_pairs_hook=_strict_object,
        parse_constant=_reject_constant,
    )


class PolicyGate(RuntimeError):
    def __init__(self, code: str, **evidence: Any):
        super().__init__(code)
        self.code = code
        self.evidence = evidence
        self.context = {}

    def retain_context(self, context: dict) -> None:
        self.context = dict(context)


class GitObjectFormat:
    def __init__(self, name: str, oid_width: int):
        self.name = name
        self.oid_width = oid_width

    def matches(self, value: object) -> bool:
        return (
            isinstance(value, str)
            and len(value) == self.oid_width
            and re.fullmatch(r"[0-9a-f]+", value) is not None
        )


def _validate_sha(value: Any, field: str) -> str:
    if not isinstance(value, str) or SHA_RE.fullmatch(value) is None:
        raise MalformedRequest(f"{field} must be a lowercase full Git object ID")
    return value


def _object_format(repo: "GitRepository") -> GitObjectFormat:
    value = repo.output(["rev-parse", "--show-object-format=storage"])
    width = OBJECT_FORMAT_WIDTHS.get(value)
    if width is None:
        raise PolicyGate("UNSUPPORTED_OR_MIXED_GIT_OBJECT_FORMAT", value=value)
    return GitObjectFormat(value, width)


def _bind_request_object_format(
    request: PublicationRequest, object_format: GitObjectFormat
) -> None:
    values = {
        "start_head": (request.start_head,),
        "source_sha": (request.source_sha,),
        "task_owned_commits": request.task_owned_commits,
        "adopted_commits": request.adopted_commits,
        "removal_authorized_commits": request.removal_authorized_commits,
    }
    for field, object_ids in values.items():
        if not all(object_format.matches(object_id) for object_id in object_ids):
            raise PolicyGate(
                "GIT_OBJECT_ID_FORMAT_MISMATCH",
                field=field,
                object_format=object_format.name,
            )


def _validate_remote(value: Any) -> str:
    if not isinstance(value, str) or not value or CONTROL_RE.search(value):
        raise MalformedRequest(
            "destination remote must be a nonempty control-free string"
        )
    return value


def _validate_heads_ref(value: Any, field: str = "destination ref") -> str:
    if (
        not isinstance(value, str)
        or not value.startswith("refs/heads/")
        or value == "refs/heads/"
        or value.startswith("-")
        or CONTROL_RE.search(value)
        or any(
            token in value
            for token in ("..", "@{", "\\", " ", "~", "^", ":", "?", "*", "[")
        )
        or value.endswith("/")
        or value.endswith(".")
        or "//" in value
        or any(
            component.startswith(".") or component.endswith(".lock")
            for component in value.split("/")
        )
    ):
        raise MalformedRequest(f"{field} must be one full refs/heads/... ref")
    return value


def _sha_set(value: Any, field: str) -> frozenset:
    if not isinstance(value, list):
        raise MalformedRequest(f"{field} must be an array")
    checked = [_validate_sha(item, field) for item in value]
    if len(set(checked)) != len(checked):
        raise MalformedRequest(f"{field} must not contain duplicates")
    return frozenset(checked)


def _default_branch_policy(value: Any) -> Optional[dict]:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
        "ref",
        "direct_push_permitted",
    }:
        raise MalformedRequest(
            "default_branch_policy must be null or contain exactly ref and "
            "direct_push_permitted"
        )
    if type(value["direct_push_permitted"]) is not bool:
        raise MalformedRequest(
            "default_branch_policy direct_push_permitted must be boolean"
        )
    return {
        "ref": _validate_heads_ref(value["ref"], "default_branch_policy ref"),
        "direct_push_permitted": value["direct_push_permitted"],
    }


def parse_request(raw: Any) -> PublicationRequest:
    if not isinstance(raw, dict):
        raise MalformedRequest("request must be a JSON object")
    if set(raw) != EXPECTED_KEYS:
        missing = sorted(EXPECTED_KEYS - set(raw))
        extra = sorted(set(raw) - EXPECTED_KEYS)
        raise MalformedRequest(
            f"request fields differ from schema; missing={missing}, extra={extra}"
        )
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 2:
        raise MalformedRequest("schema_version must equal 2")
    if type(raw["allow_create"]) is not bool:
        raise MalformedRequest("allow_create must be boolean")

    explicit = raw["explicit_destination"]
    if explicit is not None:
        if not isinstance(explicit, dict) or set(explicit) != {"remote", "ref"}:
            raise MalformedRequest(
                "explicit_destination must contain exactly remote and ref"
            )
        explicit = {
            "remote": _validate_remote(explicit["remote"]),
            "ref": _validate_heads_ref(explicit["ref"]),
        }
    creation_base = raw["creation_base_ref"]
    if creation_base is not None:
        creation_base = _validate_heads_ref(creation_base, "creation_base_ref")

    return PublicationRequest(
        schema_version=2,
        start_head=_validate_sha(raw["start_head"], "start_head"),
        source_sha=_validate_sha(raw["source_sha"], "source_sha"),
        task_owned_commits=_sha_set(raw["task_owned_commits"], "task_owned_commits"),
        adopted_commits=_sha_set(raw["adopted_commits"], "adopted_commits"),
        removal_authorized_commits=_sha_set(
            raw["removal_authorized_commits"], "removal_authorized_commits"
        ),
        explicit_destination=explicit,
        default_branch_policy=_default_branch_policy(raw["default_branch_policy"]),
        allow_create=raw["allow_create"],
        creation_base_ref=creation_base,
    )


def _parse_git_maybe_bool(value: str | None) -> bool | None:
    """Return True, False, or None when Git ignores `value` as a boolean.

    In-range `0b` numbers always return True: whether Git parses `0b` depends
    on its C library, so treating them as on can only over-report a hook.
    """
    if value is None:
        return True
    if not value.isascii():
        return None
    lowered = value.lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"", "false", "no", "off"}:
        return False
    match = re.fullmatch(
        r"[ \t\n\v\f\r]*([+-]?)"
        r"(0x[0-9a-f]+|0b[01]+|0[0-7]*|[1-9][0-9]{0,9})([kmg]?)",
        lowered,
    )
    if match is None:
        return None
    sign, digits, unit = match.groups()
    base = {"0x": 16, "0b": 2}.get(digits[:2], 8 if digits[0] == "0" else 10)
    scale = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30}[unit]
    number = (-1 if sign == "-" else 1) * int(digits, base) * scale
    if not -(1 << 31) <= number < (1 << 31):
        return None
    return True if base == 2 else (number != 0)


def _os_error_reason(error: OSError) -> str:
    if error.strerror:
        return error.strerror
    if error.errno is not None:
        return os.strerror(error.errno)
    return type(error).__name__


def _is_valid_skipped_pre_push_hooks(value: Any) -> bool:
    return (
        isinstance(value, list)
        and all(isinstance(item, str) and bool(item) for item in value)
        and len(value) == len(set(value))
    )


def _format_skipped_pre_push_hooks_drift_message(
    added: Sequence[str], removed: Sequence[str]
) -> str:
    parts: list[str] = []
    if added:
        parts.append("added: " + "; ".join(added))
    if removed:
        parts.append("removed: " + "; ".join(removed))
    if parts:
        return (
            "skipped pre-push hooks changed since planning ("
            + "; ".join(parts)
            + "); create a new plan"
        )
    return "skipped pre-push hooks order changed since planning; create a new plan"


def _wrap_skipped_hooks_listing_error(error: Exception) -> PolicyGate:
    if isinstance(error, PolicyGate):
        if error.code == "SKIPPED_HOOKS_UNLISTABLE":
            return error
        return PolicyGate(
            "SKIPPED_HOOKS_UNLISTABLE",
            reason_code=error.code,
            message=f"cannot list skipped Git hooks: {error.code}",
        )
    if isinstance(error, OSError):
        reason = _os_error_reason(error)
        return PolicyGate(
            "SKIPPED_HOOKS_UNLISTABLE",
            reason=reason,
            message=f"cannot list skipped Git hooks: {reason}",
        )
    return PolicyGate(
        "SKIPPED_HOOKS_UNLISTABLE",
        reason=type(error).__name__,
        message=f"cannot list skipped Git hooks: {type(error).__name__}",
    )


def _skipped_hook_names(
    entries: list[tuple[str, str, str | None]],
    hooks_directory: Path | None,
) -> list[str]:
    """Name the hooks that the per-event switches keep from running.

    A hook file is found by its name and mode and is never opened. A hook
    defined in Git configuration is named without its command. `entries` are
    `(scope, key, value)` configuration entries in the order Git read them.
    """
    scopes: dict[str, str] = {}
    events: dict[str, list[str]] = {}
    switched_off: dict[str, bool] = {}
    for scope, key, value in entries:
        if scope == "command" or not key.lower().startswith("hook."):
            continue
        name, separator, variable = key[len("hook.") :].rpartition(".")
        variable = variable.lower()
        if not separator:
            continue
        if variable == "command":
            scopes[name] = scope
        elif variable == "event" and value is not None:
            if value == "":
                events[name] = []
            else:
                events.setdefault(name, []).append(value)
        elif variable == "enabled":
            parsed = _parse_git_maybe_bool(value)
            if parsed is not None:
                switched_off[name] = not parsed
    # The user already switched these events off; that omits only their
    # configured hooks from the notice.
    already_off = {
        name
        for name, is_off in switched_off.items()
        if is_off and name in DISABLED_HOOK_EVENTS
    }
    hooks_dir: Path | None = None
    if hooks_directory is not None:
        try:
            directory_stat = os.stat(hooks_directory)
        except (FileNotFoundError, NotADirectoryError):
            hooks_dir = None
        except OSError as error:
            reason = _os_error_reason(error)
            raise PolicyGate(
                "SKIPPED_HOOKS_UNLISTABLE",
                reason=reason,
                message=(
                    "cannot list skipped Git hooks: hooks directory could "
                    f"not be checked ({reason})"
                ),
            ) from error
        else:
            if stat.S_ISDIR(directory_stat.st_mode):
                hooks_dir = hooks_directory
    names: list[str] = []
    for event in DISABLED_HOOK_EVENTS:
        for name, scope in scopes.items():
            if (
                event in already_off
                or switched_off.get(name)
                or event not in events.get(name, ())
            ):
                continue
            label = (
                scope
                if scope in {"local", "worktree", "global", "system"}
                else "other"
            )
            names.append(
                f"{event} (configured hook {json.dumps(name)}, {label} configuration)"
            )
        if hooks_dir is None:
            continue
        # This tool always keeps hook files out through `core.hooksPath`, and
        # some Git versions still run the file when its event is switched off,
        # so an executable hook file is named either way.
        candidate = hooks_dir / event
        try:
            file_stat = os.stat(candidate)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as error:
            reason = _os_error_reason(error)
            raise PolicyGate(
                "SKIPPED_HOOKS_UNLISTABLE",
                event=event,
                reason=reason,
                message=(
                    f"cannot list skipped Git hooks: {event} hook file could "
                    f"not be checked ({reason})"
                ),
            ) from error
        if stat.S_ISREG(file_stat.st_mode) and os.access(candidate, os.X_OK):
            names.append(f"{event} (hook file)")
    return names


class GitRepository:
    def __init__(
        self,
        path: Path,
        timeout_seconds: int = DEFAULT_GIT_TIMEOUT_SECONDS,
        config_profile: str | None = None,
        publication_credentials: bool = False,
    ):
        self.path = Path(path)
        self.timeout_seconds = timeout_seconds
        self._skipped_hooks_reported = False
        self._skipped_hooks_contexts: set[str | None] = set()
        self._skipped_hooks_seen: list[str] = []
        self._skipped_hooks_list_failed = False
        self._hook_switch_verified: set[tuple[str, str]] = set()
        self.config_profile = (
            config_profile
            if config_profile is not None
            else os.environ.get(GIT_CONFIG_PROFILE_ENV, "host-compatible")
        )
        if self.config_profile not in GIT_CONFIG_PROFILES:
            raise PolicyGate(
                "GIT_CONFIG_PROFILE_UNSUPPORTED",
                profile=self.config_profile,
                supported_profiles=sorted(GIT_CONFIG_PROFILES),
            )
        runtime = _trusted_git_runtime(
            config_profile=self.config_profile, repository_root=self.path
        )
        self.git_executable = runtime.git_executable
        self._host_runtime = runtime.host_executables
        self._windows_git_root = runtime.windows_root
        self._windows_runtime_identities: dict[
            Path,
            tuple[int, ...],
        ] = {}
        if sys.platform == "win32":
            askpass = _credential_helper_config(runtime.askpass)
            ssh_command = _credential_helper_config(runtime.ssh_executable)
            runtime_paths = {
                Path(runtime.git_executable),
                Path(runtime.ssh_executable),
                Path(runtime.askpass),
                Path(runtime.shell),
                *(Path(path) for path in runtime.command_path.split(";")),
            }
            if runtime.windows_root is not None:
                runtime_paths.update(
                    {
                        runtime.windows_root,
                        runtime.windows_root.parent,
                        Path(runtime.windows_root.anchor),
                    }
                )
            for runtime_path in runtime_paths:
                self._bind_windows_runtime_identity(runtime_path)
        else:
            askpass = runtime.askpass
            ssh_command = runtime.ssh_executable
        self._empty_hooks = tempfile.TemporaryDirectory(
            prefix="versionkeeping-empty-hooks-"
        )
        self.hooks_path = Path(self._empty_hooks.name).resolve()
        self._https_credentials_enabled = False
        self._github_provider: HostExecutable | None = None
        self._github_askpass: HostExecutable | None = None
        self._github_policy: dict | None = None
        self._publication_credentials = publication_credentials is True
        self.env = {
            key: value
            for key, value in os.environ.items()
            if key in GIT_SUBPROCESS_ENV_ALLOWLIST
        }
        self.env.update(
            {
                "GIT_ASKPASS": askpass,
                "GIT_EDITOR": "true",
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_NO_REPLACE_OBJECTS": "1",
                "GIT_OPTIONAL_LOCKS": "0",
                "GIT_PAGER": "cat",
                "GIT_SEQUENCE_EDITOR": "true",
                "GIT_SSH_COMMAND": (
                    f"{ssh_command} -oBatchMode=yes -oConnectionAttempts=1 "
                    f"-oConnectTimeout={timeout_seconds}"
                ),
                "GIT_SSH_VARIANT": "ssh",
                "GIT_TERMINAL_PROMPT": "0",
                "GCM_INTERACTIVE": "never",
                "LANG": "C",
                "LC_ALL": "C",
                "PATH": runtime.command_path
                if self.config_profile == "hardened"
                else os.environ.get("PATH", runtime.command_path),
                "SHELL": runtime.shell,
                "SSH_ASKPASS_REQUIRE": "never",
            }
        )
        if self.config_profile == "hardened":
            self.env.update(
                {
                    "GIT_ATTR_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_SYSTEM": os.devnull,
                    "GIT_PROTOCOL_FROM_USER": "0",
                }
            )
        closed_config = (
            ("core.hooksPath", str(self.hooks_path)),
            ("core.fsmonitor", "false"),
            ("core.attributesFile", os.devnull),
            ("credential.helper", ""),
            ("push.gpgSign", "false"),
            ("commit.gpgSign", "false"),
            ("tag.gpgSign", "false"),
            ("protocol.allow", "never"),
            ("protocol.ext.allow", "never"),
            ("protocol.file.allow", "always"),
            ("protocol.https.allow", "always"),
            ("protocol.ssh.allow", "always"),
            ("gc.auto", "0"),
            ("maintenance.auto", "false"),
        )
        hook_disable_config = tuple(
            (f"hook.{event}.enabled", "false") for event in DISABLED_HOOK_EVENTS
        )
        # Both profiles point `core.hooksPath` at the empty directory, so a
        # hook file stays out without relying on the per-event switch. The
        # switch is what keeps a hook defined in Git configuration from
        # running, and `_require_hooks_kept_off` checks both.
        command_config = (
            (*closed_config, *hook_disable_config)
            if self.config_profile == "hardened"
            else (closed_config[0], *hook_disable_config)
        )
        self.env["GIT_CONFIG_COUNT"] = str(len(command_config))
        for index, (key, value) in enumerate(command_config):
            self.env[f"GIT_CONFIG_KEY_{index}"] = key
            self.env[f"GIT_CONFIG_VALUE_{index}"] = value

    def _append_command_config(self, key: str, value: str) -> None:
        index = int(self.env["GIT_CONFIG_COUNT"])
        self.env[f"GIT_CONFIG_KEY_{index}"] = key
        self.env[f"GIT_CONFIG_VALUE_{index}"] = value
        self.env["GIT_CONFIG_COUNT"] = str(index + 1)

    @staticmethod
    def _command_config_pairs(env: dict[str, str]) -> list[tuple[str, str]]:
        return [
            (env[f"GIT_CONFIG_KEY_{index}"], env[f"GIT_CONFIG_VALUE_{index}"])
            for index in range(int(env.get("GIT_CONFIG_COUNT", "0")))
        ]

    @staticmethod
    def _command_config_environment(
        env: dict[str, str], pairs: Sequence[tuple[str, str]]
    ) -> dict[str, str]:
        replaced = {
            key: value
            for key, value in env.items()
            if key != "GIT_CONFIG_COUNT"
            and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
        }
        replaced["GIT_CONFIG_COUNT"] = str(len(pairs))
        for index, (key, value) in enumerate(pairs):
            replaced[f"GIT_CONFIG_KEY_{index}"] = key
            replaced[f"GIT_CONFIG_VALUE_{index}"] = value
        return replaced

    def _bind_windows_runtime_identity(self, path: Path) -> None:
        resolved = path.resolve(strict=True)
        self._windows_runtime_identities[resolved] = _windows_path_identity(
            resolved
        )

    def _verify_windows_runtime_identity(self) -> None:
        for path, expected in self._windows_runtime_identities.items():
            try:
                observed = _windows_path_identity(path)
            except OSError as error:
                raise PolicyGate("TRUSTED_WINDOWS_RUNTIME_CHANGED") from error
            if observed != expected:
                raise PolicyGate("TRUSTED_WINDOWS_RUNTIME_CHANGED")

    def _verify_runtime_identity(self) -> None:
        self._verify_windows_runtime_identity()
        try:
            for executable in self._host_runtime:
                recheck_host_executable(executable)
            if getattr(self, "_github_provider", None) is not None:
                recheck_host_executable(self._github_provider)
            if getattr(self, "_github_askpass", None) is not None:
                recheck_host_executable(self._github_askpass)
        except OSError as error:
            raise PolicyGate("TRUSTED_GIT_RUNTIME_CHANGED") from error

    def publication_credential_policy(self, endpoint: str) -> dict | None:
        """Bind only a selected Linux gh helper to an existing session token.

        This is an ordinary host-trust exception. Values never enter the base
        environment, plan identity, arguments, diagnostics, or storage.
        """
        if (not getattr(self, "_publication_credentials", False)
                or self.config_profile != "host-compatible"
                or not _github_credential_authority(endpoint)):
            return None
        source = next((name for name in ("GH_TOKEN", "GITHUB_TOKEN")
                       if os.environ.get(name)), None)
        if source is None:
            if self._github_policy is not None:
                raise PolicyGate("GITHUB_CREDENTIAL_POLICY_CHANGED")
            return None
        expected = f"!{GITHUB_GH_EXECUTABLE} auth git-credential"
        result = self._run_raw(
            ["config", "--null", "--get-regexp", r"^credential(\..*)?\.helper$"],
            check=False,
            raw_newlines=True,
        )
        if result.returncode not in (0, 1):
            raise PolicyGate("GIT_CONFIGURATION_UNAVAILABLE")
        declarations = []
        ambiguous = False
        for entry in result.stdout.split("\0"):
            if not entry:
                continue
            key, separator, value = entry.partition("\n")
            if not separator:
                raise PolicyGate("GIT_CONFIGURATION_INVENTORY_MALFORMED")
            if key.lower() != "credential.helper":
                scope = key[len("credential."):-len(".helper")]
                try:
                    scoped = urllib.parse.urlsplit(scope)
                    if (scoped.scheme not in ("http", "https") or not scoped.hostname
                            or scoped.username is not None or scoped.password is not None
                            or scoped.query or scoped.fragment or "*" in scope):
                        raise ValueError("ambiguous credential scope")
                    if scoped.scheme != "https" or scoped.hostname != "github.com":
                        continue
                    if scoped.port not in (None, 443):
                        continue
                except ValueError:
                    ambiguous = True
            # Check the whole possible chain, not --get-urlmatch's final scalar.
            # Conservatively reject even a conflicting path-specific helper.
            declarations.append([key, value])
        if not any(value == expected for _key, value in declarations):
            if self._github_policy is not None:
                raise PolicyGate("GITHUB_CREDENTIAL_POLICY_CHANGED")
            return None
        if not sys.platform.startswith("linux"):
            raise PolicyGate("GITHUB_CREDENTIAL_PROVIDER_UNAVAILABLE", platform=sys.platform)
        if ambiguous or any(value not in ("", expected) for _key, value in declarations):
            raise PolicyGate("GITHUB_CREDENTIAL_HELPER_CONFLICT")
        self._reject_configured_classes(
            lambda key: ("includeIf.*" if key.lower().startswith("includeif.") else
                         "http.*" if key.lower().startswith("http.") else
                         "credential.*" if key.lower().startswith("credential.")
                         and not key.lower().endswith(".helper") else
                         "url.*.rewrite" if _unsafe_git_config_class(key)
                         == "url.*.(insteadOf|pushInsteadOf)" else None),
        )
        match = self._run_raw(
            ["config", "--null", "--get-urlmatch", "credential.helper", endpoint],
            check=False,
            raw_newlines=True,
        )
        if match.returncode != 0 or match.stdout != expected + "\0":
            raise PolicyGate("GITHUB_CREDENTIAL_HELPER_UNSELECTED")
        try:
            if self._github_provider is None:
                self._github_provider = bind_host_executable(
                    GITHUB_GH_EXECUTABLE, excluded_roots=(self.path,),
                )
            recheck_host_executable(self._github_provider)
        except OSError:
            raise PolicyGate("GITHUB_CREDENTIAL_PROVIDER_UNAVAILABLE") from None
        try:
            if self._github_askpass is None:
                self._github_askpass = bind_host_executable(
                    GITHUB_ASKPASS_EXECUTABLE, excluded_roots=(self.path,),
                )
            recheck_host_executable(self._github_askpass)
        except OSError:
            raise PolicyGate("GITHUB_CREDENTIAL_FALLBACK_UNAVAILABLE") from None
        policy = {
            "policy": GITHUB_CREDENTIAL_POLICY, "authority": "github.com:443",
            "source": source, "helper": expected, "declarations": declarations,
            "provider_identity": [[str(path), list(identity)]
                                  for path, identity in self._github_provider.identities],
            "askpass_identity": [[str(path), list(identity)]
                                 for path, identity in self._github_askpass.identities],
        }
        if self._github_policy is not None and policy != self._github_policy:
            raise PolicyGate("GITHUB_CREDENTIAL_POLICY_CHANGED")
        self._github_policy = policy
        return policy

    def _credential_environment(self, endpoint: str) -> tuple[dict, list[str]]:
        env = self.env.copy()
        policy = self.publication_credential_policy(endpoint)
        if policy is None:
            return env, []
        value = os.environ.get(policy["source"])
        if not value:
            raise PolicyGate("GITHUB_CREDENTIAL_POLICY_CHANGED")
        env.update({policy["source"]: value, "GH_PROMPT_DISABLED": "1",
                    "GH_NO_UPDATE_NOTIFIER": "1",
                    "GIT_ASKPASS": self._github_askpass.path,
                    "SSH_ASKPASS": self._github_askpass.path,
                    "GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never"})
        return env, ["-c", "credential.helper=", "-c", "credential.helper=" + policy["helper"],
                     "-c", "http.sslVerify=true", "-c", "http.followRedirects=false",
                     "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={self.hooks_path}"]

    def enable_https_credentials(self, endpoint: str) -> None:
        """Bind one trusted noninteractive provider for one HTTPS execution."""
        _validate_transport_endpoint(
            endpoint, self.path, config_profile=self.config_profile
        )
        if urllib.parse.urlsplit(endpoint).scheme.lower() != "https":
            return
        if self._https_credentials_enabled:
            if self.config_profile == "host-compatible":
                self._reject_configured_classes(
                    _unsafe_https_git_config_class,
                    scopes={"local", "worktree"},
                )
            else:
                self._reject_configured_classes(_unsafe_https_git_config_class)
            return
        if self.config_profile == "host-compatible":
            self._reject_configured_classes(
                _unsafe_https_git_config_class,
                scopes={"local", "worktree"},
            )
            self._https_credentials_enabled = True
            return
        self._reject_configured_classes(_unsafe_https_git_config_class)
        exec_path = Path(self.output(["--exec-path"]))
        if sys.platform == "darwin":
            helper = _require_trusted_credential_helper(
                exec_path / MACOS_CREDENTIAL_HELPER
            )
            helper_config = _credential_helper_config(helper)
        elif sys.platform.startswith("linux"):
            helper = _require_linux_credential_provider(exec_path)
            helper_config = _credential_helper_config(helper)
        elif sys.platform == "win32":
            helper = _require_windows_credential_provider(
                self._windows_git_root
            )
            helper_config = _credential_helper_config(helper)
            self._bind_windows_runtime_identity(Path(helper))
            self.env["GCM_CREDENTIAL_STORE"] = "wincredman"
            self._append_command_config(
                "credential.credentialStore",
                "wincredman",
            )
        else:
            raise PolicyGate(
                "HTTPS_CREDENTIAL_PROVIDER_UNAVAILABLE",
                provider="platform-credential-provider",
            )
        self._append_command_config("credential.helper", helper_config)
        self._https_credentials_enabled = True

    def ensure_https_credentials(self, endpoint: str) -> None:
        """Check the selected provider before any push actuation."""
        if urllib.parse.urlsplit(endpoint).scheme.lower() != "https":
            return
        self.enable_https_credentials(endpoint)
        parsed = urllib.parse.urlsplit(endpoint)
        query = (
            f"protocol={parsed.scheme}\n"
            f"host={parsed.netloc}\n"
            f"path={parsed.path.lstrip('/')}\n\n"
        )
        self._verify_runtime_identity()
        env, credential_config = self._credential_environment(endpoint)
        try:
            result = subprocess.run(
                [self.git_executable, *credential_config, "credential", "fill"],
                cwd=str(self.path),
                env=env,
                input=query,
                text=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=self.timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise PolicyGate(
                "HTTPS_CREDENTIALS_UNAVAILABLE",
                profile=self.config_profile,
            ) from error
        self._verify_runtime_identity()
        if result.returncode != 0:
            raise PolicyGate(
                "HTTPS_CREDENTIALS_UNAVAILABLE",
                profile=self.config_profile,
            )

    def __enter__(self) -> "GitRepository":
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        try:
            if not self._skipped_hooks_reported and self._skipped_hooks_contexts:
                self._skipped_hooks_reported = True
                notice = self._format_skipped_hooks_notice(
                    None
                    if self._skipped_hooks_list_failed
                    else self._merged_skipped_hook_names()
                )
                if notice is not None:
                    print(notice, file=sys.stderr)
        finally:
            self._empty_hooks.cleanup()

    @staticmethod
    def _git_operation_name(args: Sequence[str]) -> str:
        index = 0
        while index < len(args):
            if args[index] == "-c" and index + 1 < len(args):
                index += 2
            elif args[index].startswith("--config-env="):
                index += 1
            else:
                return args[index]
        return "git"

    def _run_raw(
        self,
        args: Sequence[str],
        check: bool = True,
        allowed: Sequence[int] = (),
        env_overrides: Optional[Dict[str, str]] = None,
        credential_endpoint: str | None = None,
        raw_newlines: bool = False,
        ordinary_hooks_directory: bool = False,
        on_command_start: Callable[[], None] | None = None,
    ) -> subprocess.CompletedProcess:
        env, credential_config = (self._credential_environment(credential_endpoint)
                                  if credential_endpoint is not None else (self.env.copy(), []))
        if ordinary_hooks_directory:
            # Only for asking Git where its hooks directory is: the answer
            # would otherwise be this tool's own empty directory.
            env = self._command_config_environment(
                env,
                [
                    pair
                    for pair in self._command_config_pairs(env)
                    if pair[0].lower() != "core.hookspath"
                ],
            )
        if env_overrides:
            if len(env_overrides) != 1 or not (
                set(env_overrides)
                <= {
                    "VERSIONKEEPING_PUBLICATION_ENDPOINT",
                    "VERSIONKEEPING_PUBLICATION_POLICY_ENDPOINT",
                }
            ):
                raise PolicyGate("GIT_CONFIG_ENVIRONMENT_OVERRIDE_REJECTED")
            env.update(env_overrides)
        self._verify_runtime_identity()
        if on_command_start is not None:
            on_command_start()
        try:
            completed = subprocess.run(
                [self.git_executable, *credential_config, *args],
                cwd=str(self.path),
                env=env,
                stdin=subprocess.DEVNULL,
                text=not raw_newlines,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout_seconds,
            )
        except subprocess.TimeoutExpired as error:
            raise PolicyGate(
                "GIT_COMMAND_TIMEOUT",
                operation=self._git_operation_name(args),
                timeout_seconds=self.timeout_seconds,
            ) from error
        self._verify_runtime_identity()
        if raw_newlines:
            encoding = sys.getfilesystemencoding()
            stdout = (
                completed.stdout.decode(encoding, errors="surrogateescape")
                if isinstance(completed.stdout, bytes)
                else completed.stdout
            )
            stderr = (
                completed.stderr.decode(encoding, errors="surrogateescape")
                if isinstance(completed.stderr, bytes)
                else completed.stderr
            )
            if stdout is not completed.stdout or stderr is not completed.stderr:
                completed = subprocess.CompletedProcess(
                    completed.args, completed.returncode, stdout, stderr
                )
        if check and completed.returncode != 0 and completed.returncode not in allowed:
            raise RuntimeError(
                f"git command failed ({completed.returncode}): "
                f"{self._git_operation_name(args)}"
            )
        return completed

    def run_transport(
        self,
        args: Sequence[str],
        endpoint: str,
        *,
        check: bool = True,
        env_overrides: Optional[Dict[str, str]] = None,
        expected_pre_push_hooks: Optional[Sequence[str]] = None,
        on_command_start: Callable[[], None] | None = None,
    ):
        _validate_transport_endpoint(endpoint, self.path, config_profile=self.config_profile)
        if env_overrides != {"VERSIONKEEPING_PUBLICATION_ENDPOINT": endpoint}:
            raise PolicyGate("GIT_CONFIG_ENVIRONMENT_OVERRIDE_REJECTED")
        policy_config_args: list[str] = []
        index = 0
        while index < len(args):
            if args[index] == "-c" and index + 1 < len(args):
                index += 2
            elif args[index].startswith("--config-env=remote.versionkeeping-publication-"):
                suffix = "=VERSIONKEEPING_PUBLICATION_ENDPOINT"
                if not args[index].endswith(suffix):
                    raise PolicyGate("GIT_CONFIG_ENVIRONMENT_OVERRIDE_REJECTED")
                policy_config_args.append(
                    args[index][: -len(suffix)]
                    + "=VERSIONKEEPING_PUBLICATION_POLICY_ENDPOINT"
                )
                index += 1
            else:
                break
        if index == len(args) or args[index] not in {"ls-remote", "fetch", "push"}:
            raise PolicyGate("GIT_CREDENTIAL_TRANSPORT_REQUIRED")
        policy_env_overrides = (
            {"VERSIONKEEPING_PUBLICATION_POLICY_ENDPOINT": endpoint}
            if policy_config_args
            else None
        )
        self._establish_inert_policy(
            config_args=policy_config_args,
            env_overrides=policy_env_overrides,
            refresh_skipped_hooks=True,
        )
        if expected_pre_push_hooks is not None:
            self._require_skipped_pre_push_hooks_unchanged(
                expected_pre_push_hooks,
                config_args=policy_config_args,
                env_overrides=policy_env_overrides,
            )
        return self._run_raw(args, check=check, env_overrides=env_overrides,
                             credential_endpoint=endpoint,
                             on_command_start=on_command_start)

    def _config_key_inventory(
        self,
        *,
        includes: bool,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> list[tuple[str, str, str]]:
        result = self._run_raw(
            [
                *config_args,
                "config",
                "--null",
                "--show-origin",
                "--show-scope",
                "--includes" if includes else "--no-includes",
                "--name-only",
                "--list",
            ],
            check=False,
            env_overrides=env_overrides,
            raw_newlines=True,
        )
        if result.returncode != 0:
            raise PolicyGate("GIT_CONFIGURATION_UNAVAILABLE")
        fields = result.stdout.split("\0")
        if fields and fields[-1] == "":
            fields.pop()
        if len(fields) % 3 != 0:
            raise PolicyGate("GIT_CONFIGURATION_INVENTORY_MALFORMED")
        return [
            (fields[index], fields[index + 1], fields[index + 2])
            for index in range(0, len(fields), 3)
        ]

    def _establish_inert_policy(
        self,
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
        refresh_skipped_hooks: bool = False,
    ) -> None:
        # Runs before every command: configuration written after an earlier
        # check must not take effect, so the result is never cached.
        without_includes = self._config_key_inventory(
            includes=False,
            config_args=config_args,
            env_overrides=env_overrides,
        )
        include_classes = {
            config_class
            for scope, _origin, key in without_includes
            if scope != "command"
            if self.config_profile == "hardened"
            or scope in {"local", "worktree"}
            if (config_class := _unsafe_git_config_class(key))
            == "include*.path"
        }
        if include_classes:
            raise PolicyGate(
                "UNSAFE_GIT_CONFIGURATION",
                config_classes=sorted(include_classes),
            )
        inventory = self._config_key_inventory(
            includes=True,
            config_args=config_args,
            env_overrides=env_overrides,
        )
        scopes = None if self.config_profile == "hardened" else {"local", "worktree"}
        unsafe_classes = {
            config_class
            for scope, _origin, key in inventory
            if scope != "command"
            if scopes is None or scope in scopes
            if (config_class := _unsafe_git_config_class(key)) is not None
        }
        if unsafe_classes:
            raise PolicyGate(
                "UNSAFE_GIT_CONFIGURATION",
                config_classes=sorted(unsafe_classes),
            )
        self._require_hooks_kept_off(
            inventory,
            config_args=config_args,
            env_overrides=env_overrides,
        )
        self._record_skipped_hooks(
            config_args=config_args,
            env_overrides=env_overrides,
            refresh=refresh_skipped_hooks,
        )

    def _require_hooks_kept_off(
        self,
        inventory: list[tuple[str, str, str]],
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> None:
        """Refuse to run when a hook is not known to stay switched off."""
        # Git lists the configuration this tool passes with each command. When
        # the empty hooks directory is not in that list, this Git did not read
        # it, and nothing here keeps a hook file or a configured hook out.
        if not any(
            scope == "command" and key.lower() == "core.hookspath"
            for scope, _origin, key in inventory
        ):
            raise PolicyGate("GIT_COMMAND_CONFIGURATION_NOT_APPLIED")
        # A hook defined in Git configuration is not found in a hooks
        # directory: only the per-event switch keeps it out. The checks above
        # refuse one in the repository's own configuration, so what is left is
        # a hook the default profile loads from user-level or system-level
        # configuration.
        expected_hook_keys = {
            key
            for scope, _origin, key in inventory
            if scope != "command" and _is_hook_setting_key(key)
        }
        names = {
            key[len("hook.") : -len(".command")]
            for key in expected_hook_keys
            if key.lower().endswith(".command")
        }
        declared: dict[str, list[str]] = {}
        invalid_hooks: set[str] = set()
        has_valueless_setting = False
        if expected_hook_keys:
            declared, invalid_hooks, has_valueless_setting = (
                self._configured_hook_settings(
                    expected_hook_keys,
                    config_args=config_args,
                    env_overrides=env_overrides,
                )
            )
        events: set[str] = set()
        if names:
            for name in names:
                hook_events = declared.get(name, [])
                # A hook this tool has no switch for cannot be kept switched
                # off: one with a valueless event or command declaration, one
                # with no event, one for an event outside the list, or one
                # named like an event, which makes the event switch ambiguous.
                if (
                    name in invalid_hooks
                    or name.lower() in DISABLED_HOOK_EVENT_SET
                    or not hook_events
                    or any(
                        event not in DISABLED_HOOK_EVENT_SET
                        for event in hook_events
                    )
                ):
                    raise PolicyGate(
                        "UNSAFE_GIT_CONFIGURATION",
                        config_classes=["hook.*.command"],
                    )
                events.update(hook_events)
        # A non-event-level key under an event's name (such as
        # `hook.<event>.parallel`, even without a value or a matching
        # `.command`) can make Git treat the event name as a hook friendly-name
        # and ignore the per-event switch. Refuse it across every loaded scope
        # before probing.
        colliding_classes = {
            config_class
            for scope, _origin, key in inventory
            if scope != "command"
            if (config_class := _unsafe_hook_event_config_class(key))
            is not None
        }
        if colliding_classes:
            raise PolicyGate(
                "UNSAFE_GIT_CONFIGURATION",
                config_classes=sorted(colliding_classes),
            )
        # Any three-part `hook.<name>.<key>` declaration with no value is
        # refused across every loaded scope before probing, regardless of key,
        # letter case, or Git version.
        if has_valueless_setting:
            raise PolicyGate(
                "UNSAFE_GIT_CONFIGURATION",
                config_classes=["hook.*.* without value"],
            )
        if not names:
            return
        probe_names = ("probe", "") if "" in names else ("probe",)
        pending = {
            (probe_name, event)
            for probe_name in probe_names
            for event in events
        } - self._hook_switch_verified
        if not pending:
            return
        # Which hooks are configured is read again before every command. What
        # the installed Git does with the switch does not change during a run,
        # so each event is tried once.
        if not self._git_honors_hook_event_switch(pending):
            raise PolicyGate(
                "GIT_HOOK_SWITCH_UNVERIFIED",
                events=sorted({event for _name, event in pending}),
            )
        self._hook_switch_verified.update(pending)

    def _configured_hook_settings(
        self,
        expected_hook_keys: set[str],
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> tuple[dict[str, list[str]], set[str], bool]:
        listed = self._run_raw(
            [
                *config_args,
                "config",
                "--null",
                "--show-scope",
                "--includes",
                "--get-regexp",
                r"^hook\..*\..+$",
            ],
            check=False,
            env_overrides=env_overrides,
            raw_newlines=True,
        )
        if listed.returncode not in (0, 1):
            raise PolicyGate("GIT_CONFIGURATION_UNAVAILABLE")
        fields = listed.stdout.split("\0")
        if fields and fields[-1] == "":
            fields.pop()
        if len(fields) % 2 != 0:
            raise PolicyGate("GIT_CONFIGURATION_INVENTORY_MALFORMED")
        events: dict[str, list[str]] = {}
        invalid_hooks: set[str] = set()
        seen_keys: set[str] = set()
        has_valueless_setting = False
        for index in range(0, len(fields), 2):
            if fields[index] == "command":
                continue
            raw_entry = fields[index + 1]
            newline = raw_entry.find("\n")
            key = raw_entry if newline < 0 else raw_entry[:newline]
            if not _is_hook_setting_key(key):
                continue
            seen_keys.add(key)
            lowered = key.lower()
            if newline < 0:
                # Inspect only whether a value separator was present; never
                # store or print a hook's command.
                has_valueless_setting = True
                if lowered.endswith(".command"):
                    invalid_hooks.add(key[len("hook.") : -len(".command")])
                elif lowered.endswith(".event"):
                    invalid_hooks.add(key[len("hook.") : -len(".event")])
                continue
            if lowered.endswith(".event"):
                name = key[len("hook.") : -len(".event")]
                value = raw_entry[newline + 1 :]
                if value == "":
                    # Git reads an empty value as a reset of the events so far.
                    events[name] = []
                else:
                    events.setdefault(name, []).append(value)
        if not expected_hook_keys.issubset(seen_keys):
            raise PolicyGate("GIT_CONFIGURATION_INVENTORY_MALFORMED")
        return events, invalid_hooks, has_valueless_setting

    def _run_hook_switch_probe(
        self,
        args: Sequence[str],
        probe_repo: Path,
        probe_home: Path,
        *,
        switched_off: bool,
    ) -> subprocess.CompletedProcess:
        # The probe repository gets this tool's command configuration and no
        # user-level or system-level configuration, so the control run, which
        # leaves the switch out, cannot reach a hook of the user's.
        env = self._command_config_environment(
            self.env,
            [
                ("core.hooksPath", str(self.hooks_path)),
                *(
                    (f"hook.{event}.enabled", "false")
                    for event in (DISABLED_HOOK_EVENTS if switched_off else ())
                ),
            ],
        )
        env.update(
            {
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
                "HOME": str(probe_home),
                "XDG_CONFIG_HOME": str(probe_home / "xdg"),
            }
        )
        self._verify_runtime_identity()
        completed = subprocess.run(
            [self.git_executable, *args],
            cwd=str(probe_repo),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=self.timeout_seconds,
        )
        self._verify_runtime_identity()
        return completed

    def _git_honors_hook_event_switch(self, pending: set[tuple[str, str]]) -> bool:
        """Try the per-event switch on a configured hook in a scratch repository.

        For each event, a probe hook must run with the switch left out and
        must not run with the switch set, even where the repository's own
        configuration enables the event.
        """
        try:
            with tempfile.TemporaryDirectory(
                prefix="versionkeeping-hook-probe-"
            ) as tmpdir:
                probe_root = Path(tmpdir).resolve()
                probe_repo = probe_root / "repo"
                probe_home = probe_root / "home"
                probe_repo.mkdir(mode=0o700)
                probe_home.mkdir(mode=0o700)
                initialized = self._run_hook_switch_probe(
                    ["init", "-q"], probe_repo, probe_home, switched_off=True
                )
                if initialized.returncode != 0:
                    return False
                config_path = probe_repo / ".git" / "config"
                base_config = config_path.read_bytes()
                marker = probe_root / "marker"
                token = "hook-switch-probe"
                command = (
                    f"printf %s {shlex.quote(token)} > {shlex.quote(str(marker))}"
                )
                escaped = command.replace("\\", "\\\\").replace('"', '\\"')
                for probe_name in sorted({name for name, _event in pending}):
                    probe_events = sorted(
                        event for name, event in pending if name == probe_name
                    )
                    config_path.write_bytes(base_config)
                    with config_path.open(
                        "a",
                        encoding=sys.getfilesystemencoding(),
                        errors="surrogateescape",
                    ) as handle:
                        handle.write(f'\n[hook "{probe_name}"]\n')
                        for event in probe_events:
                            handle.write(f"\tevent = {event}\n")
                        handle.write(f'\tcommand = "{escaped}"\n\tenabled = true\n')
                        for event in probe_events:
                            handle.write(f'[hook "{event}"]\n\tenabled = true\n')
                    for event in probe_events:
                        if marker.exists():
                            marker.unlink()
                        control = self._run_hook_switch_probe(
                            ["hook", "run", event],
                            probe_repo,
                            probe_home,
                            switched_off=False,
                        )
                        if (
                            control.returncode != 0
                            or not marker.is_file()
                            or marker.read_text(encoding="utf-8") != token
                        ):
                            return False
                        marker.unlink()
                        switched_off = self._run_hook_switch_probe(
                            ["hook", "run", event],
                            probe_repo,
                            probe_home,
                            switched_off=True,
                        )
                        if switched_off.returncode != 0 or marker.exists():
                            return False
                return True
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            return False

    def _repository_skipped_hook_names(
        self,
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> list[str]:
        # Configured hooks: the names of their command keys, and the values of
        # their event and enabled keys only. A command value is never requested.
        entries: list[tuple[str, str, str | None]] = [
            (scope, key, None)
            for scope, _origin, key in self._config_key_inventory(
                includes=True,
                config_args=config_args,
                env_overrides=env_overrides,
            )
            if key.lower().startswith("hook.") and key.lower().endswith(".command")
        ]
        listed = self._run_raw(
            [
                *config_args,
                "config",
                "--null",
                "--show-scope",
                "--includes",
                "--get-regexp",
                r"^hook\..*\.(event|enabled)$",
            ],
            check=False,
            env_overrides=env_overrides,
            raw_newlines=True,
        )
        if listed.returncode not in (0, 1):
            raise PolicyGate("GIT_CONFIGURATION_UNAVAILABLE")
        fields = listed.stdout.split("\0")
        if fields and fields[-1] == "":
            fields.pop()
        if len(fields) % 2 != 0:
            raise PolicyGate("GIT_CONFIGURATION_INVENTORY_MALFORMED")
        for index in range(0, len(fields), 2):
            key, separator, value = fields[index + 1].partition("\n")
            entries.append((fields[index], key, value if separator else None))
        # Every command points `core.hooksPath` at an empty directory, so the
        # directory an ordinary Git command would use is looked up apart from
        # it. The hardened profile refuses any configured hooks directory and
        # derives the repository's own. The default profile asks Git with the
        # override left out, which also honors a user-level setting.
        hardened = self.config_profile == "hardened"
        located_result = self._run_raw(
            ["rev-parse", "--git-common-dir"]
            if hardened
            else [*config_args, "rev-parse", "--git-path", "hooks"],
            check=False,
            env_overrides=None if hardened else env_overrides,
            raw_newlines=True,
            ordinary_hooks_directory=not hardened,
        )
        if located_result.returncode != 0:
            raise PolicyGate("GIT_HOOKS_DIRECTORY_UNAVAILABLE")
        located = located_result.stdout.removesuffix("\n")
        if not located or "\0" in located:
            raise PolicyGate("GIT_HOOKS_DIRECTORY_UNAVAILABLE")
        directory = self.path / located / "hooks" if hardened else self.path / located
        return _skipped_hook_names(entries, directory)

    @staticmethod
    def _endpoint_policy_context(
        endpoint: str,
    ) -> tuple[list[str], dict[str, str]]:
        alias = f"versionkeeping-publication-{secrets.token_hex(16)}"
        env_name = "VERSIONKEEPING_PUBLICATION_POLICY_ENDPOINT"
        return (
            [f"--config-env=remote.{alias}.url={env_name}"],
            {env_name: endpoint},
        )

    def _collect_skipped_pre_push_hooks(
        self,
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> list[str]:
        """List skipped `pre-push` hooks freshly across base and endpoint configs."""
        try:
            plain_names = self._repository_skipped_hook_names()
            endpoint_names = (
                self._repository_skipped_hook_names(
                    config_args=config_args,
                    env_overrides=env_overrides,
                )
                if config_args
                else []
            )
        except (PolicyGate, RuntimeError, OSError) as error:
            self._skipped_hooks_list_failed = True
            raise _wrap_skipped_hooks_listing_error(error) from error
        merged: list[str] = []
        for source in (plain_names, endpoint_names):
            for name in source:
                if name not in self._skipped_hooks_seen:
                    self._skipped_hooks_seen.append(name)
                if name not in merged:
                    merged.append(name)
        return [
            name
            for name in sorted(
                merged,
                key=lambda item: (item.endswith("(hook file)"), merged.index(item)),
            )
            if name.partition(" ")[0] == "pre-push"
        ]

    def skipped_pre_push_hooks(self, endpoint: str) -> list[str]:
        """List every skipped `pre-push` hook visible with or without `endpoint`."""
        policy_config_args, policy_env_overrides = self._endpoint_policy_context(
            endpoint
        )
        return self._collect_skipped_pre_push_hooks(
            config_args=policy_config_args,
            env_overrides=policy_env_overrides,
        )

    def _require_skipped_pre_push_hooks_unchanged(
        self,
        expected: Sequence[str],
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> None:
        observed = self._collect_skipped_pre_push_hooks(
            config_args=config_args,
            env_overrides=env_overrides,
        )
        expected_list = list(expected)
        added = [hook for hook in observed if hook not in expected_list]
        removed = [hook for hook in expected_list if hook not in observed]
        if added or removed or observed != expected_list:
            raise PolicyGate(
                "REVIEWED_SKIPPED_PRE_PUSH_HOOKS_CHANGED",
                added=added,
                removed=removed,
                message=_format_skipped_pre_push_hooks_drift_message(
                    added, removed
                ),
            )

    @staticmethod
    def _format_skipped_hooks_notice(names: list[str] | None) -> str | None:
        if names is None:
            return (
                "notice: Git hooks are switched off in this repository for "
                "this run; the hooks that did not run in it could not be listed"
            )
        if not names:
            return None
        return (
            "notice: Git hooks switched off in this repository for this run "
            "and not run in it: " + "; ".join(names)
        )

    def _merged_skipped_hook_names(self) -> list[str]:
        event_order = {
            event: index for index, event in enumerate(DISABLED_HOOK_EVENTS)
        }
        return sorted(
            self._skipped_hooks_seen,
            key=lambda item: (
                event_order.get(item.partition(" ")[0], len(event_order)),
                item.endswith("(hook file)"),
                self._skipped_hooks_seen.index(item),
            ),
        )

    def _record_skipped_hooks(
        self,
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
        refresh: bool = False,
    ) -> None:
        endpoint_value = (
            next(iter(env_overrides.values()))
            if config_args and env_overrides
            else None
        )
        context_key = (
            _fingerprint(endpoint_value) if endpoint_value is not None else None
        )
        if not refresh and context_key in self._skipped_hooks_contexts:
            return
        self._skipped_hooks_contexts.add(context_key)
        try:
            names = self._repository_skipped_hook_names(
                config_args=config_args,
                env_overrides=env_overrides,
            )
        except (PolicyGate, RuntimeError, OSError):
            self._skipped_hooks_list_failed = True
            return
        for name in names:
            if name not in self._skipped_hooks_seen:
                self._skipped_hooks_seen.append(name)

    def skipped_hooks_notice(
        self,
        *,
        config_args: Sequence[str] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> str | None:
        """Say which hooks stay switched off, without running or reading one.

        The notice speaks for this repository only. A repository that receives
        a push runs its own Git process, which this tool does not configure.
        """
        try:
            names = self._repository_skipped_hook_names(
                config_args=config_args,
                env_overrides=env_overrides,
            )
        except (PolicyGate, RuntimeError, OSError):
            return self._format_skipped_hooks_notice(None)
        return self._format_skipped_hooks_notice(names)

    def _configured_classes(
        self,
        classifier: Callable[[str], str | None],
        scopes: set[str] | None = None,
    ) -> set[str]:
        return {
            config_class
            for scope, _origin, key in self._config_key_inventory(includes=True)
            if scope != "command"
            if scopes is None or scope in scopes
            if (config_class := classifier(key)) is not None
        }

    def _reject_configured_classes(
        self,
        classifier: Callable[[str], str | None],
        scopes: set[str] | None = None,
    ) -> None:
        unsafe_classes = self._configured_classes(classifier, scopes=scopes)
        if unsafe_classes:
            raise PolicyGate(
                "UNSAFE_GIT_CONFIGURATION",
                config_classes=sorted(unsafe_classes),
            )

    def run(
        self,
        args: Sequence[str],
        check: bool = True,
        allowed: Sequence[int] = (),
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> subprocess.CompletedProcess:
        self._establish_inert_policy()
        return self._run_raw(
            args,
            check=check,
            allowed=allowed,
            env_overrides=env_overrides,
        )

    def output(self, args: Sequence[str], allowed: Sequence[int] = ()) -> str:
        return self.run(args, allowed=allowed).stdout.strip()

    def config_all(self, key: str) -> List[str]:
        result = self.run(["config", "--get-all", "--", key], check=False)
        if result.returncode == 1:
            return []
        if result.returncode != 0:
            raise RuntimeError(f"unable to read Git config key {key}")
        return result.stdout.splitlines()

    def git_path(self, name: str) -> Path:
        value = Path(self.output(["rev-parse", "--git-path", name]))
        return value if value.is_absolute() else self.path / value


def _blocked(request: PublicationRequest, gate: PolicyGate) -> dict:
    destination = gate.context.get("destination")
    target = gate.context.get("target", {"present": None, "sha": None})
    return {
        "schema_version": 1,
        "status": "blocked",
        "request": request_document(request),
        "planner_effects": planner_effects(),
        "reasons": [{"code": gate.code, "evidence": gate.evidence}],
        "source_sha": request.source_sha,
        "destination": destination,
        "target": target,
        "outgoing_shas": [],
        "target_only_shas": [],
        "fast_forward": False,
        "rewrite_required": False,
        "skipped_pre_push_hooks": None,
        "push": None,
        "postchecks": [],
    }


def _partial_clone_keys(partial_config: str) -> list[str]:
    partial = []
    for line in partial_config.splitlines():
        key, _, value = line.partition(" ")
        if key.lower() == "extensions.partialclone" and value:
            partial.append(key)
        elif key.endswith(".promisor") and value.lower() in ("true", "yes", "on", "1"):
            partial.append(key)
        elif key.endswith(".partialclonefilter") and value:
            partial.append(key)
    return partial


def _active_operation_markers(repo: GitRepository) -> list[str]:
    operation_paths = (
        "MERGE_HEAD",
        "rebase-merge",
        "rebase-apply",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "BISECT_LOG",
        "sequencer",
    )
    return [name for name in operation_paths if repo.git_path(name).exists()]


def _guard_repository(repo: GitRepository) -> None:
    inside = repo.run(["rev-parse", "--is-inside-work-tree"], check=False)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise PolicyGate("NOT_A_WORKTREE")
    if repo.output(["rev-parse", "--is-shallow-repository"]) == "true":
        raise PolicyGate("SHALLOW_REPOSITORY")

    partial_config = repo.output(
        [
            "config",
            "--get-regexp",
            r"^(extensions\.partialclone|remote\..*\.(promisor|partialclonefilter))$",
        ],
        allowed=(1,),
    )
    partial = _partial_clone_keys(partial_config)
    if partial:
        raise PolicyGate("PARTIAL_OR_PROMISOR_REPOSITORY", config_keys=partial)

    replace_refs = repo.output(["for-each-ref", "--format=%(refname)", "refs/replace/"])
    if replace_refs:
        raise PolicyGate("REPLACE_REFS_PRESENT", refs=replace_refs.splitlines())

    grafts = repo.git_path("info/grafts")
    if grafts.exists() and grafts.read_bytes().strip():
        raise PolicyGate("LEGACY_GRAFTS_PRESENT")

    active = _active_operation_markers(repo)
    if active:
        raise PolicyGate("GIT_OPERATION_IN_PROGRESS", markers=active)


def _ensure_commits(repo: GitRepository, request: PublicationRequest) -> None:
    for field, sha in (
        ("start_head", request.start_head),
        ("source_sha", request.source_sha),
    ):
        result = repo.run(["cat-file", "-e", f"{sha}^{{commit}}"], check=False)
        if result.returncode != 0:
            raise PolicyGate("REQUESTED_COMMIT_UNAVAILABLE", field=field, sha=sha)


def _upstream(
    repo: GitRepository, branch_ref: str
) -> Tuple[Optional[str], Optional[str]]:
    value = repo.output(
        [
            "for-each-ref",
            "--format=%(upstream:remotename)%00%(upstream:remoteref)",
            "--",
            branch_ref,
        ]
    )
    if not value or "\x00" not in value:
        return None, None
    remote, ref = value.split("\x00", 1)
    return (remote or None), (ref or None)


def _default_push_ref(
    mode: str,
    branch_ref: str,
    selected_remote: str,
    upstream_remote: Optional[str],
    upstream_ref: Optional[str],
) -> str:
    if mode == "nothing":
        raise PolicyGate("PUSH_DEFAULT_NOTHING")
    if mode == "matching":
        raise PolicyGate("PUSH_DEFAULT_AMBIGUOUS", mode=mode)
    if mode == "current":
        return branch_ref
    if mode == "upstream":
        if not upstream_ref or upstream_remote != selected_remote:
            raise PolicyGate("PUSH_DEFAULT_AMBIGUOUS", mode=mode)
        return upstream_ref
    if mode == "simple":
        if upstream_ref is None:
            raise PolicyGate(
                "PUSH_DEFAULT_AMBIGUOUS", mode=mode, reason="upstream_missing"
            )
        if upstream_remote != selected_remote or upstream_ref != branch_ref:
            raise PolicyGate("PUSH_DEFAULT_AMBIGUOUS", mode=mode)
        return branch_ref
    raise PolicyGate("PUSH_DEFAULT_UNSUPPORTED", mode=mode)


def _remote_push_ref(values: List[str], branch_ref: str) -> Optional[str]:
    if not values:
        return None
    if len(values) != 1 or any("*" in value for value in values):
        raise PolicyGate("REMOTE_PUSH_AMBIGUOUS", count=len(values))
    value = values[0]
    if value.startswith("+"):
        value = value[1:]
    if ":" in value:
        source, target = value.split(":", 1)
    else:
        source, target = value, value
    aliases = {branch_ref, branch_ref[len("refs/heads/") :], "HEAD"}
    if source not in aliases:
        raise PolicyGate("REMOTE_PUSH_DOES_NOT_SELECT_CURRENT_BRANCH")
    if source in {branch_ref[len("refs/heads/") :], "HEAD"} and ":" not in value:
        target = branch_ref
    try:
        return _validate_heads_ref(target, "remote.push target")
    except MalformedRequest:
        raise PolicyGate("REMOTE_PUSH_INVALID_TARGET")


def _select_remote(
    repo: GitRepository,
    remotes: list[str],
    branch: str,
    upstream_remote: Optional[str],
) -> tuple[str, str]:
    push_remote = repo.config_all(f"branch.{branch}.pushRemote")
    push_default_remote = repo.config_all("remote.pushDefault")
    if len(push_remote) > 1 or len(push_default_remote) > 1:
        raise PolicyGate("DESTINATION_REMOTE_AMBIGUOUS")
    if push_remote:
        remote, selection = push_remote[0], "branch.pushRemote"
    elif push_default_remote:
        remote, selection = push_default_remote[0], "remote.pushDefault"
    elif upstream_remote:
        remote, selection = upstream_remote, "upstream"
    elif len(remotes) == 1:
        remote, selection = remotes[0], "sole_remote"
    else:
        raise PolicyGate("DESTINATION_REMOTE_AMBIGUOUS", remote_count=len(remotes))
    try:
        _validate_remote(remote)
    except MalformedRequest as error:
        raise PolicyGate("DESTINATION_REMOTE_INVALID") from error
    if remote not in remotes:
        raise PolicyGate("DESTINATION_REMOTE_NOT_CONFIGURED", remote=remote)
    return remote, selection


def _select_push_ref(
    repo: GitRepository,
    remote: str,
    branch_ref: str,
    upstream_remote: Optional[str],
    upstream_ref: Optional[str],
) -> tuple[str, str, list[str]]:
    push_default_values = repo.config_all("push.default")
    if len(push_default_values) > 1:
        raise PolicyGate("PUSH_DEFAULT_AMBIGUOUS", count=len(push_default_values))
    mode = push_default_values[0] if push_default_values else "simple"
    default_ref = _default_push_ref(
        mode, branch_ref, remote, upstream_remote, upstream_ref
    )
    remote_push_values = repo.config_all(f"remote.{remote}.push")
    configured_ref = _remote_push_ref(remote_push_values, branch_ref)
    if configured_ref is not None and configured_ref != default_ref:
        raise PolicyGate(
            "PUSH_TARGET_CONFLICT",
            remote_push_ref=configured_ref,
            push_default_ref=default_ref,
        )
    return configured_ref or default_ref, mode, remote_push_values


def _resolve_destination(
    repo: GitRepository, request: PublicationRequest
) -> Tuple[str, str, dict]:
    remotes = repo.output(["remote"]).splitlines()
    if request.explicit_destination is not None:
        remote = request.explicit_destination["remote"]
        if remote not in remotes:
            raise PolicyGate("DESTINATION_REMOTE_NOT_CONFIGURED", remote=remote)
        return remote, request.explicit_destination["ref"], {"selection": "explicit"}

    branch_ref = repo.output(["symbolic-ref", "-q", "HEAD"], allowed=(1,))
    if not branch_ref.startswith("refs/heads/"):
        raise PolicyGate("DETACHED_HEAD_REQUIRES_EXPLICIT_DESTINATION")
    branch = branch_ref[len("refs/heads/") :]
    upstream_remote, upstream_ref = _upstream(repo, branch_ref)
    remote, selection = _select_remote(repo, remotes, branch, upstream_remote)
    ref, mode, remote_push_values = _select_push_ref(
        repo, remote, branch_ref, upstream_remote, upstream_ref
    )
    return (
        remote,
        ref,
        {
            "selection": selection,
            "branch_ref": branch_ref,
            "push_default": mode,
            "remote_push": remote_push_values,
        },
    )


def _fingerprint(endpoint: str) -> str:
    return "sha256:" + hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def _require_secure_local_ancestry(
    path: Path, *, config_profile: str = "hardened"
) -> None:
    trusted_owners = {0, os.geteuid()}
    child = path.lstat()
    for parent in path.parents:
        metadata = parent.lstat()
        host_anchor = (
            config_profile == "host-compatible" and is_host_namespace_anchor(parent)
        )
        if not stat.S_ISDIR(metadata.st_mode) or (
            metadata.st_uid not in trusted_owners and not host_anchor
        ):
            raise PolicyGate(
                "UNSAFE_GIT_REMOTE",
                remote_kind="local",
                reason="ownership_or_mode",
            )
        writable = stat.S_IMODE(metadata.st_mode) & 0o022
        sticky_protection = bool(metadata.st_mode & stat.S_ISVTX) and (
            child.st_uid in trusted_owners
        )
        if writable and not sticky_protection:
            raise PolicyGate(
                "UNSAFE_GIT_REMOTE",
                remote_kind="local",
                reason="ownership_or_mode",
            )
        child = metadata


def _reject_untrusted_local_symlink_ancestors(path: Path) -> None:
    current = Path(path.anchor)
    for component in path.parts[1:-1]:
        current /= component
        metadata = current.lstat()
        if not stat.S_ISLNK(metadata.st_mode):
            continue
        parent = current.parent.lstat()
        if (
            metadata.st_uid != 0
            or parent.st_uid != 0
            or stat.S_IMODE(parent.st_mode) & 0o022
        ):
            raise PolicyGate(
                "UNSAFE_GIT_REMOTE",
                remote_kind="local",
                reason="ownership_or_mode",
            )


def _guard_local_remote(path: Path, *, config_profile: str = "hardened") -> None:
    try:
        lexical = Path(os.path.abspath(path))
        if lexical.is_symlink():
            raise OSError("symlinked local remote")
        _reject_untrusted_local_symlink_ancestors(lexical)
        resolved = lexical.resolve(strict=True)
        metadata = resolved.lstat()
    except (OSError, RuntimeError, ValueError) as error:
        raise PolicyGate(
            "UNSAFE_GIT_REMOTE",
            remote_kind="local",
            reason="unavailable",
        ) from error
    safe_kind = stat.S_ISDIR(metadata.st_mode) or (
        stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1
    )
    if (
        not safe_kind
        or resolved.is_symlink()
        or metadata.st_uid != os.geteuid()
        or stat.S_IMODE(metadata.st_mode) & 0o022
    ):
        raise PolicyGate(
            "UNSAFE_GIT_REMOTE",
            remote_kind="local",
            reason="ownership_or_mode",
        )
    _require_secure_local_ancestry(resolved, config_profile=config_profile)


def _is_scp_endpoint(endpoint: str) -> bool:
    if "://" in endpoint:
        return False
    match = SCP_ENDPOINT_RE.fullmatch(endpoint)
    if match is None:
        return False
    user = match.group("user")
    host = match.group("host")
    return not host.startswith("-") and (user is None or not user.startswith("-"))


def _validate_transport_endpoint(
    endpoint: str,
    repository_root: Path | None = None,
    *,
    config_profile: str = "hardened",
) -> None:
    if not endpoint or CONTROL_RE.search(endpoint):
        raise PolicyGate("UNSAFE_GIT_REMOTE", reason="malformed")
    lowered = endpoint.lower()
    if lowered.startswith("https://"):
        parsed = urllib.parse.urlsplit(endpoint)
        try:
            port = parsed.port
        except ValueError as error:
            raise PolicyGate("UNSAFE_GIT_REMOTE", remote_kind="https") from error
        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.hostname.startswith("-")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise PolicyGate("UNSAFE_GIT_REMOTE", remote_kind="https")
        return
    if lowered.startswith("ssh://"):
        parsed = urllib.parse.urlsplit(endpoint)
        try:
            port = parsed.port
        except ValueError as error:
            raise PolicyGate("UNSAFE_GIT_REMOTE", remote_kind="ssh") from error
        if (
            parsed.scheme.lower() != "ssh"
            or not parsed.hostname
            or parsed.hostname.startswith("-")
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise PolicyGate("UNSAFE_GIT_REMOTE", remote_kind="ssh")
        return
    if _is_scp_endpoint(endpoint):
        return
    if lowered.startswith("file://"):
        parsed = urllib.parse.urlsplit(endpoint)
        decoded = urllib.parse.unquote(parsed.path)
        if (
            parsed.netloc not in {"", "localhost"}
            or parsed.query
            or parsed.fragment
            or CONTROL_RE.search(decoded)
        ):
            raise PolicyGate("UNSAFE_GIT_REMOTE", remote_kind="local")
        local = Path(decoded)
    else:
        if urllib.parse.urlsplit(endpoint).scheme:
            raise PolicyGate("UNSAFE_GIT_REMOTE", reason="unsupported_protocol")
        local = Path(endpoint)
    if not local.is_absolute():
        if repository_root is None:
            raise PolicyGate("UNSAFE_GIT_REMOTE", reason="unsupported_protocol")
        local = repository_root / local
    _guard_local_remote(local, config_profile=config_profile)


def _endpoint(repo: GitRepository, remote: str) -> Tuple[str, str]:
    result = repo.run(
        ["remote", "get-url", "--push", "--all", "--", remote], check=False
    )
    if result.returncode != 0:
        raise PolicyGate("PUSH_ENDPOINT_UNAVAILABLE", remote=remote)
    urls = result.stdout.splitlines()
    if len(urls) != 1 or not urls[0]:
        raise PolicyGate("PUSH_ENDPOINT_AMBIGUOUS", count=len(urls))
    _validate_transport_endpoint(
        urls[0], repo.path, config_profile=repo.config_profile
    )
    return urls[0], _fingerprint(urls[0])


def _run_endpoint(
    repo: GitRepository,
    endpoint: str,
    prefix: Sequence[str],
    suffix: Sequence[str] = (),
    *,
    check: bool = False,
    expected_pre_push_hooks: Optional[Sequence[str]] = None,
    on_command_start: Callable[[], None] | None = None,
) -> subprocess.CompletedProcess:
    alias = f"versionkeeping-publication-{secrets.token_hex(16)}"
    env_name = "VERSIONKEEPING_PUBLICATION_ENDPOINT"
    kwargs: dict[str, Any] = {
        "check": check,
        "env_overrides": {env_name: endpoint},
    }
    if expected_pre_push_hooks is not None:
        kwargs["expected_pre_push_hooks"] = expected_pre_push_hooks
    if on_command_start is not None:
        kwargs["on_command_start"] = on_command_start
    return repo.run_transport(
        [
            "-c",
            "http.sslVerify=true",
            "-c",
            f"core.hooksPath={repo.hooks_path}",
            f"--config-env=remote.{alias}.url={env_name}",
            *prefix,
            "--",
            alias,
            *suffix,
        ],
        endpoint,
        **kwargs,
    )


def _probe_ref(
    repo: GitRepository,
    endpoint: str,
    ref: str,
    object_format: GitObjectFormat,
) -> Optional[str]:
    result = _run_endpoint(repo, endpoint, ["ls-remote", "--refs"], [ref])
    if result.returncode != 0:
        raise PolicyGate("PUSH_ENDPOINT_PROBE_FAILED")
    lines = result.stdout.splitlines()
    if not lines:
        return None
    if len(lines) != 1:
        raise PolicyGate("REMOTE_REF_PROBE_AMBIGUOUS", ref=ref)
    fields = lines[0].split("\t")
    if len(fields) != 2 or fields[1] != ref or not object_format.matches(fields[0]):
        raise PolicyGate("REMOTE_REF_PROBE_MALFORMED", ref=ref)
    return fields[0]


def _probe_default_branch(
    repo: GitRepository,
    endpoint: str,
    object_format: GitObjectFormat,
) -> str:
    result = _run_endpoint(repo, endpoint, ["ls-remote", "--symref"], ["HEAD"])
    if result.returncode != 0:
        raise PolicyGate("DEFAULT_BRANCH_OBSERVATION_FAILED")
    lines = result.stdout.splitlines()
    if len(lines) != 2:
        raise PolicyGate("DEFAULT_BRANCH_OBSERVATION_MALFORMED")
    symref_fields = lines[0].split("\t")
    target_fields = lines[1].split("\t")
    if (
        len(symref_fields) != 2
        or not symref_fields[0].startswith("ref: ")
        or symref_fields[1] != "HEAD"
        or len(target_fields) != 2
        or not object_format.matches(target_fields[0])
        or target_fields[1] != "HEAD"
    ):
        raise PolicyGate("DEFAULT_BRANCH_OBSERVATION_MALFORMED")
    try:
        return _validate_heads_ref(
            symref_fields[0][len("ref: ") :], "observed default branch"
        )
    except MalformedRequest as error:
        raise PolicyGate("DEFAULT_BRANCH_OBSERVATION_MALFORMED") from error


def _advertised_heads(
    repo: GitRepository, endpoint: str, object_format: GitObjectFormat
) -> Dict[str, str]:
    result = _run_endpoint(repo, endpoint, ["ls-remote", "--heads"])
    if result.returncode != 0:
        raise PolicyGate("PUSH_ENDPOINT_PROBE_FAILED")
    heads = {}
    for line in result.stdout.splitlines():
        fields = line.split("\t", 1)
        if len(fields) != 2:
            raise PolicyGate("REMOTE_REF_PROBE_MALFORMED")
        sha, ref = fields
        if (
            not object_format.matches(sha)
            or not ref.startswith("refs/heads/")
            or ref in heads
        ):
            raise PolicyGate("REMOTE_REF_PROBE_MALFORMED")
        heads[ref] = sha
    return heads


def _delete_temp(
    repo: GitRepository,
    ref: str,
    expected_shas: Sequence[str],
    object_format: GitObjectFormat,
) -> None:
    current_result = repo.run(["rev-parse", "--verify", ref], check=False)
    if current_result.returncode != 0:
        raise PolicyGate("TEMP_REF_CLEANUP_FAILED", ref=ref, reason="ref_missing")
    current = current_result.stdout.strip()
    if not object_format.matches(current) or current not in expected_shas:
        raise PolicyGate(
            "TEMP_REF_CLEANUP_FAILED",
            ref=ref,
            reason="unexpected_sha",
            observed_sha=current,
        )
    deleted = repo.run(["update-ref", "-d", ref, current], check=False)
    if deleted.returncode != 0:
        raise PolicyGate("TEMP_REF_CLEANUP_FAILED", ref=ref, reason="delete_failed")


def _reserve_temp_ref(
    repo: GitRepository, reservation_sha: str, object_format: GitObjectFormat
) -> str:
    temp_ref = f"refs/versionkeeping/publication/{secrets.token_hex(16)}"
    present = repo.run(["show-ref", "--verify", "--quiet", temp_ref], check=False)
    if present.returncode == 0:
        raise PolicyGate("TEMP_REF_COLLISION", ref=temp_ref)
    if present.returncode != 1:
        raise RuntimeError("unable to prove temporary ref absence")
    reserved = repo.run(
        ["update-ref", temp_ref, reservation_sha, "0" * object_format.oid_width],
    )
    if reserved.returncode != 0:
        raise PolicyGate("TEMP_REF_COLLISION", ref=temp_ref)
    return temp_ref


def _fetch_and_verify_ref(
    repo: GitRepository,
    endpoint: str,
    ref: str,
    expected: str,
    temp_ref: str,
    object_format: GitObjectFormat,
) -> None:
    result = _run_endpoint(
        repo,
        endpoint,
        [
            "-c",
            "maintenance.auto=false",
            "-c",
            "fetch.writeCommitGraph=false",
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "--no-auto-maintenance",
        ],
        [f"+{ref}:{temp_ref}"],
    )
    if result.returncode != 0:
        raise PolicyGate(
            "REMOTE_REF_CHANGED_DURING_FETCH", ref=ref, expected_sha=expected
        )
    fetched = repo.output(["rev-parse", "--verify", f"{temp_ref}^{{commit}}"])
    if not object_format.matches(fetched) or fetched != expected:
        raise PolicyGate(
            "REMOTE_REF_CHANGED_DURING_FETCH",
            ref=ref,
            expected_sha=expected,
            fetched_sha=fetched,
        )
    if _probe_ref(repo, endpoint, ref, object_format) != expected:
        raise PolicyGate(
            "REMOTE_REF_CHANGED_DURING_FETCH", ref=ref, expected_sha=expected
        )


def _cleanup_temp_after_error(
    repo: GitRepository,
    temp_ref: str,
    expected_shas: Sequence[str],
    error: BaseException,
    object_format: GitObjectFormat,
) -> None:
    try:
        _delete_temp(repo, temp_ref, expected_shas, object_format)
    except PolicyGate as cleanup_error:
        if isinstance(error, PolicyGate):
            error.evidence["cleanup_failure"] = {
                "code": cleanup_error.code,
                "evidence": cleanup_error.evidence,
            }
        else:
            raise cleanup_error from error


@contextmanager
def _stable_fetched_ref(
    repo: GitRepository,
    endpoint: str,
    ref: str,
    expected: str,
    reservation_sha: str,
    object_format: GitObjectFormat,
) -> Iterator[str]:
    temp_ref = _reserve_temp_ref(repo, reservation_sha, object_format)
    expected_shas = (reservation_sha, expected)
    try:
        _fetch_and_verify_ref(repo, endpoint, ref, expected, temp_ref, object_format)
        yield temp_ref
    except BaseException as error:
        _cleanup_temp_after_error(repo, temp_ref, expected_shas, error, object_format)
        raise
    else:
        _delete_temp(repo, temp_ref, expected_shas, object_format)


def _is_ancestor(repo: GitRepository, older: str, newer: str) -> bool:
    result = repo.run(["merge-base", "--is-ancestor", older, newer], check=False)
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    raise RuntimeError("git merge-base failed")


def _rev_list(repo: GitRepository, expression: str) -> Tuple[str, ...]:
    value = repo.output(["rev-list", "--topo-order", "--reverse", expression, "--"])
    return tuple(value.splitlines()) if value else ()


def _config_digest(details: dict, fingerprint: str) -> str:
    safe = dict(details)
    safe["endpoint_fingerprint"] = fingerprint
    encoded = json.dumps(safe, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _snapshot(
    repo: GitRepository,
    request: PublicationRequest,
    object_format: GitObjectFormat,
) -> RepositorySnapshot:
    context = {}
    try:
        remote, ref, selection = _resolve_destination(repo, request)
        context["destination"] = {
            "remote": remote,
            "ref": ref,
            "endpoint_fingerprint": None,
            "config_digest": None,
        }
        endpoint, fingerprint = _endpoint(repo, remote)
        default_branch_ref = _probe_default_branch(repo, endpoint, object_format)
        selection = dict(selection)
        selection["default_branch_ref"] = default_branch_ref
        selection["config_profile"] = repo.config_profile
        credential_policy = repo.publication_credential_policy(endpoint)
        if credential_policy is not None:
            selection["credential_environment"] = credential_policy
        digest = _config_digest(selection, fingerprint)
        context["destination"].update(
            {
                "endpoint_fingerprint": fingerprint,
                "config_digest": digest,
                "default_branch_ref": default_branch_ref,
            }
        )
        target_sha = _probe_ref(repo, endpoint, ref, object_format)
        context["target"] = {"present": target_sha is not None, "sha": target_sha}
        start_is_ancestor = _is_ancestor(repo, request.start_head, request.source_sha)
        if target_sha is not None:
            with _stable_fetched_ref(
                repo, endpoint, ref, target_sha, request.source_sha, object_format
            ) as target_temp:
                outgoing = _rev_list(repo, f"{target_temp}..{request.source_sha}")
                target_only = _rev_list(repo, f"{request.source_sha}..{target_temp}")
                target_ancestor = _is_ancestor(repo, target_temp, request.source_sha)
            target = PresentTarget(
                sha=target_sha,
                outgoing_shas=outgoing,
                target_only_shas=target_only,
                is_ancestor=target_ancestor,
            )
        else:
            if _probe_ref(repo, endpoint, ref, object_format) is not None:
                raise PolicyGate("REMOTE_REF_APPEARED_DURING_PROBE", ref=ref)
            advertised = _advertised_heads(repo, endpoint, object_format)
            start_advertised = request.start_head in advertised.values()
            baseline = request.start_head
            creation_base = None
            if not start_advertised and request.creation_base_ref is not None:
                creation_base_sha = _probe_ref(
                    repo, endpoint, request.creation_base_ref, object_format
                )
                if creation_base_sha is not None:
                    creation_base_to_start = ()
                    with _stable_fetched_ref(
                        repo,
                        endpoint,
                        request.creation_base_ref,
                        creation_base_sha,
                        request.source_sha,
                        object_format,
                    ) as base_temp:
                        creation_base_is_ancestor = _is_ancestor(
                            repo, base_temp, request.start_head
                        )
                        if creation_base_is_ancestor:
                            creation_base_to_start = _rev_list(
                                repo, f"{base_temp}..{request.start_head}"
                            )
                            baseline = creation_base_sha
                    creation_base = CreationBase(
                        sha=creation_base_sha,
                        is_ancestor=creation_base_is_ancestor,
                        to_start_shas=creation_base_to_start,
                    )
            outgoing = _rev_list(repo, f"{baseline}..{request.source_sha}")
            target = AbsentTarget(
                outgoing_shas=outgoing,
                start_advertised=start_advertised,
                creation_base=creation_base,
            )
        skipped_pre_push_hooks = tuple(repo.skipped_pre_push_hooks(endpoint))
        return RepositorySnapshot(
            remote=remote,
            ref=ref,
            endpoint_fingerprint=fingerprint,
            config_digest=digest,
            default_branch_ref=default_branch_ref,
            target=target,
            start_is_ancestor=start_is_ancestor,
            config_profile=repo.config_profile,
            skipped_pre_push_hooks=skipped_pre_push_hooks,
        )
    except PolicyGate as gate:
        gate.retain_context(context)
        raise


def plan_repository(path: Path, raw_request: Any) -> dict:
    request = (
        raw_request
        if isinstance(raw_request, PublicationRequest)
        else parse_request(raw_request)
    )
    with GitRepository(Path(path), publication_credentials=True) as repo:
        try:
            _guard_repository(repo)
            object_format = _object_format(repo)
            _bind_request_object_format(request, object_format)
            _ensure_commits(repo, request)
            return plan_publication(request, _snapshot(repo, request, object_format))
        except PolicyGate as gate:
            return _blocked(request, gate)
