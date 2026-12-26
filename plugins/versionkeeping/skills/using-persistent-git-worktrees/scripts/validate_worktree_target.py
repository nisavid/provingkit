#!/usr/bin/env python3
"""Validate or atomically coordinate one persistent sibling worktree creation."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

try:
    import pwd
except ImportError:
    pwd = None


# Load this skill's installed projection, independent of cwd and sibling plugins.
_host_trust_spec = importlib.util.spec_from_file_location(
    "_versionkeeping_worktree_host_trust",
    Path(__file__).resolve().with_name("host_trust.py"),
)
assert _host_trust_spec is not None and _host_trust_spec.loader is not None
_host_trust = importlib.util.module_from_spec(_host_trust_spec)
sys.modules[_host_trust_spec.name] = _host_trust
try:
    _host_trust_spec.loader.exec_module(_host_trust)
except BaseException:
    sys.modules.pop(_host_trust_spec.name, None)
    raise
HostExecutable = _host_trust.HostExecutable
HostTrustError = _host_trust.HostTrustError
bind_host_executable = _host_trust.bind_host_executable
recheck_host_executable = _host_trust.recheck_host_executable


CONTROL = re.compile(r"[\x00-\x20\x7f]")
FORBIDDEN_REF_TOKENS = ("..", "@{", "\\", "~", "^", ":", "?", "*", "[")
GIT_TIMEOUT_SECONDS = 120
MAX_INCLUDE_DEPTH = 10
MAX_INCLUDE_EXPANSIONS = 256
OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
TRUSTED_GIT_EXECUTABLE = Path("/usr/bin/git")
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
WORKTREE_TRIGGER_HOOK_EVENTS = (
    "post-checkout",
    "post-index-change",
    "reference-transaction",
)
GIT_ENV_ALLOWLIST = {
    "COMSPEC",
    "HOME",
    "LOGNAME",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "USER",
}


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


def unsafe_git_config_class(key: str) -> str | None:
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


class InvalidTarget(ValueError):
    pass


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise InvalidTarget(message)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidTarget(message)


def _bind_git_runtime(clone: Path | None = None) -> HostExecutable:
    try:
        return bind_host_executable(
            TRUSTED_GIT_EXECUTABLE,
            excluded_roots=(clone,) if clone is not None else (),
        )
    except HostTrustError as error:
        raise InvalidTarget("trusted Git executable is unavailable") from error


def trusted_git_executable() -> str:
    return _bind_git_runtime().path


class GitRuntimeChanged(InvalidTarget):
    """A completed command cannot be trusted after observable runtime drift."""


def lexical_absolute(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def reject_symlink_ancestors(path: Path, label: str) -> Path:
    absolute = lexical_absolute(path)
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current /= part
        if current.exists() or current.is_symlink():
            require(not current.is_symlink(), f"{label} contains a symlink: {current}")
    return absolute


def directory_identity(path: Path, label: str) -> tuple[int, int]:
    require(not path.is_symlink(), f"{label} must not be a symlink")
    metadata = path.lstat()
    require(stat.S_ISDIR(metadata.st_mode), f"{label} must be a directory")
    require(
        metadata.st_uid == os.getuid(), f"{label} must be owned by the current user"
    )
    require(
        stat.S_IMODE(metadata.st_mode) & 0o022 == 0,
        f"{label} must not be group- or world-writable",
    )
    return metadata.st_dev, metadata.st_ino


def require_same_directory(
    path: Path, expected_identity: tuple[int, int], label: str
) -> None:
    require(
        directory_identity(path, label) == expected_identity,
        f"{label} changed during worktree creation",
    )


def validate_name(value: str) -> str:
    require(isinstance(value, str) and bool(value), "name must be nonempty")
    path = Path(value)
    require(
        not path.is_absolute()
        and len(path.parts) == 1
        and path.parts[0] not in {".", ".."}
        and not value.startswith("-")
        and CONTROL.search(value) is None,
        "name must be one safe relative path component",
    )
    return value


def validate_branch(value: str) -> str:
    require(isinstance(value, str) and bool(value), "branch must be nonempty")
    require(
        not Path(value).is_absolute()
        and not value.startswith("-")
        and value not in {"@", "HEAD"}
        and CONTROL.search(value) is None
        and not any(token in value for token in FORBIDDEN_REF_TOKENS)
        and not value.startswith("/")
        and not value.endswith(("/", "."))
        and "//" not in value
        and all(
            component
            and not component.startswith(".")
            and not component.endswith(".lock")
            for component in value.split("/")
        ),
        "branch must be one safe branch ref without option or traversal syntax",
    )
    return value


def validated_target(main_clone: Path, name: str, branch: str) -> dict:
    clone = reject_symlink_ancestors(main_clone, "main clone")
    require(clone.is_dir(), "main clone must be an existing directory")
    name = validate_name(name)
    branch = validate_branch(branch)

    worktree_root = clone.with_name(f"{clone.name}.wt")
    reject_symlink_ancestors(worktree_root.parent, "worktree root parent")
    require(
        not worktree_root.is_symlink(),
        "sibling worktree root must not be a symlink",
    )
    if worktree_root.exists():
        require(worktree_root.is_dir(), "sibling worktree root must be a directory")
        resolved_root = worktree_root.resolve(strict=True)
    else:
        resolved_root = worktree_root

    target = worktree_root / name
    require(not target.is_symlink(), "worktree target must not be a symlink")
    if target.exists():
        require(target.is_dir(), "worktree target must be a directory when present")
        try:
            target.resolve(strict=True).relative_to(resolved_root)
        except ValueError as error:
            raise InvalidTarget("worktree target escapes sibling .wt root") from error
    require(target.parent == worktree_root, "worktree target escapes sibling .wt root")
    return {
        "schema_version": 1,
        "main_clone": str(clone),
        "worktree_root": str(worktree_root),
        "worktree_path": str(target),
        "branch": branch,
    }


Runner = Callable[..., subprocess.CompletedProcess[bytes] | subprocess.CompletedProcess[str]]


def run_command(
    arguments: list[str], **options
) -> subprocess.CompletedProcess[bytes] | subprocess.CompletedProcess[str]:
    return subprocess.run(arguments, **options)


def git_environment(
    hooks_path: Path,
    *,
    disable_hooks: bool = True,
    ceiling_directories: Path | None = None,
) -> dict[str, str]:
    environment = {
        name: value for name, value in os.environ.items() if name in GIT_ENV_ALLOWLIST
    }
    environment.update(
        {
            "GIT_ASKPASS": "false",
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_EDITOR": "true",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat",
            "GIT_PROTOCOL_FROM_USER": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "LANG": "C",
            "LC_ALL": "C",
            "PATH": TRUSTED_COMMAND_PATH,
            "SHELL": "/bin/sh",
            "SSH_ASKPASS_REQUIRE": "never",
        }
    )
    if ceiling_directories is not None:
        environment["GIT_CEILING_DIRECTORIES"] = str(ceiling_directories)
    closed_config: list[tuple[str, str]] = [
        ("core.hooksPath", str(hooks_path)),
        ("core.fsmonitor", "false"),
        ("core.attributesFile", os.devnull),
        ("credential.helper", ""),
        ("push.gpgSign", "false"),
        ("commit.gpgSign", "false"),
        ("tag.gpgSign", "false"),
        ("protocol.allow", "never"),
        ("protocol.ext.allow", "never"),
        ("protocol.file.allow", "never"),
        ("protocol.https.allow", "never"),
        ("protocol.ssh.allow", "never"),
        ("gc.auto", "0"),
        ("maintenance.auto", "false"),
    ]
    if disable_hooks:
        closed_config.extend(
            (f"hook.{event}.enabled", "false") for event in DISABLED_HOOK_EVENTS
        )
    environment["GIT_CONFIG_COUNT"] = str(len(closed_config))
    for index, (key, value) in enumerate(closed_config):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    return environment


def git_arguments(
    clone: Path, hooks_path: Path, *arguments: str,
    runtime: HostExecutable | None = None,
) -> list[str]:
    return [
        (runtime or _bind_git_runtime(clone)).path,
        "-c",
        f"core.hooksPath={hooks_path}",
        "-C",
        str(clone),
        *arguments,
    ]


def invoke_git(
    runner: Runner,
    clone: Path,
    hooks_path: Path,
    *arguments: str,
    runtime: HostExecutable | None = None,
    disable_hooks: bool = True,
    ceiling_directories: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    runtime = runtime or _bind_git_runtime(clone)
    try:
        recheck_host_executable(runtime)
    except HostTrustError as error:
        raise InvalidTarget("trusted Git executable changed before execution") from error
    result = runner(
        git_arguments(clone, hooks_path, *arguments, runtime=runtime),
        check=False,
        capture_output=True,
        env=git_environment(
            hooks_path,
            disable_hooks=disable_hooks,
            ceiling_directories=ceiling_directories,
        ),
        stdin=subprocess.DEVNULL,
        timeout=GIT_TIMEOUT_SECONDS,
    )
    try:
        recheck_host_executable(runtime)
    except HostTrustError as error:
        raise GitRuntimeChanged("trusted Git executable changed during execution") from error
    encoding = sys.getfilesystemencoding()
    stdout = (
        result.stdout.decode(encoding, errors="surrogateescape")
        if isinstance(result.stdout, bytes)
        else result.stdout
    )
    stderr = (
        result.stderr.decode(encoding, errors="surrogateescape")
        if isinstance(result.stderr, bytes)
        else result.stderr
    )
    if stdout is not result.stdout or stderr is not result.stderr:
        return subprocess.CompletedProcess(
            result.args, result.returncode, stdout, stderr
        )
    return result


def _parse_config_entry(entry: str) -> tuple[str, str | None]:
    if "\n" in entry:
        key, value = entry.split("\n", 1)
        return key, value
    return entry, None


def git_config_inventory(
    runner: Runner,
    clone: Path,
    hooks_path: Path,
    *,
    includes: bool,
    runtime: HostExecutable | None = None,
) -> list[tuple[str, str, str, str | None]]:
    try:
        result = invoke_git(
            runner,
            clone,
            hooks_path,
            "config",
            "--null",
            "--show-origin",
            "--show-scope",
            "--includes" if includes else "--no-includes",
            "--list",
            runtime=runtime,
        )
    except subprocess.TimeoutExpired as error:
        raise InvalidTarget("Git configuration preflight timed out") from error
    require(result.returncode == 0, "Git configuration preflight failed")
    fields = result.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    require(
        len(fields) % 3 == 0,
        "Git configuration preflight returned malformed metadata",
    )
    entries: list[tuple[str, str, str, str | None]] = []
    for index in range(0, len(fields), 3):
        key, value = _parse_config_entry(fields[index + 2])
        entries.append((fields[index], fields[index + 1], key, value))
    return entries


def _git_config_file_entries(
    runner: Runner,
    hooks_path: Path,
    config_file: Path,
    *,
    runtime: HostExecutable | None = None,
    error_message: str = "Git configuration include target is unreadable",
) -> list[tuple[str, str | None]]:
    try:
        result = invoke_git(
            runner,
            hooks_path,
            hooks_path,
            "config",
            "--file",
            str(config_file),
            "--no-includes",
            "--null",
            "--list",
            runtime=runtime,
            ceiling_directories=hooks_path.parent,
        )
    except subprocess.TimeoutExpired as error:
        raise InvalidTarget("Git configuration include inspection timed out") from error
    require(result.returncode == 0, error_message)
    fields = result.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    return [_parse_config_entry(field) for field in fields]


def _resolve_git_dir_path(base: Path, raw_path: str) -> Path:
    require(
        bool(raw_path)
        and "\x00" not in raw_path
        and "\n" not in raw_path
        and "\r" not in raw_path,
        "main clone must be a Git repository top-level directory",
    )
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = base / candidate
    try:
        resolved = candidate.resolve(strict=True)
        meta = resolved.stat()
    except (OSError, RuntimeError):
        raise InvalidTarget(
            "main clone must be a Git repository top-level directory"
        ) from None
    require(
        stat.S_ISDIR(meta.st_mode),
        "main clone must be a Git repository top-level directory",
    )
    return resolved


def _read_small_regular_file(
    path: Path, label: str, *, max_bytes: int = 65536
) -> bytes:
    try:
        stat_meta = path.stat()
    except OSError:
        raise InvalidTarget(f"{label} is missing or unreadable") from None
    require(
        stat.S_ISREG(stat_meta.st_mode),
        f"{label} must be a regular file",
    )
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        descriptor = os.open(path, flags)
    except OSError:
        raise InvalidTarget(f"{label} is missing or unreadable") from None
    try:
        target_meta = os.fstat(descriptor)
        require(
            stat.S_ISREG(target_meta.st_mode),
            f"{label} must be a regular file",
        )
        require(
            (stat_meta.st_dev, stat_meta.st_ino)
            == (target_meta.st_dev, target_meta.st_ino),
            f"{label} changed during inspection",
        )
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(descriptor, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(descriptor)
    data = b"".join(chunks)
    require(len(data) <= max_bytes, f"{label} is too large")
    return data


def _verify_regular_config_file(
    path: Path, *, missing_ok: bool
) -> tuple[int, int] | None:
    try:
        path.lstat()
    except FileNotFoundError:
        if missing_ok:
            return None
        raise InvalidTarget("Git configuration preflight failed") from None
    except OSError:
        raise InvalidTarget("Git configuration preflight failed") from None
    try:
        stat_meta = path.stat()
    except OSError:
        raise InvalidTarget("Git configuration preflight failed") from None
    require(
        stat.S_ISREG(stat_meta.st_mode),
        "Git configuration file must be a regular file",
    )
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        descriptor = os.open(path, flags)
    except OSError:
        raise InvalidTarget("Git configuration preflight failed") from None
    try:
        target_meta = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    require(
        stat.S_ISREG(target_meta.st_mode),
        "Git configuration file must be a regular file",
    )
    require(
        (stat_meta.st_dev, stat_meta.st_ino)
        == (target_meta.st_dev, target_meta.st_ino),
        "Git configuration file changed during inspection",
    )
    return target_meta.st_dev, target_meta.st_ino


def _resolve_clone_git_dirs(clone: Path) -> tuple[Path, Path]:
    clone_abs = lexical_absolute(clone)
    dot_git = clone_abs / ".git"
    try:
        dot_git_meta = dot_git.stat()
    except OSError:
        raise InvalidTarget(
            "main clone must be a Git repository top-level directory"
        ) from None
    encoding = sys.getfilesystemencoding()
    if stat.S_ISDIR(dot_git_meta.st_mode):
        try:
            resolved_git_dir = dot_git.resolve(strict=True)
            resolved_meta = resolved_git_dir.stat()
        except (OSError, RuntimeError):
            raise InvalidTarget(
                "main clone must be a Git repository top-level directory"
            ) from None
        require(
            stat.S_ISDIR(resolved_meta.st_mode),
            "main clone must be a Git repository top-level directory",
        )
        git_dir = dot_git
    elif stat.S_ISREG(dot_git_meta.st_mode):
        raw_gitfile = _read_small_regular_file(dot_git, "main clone .git").decode(
            encoding, errors="surrogateescape"
        )
        stripped = raw_gitfile.rstrip("\r\n")
        require(
            stripped.startswith("gitdir:"),
            "main clone must be a Git repository top-level directory",
        )
        raw_target = stripped[len("gitdir:") :].lstrip(" \t")
        resolved_git_dir = _resolve_git_dir_path(clone_abs, raw_target)
        git_dir = resolved_git_dir
    else:
        raise InvalidTarget(
            "main clone must be a Git repository top-level directory"
        )

    commondir_path = resolved_git_dir / "commondir"
    try:
        commondir_path.lstat()
    except FileNotFoundError:
        common_git_dir = git_dir
        resolved_common_git_dir = resolved_git_dir
    except OSError:
        raise InvalidTarget("Git configuration preflight failed") from None
    else:
        raw_commondir = _read_small_regular_file(
            commondir_path, "Git commondir"
        ).decode(encoding, errors="surrogateescape")
        resolved_common_git_dir = _resolve_git_dir_path(
            resolved_git_dir, raw_commondir.rstrip("\r\n")
        )
        common_git_dir = resolved_common_git_dir

    try:
        head_meta = (resolved_git_dir / "HEAD").stat()
        objects_meta = (resolved_common_git_dir / "objects").stat()
    except OSError:
        raise InvalidTarget(
            "main clone must be a Git repository top-level directory"
        ) from None
    require(
        stat.S_ISREG(head_meta.st_mode) and stat.S_ISDIR(objects_meta.st_mode),
        "main clone must be a Git repository top-level directory",
    )
    has_refs = False
    for ref_store in ("refs", "reftable"):
        try:
            ref_meta = (resolved_common_git_dir / ref_store).stat()
        except OSError:
            continue
        if stat.S_ISDIR(ref_meta.st_mode):
            has_refs = True
            break
    require(has_refs, "main clone must be a Git repository top-level directory")
    return git_dir, common_git_dir


def _origin_file_path(origin: str, clone: Path) -> Path:
    require(origin.startswith("file:"), "Git configuration origin is unsupported")
    raw = origin[len("file:") :]
    require(bool(raw) and "\x00" not in raw, "Git configuration origin is unsupported")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = clone / candidate
    return lexical_absolute(candidate)


def _split_posix_segments(raw: str) -> tuple[str, ...]:
    return tuple(segment for segment in raw.split("/") if segment)


def _expand_include_path(
    raw_value: str | None,
    declaring_file: Path,
    home: str | None,
) -> tuple[Path, tuple[str, ...]]:
    require(
        raw_value is not None
        and bool(raw_value)
        and "\x00" not in raw_value
        and "\n" not in raw_value
        and "\r" not in raw_value,
        "Git configuration include target is missing or unreadable",
    )
    assert raw_value is not None
    require(
        not raw_value.endswith("/"),
        "Git configuration include target must be a regular file",
    )
    require(
        not raw_value.startswith("%("),
        "Git configuration include target cannot be resolved",
    )
    if raw_value.startswith("~"):
        username, _separator, tail = raw_value[1:].partition("/")
        if username:
            require(
                pwd is not None,
                "Git configuration include target cannot be resolved",
            )
            assert pwd is not None
            try:
                base = pwd.getpwnam(username).pw_dir
            except KeyError:
                raise InvalidTarget(
                    "Git configuration include target cannot be resolved"
                ) from None
        else:
            require(
                bool(home),
                "Git configuration include target cannot be resolved",
            )
            assert home is not None
            base = home
        require(
            base.startswith("/"),
            "Git configuration include target cannot be resolved",
        )
        return Path("/"), (*_split_posix_segments(base), *_split_posix_segments(tail))
    if raw_value.startswith("/"):
        return Path("/"), _split_posix_segments(raw_value)
    return (
        Path(declaring_file.anchor),
        (
            *_split_posix_segments(os.fspath(declaring_file.parent)),
            *_split_posix_segments(raw_value),
        ),
    )


def _validate_include_target(
    raw_value: str | None,
    declaring_file: Path,
    clone: Path,
    home: str | None,
) -> tuple[Path, tuple[int, int]]:
    current, parts = _expand_include_path(raw_value, declaring_file, home)
    try:
        root_meta = current.lstat()
    except OSError:
        raise InvalidTarget(
            "Git configuration include target ancestry is unavailable"
        ) from None
    require(
        not stat.S_ISLNK(root_meta.st_mode) and stat.S_ISDIR(root_meta.st_mode),
        "Git configuration include target ancestry is unsafe",
    )
    current_uid = os.getuid()
    clone_parent = lexical_absolute(clone.parent)

    def require_safe_ancestor(
        parent: Path,
        parent_meta: os.stat_result,
        child_meta: os.stat_result | None,
        *,
        require_owner: bool = False,
    ) -> None:
        writable = stat.S_IMODE(parent_meta.st_mode) & 0o022
        if require_owner or parent.is_relative_to(clone_parent):
            require(
                parent_meta.st_uid == current_uid,
                "Git configuration include target ancestry must be owned by the current user",
            )
            require(
                writable == 0,
                "Git configuration include target ancestry must not be group- or world-writable",
            )
        else:
            sticky_protected = (
                child_meta is not None
                and bool(parent_meta.st_mode & stat.S_ISVTX)
                and child_meta.st_uid == current_uid
            )
            require(
                writable == 0 or sticky_protected,
                "Git configuration include target ancestry must not be group- or world-writable",
            )

    ancestors: list[tuple[Path, os.stat_result]] = [(current, root_meta)]
    leaf_meta: os.stat_result | None = None
    for index, part in enumerate(parts):
        if part == ".":
            continue
        if part == "..":
            require(
                len(ancestors) > 1,
                "Git configuration include target ancestry is unsafe",
            )
            popped_path, popped_meta = ancestors.pop()
            require_safe_ancestor(
                popped_path, popped_meta, None, require_owner=True
            )
            current = ancestors[-1][0]
            continue
        next_path = current / part
        try:
            meta = next_path.lstat()
        except OSError:
            raise InvalidTarget(
                "Git configuration include target is missing or unreadable"
            ) from None
        require(
            not stat.S_ISLNK(meta.st_mode),
            "Git configuration include target must not be a symlink",
        )
        if index < len(parts) - 1:
            require(
                stat.S_ISDIR(meta.st_mode),
                "Git configuration include target is missing or unreadable",
            )
            require_safe_ancestor(ancestors[-1][0], ancestors[-1][1], meta)
            ancestors.append((next_path, meta))
            current = next_path
        else:
            current = next_path
            leaf_meta = meta

    require(
        leaf_meta is not None,
        "Git configuration include target must be a regular file",
    )
    assert leaf_meta is not None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        descriptor = os.open(current, flags)
    except OSError:
        raise InvalidTarget(
            "Git configuration include target is missing or unreadable"
        ) from None
    try:
        target_meta = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    require(
        stat.S_ISREG(target_meta.st_mode),
        "Git configuration include target must be a regular file",
    )
    require(
        (leaf_meta.st_dev, leaf_meta.st_ino)
        == (target_meta.st_dev, target_meta.st_ino),
        "Git configuration include target changed during inspection",
    )
    require(
        target_meta.st_uid == current_uid,
        "Git configuration include target must be owned by the current user",
    )
    require(
        stat.S_IMODE(target_meta.st_mode) & 0o022 == 0,
        "Git configuration include target must not be group- or world-writable",
    )
    require_safe_ancestor(
        ancestors[-1][0], ancestors[-1][1], target_meta, require_owner=True
    )

    return current, (target_meta.st_dev, target_meta.st_ino)


def _walk_plain_includes(
    runner: Runner,
    clone: Path,
    hooks_path: Path,
    local_config_path: Path,
    local_config_id: tuple[int, int],
    local_entries: list[tuple[str, str | None]],
    *,
    runtime: HostExecutable,
) -> tuple[set[Path], bool, set[str]]:
    home = os.environ.get("HOME")
    allowed_origins: set[Path] = {local_config_path}
    parsed_cache: dict[tuple[int, int], list[tuple[str, str | None]]] = {}
    expansions = 0
    worktree_config_enabled = False
    included_unsafe_classes: set[str] = set()

    def visit(
        raw_value: str | None,
        declaring_file: Path,
        depth: int,
        active_stack: frozenset[tuple[int, int]],
    ) -> None:
        nonlocal expansions, worktree_config_enabled
        require(
            depth <= MAX_INCLUDE_DEPTH,
            "Git configuration include nesting exceeds limit",
        )
        expansions += 1
        require(
            expansions <= MAX_INCLUDE_EXPANSIONS,
            "Git configuration include expansion exceeds limit",
        )
        target_path, target_id = _validate_include_target(
            raw_value, declaring_file, clone, home
        )
        require(
            target_id not in active_stack,
            "Git configuration include cycle detected",
        )
        allowed_origins.add(target_path)
        entries = parsed_cache.get(target_id)
        if entries is None:
            entries = _git_config_file_entries(
                runner, hooks_path, target_path, runtime=runtime
            )
            parsed_cache[target_id] = entries
        next_stack = active_stack | {target_id}
        for key, value in entries:
            lowered = key.lower()
            if lowered == "include.path":
                visit(value, target_path, depth + 1, next_stack)
            elif lowered == "extensions.worktreeconfig":
                worktree_config_enabled = not _config_value_is_false(value)
            else:
                config_class = unsafe_git_config_class(key)
                if config_class == "include*.path":
                    raise InvalidTarget("unsafe Git configuration: include*.path")
                if config_class is not None and config_class != "hook.*.command":
                    included_unsafe_classes.add(config_class)

    for key, value in local_entries:
        lowered = key.lower()
        if lowered == "include.path":
            visit(value, local_config_path, 1, frozenset({local_config_id}))
        elif unsafe_git_config_class(key) == "include*.path":
            raise InvalidTarget("unsafe Git configuration: include*.path")
        elif lowered == "extensions.worktreeconfig":
            worktree_config_enabled = not _config_value_is_false(value)

    return allowed_origins, worktree_config_enabled, included_unsafe_classes


def _extract_configured_hook_events(
    inventory: list[tuple[str, str, str, str | None]],
) -> tuple[set[str], set[str], bool]:
    hook_command_names: set[str] = set()
    events_by_hook: dict[str, list[str]] = {}
    invalid_hooks: set[str] = set()

    for scope, _origin, key, value in inventory:
        if scope == "command":
            continue
        lowered = key.lower()
        if (
            lowered.startswith("hook.")
            and lowered.endswith(".command")
            and len(key) >= len("hook.") + len(".command")
        ):
            hook_name = key[len("hook.") : -len(".command")]
            hook_command_names.add(hook_name)
            if value is None:
                invalid_hooks.add(hook_name)
        elif (
            lowered.startswith("hook.")
            and lowered.endswith(".event")
            and len(key) >= len("hook.") + len(".event")
        ):
            hook_name = key[len("hook.") : -len(".event")]
            if value is None:
                invalid_hooks.add(hook_name)
            elif value == "":
                events_by_hook[hook_name] = []
            else:
                events_by_hook.setdefault(hook_name, []).append(value)

    if not hook_command_names:
        return set(), set(), True

    all_events: set[str] = set()
    all_admissible = True
    for hook_name in hook_command_names:
        if hook_name in invalid_hooks or hook_name.lower() in DISABLED_HOOK_EVENT_SET:
            all_admissible = False
            continue
        events = events_by_hook.get(hook_name, [])
        if not events or any(event not in DISABLED_HOOK_EVENT_SET for event in events):
            all_admissible = False
            continue
        all_events.update(events)
    return hook_command_names, all_events, all_admissible


def _config_value_is_false(value: str | None) -> bool:
    # A key without a value is true; Git reads these spellings as false.
    return value is not None and value.lower() in {"", "false", "no", "off", "0"}


def skipped_hook_names(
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
            switched_off[name] = _config_value_is_false(value)
    # The user already switched these off; this tool is not what skips them.
    already_off = {
        name
        for name, is_off in switched_off.items()
        if is_off and name in DISABLED_HOOK_EVENT_SET
    }
    names: list[str] = []
    for event in DISABLED_HOOK_EVENTS:
        if event in already_off:
            continue
        for name, scope in scopes.items():
            if switched_off.get(name) or event not in events.get(name, ()):
                continue
            label = (
                scope
                if scope in {"local", "worktree", "global", "system"}
                else "other"
            )
            names.append(
                f"{event} (configured hook {json.dumps(name)}, {label} configuration)"
            )
        if hooks_directory is None:
            continue
        candidate = hooks_directory / event
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                names.append(f"{event} (hook file)")
        except OSError:
            continue
    return names


def skipped_hooks_notice(names: list[str] | None) -> str | None:
    if names is None:
        return (
            "notice: Git hooks are switched off for this run; "
            "the hooks that did not run could not be listed"
        )
    if not names:
        return None
    return (
        "notice: Git hooks switched off for this run and not run: "
        + "; ".join(names)
    )


def _hooks_directory(
    runner: Runner,
    clone: Path,
    hooks_path: Path,
    *,
    runtime: HostExecutable,
) -> Path | None:
    # Every Git command here points `core.hooksPath` at an empty directory, so
    # the directory an ordinary Git command would use is derived instead.
    try:
        result = invoke_git(
            runner,
            clone,
            hooks_path,
            "rev-parse",
            "--git-common-dir",
            runtime=runtime,
        )
    except subprocess.TimeoutExpired:
        return None
    raw = result.stdout.removesuffix("\n")
    if result.returncode != 0 or not raw or "\x00" in raw:
        return None
    return clone / raw / "hooks"


def _escape_git_config_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def git_honors_hook_event_switch(
    runner: Runner,
    hooks_path: Path,
    events: set[str],
    *,
    include_blank_hook_name: bool = False,
    runtime: HostExecutable,
) -> bool:
    probe_events = sorted(set(WORKTREE_TRIGGER_HOOK_EVENTS) | set(events))
    probe_hook_names = ("probe", "") if include_blank_hook_name else ("probe",)
    try:
        with tempfile.TemporaryDirectory(
            prefix="versionkeeping-hook-probe-"
        ) as tmpdir:
            probe_root = Path(tmpdir).resolve()
            probe_repo = probe_root / "repo"
            probe_repo.mkdir(mode=0o700)
            init_result = invoke_git(
                runner, probe_repo, hooks_path, "init", "-q", runtime=runtime
            )
            if init_result.returncode != 0:
                return False
            config_path = probe_repo / ".git/config"
            base_config = config_path.read_bytes()
            marker = probe_root / "marker"
            token = "hook-switch-probe"
            command = f"printf %s {shlex.quote(token)} > {shlex.quote(str(marker))}"
            escaped_command = _escape_git_config_value(command)

            for hook_name in probe_hook_names:
                config_path.write_bytes(base_config)
                with config_path.open(
                    "a",
                    encoding=sys.getfilesystemencoding(),
                    errors="surrogateescape",
                ) as handle:
                    handle.write(f'\n[hook "{hook_name}"]\n')
                    for event in probe_events:
                        handle.write(f"\tevent = {event}\n")
                    handle.write(
                        f'\tcommand = "{escaped_command}"\n'
                        "\tenabled = true\n"
                    )
                    for event in probe_events:
                        handle.write(f'[hook "{event}"]\n\tenabled = true\n')
                for event in probe_events:
                    if marker.exists():
                        marker.unlink()
                    control = invoke_git(
                        runner,
                        probe_repo,
                        hooks_path,
                        "hook",
                        "run",
                        event,
                        runtime=runtime,
                        disable_hooks=False,
                    )
                    if (
                        control.returncode != 0
                        or not marker.is_file()
                        or marker.read_text(encoding="utf-8") != token
                    ):
                        return False
                    marker.unlink()
                    switched_off = invoke_git(
                        runner,
                        probe_repo,
                        hooks_path,
                        "hook",
                        "run",
                        event,
                        runtime=runtime,
                        disable_hooks=True,
                    )
                    if switched_off.returncode != 0 or marker.exists():
                        return False
            return True
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return False


def establish_inert_git_policy(
    runner: Runner,
    clone: Path,
    hooks_path: Path,
    *,
    runtime: HostExecutable | None = None,
) -> list[tuple[str, str, str | None]]:
    """Refuse unsafe configuration; return the `(scope, key, value)` entries checked."""
    runtime = runtime or _bind_git_runtime(clone)
    # Inspect the repository's config files and walk plain includes before any
    # `git -C <clone>` command runs, so Git never follows an unvalidated
    # include target during repository discovery.
    git_dir, common_git_dir = _resolve_clone_git_dirs(clone)
    local_config_path = common_git_dir / "config"
    local_config_id = _verify_regular_config_file(
        local_config_path, missing_ok=True
    )
    allowed_origins: set[Path] = set()
    worktree_config_enabled = False
    if local_config_id is not None:
        local_entries = _git_config_file_entries(
            runner,
            hooks_path,
            local_config_path,
            runtime=runtime,
            error_message="Git configuration preflight failed",
        )
        direct_unsafe_classes: set[str] = set()
        for key, _value in local_entries:
            if key.lower() == "include.path":
                continue
            config_class = unsafe_git_config_class(key)
            if config_class is not None and config_class != "hook.*.command":
                direct_unsafe_classes.add(config_class)
        require(
            not direct_unsafe_classes,
            "unsafe Git configuration: "
            + ",".join(sorted(direct_unsafe_classes)),
        )
        (
            allowed_origins,
            worktree_config_enabled,
            included_unsafe_classes,
        ) = _walk_plain_includes(
            runner,
            clone,
            hooks_path,
            local_config_path,
            local_config_id,
            local_entries,
            runtime=runtime,
        )
        require(
            not included_unsafe_classes,
            "unsafe Git configuration: "
            + ",".join(sorted(included_unsafe_classes)),
        )

    if worktree_config_enabled:
        worktree_config_path = git_dir / "config.worktree"
        worktree_config_id = _verify_regular_config_file(
            worktree_config_path, missing_ok=True
        )
        if worktree_config_id is not None:
            allowed_origins.add(worktree_config_path)
            worktree_entries = _git_config_file_entries(
                runner,
                hooks_path,
                worktree_config_path,
                runtime=runtime,
                error_message="Git configuration preflight failed",
            )
            worktree_unsafe_classes: set[str] = set()
            for key, _value in worktree_entries:
                if key.lower() == "include.path":
                    raise InvalidTarget(
                        "unsafe Git configuration: worktree include.path"
                    )
                config_class = unsafe_git_config_class(key)
                if config_class is not None and config_class != "hook.*.command":
                    worktree_unsafe_classes.add(config_class)
            require(
                not worktree_unsafe_classes,
                "unsafe Git configuration: "
                + ",".join(sorted(worktree_unsafe_classes)),
            )

    try:
        toplevel_result = invoke_git(
            runner,
            clone,
            hooks_path,
            "rev-parse",
            "--show-toplevel",
            runtime=runtime,
        )
    except subprocess.TimeoutExpired as error:
        raise InvalidTarget("Git configuration preflight timed out") from error
    require(
        toplevel_result.returncode == 0,
        "main clone must be a Git repository top-level directory",
    )
    toplevel_raw = toplevel_result.stdout.removesuffix("\n")
    require(
        bool(toplevel_raw) and "\x00" not in toplevel_raw,
        "main clone must be a Git repository top-level directory",
    )
    toplevel_path = Path(toplevel_raw)
    require(
        toplevel_path.is_absolute()
        and lexical_absolute(toplevel_path) == lexical_absolute(clone),
        "main clone must be a Git repository top-level directory",
    )
    inventory = git_config_inventory(
        runner,
        clone,
        hooks_path,
        includes=True,
        runtime=runtime,
    )
    unsafe_classes: set[str] = set()
    for scope, origin, key, _value in inventory:
        if scope == "command":
            continue
        origin_path = _origin_file_path(origin, clone)
        require(
            origin_path in allowed_origins,
            "Git configuration include origin was not validated",
        )
        lowered = key.lower()
        if lowered == "include.path":
            require(
                scope == "local",
                "unsafe Git configuration: worktree include.path",
            )
            continue
        config_class = unsafe_git_config_class(key)
        if config_class is not None:
            unsafe_classes.add(config_class)

    if unsafe_classes == {"hook.*.command"}:
        hook_names, hook_events, all_admissible = _extract_configured_hook_events(
            inventory
        )
        if all_admissible and git_honors_hook_event_switch(
            runner,
            hooks_path,
            hook_events,
            include_blank_hook_name="" in hook_names,
            runtime=runtime,
        ):
            unsafe_classes.discard("hook.*.command")

    require(
        not unsafe_classes,
        "unsafe Git configuration: " + ",".join(sorted(unsafe_classes)),
    )
    return [(scope, key, value) for scope, _origin, key, value in inventory]


def local_branch_oid(
    runner: Runner, clone: Path, hooks_path: Path, branch: str,
    *, runtime: HostExecutable | None = None,
) -> str | None:
    try:
        result = invoke_git(
            runner,
            clone,
            hooks_path,
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{branch}",
            runtime=runtime,
        )
    except subprocess.TimeoutExpired as error:
        raise InvalidTarget("local branch preflight timed out") from error
    if result.returncode == 1:
        return None
    require(result.returncode == 0, "local branch preflight failed")
    try:
        identity = invoke_git(
            runner,
            clone,
            hooks_path,
            "show-ref",
            "--verify",
            "--hash",
            f"refs/heads/{branch}",
            runtime=runtime,
        )
    except subprocess.TimeoutExpired as error:
        raise InvalidTarget("local branch identity check timed out") from error
    require(identity.returncode == 0, "local branch identity check failed")
    object_id = identity.stdout.strip()
    require(
        OBJECT_ID.fullmatch(object_id) is not None,
        "local branch preflight returned a malformed object identity",
    )
    return object_id


def create_worktree(
    receipt: dict,
    *,
    existing_branch: bool = False,
    runner: Runner = run_command,
) -> dict:
    require(
        set(receipt)
        == {
            "schema_version",
            "main_clone",
            "worktree_root",
            "worktree_path",
            "branch",
        }
        and type(receipt["schema_version"]) is int
        and receipt["schema_version"] == 1,
        "worktree receipt schema is invalid",
    )
    expected = validated_target(
        Path(receipt["main_clone"]),
        Path(receipt["worktree_path"]).name,
        receipt["branch"],
    )
    require(receipt == expected, "worktree receipt no longer matches the target")

    clone = Path(receipt["main_clone"])
    worktree_root = Path(receipt["worktree_root"])
    target = Path(receipt["worktree_path"])
    branch = receipt["branch"]

    parent_identity = directory_identity(clone.parent, "worktree root parent")
    clone_identity = directory_identity(clone, "main clone")
    require(
        not target.exists() and not target.is_symlink(),
        "worktree target already exists",
    )

    runtime = _bind_git_runtime(clone)
    with tempfile.TemporaryDirectory(prefix="versionkeeping-empty-hooks-") as hooks:
        hooks_path = Path(hooks).resolve()
        establish_inert_git_policy(runner, clone, hooks_path, runtime=runtime)
        require_same_directory(clone.parent, parent_identity, "worktree root parent")
        require_same_directory(clone, clone_identity, "main clone")
        if not worktree_root.exists():
            try:
                worktree_root.mkdir(mode=0o700)
            except FileExistsError:
                pass
        root_identity = directory_identity(worktree_root, "sibling worktree root")
        branch_before = local_branch_oid(runner, clone, hooks_path, branch, runtime=runtime)
        require(
            (branch_before is not None) == existing_branch,
            "branch existence does not match --existing-branch",
        )
        add_arguments = ["worktree", "add"]
        if existing_branch:
            add_arguments.extend(["--", str(target), branch])
        else:
            add_arguments.extend(["-b", branch, "--", str(target)])

        hooks_directory = _hooks_directory(runner, clone, hooks_path, runtime=runtime)
        require_same_directory(clone.parent, parent_identity, "worktree root parent")
        require_same_directory(clone, clone_identity, "main clone")
        require_same_directory(worktree_root, root_identity, "sibling worktree root")
        # The configuration may have changed since the first check: check it
        # again immediately before the command that acts on it.
        entries = establish_inert_git_policy(runner, clone, hooks_path, runtime=runtime)
        # Hooks stay switched off. Say which ones that leaves out, by name only.
        notice = skipped_hooks_notice(
            skipped_hook_names(entries, hooks_directory)
            if hooks_directory is not None
            else None
        )
        if notice is not None:
            print(notice, file=sys.stderr)
        try:
            result = invoke_git(runner, clone, hooks_path, *add_arguments, runtime=runtime)
        except GitRuntimeChanged as error:
            return {
                "schema_version": 1,
                "status": "unknown",
                "reason": str(error),
                "worktree_path": str(target),
            }
        except subprocess.TimeoutExpired:
            return {
                "schema_version": 1,
                "status": "unknown",
                "reason": "git worktree add timed out after mutation began",
                "worktree_path": str(target),
            }
        if result.returncode != 0:
            return {
                "schema_version": 1,
                "status": "unknown",
                "reason": "git worktree add failed after mutation began",
                "returncode": result.returncode,
                "worktree_path": str(target),
            }

        try:
            require_same_directory(
                clone.parent, parent_identity, "worktree root parent"
            )
            require_same_directory(clone, clone_identity, "main clone")
            require_same_directory(
                worktree_root, root_identity, "sibling worktree root"
            )
            require(
                not target.is_symlink() and target.is_dir(),
                "created worktree path is invalid",
            )
            require(
                target.resolve(strict=True).parent
                == worktree_root.resolve(strict=True),
                "created worktree escapes sibling root",
            )
            # A change made while `git worktree add` ran cannot be undone, but
            # it must not be reported as a clean creation, and the commands
            # below must not run under it.
            establish_inert_git_policy(runner, clone, hooks_path, runtime=runtime)
            listing = invoke_git(
                runner, clone, hooks_path, "worktree", "list", "--porcelain", runtime=runtime
            )
            status_result = invoke_git(runner, target, hooks_path, "status", "--short", runtime=runtime)
            symbolic_branch = invoke_git(
                runner,
                target,
                hooks_path,
                "symbolic-ref",
                "--quiet",
                "--short",
                "HEAD",
                runtime=runtime,
            )
        except (InvalidTarget, OSError, subprocess.TimeoutExpired) as error:
            return {
                "schema_version": 1,
                "status": "unknown",
                "reason": f"worktree creation succeeded but verification failed: {error}",
                "worktree_path": str(target),
            }
        if (
            listing.returncode != 0
            or status_result.returncode != 0
            or symbolic_branch.returncode != 0
            or symbolic_branch.stdout.strip() != branch
            or f"worktree {target}\n" not in f"{listing.stdout}\n"
        ):
            return {
                "schema_version": 1,
                "status": "unknown",
                "reason": "worktree creation succeeded but verification failed",
                "worktree_path": str(target),
            }
    return {
        **receipt,
        "status": "created",
        "existing_branch": existing_branch,
        "status_short": status_result.stdout,
    }


def main(argv=None) -> int:
    parser = ArgumentParser()
    parser.add_argument("--main-clone", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--branch", required=True)
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--existing-branch", action="store_true")
    try:
        arguments = parser.parse_args(argv)
        require(
            arguments.create or not arguments.existing_branch,
            "--existing-branch requires --create",
        )
        result = validated_target(
            arguments.main_clone, arguments.name, arguments.branch
        )
        if arguments.create:
            result = create_worktree(
                result,
                existing_branch=arguments.existing_branch,
            )
    except (InvalidTarget, OSError) as error:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "status": "blocked",
                    "reason": str(error),
                },
                sort_keys=True,
            )
        )
        return 2
    if not arguments.create:
        result = {"status": "valid", **result}
    print(json.dumps(result, sort_keys=True))
    return (
        3
        if result["status"] == "unknown"
        else 2
        if result["status"] == "blocked"
        else 0
    )


if __name__ == "__main__":
    sys.exit(main())
