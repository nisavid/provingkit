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
    clone: Path,
    hooks_path: Path,
    *arguments: str,
    runtime: HostExecutable | None = None,
    git_dir: Path | None = None,
    with_work_tree: bool = True,
) -> list[str]:
    prefix = [
        (runtime or _bind_git_runtime(clone)).path,
        "-c",
        f"core.hooksPath={hooks_path}",
        "-C",
        str(clone),
    ]
    if git_dir is not None:
        prefix.append(f"--git-dir={git_dir}")
        if with_work_tree:
            prefix.append(f"--work-tree={clone}")
    return [*prefix, *arguments]


def invoke_git(
    runner: Runner,
    clone: Path,
    hooks_path: Path,
    *arguments: str,
    runtime: HostExecutable | None = None,
    disable_hooks: bool = True,
    ceiling_directories: Path | None = None,
    git_dir: Path | None = None,
    with_work_tree: bool = True,
) -> subprocess.CompletedProcess[str]:
    runtime = runtime or _bind_git_runtime(clone)
    try:
        recheck_host_executable(runtime)
    except HostTrustError as error:
        raise InvalidTarget("trusted Git executable changed before execution") from error
    result = runner(
        git_arguments(
            clone,
            hooks_path,
            *arguments,
            runtime=runtime,
            git_dir=git_dir,
            with_work_tree=with_work_tree,
        ),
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
    git_dir: Path,
    runtime: HostExecutable | None = None,
) -> list[tuple[str, str, str | None]]:
    try:
        result = invoke_git(
            runner,
            clone,
            hooks_path,
            "config",
            "--null",
            "--show-scope",
            "--includes",
            "--list",
            runtime=runtime,
            git_dir=git_dir,
        )
    except subprocess.TimeoutExpired as error:
        raise InvalidTarget("Git configuration preflight timed out") from error
    require(result.returncode == 0, "Git configuration preflight failed")
    fields = result.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    require(
        len(fields) % 2 == 0,
        "Git configuration preflight returned malformed metadata",
    )
    entries: list[tuple[str, str, str | None]] = []
    for index in range(0, len(fields), 2):
        key, value = _parse_config_entry(fields[index + 1])
        entries.append((fields[index], key, value))
    return entries


def _git_config_file_entries(
    runner: Runner,
    hooks_path: Path,
    config_file: Path,
    *,
    runtime: HostExecutable | None = None,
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
        raise InvalidTarget("Git configuration preflight timed out") from error
    require(result.returncode == 0, "Git configuration preflight failed")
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


def _verify_regular_config_file(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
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
    return True


def _resolve_clone_git_dirs(clone: Path) -> tuple[Path, Path]:
    clone_abs = lexical_absolute(clone)
    dot_git = clone_abs / ".git"
    try:
        dot_git_lstat = dot_git.lstat()
    except OSError:
        raise InvalidTarget(
            "main clone must be a Git repository top-level directory"
        ) from None
    require(
        dot_git_lstat.st_uid == os.getuid(),
        "main clone Git directory must be owned by the current user",
    )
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
    elif stat.S_ISREG(dot_git_meta.st_mode):
        raw_gitfile = _read_small_regular_file(dot_git, "main clone .git").decode(
            encoding, errors="surrogateescape"
        )
        stripped = raw_gitfile.rstrip("\r\n")
        require(
            stripped.startswith("gitdir: "),
            "main clone must be a Git repository top-level directory",
        )
        raw_target = stripped[len("gitdir: ") :]
        resolved_git_dir = _resolve_git_dir_path(clone_abs, raw_target)
        try:
            resolved_lstat = resolved_git_dir.lstat()
        except OSError:
            raise InvalidTarget(
                "main clone must be a Git repository top-level directory"
            ) from None
        require(
            resolved_lstat.st_uid == os.getuid(),
            "main clone Git directory must be owned by the current user",
        )
    else:
        raise InvalidTarget(
            "main clone must be a Git repository top-level directory"
        )

    commondir_path = resolved_git_dir / "commondir"
    try:
        commondir_path.lstat()
    except FileNotFoundError:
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
    return resolved_git_dir, resolved_common_git_dir


def _extract_configured_hook_events(
    inventory: list[tuple[str, str, str | None]],
) -> tuple[set[str], set[str], bool]:
    hook_command_names: set[str] = set()
    events_by_hook: dict[str, list[str]] = {}
    invalid_hooks: set[str] = set()

    for scope, key, value in inventory:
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
        if hook_name in invalid_hooks:
            all_admissible = False
            continue
        events = events_by_hook.get(hook_name, [])
        if not events or any(event not in DISABLED_HOOK_EVENT_SET for event in events):
            all_admissible = False
            continue
        all_events.update(events)
    return hook_command_names, all_events, all_admissible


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
            parsed = _parse_git_maybe_bool(value)
            if parsed is not None:
                switched_off[name] = not parsed
    # The user already switched these events off; that omits only their
    # configured hooks from the notice.
    already_off = {
        name
        for name, is_off in switched_off.items()
        if is_off and name in DISABLED_HOOK_EVENT_SET
    }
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
        if hooks_directory is None:
            continue
        # This tool always keeps hook files out through `core.hooksPath`, and
        # some Git versions still run the file when its event is switched off,
        # so an executable hook file is named either way.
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
    git_dir: Path,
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
            git_dir=git_dir,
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
    git_dirs: tuple[Path, Path],
    runtime: HostExecutable | None = None,
) -> list[tuple[str, str, str | None]]:
    """Refuse unsafe configuration; return the `(scope, key, value)` entries checked."""
    runtime = runtime or _bind_git_runtime(clone)
    git_dir, common_git_dir = git_dirs
    # Inspect the clone's own config files before any Git command opens the
    # repository, so Git never follows an include during repository opening.
    local_config_path = common_git_dir / "config"
    worktree_config_enabled = False
    if _verify_regular_config_file(local_config_path):
        local_entries = _git_config_file_entries(
            runner,
            hooks_path,
            local_config_path,
            runtime=runtime,
        )
        has_worktree_config = False
        for key, _value in local_entries:
            if unsafe_git_config_class(key) == "include*.path":
                raise InvalidTarget("unsafe Git configuration: include*.path")
            if key.lower() == "extensions.worktreeconfig":
                has_worktree_config = True
        if has_worktree_config:
            try:
                worktree_config_result = invoke_git(
                    runner,
                    hooks_path,
                    hooks_path,
                    "config",
                    "--file",
                    str(local_config_path),
                    "--no-includes",
                    "--type=bool",
                    "--get",
                    "extensions.worktreeConfig",
                    runtime=runtime,
                    ceiling_directories=hooks_path.parent,
                )
            except subprocess.TimeoutExpired as error:
                raise InvalidTarget("Git configuration preflight timed out") from error
            require(
                worktree_config_result.returncode == 0
                and worktree_config_result.stdout.strip() in {"true", "false"},
                "Git configuration preflight failed",
            )
            worktree_config_enabled = worktree_config_result.stdout.strip() == "true"

    if worktree_config_enabled:
        worktree_config_path = git_dir / "config.worktree"
        if _verify_regular_config_file(worktree_config_path):
            worktree_entries = _git_config_file_entries(
                runner,
                hooks_path,
                worktree_config_path,
                runtime=runtime,
            )
            for key, _value in worktree_entries:
                if unsafe_git_config_class(key) == "include*.path":
                    raise InvalidTarget(
                        "unsafe Git configuration: include*.path"
                    )

    try:
        bare_result = invoke_git(
            runner,
            clone,
            hooks_path,
            "rev-parse",
            "--is-bare-repository",
            runtime=runtime,
            git_dir=git_dir,
            with_work_tree=False,
        )
    except subprocess.TimeoutExpired as error:
        raise InvalidTarget("Git configuration preflight timed out") from error
    require(
        bare_result.returncode == 0,
        "main clone must be a Git repository top-level directory",
    )
    bare_value = bare_result.stdout.strip()
    require(
        bare_value in {"true", "false"},
        "main clone must be a Git repository top-level directory",
    )
    require(
        bare_value == "false",
        "main clone must not be a bare repository",
    )

    inventory = git_config_inventory(
        runner,
        clone,
        hooks_path,
        git_dir=git_dir,
        runtime=runtime,
    )
    unsafe_classes: set[str] = set()
    for scope, key, value in inventory:
        if scope == "command":
            continue
        config_class = unsafe_git_config_class(key)
        if config_class is not None:
            unsafe_classes.add(config_class)
        if value is None and _is_hook_setting_key(key):
            unsafe_classes.add("hook.*.* without value")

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
    return inventory


def local_branch_oid(
    runner: Runner,
    clone: Path,
    hooks_path: Path,
    branch: str,
    *,
    git_dir: Path,
    runtime: HostExecutable | None = None,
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
            git_dir=git_dir,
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
            git_dir=git_dir,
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
    git_dirs = _resolve_clone_git_dirs(clone)
    git_dir = git_dirs[0]
    with tempfile.TemporaryDirectory(prefix="versionkeeping-empty-hooks-") as hooks:
        hooks_path = Path(hooks).resolve()
        establish_inert_git_policy(
            runner, clone, hooks_path, runtime=runtime, git_dirs=git_dirs
        )
        require_same_directory(clone.parent, parent_identity, "worktree root parent")
        require_same_directory(clone, clone_identity, "main clone")
        if not worktree_root.exists():
            try:
                worktree_root.mkdir(mode=0o700)
            except FileExistsError:
                pass
        root_identity = directory_identity(worktree_root, "sibling worktree root")
        branch_before = local_branch_oid(
            runner, clone, hooks_path, branch, git_dir=git_dir, runtime=runtime
        )
        require(
            (branch_before is not None) == existing_branch,
            "branch existence does not match --existing-branch",
        )
        add_arguments = ["worktree", "add"]
        if existing_branch:
            add_arguments.extend(["--", str(target), branch])
        else:
            add_arguments.extend(["-b", branch, "--", str(target)])

        hooks_directory = _hooks_directory(
            runner, clone, hooks_path, runtime=runtime, git_dir=git_dir
        )
        require_same_directory(clone.parent, parent_identity, "worktree root parent")
        require_same_directory(clone, clone_identity, "main clone")
        require_same_directory(worktree_root, root_identity, "sibling worktree root")
        # The configuration may have changed since the first check: check it
        # again immediately before the command that acts on it.
        entries = establish_inert_git_policy(
            runner, clone, hooks_path, runtime=runtime, git_dirs=git_dirs
        )
        # Hooks stay switched off. Say which ones that leaves out, by name only.
        notice = skipped_hooks_notice(
            skipped_hook_names(entries, hooks_directory)
            if hooks_directory is not None
            else None
        )
        if notice is not None:
            print(notice, file=sys.stderr)
        try:
            result = invoke_git(
                runner,
                clone,
                hooks_path,
                *add_arguments,
                runtime=runtime,
                git_dir=git_dir,
            )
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
            establish_inert_git_policy(
                runner, clone, hooks_path, runtime=runtime, git_dirs=git_dirs
            )
            listing = invoke_git(
                runner,
                clone,
                hooks_path,
                "worktree",
                "list",
                "--porcelain",
                runtime=runtime,
                git_dir=git_dir,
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
