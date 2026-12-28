#!/usr/bin/env python3
"""Plan one Graphite draft transport and emit an exact publisher handoff."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import urllib.parse
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Iterator

# Standalone and installed scripts load only their adjacent generated helper.
_host_trust_spec = importlib.util.spec_from_file_location(
    f"{__name__}._host_trust", Path(__file__).with_name("host_trust.py")
)
if _host_trust_spec is None or _host_trust_spec.loader is None:
    raise ImportError("adjacent host trust helper is unavailable")
_host_trust = importlib.util.module_from_spec(_host_trust_spec)
sys.modules[_host_trust_spec.name] = _host_trust
try:
    _host_trust_spec.loader.exec_module(_host_trust)
except BaseException:
    sys.modules.pop(_host_trust_spec.name, None)
    raise

PUBLISHER_SCRIPTS = Path(__file__).parents[2] / "publishing-reviewable-prs/scripts"
WRITER_SCRIPTS = (
    Path(__file__).parents[2] / "writing-reviewable-pr-descriptions/scripts"
)
for scripts in (PUBLISHER_SCRIPTS, WRITER_SCRIPTS):
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))

from change_navigation.review_input import (  # noqa: E402
    PR_NUMBER_TOKEN,
    ReviewInputError,
    bind_review_input,
    load_review_input,
)
from change_navigation.sensitive_content import suspected_secret_error  # noqa: E402
from publication_receipts import (  # noqa: E402
    creation_transaction_lock,
    prepare_receipt_store,
)
from required_review import build_candidate as build_publication_candidate  # noqa: E402
from reviewable_pr_state import (  # noqa: E402
    ExpectedIdentity,
    PublicationError,
    head_base_matches,
    identity_matches,
    open_prs,
    validate_identity_inputs,
)

SCHEMA_VERSION = 2
READ_TIMEOUT_SECONDS = 30
MUTATION_TIMEOUT_SECONDS = 300
VALIDATION_PR_NUMBER = 2_147_483_647
VALIDATOR = WRITER_SCRIPTS / "validate_change_navigation.py"
UPDATE = PUBLISHER_SCRIPTS / "update_reviewable_pr.py"
AUDIT = PUBLISHER_SCRIPTS / "audit_reviewable_pr.py"
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
OBJECT_ID_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
SCP_ENDPOINT_RE = re.compile(
    r"(?:(?P<user>[^/@:\s]+)@)?"
    r"(?P<host>\[[0-9A-Fa-f:.]+\]|[^/:\s]+):"
    r"(?P<path>[^:\s][^\s]*)"
)
GRAPHITE_METADATA_MAX_BYTES = 64 * 1024 * 1024
SUPPORTED_GRAPHITE_VERSION = "1.8.6"
TRUSTED_COMMAND_PATH = "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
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
TRUSTED_SYSTEM_EXECUTABLES = {
    "git": Path("/usr/bin/git"),
    "ssh": Path("/usr/bin/ssh"),
}
TRUSTED_GRAPHITE_EXECUTABLE_ENV = "MERGECRAFT_TRUSTED_GT_EXECUTABLE"
GIT_CONFIG_PROFILE_ENV = "MERGECRAFT_GIT_CONFIG_PROFILE"
GIT_CONFIG_PROFILES = frozenset(("host-compatible", "hardened"))
SUBPROCESS_ENV_ALLOWLIST = {
    "ALL_PROXY",
    "COMSPEC",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GRAPHITE_API_TOKEN",
    "GRAPHITE_TOKEN",
    "HOME",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "LOGNAME",
    "NO_PROXY",
    "SSL_CERT_DIR",
    "SSL_CERT_FILE",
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
GRAPHITE_METADATA_TABLES = {
    "branch_metadata": (
        ("branch_name", "text", 1, None, 1),
        ("parent_branch_name", "text", 0, None, 0),
        ("parent_branch_revision", "text", 0, None, 0),
        ("last_submitted_version", "text", 0, None, 0),
        ("state", "text", 0, None, 0),
        ("children", "text", 0, None, 0),
        ("branch_revision", "text", 0, None, 0),
        ("validation_result", "text", 0, None, 0),
        ("parent_head_revision", "text", 0, None, 0),
    ),
    "kysely_migration": (
        ("name", "varchar(255)", 1, None, 1),
        ("timestamp", "varchar(255)", 1, None, 0),
    ),
    "kysely_migration_lock": (
        ("id", "varchar(255)", 1, None, 1),
        ("is_locked", "integer", 1, "0", 0),
    ),
}
GRAPHITE_METADATA_OBJECTS = {
    ("index", "idx_branch_metadata_parent", "branch_metadata"),
    ("table", "branch_metadata", "branch_metadata"),
    ("table", "kysely_migration", "kysely_migration"),
    ("table", "kysely_migration_lock", "kysely_migration_lock"),
}
GRAPHITE_METADATA_MIGRATIONS = (
    "20260211_initial_schema",
    "20260212_add_validation_columns",
    "20260220_add_parent_head_revision",
)
_EMPTY_HOOKS: tempfile.TemporaryDirectory[str] | None = None
# `(probe hook name, event)` pairs for which the installed Git was shown to
# honor the per-event hook switch during this run.
_HOOK_SWITCH_VERIFIED: set[tuple[str, str]] = set()
_SKIPPED_HOOKS_REPORTING = False
_SKIPPED_HOOKS_REPORTED = False
_EXPECTED_SUBMIT_PRE_PUSH_HOOKS: list[str] | None = None


@contextmanager
def _report_skipped_hooks_once() -> Iterator[None]:
    global _SKIPPED_HOOKS_REPORTING, _SKIPPED_HOOKS_REPORTED
    previous_reporting = _SKIPPED_HOOKS_REPORTING
    previous_reported = _SKIPPED_HOOKS_REPORTED
    _SKIPPED_HOOKS_REPORTING = True
    _SKIPPED_HOOKS_REPORTED = False
    try:
        yield
    finally:
        _SKIPPED_HOOKS_REPORTING = previous_reporting
        _SKIPPED_HOOKS_REPORTED = previous_reported


@contextmanager
def _expected_submit_pre_push_hooks(expected: list[str]) -> Iterator[None]:
    global _EXPECTED_SUBMIT_PRE_PUSH_HOOKS
    previous = _EXPECTED_SUBMIT_PRE_PUSH_HOOKS
    _EXPECTED_SUBMIT_PRE_PUSH_HOOKS = list(expected)
    try:
        yield
    finally:
        _EXPECTED_SUBMIT_PRE_PUSH_HOOKS = previous


class GraphiteTransportError(PublicationError):
    """The requested Graphite transport cannot be bound safely."""


class _PreSubmitHookCheckFailed(GraphiteTransportError):
    """Stopped before `gt submit` because a Git policy or pre-push hook check failed."""


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha_text(value: str) -> str:
    return _sha_bytes(value.encode("utf-8"))


def _exact_keys(value: dict[str, Any], keys: set[str], label: str) -> None:
    if set(value) != keys:
        raise GraphiteTransportError(f"{label} has unsupported or missing fields")


def _parse_strict_json(value: str, label: str) -> dict[str, Any]:
    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise GraphiteTransportError(f"duplicate JSON key: {key}")
            result[key] = item
        return result

    def reject_constant(value: str) -> None:
        raise GraphiteTransportError(f"non-finite JSON value: {value}")

    try:
        parsed = json.loads(
            value,
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except json.JSONDecodeError as error:
        raise GraphiteTransportError(f"{label} is not strict JSON") from error
    if not isinstance(parsed, dict):
        raise GraphiteTransportError(f"{label} must be a JSON object")
    return parsed


def _strict_json(path: Path) -> dict[str, Any]:
    if not path.is_absolute():
        raise GraphiteTransportError("request and plan paths must be absolute")
    try:
        value = path.read_text(encoding="utf-8")
    except OSError as error:
        raise GraphiteTransportError(f"cannot read strict JSON: {error}") from error
    return _parse_strict_json(value, "JSON document")


def _write_private_json(path: Path, value: dict[str, Any]) -> None:
    if not path.is_absolute():
        raise GraphiteTransportError("output path must be absolute")
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        temporary = Path(temporary_name)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                output.write(_canonical(value) + b"\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if temporary.exists():
                temporary.unlink()
    except OSError as error:
        raise GraphiteTransportError(f"cannot write output: {error}") from error


def _empty_hooks_path() -> Path:
    global _EMPTY_HOOKS
    if _EMPTY_HOOKS is None:
        _EMPTY_HOOKS = tempfile.TemporaryDirectory(
            prefix="mergecraft-graphite-empty-hooks-"
        )
    return Path(_EMPTY_HOOKS.name).resolve()


def _trusted_system_executable(
    name: str, root: Path | None = None, *, profile: str | None = None,
    bindings: list[_host_trust.HostExecutable] | None = None,
) -> str:
    path = TRUSTED_SYSTEM_EXECUTABLES[name]
    if (profile or _git_config_profile()) == "host-compatible":
        try:
            bound = _host_trust.bind_host_executable(
                path, excluded_roots=() if root is None else (root,)
            )
            if bindings is not None:
                bindings.append(bound)
            return bound.path
        except _host_trust.HostTrustError as error:
            raise GraphiteTransportError(
                f"trusted {name} executable is unavailable"
            ) from error
    try:
        resolved = path.resolve(strict=True)
        if resolved != path:
            raise OSError("system executable is redirected")
        for parent in (Path("/"), Path("/usr"), Path("/usr/bin")):
            metadata = parent.lstat()
            if (
                not stat.S_ISDIR(metadata.st_mode)
                or metadata.st_uid != 0
                or stat.S_IMODE(metadata.st_mode) & 0o022
            ):
                raise OSError("system executable ancestry is mutable")
        metadata = resolved.lstat()
    except OSError as error:
        raise GraphiteTransportError(
            f"trusted {name} executable is unavailable"
        ) from error
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != 0
        or stat.S_IMODE(metadata.st_mode) & 0o022
        or stat.S_IMODE(metadata.st_mode) & 0o111 == 0
    ):
        raise GraphiteTransportError(f"trusted {name} executable is unavailable")
    if bindings is not None:
        try:
            bindings.append(
                _host_trust.bind_host_executable(
                    resolved, excluded_roots=() if root is None else (root,)
                )
            )
        except _host_trust.HostTrustError as error:
            raise GraphiteTransportError(
                f"trusted {name} executable is unavailable"
            ) from error
    return str(resolved)


def _trusted_graphite_executable(root: Path, *, profile: str | None = None) -> str:
    configured = os.environ.get(TRUSTED_GRAPHITE_EXECUTABLE_ENV)
    if configured is not None:
        selected = Path(configured)
        if not selected.is_absolute():
            raise GraphiteTransportError("trusted gt executable is unavailable")
    else:
        located = shutil.which("gt", path=TRUSTED_COMMAND_PATH)
        if located is None:
            raise GraphiteTransportError("trusted gt executable is unavailable")
        selected = Path(located)
    try:
        resolved = selected.resolve(strict=True)
        repository = root.resolve(strict=True)
        lexical = Path(os.path.abspath(selected))
        if any(
            candidate == excluded or excluded in candidate.parents
            for candidate in (lexical, resolved)
            for excluded in (Path(os.path.abspath(root)), repository)
        ):
            raise OSError("Graphite executable is candidate-controlled")
        for parent in reversed(resolved.parents):
            metadata = parent.lstat()
            if (
                not stat.S_ISDIR(metadata.st_mode)
                or (
                    metadata.st_uid not in {0, os.geteuid()}
                    and not (
                        (profile or _git_config_profile()) == "host-compatible"
                        and _host_trust.is_host_namespace_anchor(parent)
                    )
                )
                or stat.S_IMODE(metadata.st_mode) & 0o022
            ):
                raise OSError("Graphite executable ancestry is mutable")
        metadata = resolved.lstat()
    except (OSError, RuntimeError) as error:
        raise GraphiteTransportError("trusted gt executable is unavailable") from error
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid not in {0, os.geteuid()}
        or stat.S_IMODE(metadata.st_mode) & 0o022
        or stat.S_IMODE(metadata.st_mode) & 0o111 == 0
    ):
        raise GraphiteTransportError("trusted gt executable is unavailable")
    return str(resolved)


def _bind_executable(
    arguments: list[str], root: Path, *, profile: str | None = None,
    bindings: list[_host_trust.HostExecutable] | None = None,
) -> list[str]:
    if not arguments:
        raise GraphiteTransportError("command is empty")
    executable = arguments[0]
    if executable in TRUSTED_SYSTEM_EXECUTABLES:
        bound = _trusted_system_executable(
            executable, root, profile=profile, bindings=bindings
        )
    elif executable == "gt":
        bound = _trusted_graphite_executable(root, profile=profile)
        if bindings is not None:
            try:
                bindings.append(
                    _host_trust.bind_host_executable(Path(bound), excluded_roots=(root,))
                )
            except _host_trust.HostTrustError as error:
                raise GraphiteTransportError(
                    "trusted gt executable is unavailable"
                ) from error
    elif Path(executable).is_absolute():
        bound = executable
    else:
        raise GraphiteTransportError("command executable lacks trusted provenance")
    return [bound, *arguments[1:]]


def _git_config_profile() -> str:
    profile = os.environ.get(GIT_CONFIG_PROFILE_ENV, "host-compatible")
    if profile not in GIT_CONFIG_PROFILES:
        raise GraphiteTransportError(
            f"unsupported Git configuration profile: {profile}"
        )
    return profile


def _environment(
    profile: str | None = None, *, root: Path | None = None,
    bindings: list[_host_trust.HostExecutable] | None = None,
) -> dict[str, str]:
    profile = _git_config_profile() if profile is None else profile
    ssh = _trusted_system_executable("ssh", root, profile=profile, bindings=bindings)
    environment = {
        key: value for key, value in os.environ.items() if key in SUBPROCESS_ENV_ALLOWLIST
    }
    environment["GH_HOST"] = "github.com"
    environment["GITHUB_HOST"] = "github.com"
    environment.update(
        {
            "GIT_ASKPASS": "false",
            "GIT_EDITOR": "true",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_PAGER": "cat",
            "GIT_SEQUENCE_EDITOR": "true",
            "GIT_SSH_COMMAND": (
                f"{ssh} "
                "-oBatchMode=yes -oConnectionAttempts=1 "
                f"-oConnectTimeout={READ_TIMEOUT_SECONDS}"
            ),
            "GIT_SSH_VARIANT": "ssh",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "LANG": "C",
            "LC_ALL": "C",
            "PATH": (
                TRUSTED_COMMAND_PATH
                if profile == "hardened"
                else os.environ.get("PATH", TRUSTED_COMMAND_PATH)
            ),
            "PYTHONDONTWRITEBYTECODE": "1",
            "SHELL": "/bin/sh",
            "SSH_ASKPASS_REQUIRE": "never",
        }
    )
    closed_config = (
        ("core.hooksPath", str(_empty_hooks_path())),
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
    if profile == "hardened":
        environment.update(
            {
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_PROTOCOL_FROM_USER": "0",
            }
        )
        command_config = (*closed_config, *hook_disable_config)
    else:
        # Both profiles point `core.hooksPath` at the empty directory, so a
        # hook file stays out without relying on the per-event switch. The
        # switch is what keeps a hook defined in Git configuration from
        # running, and `_require_hooks_kept_off` checks both.
        command_config = (closed_config[0], *hook_disable_config)
    environment["GIT_CONFIG_COUNT"] = str(len(command_config))
    for index, (key, value) in enumerate(command_config):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    return environment


def _environment_variant(
    environment: dict[str, str],
    *,
    ordinary_hooks_directory: bool,
    hook_switch: bool,
    probe_home: Path | None,
) -> dict[str, str]:
    """Adjust one command's environment away from the usual one.

    `ordinary_hooks_directory` leaves the empty hooks directory out, only to
    ask Git where its hooks directory is. `hook_switch=False` and `probe_home`
    are for the hook switch probe, which runs in a scratch repository without
    user-level or system-level configuration.
    """
    command_config = [
        (key, value)
        for key, value in (
            (
                environment[f"GIT_CONFIG_KEY_{index}"],
                environment[f"GIT_CONFIG_VALUE_{index}"],
            )
            for index in range(int(environment["GIT_CONFIG_COUNT"]))
        )
        if not (ordinary_hooks_directory and key == "core.hooksPath")
        if hook_switch or not key.startswith("hook.")
    ]
    adjusted = {
        key: value
        for key, value in environment.items()
        if key != "GIT_CONFIG_COUNT"
        and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
    }
    if probe_home is not None:
        adjusted.update(
            {
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
                "HOME": str(probe_home),
                "XDG_CONFIG_HOME": str(probe_home / "xdg"),
            }
        )
    adjusted["GIT_CONFIG_COUNT"] = str(len(command_config))
    for index, (key, value) in enumerate(command_config):
        adjusted[f"GIT_CONFIG_KEY_{index}"] = key
        adjusted[f"GIT_CONFIG_VALUE_{index}"] = value
    return adjusted


def _run_raw(
    arguments: list[str],
    *,
    cwd: Path,
    timeout: int = READ_TIMEOUT_SECONDS,
    allowed: tuple[int, ...] = (),
    raw_newlines: bool = False,
    ordinary_hooks_directory: bool = False,
    hook_switch: bool = True,
    probe_home: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    profile = _git_config_profile()
    bindings: list[_host_trust.HostExecutable] = []
    bound_arguments = _bind_executable(
        arguments, cwd, profile=profile, bindings=bindings
    )
    environment = _environment(profile, root=cwd, bindings=bindings)
    if ordinary_hooks_directory or not hook_switch or probe_home is not None:
        environment = _environment_variant(
            environment,
            ordinary_hooks_directory=ordinary_hooks_directory,
            hook_switch=hook_switch,
            probe_home=probe_home,
        )

    def recheck() -> None:
        try:
            for bound in bindings:
                _host_trust.recheck_host_executable(bound)
        except _host_trust.HostTrustError as error:
            raise GraphiteTransportError("command executable changed") from error

    recheck()
    try:
        result = subprocess.run(
            bound_arguments,
            cwd=cwd,
            env=environment,
            text=not raw_newlines,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as error:
        raise GraphiteTransportError(
            f"command did not complete: {arguments[0]}"
        ) from error
    recheck()
    if raw_newlines:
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
            result = subprocess.CompletedProcess(
                result.args, result.returncode, stdout, stderr
            )
    if result.returncode != 0 and result.returncode not in allowed:
        raise GraphiteTransportError(
            f"command failed with status {result.returncode}: {arguments[0]}"
        )
    return result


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
    patterns = (
        (r"protocol(?:\..*)?\.allow", "protocol.*.allow"),
        (
            r"filter\..*\.(?:clean|smudge|process)",
            "filter.*.(clean|smudge|process)",
        ),
        (r"hook\..*\.command", "hook.*.command"),
        (r"gpg\..*\.program", "gpg.*.program"),
        (r"credential(?:\..*)?\.helper", "credential.*.helper"),
        (r"diff\..*\.(?:command|textconv)", "diff.*.(command|textconv)"),
        (r"difftool\..*\.cmd", "difftool.*.cmd"),
        (r"merge\..*\.driver", "merge.*.driver"),
        (r"mergetool\..*\.cmd", "mergetool.*.cmd"),
        (
            r"remote\..*\.(?:vcs|uploadpack|receivepack)",
            "remote.*.(vcs|uploadpack|receivepack)",
        ),
        (r"url\..*\.(?:insteadof|pushinsteadof)", "url.*.(insteadOf|pushInsteadOf)"),
        (r"submodule\..*\.update", "submodule.*.update"),
    )
    for pattern, config_class in patterns:
        if re.fullmatch(pattern, normalized, re.DOTALL):
            return config_class
    return _unsafe_hook_event_config_class(normalized)


def _config_key_inventory(root: Path, *, includes: bool) -> list[tuple[str, str, str]]:
    result = _run_raw(
        [
            "git",
            "config",
            "--null",
            "--show-origin",
            "--show-scope",
            "--includes" if includes else "--no-includes",
            "--name-only",
            "--list",
        ],
        cwd=root,
        raw_newlines=True,
    )
    fields = result.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 3 != 0:
        raise GraphiteTransportError("Git configuration inventory is malformed")
    return [
        (fields[index], fields[index + 1], fields[index + 2])
        for index in range(0, len(fields), 3)
    ]


def _effective_config_sha256(root: Path, profile: str | None = None) -> str:
    profile = profile or _git_config_profile()
    result = _run_raw(
        [
            "git",
            "config",
            "--null",
            "--show-origin",
            "--show-scope",
            "--includes",
            "--list",
        ],
        cwd=root,
        raw_newlines=True,
    )
    fields = result.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 3 != 0:
        raise GraphiteTransportError("Git configuration inventory is malformed")
    inventory: list[dict[str, str | None]] = []
    for index in range(0, len(fields), 3):
        scope, origin, key_value = fields[index : index + 3]
        key, separator, value = key_value.partition("\n")
        if not key:
            raise GraphiteTransportError("Git configuration inventory is malformed")
        if scope != "command":
            inventory.append(
                {
                    "scope": scope,
                    "origin": origin,
                    "key": key,
                    "value": value if separator else None,
                }
            )
    inventory.insert(0, {"config_profile": profile})
    encoded = json.dumps(
        inventory, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8", errors="surrogatepass")
    return _sha_bytes(encoded)


def _local_remote_path(endpoint: str, root: Path) -> Path | None:
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme == "file":
        if (
            parsed.netloc not in {"", "localhost"}
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise GraphiteTransportError("repository remote transport is unsupported")
        value = urllib.parse.unquote(parsed.path)
        if CONTROL_RE.search(value) or not Path(value).is_absolute():
            raise GraphiteTransportError("repository remote transport is unsupported")
        return Path(value)
    if parsed.scheme:
        return None
    if _is_scp_endpoint(endpoint):
        return None
    path = Path(endpoint)
    if path.is_absolute():
        return path
    if endpoint.startswith("-"):
        raise GraphiteTransportError("repository remote transport is unsupported")
    return root / path


def _require_secure_local_ancestry(path: Path) -> None:
    trusted_owners = {0, os.geteuid()}
    child = path.lstat()
    for parent in path.parents:
        metadata = parent.lstat()
        if not stat.S_ISDIR(metadata.st_mode) or (
            metadata.st_uid not in trusted_owners
            and not (
                _git_config_profile() == "host-compatible"
                and _host_trust.is_host_namespace_anchor(parent)
            )
        ):
            raise GraphiteTransportError(
                "repository local remote is not owner-secure"
            )
        writable = stat.S_IMODE(metadata.st_mode) & 0o022
        sticky_protection = bool(metadata.st_mode & stat.S_ISVTX) and (
            child.st_uid in trusted_owners
        )
        if writable and not sticky_protection:
            raise GraphiteTransportError(
                "repository local remote is not owner-secure"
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
            raise GraphiteTransportError(
                "repository local remote is not owner-secure"
            )


def _validate_local_remote(path: Path) -> None:
    try:
        lexical = Path(os.path.abspath(path))
        if lexical.is_symlink():
            raise OSError("symlinked local remote")
        _reject_untrusted_local_symlink_ancestors(lexical)
        resolved = lexical.resolve(strict=True)
        metadata = resolved.lstat()
    except (OSError, RuntimeError, ValueError) as error:
        raise GraphiteTransportError(
            "repository local remote is not owner-secure"
        ) from error
    if resolved.is_symlink() or metadata.st_uid != os.geteuid():
        raise GraphiteTransportError("repository local remote is not owner-secure")
    if not (stat.S_ISDIR(metadata.st_mode) or stat.S_ISREG(metadata.st_mode)):
        raise GraphiteTransportError("repository local remote is not owner-secure")
    if stat.S_ISREG(metadata.st_mode) and metadata.st_nlink != 1:
        raise GraphiteTransportError("repository local remote is not owner-secure")
    if stat.S_IMODE(metadata.st_mode) & 0o022:
        raise GraphiteTransportError("repository local remote is not owner-secure")
    _require_secure_local_ancestry(resolved)


def _is_scp_endpoint(endpoint: str) -> bool:
    if "://" in endpoint:
        return False
    match = SCP_ENDPOINT_RE.fullmatch(endpoint)
    if match is None:
        return False
    user = match.group("user")
    host = match.group("host")
    return not host.startswith("-") and (user is None or not user.startswith("-"))


def _validate_remote_endpoint(endpoint: str, root: Path) -> None:
    if not endpoint or CONTROL_RE.search(endpoint):
        raise GraphiteTransportError("repository remote transport is unsupported")
    local = _local_remote_path(endpoint, root)
    if local is not None:
        _validate_local_remote(local)
        return
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme == "https":
        try:
            port = parsed.port
        except ValueError as error:
            raise GraphiteTransportError(
                "repository remote transport is unsupported"
            ) from error
        if (
            not parsed.hostname
            or parsed.hostname.startswith("-")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or port is not None and not 1 <= port <= 65535
        ):
            raise GraphiteTransportError("repository remote transport is unsupported")
        return
    if parsed.scheme == "ssh":
        try:
            port = parsed.port
        except ValueError as error:
            raise GraphiteTransportError(
                "repository remote transport is unsupported"
            ) from error
        if (
            not parsed.hostname
            or parsed.hostname.startswith("-")
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or port is not None and not 1 <= port <= 65535
        ):
            raise GraphiteTransportError("repository remote transport is unsupported")
        return
    if _is_scp_endpoint(endpoint):
        return
    raise GraphiteTransportError("repository remote transport is unsupported")


def _validate_repository_remotes(root: Path) -> None:
    result = _run_raw(
        [
            "git",
            "config",
            "--null",
            "--includes",
            "--get-regexp",
            r"^remote\..*\.(url|pushurl)$",
        ],
        cwd=root,
        allowed=(1,),
        raw_newlines=True,
    )
    fields = result.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    for field in fields:
        if "\n" not in field:
            raise GraphiteTransportError("Git remote inventory is malformed")
        _key, endpoint = field.split("\n", 1)
        _validate_remote_endpoint(endpoint, root)


def _establish_inert_git_policy(
    root: Path, *, report_skipped_hooks: bool = True
) -> str:
    global _SKIPPED_HOOKS_REPORTED
    profile = _git_config_profile()
    scopes = {"local", "worktree"} if profile == "host-compatible" else None
    without_includes = _config_key_inventory(root, includes=False)
    include_classes = {
        config_class
        for scope, _origin, key in without_includes
        if (scopes is None and scope != "command") or (
            scopes is not None and scope in scopes
        )
        if (config_class := _unsafe_git_config_class(key)) == "include*.path"
    }
    if include_classes:
        raise GraphiteTransportError(
            "unsafe repository Git configuration: "
            + ",".join(sorted(include_classes))
        )
    inventory = _config_key_inventory(root, includes=True)
    unsafe_classes = {
        config_class
        for scope, _origin, key in inventory
        if (scopes is None and scope != "command") or (
            scopes is not None and scope in scopes
        )
        if (config_class := _unsafe_git_config_class(key)) is not None
    }
    if unsafe_classes:
        raise GraphiteTransportError(
            "unsafe repository Git configuration: "
            + ",".join(sorted(unsafe_classes))
        )
    _require_hooks_kept_off(root, inventory)
    _validate_repository_remotes(root)
    digest = _effective_config_sha256(root, profile)
    if report_skipped_hooks and _SKIPPED_HOOKS_REPORTING and not _SKIPPED_HOOKS_REPORTED:
        # Once per run, immediately after the first check that passes: a
        # rejected request or refused repository gets no further Git command
        # and no notice.
        _SKIPPED_HOOKS_REPORTED = True
        notice = _format_skipped_hooks_notice(root)
        if notice is not None:
            print(notice, file=sys.stderr)
    return digest


def _require_hooks_kept_off(
    root: Path, inventory: list[tuple[str, str, str]]
) -> None:
    """Refuse to run when a hook is not known to stay switched off."""
    # Git lists the configuration this tool passes with each command. When the
    # empty hooks directory is not in that list, this Git did not read it, and
    # nothing here keeps a hook file or a configured hook out.
    if not any(
        scope == "command" and key.lower() == "core.hookspath"
        for scope, _origin, key in inventory
    ):
        raise GraphiteTransportError(
            "Git did not apply the configuration that keeps hooks switched off"
        )
    # A hook defined in Git configuration is not found in a hooks directory:
    # only the per-event switch keeps it out. The checks before this one refuse
    # one in the repository's own configuration, so what is left is a hook the
    # default profile loads from user-level or system-level configuration.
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
            _configured_hook_settings(root, expected_hook_keys)
        )
    events: set[str] = set()
    if names:
        for name in names:
            hook_events = declared.get(name, [])
            # A hook this tool has no switch for cannot be kept switched off:
            # one with a valueless event or command declaration, one with no
            # event, one for an event outside the list, or one named like an
            # event, which makes the event switch ambiguous.
            if (
                name in invalid_hooks
                or name.lower() in DISABLED_HOOK_EVENT_SET
                or not hook_events
                or any(
                    event not in DISABLED_HOOK_EVENT_SET for event in hook_events
                )
            ):
                raise GraphiteTransportError(
                    "unsafe Git configuration: hook.*.command"
                )
            events.update(hook_events)
    # A non-event-level key under an event's name (such as
    # `hook.<event>.parallel`, even without a value or a matching `.command`)
    # can make Git treat the event name as a hook friendly-name and ignore the
    # per-event switch. Refuse it across every loaded scope before probing.
    colliding_classes = {
        config_class
        for scope, _origin, key in inventory
        if scope != "command"
        if (config_class := _unsafe_hook_event_config_class(key)) is not None
    }
    if colliding_classes:
        raise GraphiteTransportError(
            "unsafe Git configuration: " + ",".join(sorted(colliding_classes))
        )
    # Any three-part `hook.<name>.<key>` declaration with no value is refused
    # across every loaded scope before probing, regardless of key, letter case,
    # or Git version.
    if has_valueless_setting:
        raise GraphiteTransportError(
            "unsafe Git configuration: hook.*.* without value"
        )
    if not names:
        return
    probe_names = ("probe", "") if "" in names else ("probe",)
    pending = {
        (probe_name, event) for probe_name in probe_names for event in events
    } - _HOOK_SWITCH_VERIFIED
    if not pending:
        return
    # Which hooks are configured is read again before every command. What the
    # installed Git does with the switch does not change during a run, so each
    # event is tried once.
    if not _git_honors_hook_event_switch(pending):
        raise GraphiteTransportError(
            "Git was not shown to keep configured hooks switched off: "
            + ",".join(sorted({event for _name, event in pending}))
        )
    _HOOK_SWITCH_VERIFIED.update(pending)


def _configured_hook_settings(
    root: Path, expected_hook_keys: set[str]
) -> tuple[dict[str, list[str]], set[str], bool]:
    listed = _run_raw(
        [
            "git",
            "config",
            "--null",
            "--show-scope",
            "--includes",
            "--get-regexp",
            r"^hook\..*\..+$",
        ],
        cwd=root,
        allowed=(1,),
        raw_newlines=True,
    )
    fields = listed.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2 != 0:
        raise GraphiteTransportError("Git hook configuration inventory is malformed")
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
            # Inspect only whether a value separator was present; never store
            # or print a hook's command.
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
        raise GraphiteTransportError("Git hook configuration inventory is malformed")
    return events, invalid_hooks, has_valueless_setting


def _git_honors_hook_event_switch(pending: set[tuple[str, str]]) -> bool:
    """Try the per-event switch on a configured hook in a scratch repository.

    For each event, a probe hook must run with the switch left out and must
    not run with the switch set, even where the repository's own configuration
    enables the event. The scratch repository gets no user-level or
    system-level configuration, so the run that leaves the switch out cannot
    reach a hook of the user's.
    """
    try:
        with tempfile.TemporaryDirectory(
            prefix="mergecraft-graphite-hook-probe-"
        ) as tmpdir:
            probe_root = Path(tmpdir).resolve()
            probe_repo = probe_root / "repo"
            probe_home = probe_root / "home"
            probe_repo.mkdir(mode=0o700)
            probe_home.mkdir(mode=0o700)
            _run_raw(["git", "init", "-q"], cwd=probe_repo, probe_home=probe_home)
            config_path = probe_repo / ".git" / "config"
            base_config = config_path.read_bytes()
            marker = probe_root / "marker"
            token = "hook-switch-probe"
            command = f"printf %s {shlex.quote(token)} > {shlex.quote(str(marker))}"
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
                    _run_raw(
                        ["git", "hook", "run", event],
                        cwd=probe_repo,
                        hook_switch=False,
                        probe_home=probe_home,
                    )
                    if (
                        not marker.is_file()
                        or marker.read_text(encoding="utf-8") != token
                    ):
                        return False
                    marker.unlink()
                    _run_raw(
                        ["git", "hook", "run", event],
                        cwd=probe_repo,
                        probe_home=probe_home,
                    )
                    if marker.exists():
                        return False
            return True
    except (GraphiteTransportError, OSError, UnicodeError):
        return False


def _run(
    arguments: list[str], *, cwd: Path, timeout: int = READ_TIMEOUT_SECONDS
) -> subprocess.CompletedProcess[str]:
    executable = Path(arguments[0]).name if arguments else ""
    if executable in {"git", "gt"}:
        if _EXPECTED_SUBMIT_PRE_PUSH_HOOKS is not None and arguments[:2] == [
            "gt",
            "submit",
        ]:
            # `gt submit` has not started yet: a refusal here is a stop, not a
            # transport outcome to inspect.
            try:
                _establish_inert_git_policy(cwd)
                observed = _skipped_pre_push_hooks(cwd)
                _require_skipped_pre_push_hooks_unchanged(
                    _EXPECTED_SUBMIT_PRE_PUSH_HOOKS,
                    observed,
                )
            except GraphiteTransportError as error:
                raise _PreSubmitHookCheckFailed(str(error)) from error
        else:
            _establish_inert_git_policy(cwd)
    return _run_raw(arguments, cwd=cwd, timeout=timeout)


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


def _validate_skipped_pre_push_hooks(value: Any) -> None:
    if (
        not isinstance(value, list)
        or not all(isinstance(item, str) and bool(item) for item in value)
        or len(value) != len(set(value))
    ):
        raise GraphiteTransportError(
            "plan skipped_pre_push_hooks must be a list of distinct strings; "
            "create a new plan"
        )


def _format_skipped_pre_push_hooks_drift_message(
    added: list[str], removed: list[str]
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


def _require_skipped_pre_push_hooks_unchanged(
    expected: list[str], observed: list[str]
) -> None:
    added = [hook for hook in observed if hook not in expected]
    removed = [hook for hook in expected if hook not in observed]
    if added or removed or observed != expected:
        raise GraphiteTransportError(
            _format_skipped_pre_push_hooks_drift_message(added, removed)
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
            raise GraphiteTransportError(
                "cannot list skipped Git hooks: hooks directory could not be "
                f"checked ({reason})"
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
            raise GraphiteTransportError(
                f"cannot list skipped Git hooks: {event} hook file could not "
                f"be checked ({reason})"
            ) from error
        if stat.S_ISREG(file_stat.st_mode) and os.access(candidate, os.X_OK):
            names.append(f"{event} (hook file)")
    return names


def _skipped_pre_push_hooks(root: Path) -> list[str]:
    try:
        names = _repository_skipped_hook_names(root)
    except GraphiteTransportError as error:
        detail = str(error)
        if detail.startswith("cannot list skipped Git hooks:"):
            raise
        raise GraphiteTransportError(
            f"cannot list skipped Git hooks: {detail}"
        ) from error
    return [name for name in names if name.partition(" ")[0] == "pre-push"]


def _repository_skipped_hook_names(root: Path) -> list[str]:
    # Configured hooks: the names of their command keys, and the values of
    # their event and enabled keys only. A command value is never requested.
    entries: list[tuple[str, str, str | None]] = [
        (scope, key, None)
        for scope, _origin, key in _config_key_inventory(root, includes=True)
        if key.lower().startswith("hook.") and key.lower().endswith(".command")
    ]
    listed = _run_raw(
        [
            "git",
            "config",
            "--null",
            "--show-scope",
            "--includes",
            "--get-regexp",
            r"^hook\..*\.(event|enabled)$",
        ],
        cwd=root,
        allowed=(1,),
        raw_newlines=True,
    )
    fields = listed.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2 != 0:
        raise GraphiteTransportError("Git hook configuration inventory is malformed")
    for index in range(0, len(fields), 2):
        key, separator, value = fields[index + 1].partition("\n")
        entries.append((fields[index], key, value if separator else None))
    # Every command points `core.hooksPath` at an empty directory, so the
    # directory an ordinary Git command would use is looked up apart from it.
    # The hardened profile refuses any configured hooks directory and derives
    # the repository's own. The default profile asks Git with the override
    # left out, which also honors a user-level setting.
    hardened = _git_config_profile() == "hardened"
    located = _run_raw(
        ["git", "rev-parse", "--git-common-dir"]
        if hardened
        else ["git", "rev-parse", "--git-path", "hooks"],
        cwd=root,
        raw_newlines=True,
        ordinary_hooks_directory=not hardened,
    ).stdout.removesuffix("\n")
    if not located or "\0" in located:
        raise GraphiteTransportError("Git hooks directory is unavailable")
    directory = root / located / "hooks" if hardened else root / located
    return _skipped_hook_names(entries, directory)


def _format_skipped_hooks_notice(root: Path) -> str | None:
    try:
        names = _repository_skipped_hook_names(root)
    except GraphiteTransportError:
        return (
            "notice: Git hooks are switched off in this repository for this "
            "run; the hooks that did not run in it could not be listed"
        )
    if not names:
        return None
    return (
        "notice: Git hooks switched off in this repository for this run and "
        "not run in it: " + "; ".join(names)
    )


def skipped_hooks_notice(root: Path | None) -> str | None:
    """Say which hooks stayed switched off, without running or reading one.

    The notice speaks for this repository only. A repository that receives a
    push runs its own Git process, which this tool does not configure.
    """
    if root is None or not root.is_absolute() or not root.is_dir():
        return None
    try:
        _establish_inert_git_policy(root, report_skipped_hooks=False)
    except GraphiteTransportError:
        # The tool refuses this repository as it stands, so it is not
        # inspected further.
        return None
    return _format_skipped_hooks_notice(root)


def _strict_command_line(arguments: list[str], root: Path, label: str) -> str:
    output = _run(arguments, cwd=root).stdout
    if (
        not output.endswith("\n")
        or "\n" in output[:-1]
        or not output[:-1]
        or CONTROL_RE.search(output[:-1])
    ):
        raise GraphiteTransportError(f"{label} is unavailable")
    return output[:-1]


def _github_repository_for_endpoint(endpoint: str) -> str | None:
    if _is_scp_endpoint(endpoint):
        match = SCP_ENDPOINT_RE.fullmatch(endpoint)
        assert match is not None
        if match.group("host").lower() != "github.com":
            return None
        path = match.group("path")
    else:
        parsed = urllib.parse.urlsplit(endpoint)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and host == "github.com":
            path = parsed.path.removeprefix("/")
        elif parsed.scheme == "ssh" and host in {"github.com", "ssh.github.com"}:
            path = parsed.path.removeprefix("/")
        else:
            return None
    if path.endswith(".git"):
        path = path[:-4]
    return path if path and path.count("/") == 1 else None


def _graphite_repository_binding(
    root: Path,
    candidates: list[dict[str, Any]],
    target_repository: str,
) -> dict[str, str]:
    version = _strict_command_line(
        ["gt", "--version"],
        root,
        "Graphite version",
    )
    if version != SUPPORTED_GRAPHITE_VERSION:
        raise GraphiteTransportError("unsupported Graphite version")
    target_owner, target_name = target_repository.split("/", 1)
    if (
        _strict_command_line(
            ["gt", "repo", "owner"],
            root,
            "Graphite target repository owner",
        )
        != target_owner
        or _strict_command_line(
            ["gt", "repo", "name"],
            root,
            "Graphite target repository name",
        )
        != target_name
    ):
        raise GraphiteTransportError("Graphite repository binding differs from plan")
    head_repositories = {entry["head_repository"] for entry in candidates}
    if len(head_repositories) != 1:
        raise GraphiteTransportError("Graphite stack spans multiple head repositories")
    head_repository = next(iter(head_repositories))
    remote = _strict_command_line(
        ["gt", "repo", "remote"],
        root,
        "Graphite publication remote",
    )
    if remote.startswith("-") or any(character.isspace() for character in remote):
        raise GraphiteTransportError("Graphite publication remote is invalid")
    fetch_endpoint = _strict_command_line(
        ["git", "remote", "get-url", "--all", "--", remote],
        root,
        "Graphite fetch endpoint",
    )
    push_endpoint = _strict_command_line(
        ["git", "remote", "get-url", "--push", "--all", "--", remote],
        root,
        "Graphite push endpoint",
    )
    for endpoint in (fetch_endpoint, push_endpoint):
        _validate_remote_endpoint(endpoint, root)
        if _github_repository_for_endpoint(endpoint) != head_repository:
            raise GraphiteTransportError(
                "Graphite repository binding differs from plan"
            )
    return {
        "contract": "mergecraft-graphite-repository-binding-v1",
        "graphite_version": version,
        "target_repository": target_repository,
        "head_repository": head_repository,
        "remote_sha256": _sha_text(remote),
        "fetch_endpoint_sha256": _sha_text(fetch_endpoint),
        "push_endpoint_sha256": _sha_text(push_endpoint),
    }


def _graphite_metadata_path(root: Path) -> Path:
    value = _run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root,
    ).stdout
    if not value.endswith("\n") or "\n" in value[:-1] or CONTROL_RE.search(value[:-1]):
        raise GraphiteTransportError("Git common directory is unreadable")
    common = Path(value[:-1])
    if not common.is_absolute():
        raise GraphiteTransportError("Git common directory is not absolute")
    return common / ".graphite_metadata.db"


def _metadata_identity(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_nlink,
        metadata.st_uid,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _read_graphite_metadata(path: Path) -> bytes:
    for suffix in ("-journal", "-wal", "-shm"):
        if os.path.lexists(f"{path}{suffix}"):
            raise GraphiteTransportError(
                "Graphite metadata has an unsupported transactional sidecar"
            )
    flags = os.O_RDONLY
    for name in ("O_CLOEXEC", "O_NOFOLLOW", "O_NONBLOCK"):
        flags |= getattr(os, name, 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise GraphiteTransportError("Graphite metadata is unavailable") from error
    try:
        before = os.fstat(descriptor)
        try:
            parent = path.parent.stat()
        except OSError as error:
            raise GraphiteTransportError(
                "Graphite metadata directory is unavailable"
            ) from error
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) & 0o022
            or parent.st_uid != os.geteuid()
            or stat.S_IMODE(parent.st_mode) & 0o022
            or before.st_size <= 0
            or before.st_size > GRAPHITE_METADATA_MAX_BYTES
        ):
            raise GraphiteTransportError("Graphite metadata is not owner-secure")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                raise GraphiteTransportError("Graphite metadata changed while read")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise GraphiteTransportError("Graphite metadata changed while read")
        after = os.fstat(descriptor)
        if _metadata_identity(after) != _metadata_identity(before):
            raise GraphiteTransportError("Graphite metadata changed while read")
    except OSError as error:
        raise GraphiteTransportError("Graphite metadata could not be read") from error
    finally:
        os.close(descriptor)
    for suffix in ("-journal", "-wal", "-shm"):
        if os.path.lexists(f"{path}{suffix}"):
            raise GraphiteTransportError(
                "Graphite metadata changed while it was read"
            )
    return b"".join(chunks)


def _graphite_schema_contract() -> dict[str, Any]:
    return {
        "objects": [list(item) for item in sorted(GRAPHITE_METADATA_OBJECTS)],
        "tables": {
            table: [list(column) for column in columns]
            for table, columns in sorted(GRAPHITE_METADATA_TABLES.items())
        },
        "migrations": list(GRAPHITE_METADATA_MIGRATIONS),
        "parent_index": [[0, 1, "parent_branch_name"]],
        "migration_lock": ["migration_lock", 0],
    }


def _validate_graphite_schema(connection: sqlite3.Connection) -> None:
    objects = {
        (object_type, name, table)
        for object_type, name, table in connection.execute(
            """
            SELECT type, name, tbl_name
            FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
            """
        )
    }
    if objects != GRAPHITE_METADATA_OBJECTS:
        raise GraphiteTransportError("unsupported Graphite metadata schema")
    for table, expected in GRAPHITE_METADATA_TABLES.items():
        actual = tuple(
            (name, str(column_type).lower(), not_null, default, primary_key)
            for (
                _column_id,
                name,
                column_type,
                not_null,
                default,
                primary_key,
            ) in connection.execute(f'PRAGMA table_info("{table}")')
        )
        if actual != expected:
            raise GraphiteTransportError("unsupported Graphite metadata schema")
    index = list(
        connection.execute('PRAGMA index_info("idx_branch_metadata_parent")')
    )
    if index != [(0, 1, "parent_branch_name")]:
        raise GraphiteTransportError("unsupported Graphite metadata schema")
    migrations = tuple(
        row[0]
        for row in connection.execute(
            "SELECT name FROM kysely_migration ORDER BY name"
        )
    )
    if migrations != GRAPHITE_METADATA_MIGRATIONS:
        raise GraphiteTransportError("unsupported Graphite metadata schema")
    lock = list(connection.execute("SELECT id, is_locked FROM kysely_migration_lock"))
    if lock != [("migration_lock", 0)]:
        raise GraphiteTransportError("unsupported Graphite metadata schema")
    if list(connection.execute("PRAGMA integrity_check")) != [("ok",)]:
        raise GraphiteTransportError("Graphite metadata failed integrity validation")


def _open_bound_graphite_metadata(raw: bytes) -> tuple[sqlite3.Connection, Path]:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="mergecraft-graphite-metadata-", suffix=".db"
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        uri_path = urllib.parse.quote(str(temporary), safe="/")
        connection = sqlite3.connect(
            f"file:{uri_path}?mode=ro&immutable=1",
            uri=True,
        )
        connection.execute("PRAGMA query_only=ON")
        return connection, temporary
    except (OSError, sqlite3.Error) as error:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise GraphiteTransportError("Graphite metadata is unreadable") from error


def _graphite_mutation_inventory(
    root: Path,
    candidates: list[dict[str, Any]],
    current_branch: str,
) -> dict[str, Any]:
    path = _graphite_metadata_path(root)
    raw = _read_graphite_metadata(path)
    connection, temporary = _open_bound_graphite_metadata(raw)
    try:
        _validate_graphite_schema(connection)
        records: dict[str, dict[str, str | None]] = {}
        for branch, parent, revision, validation in connection.execute(
            """
            SELECT branch_name, parent_branch_name, branch_revision,
                   validation_result
            FROM branch_metadata
            """
        ):
            if (
                not isinstance(branch, str)
                or not branch
                or CONTROL_RE.search(branch)
                or parent is not None
                and (
                    not isinstance(parent, str)
                    or not parent
                    or CONTROL_RE.search(parent)
                )
                or not isinstance(revision, str)
                or OBJECT_ID_RE.fullmatch(revision) is None
                or validation is not None
                and not isinstance(validation, str)
                or branch in records
            ):
                raise GraphiteTransportError(
                    "unsupported Graphite metadata contents"
                )
            records[branch] = {
                "parent": parent,
                "revision": revision,
                "validation": validation,
            }
        trunks = [
            branch
            for branch, record in records.items()
            if record["validation"] == "TRUNK"
        ]
        if len(trunks) != 1:
            raise GraphiteTransportError(
                "Graphite metadata does not identify exactly one trunk"
            )
        trunk = trunks[0]
        trunk_record = records[trunk]
        if trunk_record["parent"] is not None:
            raise GraphiteTransportError("Graphite trunk metadata has a parent")
        descendant_first: list[dict[str, str]] = []
        visited: set[str] = set()
        branch = current_branch
        while branch != trunk:
            if branch in visited:
                raise GraphiteTransportError("Graphite metadata contains a cycle")
            visited.add(branch)
            record = records.get(branch)
            if record is None or not isinstance(record["parent"], str):
                raise GraphiteTransportError(
                    "Graphite metadata chain does not reach its trunk"
                )
            descendant_first.append(
                {
                    "branch": branch,
                    "parent": record["parent"],
                    "revision": str(record["revision"]),
                }
            )
            branch = record["parent"]
        branches = list(reversed(descendant_first))
        candidate_branches = [entry["local_branch"] for entry in candidates]
        if [entry["branch"] for entry in branches] != candidate_branches:
            raise GraphiteTransportError(
                "reviewed stack does not exactly match Graphite metadata"
            )
        if candidates[0]["base"] != trunk:
            raise GraphiteTransportError(
                "reviewed stack does not start at the Graphite trunk"
            )
        if trunk_record["revision"] != candidates[0]["base_oid"]:
            raise GraphiteTransportError(
                "Graphite trunk revision differs from the reviewed base"
            )
        for inventory_entry, candidate in zip(branches, candidates, strict=True):
            if inventory_entry["revision"] != candidate["head_oid"]:
                raise GraphiteTransportError(
                    "Graphite branch revision differs from the reviewed candidate"
                )
        return {
            "contract": "mergecraft-graphite-mutation-inventory-v1",
            "metadata_sha256": _sha_bytes(raw),
            "schema_sha256": _sha_bytes(_canonical(_graphite_schema_contract())),
            "trunk": {
                "branch": trunk,
                "revision": trunk_record["revision"],
            },
            "branches": branches,
            "submit_scope": "current-and-downstack-only",
        }
    except sqlite3.Error as error:
        raise GraphiteTransportError("Graphite metadata query failed") from error
    finally:
        connection.close()
        try:
            temporary.unlink()
        except OSError as error:
            raise GraphiteTransportError(
                "Graphite metadata snapshot cleanup failed"
            ) from error


def _read_text(path: Path, label: str) -> str:
    if not path.is_absolute():
        raise GraphiteTransportError(f"{label} path must be absolute")
    try:
        raw = path.read_bytes()
        value = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise GraphiteTransportError(f"cannot read {label}: {error}") from error
    if suspected_secret_error(value) is not None:
        raise GraphiteTransportError(
            f"{label} contains a suspected credential or secret"
        )
    return value


def _read_source(path: Path) -> tuple[bytes, str]:
    if not path.is_absolute():
        raise GraphiteTransportError("body source path must be absolute")
    try:
        raw = path.read_bytes()
        value = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise GraphiteTransportError(f"cannot read body source: {error}") from error
    if suspected_secret_error(value) is not None:
        raise GraphiteTransportError(
            "body source contains a suspected credential or secret"
        )
    return raw, value


def _review_profile(entry: dict[str, Any]) -> tuple[str, Path | None, list[str]]:
    mode = entry["review_mode"]
    bundle_value = entry["review_bundle"]
    specialists = entry["selected_specialists"]
    if mode not in {"required", "not-required"}:
        raise GraphiteTransportError("review_mode must be required or not-required")
    if (
        not isinstance(specialists, list)
        or not all(isinstance(value, str) and value for value in specialists)
        or specialists != sorted(set(specialists))
    ):
        raise GraphiteTransportError(
            "selected_specialists must be an explicit sorted unique string list"
        )
    if mode == "required":
        if not isinstance(bundle_value, str) or not Path(bundle_value).is_absolute():
            raise GraphiteTransportError(
                "required review needs an absolute review_bundle path"
            )
        bundle = Path(bundle_value)
    else:
        if bundle_value is not None:
            raise GraphiteTransportError(
                "not-required review cannot carry a review_bundle path"
            )
        bundle = None
    return mode, bundle, specialists


def _matching_prs(entry: dict[str, Any], repository: str) -> list[dict[str, Any]]:
    return [
        stored
        for stored in open_prs(repository, entry["base"], entry["head"])
        if head_base_matches(
            stored,
            base=entry["base"],
            head=entry["head"],
            head_owner=entry["head_owner"],
            head_repository=entry["head_repository"],
        )
    ]


def _candidate(entry: dict[str, Any], repository: str) -> dict[str, Any]:
    _exact_keys(
        entry,
        {
            "base",
            "base_oid",
            "head",
            "head_oid",
            "head_owner",
            "head_repository",
            "title",
            "body_source",
            "review_input",
            "review_mode",
            "review_bundle",
            "selected_specialists",
        },
        "stack entry",
    )
    body_source = entry["body_source"]
    if not isinstance(body_source, dict):
        raise GraphiteTransportError("stack entry body_source must be an object")
    _exact_keys(body_source, {"mode", "path"}, "stack entry body_source")
    if body_source["mode"] not in {"file", "template"}:
        raise GraphiteTransportError("body_source mode must be file or template")
    if not isinstance(entry["title"], str) or not entry["title"].strip():
        raise GraphiteTransportError("stack entry title must be non-empty")
    if suspected_secret_error(entry["title"]) is not None:
        raise GraphiteTransportError("stack entry title contains a suspected secret")
    validate_identity_inputs(
        repository=repository,
        pr_number=None,
        base=entry["base"],
        base_oid=entry["base_oid"],
        head=entry["head"],
        head_oid=entry["head_oid"],
        head_owner=entry["head_owner"],
        head_repository=entry["head_repository"],
    )
    local_branch = entry["head"].split(":", 1)[1]
    source_path = Path(body_source["path"])
    review_input_path = Path(entry["review_input"])
    _review_profile(entry)
    source_raw, source = _read_source(source_path)
    try:
        if not review_input_path.is_absolute():
            raise GraphiteTransportError("review input path must be absolute")
        review_input_raw = review_input_path.read_bytes()
        review_input = load_review_input(review_input_path)
        if review_input_path.read_bytes() != review_input_raw:
            raise GraphiteTransportError("review input changed while it was read")
    except OSError as error:
        raise GraphiteTransportError(f"cannot read review input: {error}") from error
    except ReviewInputError as error:
        raise GraphiteTransportError(f"invalid review input: {error}") from error
    if body_source["mode"] == "template":
        if PR_NUMBER_TOKEN not in source:
            raise GraphiteTransportError(
                f"new-PR body template must contain {PR_NUMBER_TOKEN}"
            )
        if review_input.pr_number != PR_NUMBER_TOKEN:
            raise GraphiteTransportError(
                "template transport requires a new-PR review input"
            )
        rendered = source.replace(PR_NUMBER_TOKEN, str(VALIDATION_PR_NUMBER))
        template = source
        pr_number = VALIDATION_PR_NUMBER
    else:
        if type(review_input.pr_number) is not int:
            raise GraphiteTransportError(
                "existing transport requires a numbered review input"
            )
        rendered = source
        template = None
        pr_number = review_input.pr_number
    try:
        bind_review_input(
            review_input,
            repository=repository,
            pr_number=pr_number,
            base=entry["base"],
            base_oid=entry["base_oid"],
            head=entry["head"],
            head_oid=entry["head_oid"],
            head_owner=entry["head_owner"],
            head_repository=entry["head_repository"],
            title=entry["title"],
            body=rendered,
            template_body=template,
        )
    except ReviewInputError as error:
        raise GraphiteTransportError(f"review input drift: {error}") from error
    arguments = [
        sys.executable,
        "-B",
        str(VALIDATOR),
        "/dev/stdin",
        "--repository",
        repository,
        "--pr",
        str(pr_number),
        "--title",
        entry["title"],
        "--review-input",
        str(review_input_path),
    ]
    if template is not None:
        arguments.extend(["--template-body", str(source_path)])
    try:
        result = subprocess.run(
            arguments,
            input=rendered,
            text=True,
            capture_output=True,
            check=False,
            timeout=READ_TIMEOUT_SECONDS,
            env=_environment(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GraphiteTransportError("candidate validation did not complete") from error
    if result.returncode != 0:
        raise GraphiteTransportError("candidate body failed canonical validation")
    return {
        **entry,
        "local_branch": local_branch,
        "body_source_sha256": _sha_bytes(source_raw),
        "review_input_raw_sha256": _sha_bytes(review_input_raw),
        "review_input_sha256": review_input.content_sha256,
        "review_input_pr": review_input.pr_number,
    }


def _git_graphite_snapshot(root: Path, current_branch: str) -> dict[str, Any]:
    config_sha256 = _establish_inert_git_policy(root)
    resolved = Path(
        _run(["git", "rev-parse", "--show-toplevel"], cwd=root).stdout.strip()
    ).resolve()
    if resolved != root.resolve():
        raise GraphiteTransportError("repository root does not match Git")
    status = _run(["git", "status", "--porcelain=v1"], cwd=root).stdout
    if status:
        raise GraphiteTransportError("Graphite transport requires a clean worktree")
    branch = _run(
        ["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=root
    ).stdout.strip()
    if branch != current_branch:
        raise GraphiteTransportError("current branch changed before transport")
    log_short = _run(["gt", "log", "short"], cwd=root).stdout
    trunk = _run(["gt", "trunk"], cwd=root).stdout
    return {
        "repository_root": str(root.resolve()),
        "current_branch": branch,
        "clean_status_sha256": _sha_text(status),
        "git_config_sha256": config_sha256,
        "config_profile": _git_config_profile(),
        "gt_log_short_sha256": _sha_text(log_short),
        "gt_trunk_sha256": _sha_text(trunk),
    }


def _live_preimage(entry: dict[str, Any], repository: str) -> dict[str, Any] | None:
    matches = _matching_prs(entry, repository)
    mode = entry["body_source"]["mode"]
    if mode == "template":
        if matches:
            raise GraphiteTransportError(
                "new-PR transport found an existing open PR for its head/base"
            )
        return None
    if len(matches) != 1:
        raise GraphiteTransportError(
            "existing transport requires exactly one open PR for its head/base"
        )
    stored = matches[0]
    if stored.get("number") != entry["review_input_pr"]:
        raise GraphiteTransportError("existing PR number differs from review input")
    title = stored.get("title")
    body = stored.get("body")
    is_draft = stored.get("isDraft")
    if (
        not isinstance(title, str)
        or not isinstance(body, str)
        or type(is_draft) is not bool
    ):
        raise GraphiteTransportError("existing PR preimage is unreadable")
    if (
        suspected_secret_error(title) is not None
        or suspected_secret_error(body) is not None
    ):
        raise GraphiteTransportError("existing PR contains a suspected secret")
    try:
        review_input = load_review_input(Path(entry["review_input"]))
        bind_review_input(
            review_input,
            repository=repository,
            pr_number=int(stored["number"]),
            base=entry["base"],
            base_oid=entry["base_oid"],
            head=entry["head"],
            head_oid=entry["head_oid"],
            head_owner=entry["head_owner"],
            head_repository=entry["head_repository"],
            title=entry["title"],
            body=_read_text(Path(entry["body_source"]["path"]), "body source"),
            stored_title=title,
            stored_body=body,
        )
    except ReviewInputError as error:
        raise GraphiteTransportError(f"existing PR baseline drift: {error}") from error
    return {
        "number": stored["number"],
        "url": stored["url"],
        "title_sha256": _sha_text(title),
        "body_sha256": _sha_text(body),
        "is_draft": is_draft,
    }


def build_plan(request: dict[str, Any]) -> dict[str, Any]:
    _exact_keys(
        request,
        {"schema_version", "repository", "repository_root", "current_branch", "stack"},
        "request",
    )
    if request["schema_version"] != SCHEMA_VERSION:
        raise GraphiteTransportError(f"request schema_version must be {SCHEMA_VERSION}")
    if not isinstance(request["repository"], str):
        raise GraphiteTransportError("repository must be OWNER/REPO")
    root = Path(request["repository_root"])
    if not root.is_absolute() or not root.is_dir():
        raise GraphiteTransportError("repository_root must be an absolute directory")
    _establish_inert_git_policy(root)
    if not isinstance(request["current_branch"], str) or not request["current_branch"]:
        raise GraphiteTransportError("current_branch must be non-empty")
    if not isinstance(request["stack"], list) or not request["stack"]:
        raise GraphiteTransportError("stack must be a non-empty list")
    candidates = [_candidate(item, request["repository"]) for item in request["stack"]]
    if candidates[-1]["local_branch"] != request["current_branch"]:
        raise GraphiteTransportError("current branch must be the top stack entry")
    for index, entry in enumerate(candidates):
        local_oid = _run(
            ["git", "rev-parse", f"refs/heads/{entry['local_branch']}^{{commit}}"],
            cwd=root,
        ).stdout.strip()
        if local_oid != entry["head_oid"]:
            raise GraphiteTransportError("local stack head OID differs from request")
        base_oid = _run(
            ["git", "rev-parse", f"refs/heads/{entry['base']}^{{commit}}"],
            cwd=root,
        ).stdout.strip()
        if base_oid != entry["base_oid"]:
            raise GraphiteTransportError("local stack base OID differs from request")
        if index and entry["base"] != candidates[index - 1]["local_branch"]:
            raise GraphiteTransportError("stack entries are not a bottom-to-top chain")
    repository_binding = _graphite_repository_binding(
        root,
        candidates,
        request["repository"],
    )
    snapshot = _git_graphite_snapshot(root, request["current_branch"])
    mutation_inventory = _graphite_mutation_inventory(
        root,
        candidates,
        request["current_branch"],
    )
    mutation_inventory["repository_binding"] = repository_binding
    preimages = [_live_preimage(entry, request["repository"]) for entry in candidates]
    skipped_pre_push_hooks = _skipped_pre_push_hooks(root)
    unsigned = {
        "schema_version": SCHEMA_VERSION,
        "request": request,
        "candidates": candidates,
        "mutation_inventory": mutation_inventory,
        "snapshot": snapshot,
        "preimages": preimages,
        "skipped_pre_push_hooks": skipped_pre_push_hooks,
    }
    return {**unsigned, "content_sha256": _sha_bytes(_canonical(unsigned))}


def _load_plan(path: Path) -> dict[str, Any]:
    plan = _strict_json(path)
    if "skipped_pre_push_hooks" not in plan:
        raise GraphiteTransportError(
            "plan is missing skipped_pre_push_hooks; create a new plan"
        )
    _exact_keys(
        plan,
        {
            "schema_version",
            "request",
            "candidates",
            "mutation_inventory",
            "snapshot",
            "preimages",
            "skipped_pre_push_hooks",
            "content_sha256",
        },
        "plan",
    )
    supplied = plan["content_sha256"]
    if plan["schema_version"] != SCHEMA_VERSION:
        raise GraphiteTransportError(f"plan schema_version must be {SCHEMA_VERSION}")
    unsigned = dict(plan)
    del unsigned["content_sha256"]
    if not isinstance(supplied, str) or supplied != _sha_bytes(_canonical(unsigned)):
        raise GraphiteTransportError("plan content digest does not match")
    _validate_skipped_pre_push_hooks(plan["skipped_pre_push_hooks"])
    return plan


def _identity(
    entry: dict[str, Any], stored: dict[str, Any], repository: str
) -> ExpectedIdentity:
    number = stored.get("number")
    if type(number) is not int or number <= 0:
        raise GraphiteTransportError("transport PR has an invalid number")
    expected = ExpectedIdentity(
        repository=repository,
        pr_number=number,
        base=entry["base"],
        base_oid=entry["base_oid"],
        head=entry["head"],
        head_oid=entry["head_oid"],
        head_owner=entry["head_owner"],
        head_repository=entry["head_repository"],
    )
    if not identity_matches(stored, expected):
        raise GraphiteTransportError("transport PR identity or pushed OIDs differ")
    return expected


def _identity_arguments(expected: ExpectedIdentity) -> list[str]:
    return [
        "--repository",
        expected.repository,
        "--pr",
        str(expected.pr_number),
        "--base",
        expected.base,
        "--base-oid",
        expected.base_oid,
        "--head",
        expected.head,
        "--head-oid",
        expected.head_oid,
        "--head-owner",
        expected.head_owner,
        "--head-repository",
        expected.head_repository,
    ]


def _publisher_arguments(
    expected: ExpectedIdentity, entry: dict[str, Any]
) -> list[str]:
    review_mode, review_bundle, specialists = _review_profile(entry)
    arguments = [
        *_identity_arguments(expected),
        "--review-input",
        entry["review_input"],
        "--review-mode",
        review_mode,
        "--selected-specialists",
        _canonical(specialists).decode("utf-8"),
    ]
    if review_bundle is not None:
        arguments.extend(["--review-bundle", str(review_bundle)])
    return arguments


def _target_publication_candidate_sha256(
    *,
    entry: dict[str, Any],
    expected: ExpectedIdentity,
    source_raw: bytes,
    target_body: str,
    final_operation: str,
) -> str:
    review_mode, _review_bundle, specialists = _review_profile(entry)
    if final_operation == "mark-ready":
        body_source_kind = "stored-body"
        candidate_source = target_body.encode("utf-8")
    else:
        body_source_kind = (
            "template" if entry["body_source"]["mode"] == "template" else "body"
        )
        candidate_source = source_raw
    try:
        candidate = build_publication_candidate(
            operation=final_operation,
            repository=expected.repository,
            pr_number=expected.pr_number,
            base=expected.base,
            base_oid=expected.base_oid,
            head=expected.head,
            head_oid=expected.head_oid,
            head_owner=expected.head_owner,
            head_repository=expected.head_repository,
            title=entry["title"],
            body_source_kind=body_source_kind,
            body_source_raw=candidate_source,
            published_body=target_body,
            review_input_path=Path(entry["review_input"]),
            review_mode=review_mode,
            selected_specialists=specialists,
        )
    except PublicationError as error:
        raise GraphiteTransportError(
            f"cannot freeze publication convergence target: {error}"
        ) from error
    return candidate.content_sha256


def _publication_commands(
    expected: ExpectedIdentity,
    entry: dict[str, Any],
    *,
    transport_title_sha256: str,
    transport_body_sha256: str,
    target_body_sha256: str,
    is_draft: bool,
    target_is_draft: bool,
) -> list[list[str]]:
    common = _publisher_arguments(expected, entry)
    commands: list[list[str]] = []
    if (
        transport_title_sha256 != _sha_text(entry["title"])
        or transport_body_sha256 != target_body_sha256
    ):
        body_flag = (
            "--body-template"
            if entry["body_source"]["mode"] == "template"
            else "--body-file"
        )
        commands.append(
            [
                sys.executable,
                str(UPDATE),
                "text",
                *common,
                "--expected-title-sha256",
                transport_title_sha256,
                "--expected-body-sha256",
                transport_body_sha256,
                "--expected-state",
                "draft" if is_draft else "ready",
                "--text-scope",
                "title-body",
                "--title",
                entry["title"],
                body_flag,
                entry["body_source"]["path"],
            ]
        )
    if not target_is_draft and is_draft:
        commands.append(
            [
                sys.executable,
                str(UPDATE),
                "ready",
                *common,
                "--expected-title-sha256",
                _sha_text(entry["title"]),
                "--expected-body-sha256",
                target_body_sha256,
            ]
        )
    return commands


def _handoff_entry(
    entry: dict[str, Any],
    preimage: dict[str, Any] | None,
    stored: dict[str, Any],
    repository: str,
) -> dict[str, Any]:
    expected = _identity(entry, stored, repository)
    title = stored.get("title")
    body = stored.get("body")
    is_draft = stored.get("isDraft")
    if (
        not isinstance(title, str)
        or not isinstance(body, str)
        or type(is_draft) is not bool
    ):
        raise GraphiteTransportError("transport PR state is unreadable")
    if (
        suspected_secret_error(title) is not None
        or suspected_secret_error(body) is not None
    ):
        raise GraphiteTransportError("transport PR contains a suspected secret")
    if preimage is None and not is_draft:
        raise GraphiteTransportError("new Graphite PR was not created as a draft")
    if preimage is not None and preimage["is_draft"] is True and not is_draft:
        raise GraphiteTransportError("Graphite unexpectedly marked a draft PR ready")
    source_path = Path(entry["body_source"]["path"])
    source_raw, source = _read_source(source_path)
    target_body = (
        source.replace(PR_NUMBER_TOKEN, str(expected.pr_number))
        if entry["body_source"]["mode"] == "template"
        else source
    )
    target_is_draft = True if preimage is None else preimage["is_draft"]
    commands = _publication_commands(
        expected,
        entry,
        transport_title_sha256=_sha_text(title),
        transport_body_sha256=_sha_text(body),
        target_body_sha256=_sha_text(target_body),
        is_draft=is_draft,
        target_is_draft=target_is_draft,
    )
    if commands:
        final_operation = "mark-ready" if commands[-1][2] == "ready" else "update-text"
    else:
        final_operation = "update-text" if target_is_draft else "mark-ready"
    target_candidate_sha256 = _target_publication_candidate_sha256(
        entry=entry,
        expected=expected,
        source_raw=source_raw,
        target_body=target_body,
        final_operation=final_operation,
    )
    review_mode, review_bundle, specialists = _review_profile(entry)
    audit = [sys.executable, str(AUDIT), "audit", *_identity_arguments(expected)]
    return {
        "repository": repository,
        "pr": expected.pr_number,
        "url": expected.url,
        "base": expected.base,
        "base_oid": expected.base_oid,
        "head": expected.head,
        "head_oid": expected.head_oid,
        "is_draft": is_draft,
        "transport_title_sha256": _sha_text(title),
        "transport_body_sha256": _sha_text(body),
        "target_title": entry["title"],
        "target_body_source": dict(entry["body_source"]),
        "target_review_input": entry["review_input"],
        "target_title_sha256": _sha_text(entry["title"]),
        "target_body_sha256": _sha_text(target_body),
        "target_is_draft": target_is_draft,
        "target_review_input_sha256": entry["review_input_sha256"],
        "target_review_mode": review_mode,
        "target_publication_candidate_sha256": target_candidate_sha256,
        "target_review_bundle": str(review_bundle)
        if review_bundle is not None
        else None,
        "target_selected_specialists": specialists,
        "target_identity_epoch": {
            "repository": repository,
            "pr_number": expected.pr_number,
            "url": expected.url,
            "base": expected.base,
            "base_oid": expected.base_oid,
            "head": expected.head,
            "head_oid": expected.head_oid,
            "head_owner": expected.head_owner,
            "head_repository": expected.head_repository,
        },
        "publisher_commands": commands,
        "final_audit_command": audit,
    }


def execute(plan: dict[str, Any], output_path: Path) -> dict[str, Any]:
    if not isinstance(plan, dict) or "skipped_pre_push_hooks" not in plan:
        raise GraphiteTransportError(
            "plan is missing skipped_pre_push_hooks; create a new plan"
        )
    _validate_skipped_pre_push_hooks(plan["skipped_pre_push_hooks"])
    receipt_root = prepare_receipt_store()
    root = Path(plan["request"]["repository_root"])
    lock_entries = sorted(
        plan["candidates"],
        key=lambda entry: (
            entry["base"],
            entry["head"],
            entry["head_owner"],
            entry["head_repository"],
        ),
    )
    with ExitStack() as stack:
        for entry in lock_entries:
            stack.enter_context(
                creation_transaction_lock(
                    receipt_root,
                    repository=plan["request"]["repository"],
                    base=entry["base"],
                    head=entry["head"],
                    head_owner=entry["head_owner"],
                    head_repository=entry["head_repository"],
                )
            )
        rebuilt = build_plan(plan["request"])
        if rebuilt != plan:
            _require_skipped_pre_push_hooks_unchanged(
                plan["skipped_pre_push_hooks"],
                rebuilt["skipped_pre_push_hooks"],
            )
            raise GraphiteTransportError(
                "live state or candidate inputs drifted from plan"
            )
        command_error: str | None = None
        try:
            with _expected_submit_pre_push_hooks(plan["skipped_pre_push_hooks"]):
                _run(
                    [
                        "gt",
                        "submit",
                        "--no-stack",
                        "--draft",
                        "--no-edit",
                        "--no-ai",
                        "--no-interactive",
                    ],
                    cwd=root,
                    timeout=MUTATION_TIMEOUT_SECONDS,
                )
        except _PreSubmitHookCheckFailed:
            raise
        except GraphiteTransportError as error:
            command_error = str(error)
        handoffs: list[dict[str, Any]] = []
        failures: list[str] = []
        for index, entry in enumerate(plan["candidates"]):
            try:
                matches = _matching_prs(entry, plan["request"]["repository"])
                if len(matches) != 1:
                    raise GraphiteTransportError(
                        "transport did not yield exactly one open PR for the head/base"
                    )
                handoffs.append(
                    _handoff_entry(
                        entry,
                        plan["preimages"][index],
                        matches[0],
                        plan["request"]["repository"],
                    )
                )
            except GraphiteTransportError as error:
                failures.append(f"stack[{index}]: {error}")
    status = (
        "transport-complete-repair-required"
        if not failures
        else "transport-ambiguous-inspection-required"
    )
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "plan_sha256": plan["content_sha256"],
        "repository_root": str(root.resolve()),
        "transport_command_error": command_error,
        "pull_requests": handoffs,
        "failures": failures,
    }
    unsigned = dict(result)
    result["content_sha256"] = _sha_bytes(_canonical(unsigned))
    _write_private_json(output_path, result)
    if failures:
        raise GraphiteTransportError(
            "Graphite transport is ambiguous; inspect the private handoff output"
        )
    return result


def _load_handoff(path: Path) -> dict[str, Any]:
    handoff = _strict_json(path)
    _exact_keys(
        handoff,
        {
            "schema_version",
            "status",
            "plan_sha256",
            "repository_root",
            "transport_command_error",
            "pull_requests",
            "failures",
            "content_sha256",
        },
        "handoff",
    )
    supplied = handoff["content_sha256"]
    if handoff["schema_version"] != SCHEMA_VERSION:
        raise GraphiteTransportError(f"handoff schema_version must be {SCHEMA_VERSION}")
    unsigned = dict(handoff)
    del unsigned["content_sha256"]
    if not isinstance(supplied, str) or supplied != _sha_bytes(_canonical(unsigned)):
        raise GraphiteTransportError("handoff content digest does not match")
    if handoff["status"] != "transport-complete-repair-required":
        raise GraphiteTransportError(
            "only a complete transport handoff can be repaired"
        )
    if handoff["failures"] != [] or not isinstance(handoff["pull_requests"], list):
        raise GraphiteTransportError("transport handoff is incomplete")
    return handoff


def _checked_helper_command(command: Any, *, operation: str) -> list[str]:
    if (
        not isinstance(command, list)
        or not command
        or any(not isinstance(item, str) or not item for item in command)
    ):
        raise GraphiteTransportError("publisher handoff command is invalid")
    executable = Path(command[0]).resolve()
    if executable != Path(sys.executable).resolve():
        raise GraphiteTransportError("publisher handoff executable drifted")
    expected_script = UPDATE if operation == "publish" else AUDIT
    if len(command) < 3 or Path(command[1]).resolve() != expected_script.resolve():
        raise GraphiteTransportError("publisher handoff script drifted")
    allowed_operations = {"text", "ready"} if operation == "publish" else {"audit"}
    if command[2] not in allowed_operations:
        raise GraphiteTransportError("publisher handoff operation is invalid")
    return command


def _run_json_command(
    command: list[str], *, cwd: Path, operation: str
) -> dict[str, Any]:
    checked = _checked_helper_command(command, operation=operation)
    result = _run(checked, cwd=cwd, timeout=MUTATION_TIMEOUT_SECONDS)
    return _parse_strict_json(result.stdout, "publisher helper output")


def _repair_checkpoint_path(output_path: Path) -> Path:
    return output_path.with_name(f".{output_path.name}.checkpoint.json")


def _repair_checkpoint(
    output_path: Path, handoff: dict[str, Any]
) -> tuple[Path, dict[str, Any]]:
    path = _repair_checkpoint_path(output_path)
    if not path.exists():
        return path, {
            "schema_version": SCHEMA_VERSION,
            "handoff_sha256": handoff["content_sha256"],
            "completed": [],
        }
    checkpoint = _strict_json(path)
    _exact_keys(
        checkpoint,
        {"schema_version", "handoff_sha256", "completed"},
        "repair checkpoint",
    )
    if (
        checkpoint["schema_version"] != SCHEMA_VERSION
        or checkpoint["handoff_sha256"] != handoff["content_sha256"]
        or not isinstance(checkpoint["completed"], list)
    ):
        raise GraphiteTransportError("repair checkpoint does not match handoff")
    return path, checkpoint


def _audit_summary(audit: dict[str, Any]) -> dict[str, Any]:
    return {
        key: audit[key]
        for key in (
            "status",
            "receipt_id",
            "provenance",
            "sequence",
            "identity_epoch",
            "final",
            "review_input_sha256",
            "review",
        )
        if key in audit
    }


def _review_matches_target(audit: dict[str, Any], item: dict[str, Any]) -> bool:
    review = audit.get("review")
    if not isinstance(review, dict) or set(review) != {
        "mode",
        "publication_candidate_sha256",
        "observation",
    }:
        return False
    mode = item.get("target_review_mode")
    if (
        mode not in {"required", "not-required"}
        or review.get("mode") != mode
        or review.get("publication_candidate_sha256")
        != item.get("target_publication_candidate_sha256")
    ):
        return False
    observation = review.get("observation")
    return isinstance(observation, dict) if mode == "required" else observation is None


def _validate_handoff_target(item: dict[str, Any]) -> None:
    candidate_sha = item.get("target_publication_candidate_sha256")
    mode = item.get("target_review_mode")
    specialists = item.get("target_selected_specialists")
    bundle = item.get("target_review_bundle")
    if (
        not isinstance(candidate_sha, str)
        or len(candidate_sha) != 64
        or any(character not in "0123456789abcdef" for character in candidate_sha)
    ):
        raise GraphiteTransportError("handoff publication candidate digest is invalid")
    if (
        not isinstance(specialists, list)
        or not all(isinstance(value, str) and value for value in specialists)
        or specialists != sorted(set(specialists))
    ):
        raise GraphiteTransportError("handoff review specialists are invalid")
    if mode == "required":
        if not isinstance(bundle, str) or not Path(bundle).is_absolute():
            raise GraphiteTransportError("handoff required review bundle is invalid")
    elif mode == "not-required":
        if bundle is not None:
            raise GraphiteTransportError(
                "handoff not-required review bundle must be null"
            )
    else:
        raise GraphiteTransportError("handoff review mode is invalid")


def _audit_matches_target(audit: dict[str, Any], item: dict[str, Any]) -> bool:
    return (
        set(audit)
        == {
            "status",
            "receipt_id",
            "provenance",
            "sequence",
            "identity_epoch",
            "final",
            "review_input_sha256",
            "review",
        }
        and audit.get("status") == "verified"
        and isinstance(audit.get("receipt_id"), str)
        and bool(audit["receipt_id"])
        and audit.get("provenance") == "canonical"
        and type(audit.get("sequence")) is int
        and audit["sequence"] > 0
        and audit.get("identity_epoch") == item.get("target_identity_epoch")
        and audit.get("final")
        == {
            "is_draft": item.get("target_is_draft"),
            "title_sha256": item.get("target_title_sha256"),
            "body_sha256": item.get("target_body_sha256"),
        }
        and audit.get("review_input_sha256") == item.get("target_review_input_sha256")
        and _review_matches_target(audit, item)
    )


def _authorized_handoff(handoff: dict[str, Any], expected_sha256: str) -> dict[str, Any]:
    # Freeze exactly once before hashing; caller-owned nested objects may change.
    frozen = _parse_strict_json(_canonical(handoff).decode("utf-8"), "handoff")
    # The caller retains this value from execute's result, independently of the file.
    unsigned = {key: value for key, value in frozen.items() if key != "content_sha256"}
    actual = _sha_bytes(_canonical(unsigned))
    if (
        not isinstance(expected_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
        or frozen.get("content_sha256") != actual
        or expected_sha256 != actual
    ):
        raise GraphiteTransportError("handoff differs from retained authorization digest")
    return frozen


def _repair_commands(
    item: dict[str, Any],
) -> tuple[ExpectedIdentity, dict[str, Any], list[list[str]], list[str]]:
    _exact_keys(
        item,
        {
            "repository", "pr", "url", "base", "base_oid", "head", "head_oid",
            "is_draft", "transport_title_sha256", "transport_body_sha256",
            "target_title", "target_body_source", "target_review_input",
            "target_title_sha256", "target_body_sha256", "target_is_draft",
            "target_review_input_sha256", "target_review_mode",
            "target_publication_candidate_sha256", "target_review_bundle",
            "target_selected_specialists", "target_identity_epoch",
            "publisher_commands", "final_audit_command",
        },
        "handoff target",
    )
    _validate_handoff_target(item)
    epoch = item.get("target_identity_epoch")
    fields = {
        "repository", "pr_number", "base", "base_oid", "head", "head_oid",
        "head_owner", "head_repository",
    }
    if not isinstance(epoch, dict) or set(epoch) != fields | {"url"}:
        raise GraphiteTransportError("handoff identity is invalid")
    identity = {key: epoch[key] for key in fields}
    if any(
        not isinstance(value, str)
        for key, value in identity.items()
        if key != "pr_number"
    ):
        raise GraphiteTransportError("handoff identity is invalid")
    try:
        validate_identity_inputs(**identity)
    except PublicationError as error:
        raise GraphiteTransportError(f"handoff identity is invalid: {error}") from error
    expected = ExpectedIdentity(**identity)
    if (
        any(
            item.get(key) != epoch[key]
            for key in ("repository", "base", "base_oid", "head", "head_oid")
        )
        or type(item.get("pr")) is not int
        or item["pr"] != expected.pr_number
        or item.get("url") != expected.url
        or epoch["url"] != expected.url
    ):
        raise GraphiteTransportError("handoff identity drifted")
    for key in (
        "transport_title_sha256", "transport_body_sha256", "target_title_sha256",
        "target_body_sha256", "target_review_input_sha256",
    ):
        if (
            not isinstance(item.get(key), str)
            or re.fullmatch(r"[0-9a-f]{64}", item[key]) is None
        ):
            raise GraphiteTransportError("handoff payload digest is invalid")
    if (
        type(item.get("is_draft")) is not bool
        or type(item.get("target_is_draft")) is not bool
        or (not item["is_draft"] and item["target_is_draft"])
    ):
        raise GraphiteTransportError("handoff readiness is invalid")
    title = item.get("target_title")
    source = item.get("target_body_source")
    review_input = item.get("target_review_input")
    if not isinstance(title, str) or _sha_text(title) != item["target_title_sha256"]:
        raise GraphiteTransportError("handoff title drifted")
    if (
        not isinstance(source, dict)
        or set(source) != {"mode", "path"}
        or not isinstance(source["mode"], str)
        or source["mode"] not in {"template", "file"}
        or not isinstance(source["path"], str)
        or not Path(source["path"]).is_absolute()
        or not isinstance(review_input, str)
        or not Path(review_input).is_absolute()
    ):
        raise GraphiteTransportError("handoff source paths are invalid")
    entry = {
        "title": title,
        "body_source": source,
        "review_input": review_input,
        "review_mode": item["target_review_mode"],
        "review_bundle": item["target_review_bundle"],
        "selected_specialists": item["target_selected_specialists"],
    }
    commands = _publication_commands(
        expected,
        entry,
        transport_title_sha256=item["transport_title_sha256"],
        transport_body_sha256=item["transport_body_sha256"],
        target_body_sha256=item["target_body_sha256"],
        is_draft=item["is_draft"],
        target_is_draft=item["target_is_draft"],
    )
    audit = [sys.executable, str(AUDIT), "audit", *_identity_arguments(expected)]
    # Compare complete argv, including inventory/order. Argparse aliases, duplicate
    # options, --option=value overrides, and extra targets cannot enter execution.
    if (
        item.get("publisher_commands") != commands
        or item.get("final_audit_command") != audit
    ):
        raise GraphiteTransportError("handoff commands differ from canonical target")
    return expected, entry, commands, audit


def _validate_repair_payload(
    item: dict[str, Any],
    expected: ExpectedIdentity,
    entry: dict[str, Any],
    commands: list[list[str]],
) -> None:
    source_raw, source = _read_source(Path(entry["body_source"]["path"]))
    body = (
        source.replace(PR_NUMBER_TOKEN, str(expected.pr_number))
        if entry["body_source"]["mode"] == "template"
        else source
    )
    if _sha_text(body) != item["target_body_sha256"]:
        raise GraphiteTransportError("handoff body source drifted")
    try:
        review = load_review_input(Path(entry["review_input"]))
    except (ReviewInputError, OSError) as error:
        raise GraphiteTransportError(f"handoff review input is invalid: {error}") from error
    if review.content_sha256 != item["target_review_input_sha256"]:
        raise GraphiteTransportError("handoff review input drifted")
    final_operation = "mark-ready" if commands[-1][2] == "ready" else "update-text"
    candidate_sha256 = _target_publication_candidate_sha256(
        entry=entry,
        expected=expected,
        source_raw=source_raw,
        target_body=body,
        final_operation=final_operation,
    )
    if candidate_sha256 != item["target_publication_candidate_sha256"]:
        raise GraphiteTransportError("handoff publication candidate drifted")


@contextmanager
def _repair_payload_snapshot(
    item: dict[str, Any],
    expected: ExpectedIdentity,
    entry: dict[str, Any],
    commands: list[list[str]],
) -> Iterator[list[list[str]]]:
    # Helpers must consume the bytes validated here, not reopen mutable inputs.
    # Candidate identity binds bytes, not these private temporary file paths.
    with tempfile.TemporaryDirectory(prefix="mergecraft-repair-") as directory:
        root = Path(directory)
        body_path = root / "body.md"
        review_path = root / "review-input.json"
        try:
            body_raw, _ = _read_source(Path(entry["body_source"]["path"]))
            review_raw = Path(entry["review_input"]).read_bytes()
            body_path.write_bytes(body_raw)
            review_path.write_bytes(review_raw)
            body_path.chmod(0o400)
            review_path.chmod(0o400)
        except OSError as error:
            raise GraphiteTransportError(f"cannot snapshot repair inputs: {error}") from error
        frozen_entry = {
            **entry,
            "body_source": {**entry["body_source"], "path": str(body_path)},
            "review_input": str(review_path),
        }
        _validate_repair_payload(item, expected, frozen_entry, commands)
        yield _publication_commands(
            expected,
            frozen_entry,
            transport_title_sha256=item["transport_title_sha256"],
            transport_body_sha256=item["transport_body_sha256"],
            target_body_sha256=item["target_body_sha256"],
            is_draft=item["is_draft"],
            target_is_draft=item["target_is_draft"],
        )


def repair(
    handoff: dict[str, Any],
    output_path: Path,
    *,
    expected_handoff_sha256: str,
) -> dict[str, Any]:
    handoff = _authorized_handoff(handoff, expected_handoff_sha256)
    if not isinstance(handoff.get("pull_requests"), list) or not handoff["pull_requests"]:
        raise GraphiteTransportError("handoff PR inventory is invalid")
    # Preflight every member before even a read-only helper is launched.
    prepared = []
    identities = set()
    for item in handoff.get("pull_requests", []):
        if not isinstance(item, dict):
            raise GraphiteTransportError("handoff PR entry is invalid")
        expected, entry, commands, audit = _repair_commands(item)
        key = (expected.repository, expected.pr_number)
        if key in identities:
            raise GraphiteTransportError("handoff contains a duplicate target")
        identities.add(key)
        prepared.append((item, expected, entry, commands, audit))
    root = Path(handoff["repository_root"])
    if not root.is_absolute() or not root.is_dir():
        raise GraphiteTransportError("handoff repository root is unavailable")
    checkpoint_path, checkpoint = _repair_checkpoint(output_path, handoff)
    completed = {
        item.get("pr"): item
        for item in checkpoint["completed"]
        if isinstance(item, dict) and type(item.get("pr")) is int
    }
    if len(completed) != len(checkpoint["completed"]):
        raise GraphiteTransportError("repair checkpoint PR inventory is invalid")
    repaired: list[dict[str, Any]] = []
    for item, expected, entry, checked_commands, audit_command in prepared:
        try:
            current_audit = _run_json_command(
                audit_command, cwd=root, operation="audit"
            )
        except GraphiteTransportError:
            current_audit = {"status": "unavailable"}
        prior = completed.get(item.get("pr"))
        if prior is not None:
            if (
                not _audit_matches_target(current_audit, item)
                or _audit_summary(current_audit) != prior.get("audit")
                or prior.get("target_title_sha256") != item.get("target_title_sha256")
                or prior.get("target_body_sha256") != item.get("target_body_sha256")
                or prior.get("target_review_mode") != item.get("target_review_mode")
                or prior.get("target_publication_candidate_sha256")
                != item.get("target_publication_candidate_sha256")
                or prior.get("target_review_bundle") != item.get("target_review_bundle")
                or prior.get("target_selected_specialists")
                != item.get("target_selected_specialists")
            ):
                raise GraphiteTransportError(
                    "checkpointed PR no longer has its exact verified target"
                )
            repaired.append(prior)
            continue
        command_results: list[dict[str, Any]] = []
        if _audit_matches_target(current_audit, item):
            audit = current_audit
        elif checked_commands:
            with _repair_payload_snapshot(
                item, expected, entry, checked_commands
            ) as frozen_commands:
                command_results = [
                    _run_json_command(command, cwd=root, operation="publish")
                    for command in frozen_commands
                ]
            audit = _run_json_command(audit_command, cwd=root, operation="audit")
        else:
            audit = current_audit
        if not _audit_matches_target(audit, item):
            raise GraphiteTransportError(
                "publisher audit did not verify the exact handoff target"
            )
        record = {
            "repository": item.get("repository"),
            "pr": item.get("pr"),
            "url": item.get("url"),
            "target_title_sha256": item.get("target_title_sha256"),
            "target_body_sha256": item.get("target_body_sha256"),
            "target_is_draft": item.get("target_is_draft"),
            "target_review_input_sha256": item.get("target_review_input_sha256"),
            "target_review_mode": item.get("target_review_mode"),
            "target_publication_candidate_sha256": item.get(
                "target_publication_candidate_sha256"
            ),
            "target_review_bundle": item.get("target_review_bundle"),
            "target_selected_specialists": item.get("target_selected_specialists"),
            "target_identity_epoch": item.get("target_identity_epoch"),
            "publisher_result_sha256": [
                _sha_bytes(_canonical(result)) for result in command_results
            ],
            "audit": _audit_summary(audit),
        }
        repaired.append(record)
        checkpoint["completed"].append(record)
        _write_private_json(checkpoint_path, checkpoint)
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": "canonical-repair-complete",
        "handoff_sha256": handoff["content_sha256"],
        "pull_requests": repaired,
    }
    unsigned = dict(result)
    result["content_sha256"] = _sha_bytes(_canonical(unsigned))
    _write_private_json(output_path, result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)
    plan_parser = subparsers.add_parser("plan")
    plan_parser.add_argument("--request", required=True, type=Path)
    plan_parser.add_argument("--output", required=True, type=Path)
    execute_parser = subparsers.add_parser("execute")
    execute_parser.add_argument("--plan", required=True, type=Path)
    execute_parser.add_argument("--output", required=True, type=Path)
    repair_parser = subparsers.add_parser("repair")
    repair_parser.add_argument("--handoff", required=True, type=Path)
    repair_parser.add_argument("--output", required=True, type=Path)
    repair_parser.add_argument(
        "--expected-handoff-sha256", required=True,
        help="digest retained from execute output, independently of the handoff file",
    )
    args = parser.parse_args()
    # Emit the skipped-hooks notice once per run immediately after the first
    # passing Git policy check. `repair` runs no Git or Graphite command.
    try:
        if args.operation == "plan":
            with _report_skipped_hooks_once():
                request = _strict_json(args.request)
                plan = build_plan(request)
                _write_private_json(args.output, plan)
            result = {
                "status": "ready",
                "plan_sha256": plan["content_sha256"],
                "output": str(args.output),
            }
        elif args.operation == "execute":
            with _report_skipped_hooks_once():
                plan = _load_plan(args.plan)
                result = execute(plan, args.output)
        else:
            result = repair(
                _load_handoff(args.handoff), args.output,
                expected_handoff_sha256=args.expected_handoff_sha256,
            )
    except GraphiteTransportError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
