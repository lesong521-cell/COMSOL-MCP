"""Remote Linux HPC / SSH / Slurm and local COMSOL batch execution runners."""

from __future__ import annotations

import base64
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from comsol_mcp.checksum import file_sha256 as local_file_sha256
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.java_codegen import BATCH_OK_SENTINEL
from comsol_mcp.mph_inspector import _MAX_XML_BYTES, inspect_mph_xml_payload

_SSH_TARGET_RE = re.compile(r"^[A-Za-z0-9._@:+\-\[\]]+$")
_SLURM_VAL_RE = re.compile(r"^[A-Za-z0-9_.:/@=,\-+]+$")
_SLURM_EXTRA_RE = re.compile(r"^-[A-Za-z0-9\-_=.:/,]+$")
_SSH_OPT_RE = re.compile(r"^[A-Za-z0-9_.:/@=,\-+~]+$")
_SHELL_META_CHARS = set(";|&$`<>(){}[]!*?~\\'\"\n\r\t\x00")
_BATCH_PREFS_TEXT = (
    "security.external.enable=off\n"
    "security.external.filepermission=all\n"
    "security.external.propertypermission=all\n"
    "security.external.runtimepermission=all\n"
)


def validate_ssh_target(target: str) -> str:
    """Validate an SSH destination (user@host or alias) against option/shell injection."""
    cleaned = (target or "").strip()
    if not cleaned:
        raise ValueError("SSH target must not be empty.")
    if cleaned.startswith("-"):
        raise ValueError(f"Invalid SSH target {target!r}: must not start with '-'.")
    if any(ch in _SHELL_META_CHARS or ch.isspace() for ch in cleaned):
        raise ValueError(f"Invalid SSH target {target!r}: disallowed whitespace or metacharacters.")
    if not _SSH_TARGET_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid SSH target {target!r}.")
    return cleaned


def validate_remote_path(path: str, remote_workdir: str | None = None) -> str:
    """Validate a POSIX remote path and enforce remote_workdir confinement when configured."""
    raw = (path or "").strip()
    if not raw:
        raise ValueError("Remote path must not be empty.")
    if any(ch in "\x00\n\r" for ch in raw):
        raise ValueError("Remote path contains disallowed control characters.")
    if PurePosixPath(raw).parts and ".." in PurePosixPath(raw).parts:
        raise ValueError(f"Remote path {path!r} must not contain '..' traversal.")
    if remote_workdir:
        base = posixpath.normpath(remote_workdir.strip())
        candidate = raw if raw.startswith("/") else posixpath.join(base, raw)
        norm = posixpath.normpath(candidate)
        if norm != base and not norm.startswith(base.rstrip("/") + "/"):
            raise PermissionError(
                f"Remote path {path!r} escapes configured remote_workdir {remote_workdir!r}."
            )
        return norm
    return posixpath.normpath(raw)


def validate_slurm_option(name: str, value: str) -> str:
    """Validate a Slurm directive value (partition, account, time, mem)."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"Slurm {name} must not be empty.")
    if any(ch in _SHELL_META_CHARS or ch.isspace() for ch in cleaned):
        raise ValueError(f"Invalid Slurm {name} {value!r}: disallowed characters.")
    if not _SLURM_VAL_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid Slurm {name} {value!r}.")
    return cleaned


def validate_slurm_extra_arg(arg: str) -> str:
    """Validate an extra Slurm CLI flag (e.g. --qos=normal)."""
    cleaned = (arg or "").strip()
    if not _SLURM_EXTRA_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid Slurm extra arg {arg!r}.")
    return cleaned


def validate_ssh_option(opt: str) -> str:
    """Validate a single `ssh -o` Key=Value option."""
    cleaned = (opt or "").strip()
    if not _SSH_OPT_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid SSH option {opt!r}.")
    return cleaned


def discover_local_comsol_binaries(
    configured_bin: Path | None = None,
    version: str | None = None,
) -> dict[str, Path | None]:
    """Locate local COMSOL compile/batch/server/java executables without starting a JVM."""
    exe_suffix = ".exe" if os.name == "nt" else ""
    compile_name = f"comsolcompile{exe_suffix}"
    batch_name = f"comsolbatch{exe_suffix}"
    server_name = f"comsolmphserver{exe_suffix}"
    java_name = f"java{exe_suffix}"

    search_dirs: list[Path] = []
    root_dir: Path | None = None

    if configured_bin is not None:
        cfg = configured_bin.expanduser()
        if cfg.is_dir():
            search_dirs.append(cfg)
        else:
            search_dirs.append(cfg.parent)

    try:
        import mph  # type: ignore[import-untyped]

        backend = mph.discovery.backend(version) if version is not None else mph.discovery.backend()
        root_dir = Path(backend["root"])
        arch_dir = "win64" if os.name == "nt" else "glnxa64"
        search_dirs.append(root_dir / "bin" / arch_dir)
    except Exception:
        pass

    for cmd in ("comsolbatch", "comsol"):
        found = shutil.which(cmd)
        if found:
            search_dirs.append(Path(found).resolve().parent)

    if os.name == "nt":
        for drive in ("C:", "D:"):
            for ver_dir in ("COMSOL64", "COMSOL63", "COMSOL62", "COMSOL61"):
                cand = Path(f"{drive}/Program Files/COMSOL/{ver_dir}/Multiphysics/bin/win64")
                cand2 = Path(f"{drive}/COMSOL/{ver_dir}/Multiphysics/bin/win64")
                search_dirs.extend([cand2, cand])
    else:
        for cand in sorted(Path("/usr/local").glob("comsol*/multiphysics/bin/glnxa64"), reverse=True):
            search_dirs.append(cand)

    def _find(name: str) -> Path | None:
        for directory in search_dirs:
            candidate = directory / name
            if candidate.is_file():
                return candidate
        return None

    comsol_cli = _find(f"comsol{exe_suffix}")
    compile_bin = _find(compile_name)
    batch_bin = _find(batch_name)
    server_bin = _find(server_name)
    if os.name != "nt" and comsol_cli is not None:
        compile_bin = compile_bin or comsol_cli
        batch_bin = batch_bin or comsol_cli
        server_bin = server_bin or comsol_cli

    ref_bin = batch_bin or compile_bin or server_bin or comsol_cli
    if root_dir is None and ref_bin is not None:
        # .../Multiphysics/bin/<arch>/comsolbatch -> up 3 levels is Multiphysics root
        maybe_root = ref_bin.parent.parent.parent
        if (maybe_root / "apiplugins").is_dir():
            root_dir = maybe_root

    java_bin: Path | None = None
    if root_dir is not None:
        arch_dir = "win64" if os.name == "nt" else "glnxa64"
        jre_java = root_dir / "java" / arch_dir / "jre" / "bin" / java_name
        if jre_java.is_file():
            java_bin = jre_java
    if java_bin is None:
        which_java = shutil.which("java")
        if which_java:
            java_bin = Path(which_java).resolve()

    return {
        "root": root_dir,
        "comsol": comsol_cli,
        "comsolcompile": compile_bin,
        "comsolbatch": batch_bin,
        "comsolmphserver": server_bin,
        "java": java_bin,
    }


@dataclass(slots=True)
class BatchJobOutcome:
    """Result returned by a BatchRunner Java job execution."""

    ok: bool
    manifest: dict[str, Any] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    batch_log_tail: str = ""
    elapsed_sec: float = 0.0
    job_dir: str = ""
    slurm_job_id: str | None = None
    slurm_state: str | None = None
    slurm_exit_code: str | None = None
    slurm_elapsed: str | None = None
    downloaded_files: dict[str, Path] = field(default_factory=dict)


class BatchRunner(Protocol):
    """Execution contract shared by LocalBatchRunner, SshBatchRunner, and SlurmSshBatchRunner."""

    is_remote: bool

    def probe(self) -> dict[str, Any]: ...

    def execute_java_job(
        self,
        *,
        class_name: str,
        java_source: str,
        job_dir: Path,
        remote_job_dir: str | None = None,
        extra_downloads: list[tuple[str, Path]] | None = None,
        timeout_sec: float | None = None,
    ) -> BatchJobOutcome: ...

    def inspect_remote_mph(self, remote_path: str) -> dict[str, Any]: ...

    def file_sha256(self, path: str) -> str: ...

    def path_exists(self, path: str) -> bool: ...

    def copy_model_file(self, src: str, dst: str) -> None: ...

    def upload_file(self, local_path: Path, remote_path: str) -> str: ...

    def download_file(self, remote_path: str, local_path: Path) -> Path: ...

    def remove_job_dir(self, job_dir: str) -> None: ...


def _tail_text(path: Path, max_chars: int = 4000) -> str:
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    return text[-max_chars:]


def _read_manifest_outcome(
    *,
    manifest_path: Path,
    batch_log_path: Path,
    stdout: str,
    stderr: str,
    elapsed: float,
    job_dir: str,
    downloaded: dict[str, Path],
    slurm_job_id: str | None = None,
    slurm_state: str | None = None,
    slurm_exit_code: str | None = None,
    slurm_elapsed: str | None = None,
) -> BatchJobOutcome:
    log_tail = _tail_text(batch_log_path)
    if not manifest_path.is_file():
        return BatchJobOutcome(
            ok=False,
            manifest={
                "ok": False,
                "error": "COMSOL job did not produce manifest.json (check batch_log_tail / stderr).",
            },
            stdout=stdout,
            stderr=stderr,
            batch_log_tail=log_tail,
            elapsed_sec=elapsed,
            job_dir=job_dir,
            slurm_job_id=slurm_job_id,
            slurm_state=slurm_state,
            slurm_exit_code=slurm_exit_code,
            slurm_elapsed=slurm_elapsed,
            downloaded_files=downloaded,
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        return BatchJobOutcome(
            ok=False,
            manifest={"ok": False, "error": f"Invalid manifest.json: {exc}"},
            stdout=stdout,
            stderr=stderr,
            batch_log_tail=log_tail,
            elapsed_sec=elapsed,
            job_dir=job_dir,
            slurm_job_id=slurm_job_id,
            slurm_state=slurm_state,
            slurm_exit_code=slurm_exit_code,
            slurm_elapsed=slurm_elapsed,
            downloaded_files=downloaded,
        )
    ok = bool(manifest.get("ok")) and manifest.get("sentinel") == BATCH_OK_SENTINEL
    return BatchJobOutcome(
        ok=ok,
        manifest=manifest,
        stdout=stdout,
        stderr=stderr,
        batch_log_tail=log_tail,
        elapsed_sec=elapsed,
        job_dir=job_dir,
        slurm_job_id=slurm_job_id,
        slurm_state=slurm_state,
        slurm_exit_code=slurm_exit_code,
        slurm_elapsed=slurm_elapsed,
        downloaded_files=downloaded,
    )


class LocalBatchRunner:
    """Runs COMSOL Java batch or client-server jobs on the local workstation."""

    is_remote = False

    def __init__(self, config: ComsolMcpConfig) -> None:
        self.config = config

    def _bins(self) -> dict[str, Path | None]:
        return discover_local_comsol_binaries(
            configured_bin=self.config.local_comsol_bin,
            version=self.config.comsol_version,
        )

    def probe(self) -> dict[str, Any]:
        bins = self._bins()
        compile_bin = bins.get("comsolcompile")
        batch_bin = bins.get("comsolbatch")
        java_bin = bins.get("java")
        root = bins.get("root")
        ok = bool(compile_bin and (batch_bin if self.config.java_exec_mode == "batch" else java_bin))
        version_str = None
        probe_bin = batch_bin or compile_bin
        if probe_bin is not None:
            try:
                proc = subprocess.run(
                    [str(probe_bin), "--version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    shell=False,
                )
                version_str = (proc.stdout or proc.stderr).strip() or None
            except Exception:
                version_str = None
        return {
            "ok": ok,
            "transport": "local",
            "java_exec_mode": self.config.java_exec_mode,
            "comsol_root": str(root) if root else None,
            "comsolcompile": str(compile_bin) if compile_bin else None,
            "comsolbatch": str(batch_bin) if batch_bin else None,
            "java": str(java_bin) if java_bin else None,
            "reported_version": version_str,
        }

    def execute_java_job(
        self,
        *,
        class_name: str,
        java_source: str,
        job_dir: Path,
        remote_job_dir: str | None = None,
        extra_downloads: list[tuple[str, Path]] | None = None,
        timeout_sec: float | None = None,
    ) -> BatchJobOutcome:
        del remote_job_dir, extra_downloads
        t0 = time.monotonic()
        bins = self._bins()
        compile_bin = bins.get("comsolcompile")
        batch_bin = bins.get("comsolbatch")
        java_bin = bins.get("java")
        root = bins.get("root")

        if compile_bin is None:
            return BatchJobOutcome(
                ok=False,
                manifest={"ok": False, "error": "Local comsolcompile binary not found."},
                job_dir=str(job_dir),
            )
        if self.config.java_exec_mode == "batch" and batch_bin is None:
            return BatchJobOutcome(
                ok=False,
                manifest={"ok": False, "error": "Local comsolbatch binary not found."},
                job_dir=str(job_dir),
            )
        if self.config.java_exec_mode == "client-server" and (java_bin is None or root is None):
            return BatchJobOutcome(
                ok=False,
                manifest={"ok": False, "error": "Local Java / COMSOL apiplugins not found for client-server mode."},
                job_dir=str(job_dir),
            )

        job_dir.mkdir(parents=True, exist_ok=True)
        java_path = job_dir / f"{class_name}.java"
        class_path = job_dir / f"{class_name}.class"
        manifest_path = job_dir / "manifest.json"
        batch_log_path = job_dir / "batch.log"
        prefs_dir = job_dir / "prefs"
        prefs_dir.mkdir(parents=True, exist_ok=True)
        (prefs_dir / "comsol.prefs").write_text(_BATCH_PREFS_TEXT, encoding="utf-8")
        java_path.write_text(java_source, encoding="utf-8")

        compile_cmd = [str(compile_bin)]
        if os.name != "nt" and compile_bin.name == "comsol":
            compile_cmd.append("compile")
        compile_cmd.append(str(java_path))

        timeout = timeout_sec or float(self.config.slurm_timeout or 3600)
        comp = subprocess.run(
            compile_cmd,
            cwd=str(job_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=min(timeout, 300.0),
            shell=False,
        )
        if comp.returncode != 0 or not class_path.is_file():
            return BatchJobOutcome(
                ok=False,
                manifest={
                    "ok": False,
                    "error": f"comsolcompile failed (rc={comp.returncode}): {(comp.stderr or comp.stdout).strip()}",
                },
                stdout=comp.stdout,
                stderr=comp.stderr,
                elapsed_sec=time.monotonic() - t0,
                job_dir=str(job_dir),
            )

        cores = self.config.cores or 4
        env = os.environ.copy()
        if self.config.java_exec_mode == "client-server":
            assert java_bin is not None and root is not None
            cp = f"{root / 'apiplugins' / '*'}{os.pathsep}{job_dir}"
            env["COMSOL_HOST"] = self.config.comsol_host
            if self.config.comsol_port is not None:
                env["COMSOL_PORT"] = str(self.config.comsol_port)
            if self.config.comsol_portfile is not None:
                env["COMSOL_PORTFILE"] = str(self.config.comsol_portfile)
            if self.config.comsol_user:
                env["COMSOL_USER"] = self.config.comsol_user
            if self.config.comsol_password:
                env["COMSOL_PASSWORD"] = self.config.comsol_password
            run_cmd = [str(java_bin)]
            if self.config.local_comsol_prefsdir:
                run_cmd.append(f"-Dcs.prefsdir={self.config.local_comsol_prefsdir}")
            run_cmd.extend(["-cp", cp, class_name])
        else:
            assert batch_bin is not None
            run_cmd = [str(batch_bin)]
            if os.name != "nt" and batch_bin.name == "comsol":
                run_cmd.append("batch")
            run_cmd.extend(
                [
                    "-np",
                    str(cores),
                    "-nosave",
                    "-prefsdir",
                    str(prefs_dir),
                    "-inputfile",
                    str(class_path),
                    "-batchlog",
                    str(batch_log_path),
                ]
            )

        proc = subprocess.run(
            run_cmd,
            cwd=str(job_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
        return _read_manifest_outcome(
            manifest_path=manifest_path,
            batch_log_path=batch_log_path,
            stdout=comp.stdout + proc.stdout,
            stderr=comp.stderr + proc.stderr,
            elapsed=time.monotonic() - t0,
            job_dir=str(job_dir),
            downloaded={},
        )

    def inspect_remote_mph(self, remote_path: str) -> dict[str, Any]:
        raise RuntimeError("LocalBatchRunner does not inspect remote paths.")

    def file_sha256(self, path: str) -> str:
        return local_file_sha256(Path(path))

    def path_exists(self, path: str) -> bool:
        return Path(path).is_file()

    def copy_model_file(self, src: str, dst: str) -> None:
        dst_p = Path(dst)
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst_p)

    def upload_file(self, local_path: Path, remote_path: str) -> str:
        dst_p = Path(remote_path)
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        if local_path.resolve() != dst_p.resolve():
            shutil.copy2(local_path, dst_p)
        return str(dst_p)

    def download_file(self, remote_path: str, local_path: Path) -> Path:
        src_p = Path(remote_path)
        if not src_p.is_file():
            raise FileNotFoundError(f"Model file does not exist: {remote_path}")
        local_path.parent.mkdir(parents=True, exist_ok=True)
        if src_p.resolve() != local_path.resolve():
            shutil.copy2(src_p, local_path)
        return local_path

    def remove_job_dir(self, job_dir: str) -> None:
        p = Path(job_dir)
        if p.is_dir() and p.name.startswith(("geom_", "save_", "solve_", "eval_", "integ_", "post_")):
            shutil.rmtree(p, ignore_errors=True)


def _render_comsol_root_lookup() -> list[str]:
    """Emit shell lines resolving COMSOL_ROOT from COMSOL_BIN via apiplugins walk-up."""
    return [
        "COMSOL_BIN_REAL=\"$COMSOL_BIN\"",
        "if [ -n \"$COMSOL_BIN\" ]; then",
        "  COMSOL_BIN_CMD=$(command -v \"$COMSOL_BIN\" 2>/dev/null || echo \"$COMSOL_BIN\")",
        "  COMSOL_BIN_REAL=\"$COMSOL_BIN_CMD\"",
        "  if command -v readlink >/dev/null 2>&1; then",
        "    RESOLVED_BIN=$(readlink -f \"$COMSOL_BIN_CMD\" 2>/dev/null || true)",
        "    if [ -n \"$RESOLVED_BIN\" ]; then COMSOL_BIN_REAL=\"$RESOLVED_BIN\"; fi",
        "  fi",
        "fi",
        "COMSOL_ROOT=\"\"",
        "if [ -n \"$COMSOL_BIN_REAL\" ]; then",
        "  _dir=$(dirname \"$COMSOL_BIN_REAL\")",
        "  for _up in 1 2 3 4; do",
        "    _dir=$(dirname \"$_dir\")",
        "    if [ -d \"$_dir/apiplugins\" ]; then COMSOL_ROOT=\"$_dir\"; break; fi",
        "  done",
        "  if [ -z \"$COMSOL_ROOT\" ]; then",
        "    COMSOL_ROOT=$(dirname \"$(dirname \"$(dirname \"$COMSOL_BIN_REAL\")\")\")",
        "  fi",
        "fi",
    ]


class SshBatchRunner:
    """Runs COMSOL Java batch or client-server jobs on a remote Linux host via SSH/SCP."""

    is_remote = True

    def __init__(self, config: ComsolMcpConfig) -> None:
        self.config = config
        if not config.ssh_target:
            raise ValueError("ssh_target is required for SSH batch transport.")
        self.ssh_target = validate_ssh_target(config.ssh_target)
        self.ssh_bin = shutil.which("ssh") or "ssh"
        self.scp_bin = shutil.which("scp") or "scp"

    def _base_ssh_args(self, *, is_scp: bool = False) -> list[str]:
        args: list[str] = [self.scp_bin if is_scp else self.ssh_bin]
        if self.config.ssh_port is not None:
            args.extend(["-P" if is_scp else "-p", str(self.config.ssh_port)])
        if self.config.ssh_identity:
            args.extend(["-i", str(self.config.ssh_identity)])
        args.extend(["-o", "BatchMode=yes"])
        has_host_key_opt = any("StrictHostKeyChecking" in opt for opt in self.config.ssh_options)
        if not has_host_key_opt:
            args.extend(["-o", "StrictHostKeyChecking=accept-new"])
        if self.config.ssh_multiplex and os.name != "nt":
            has_cm = any("ControlMaster" in opt for opt in self.config.ssh_options)
            if not has_cm:
                args.extend(
                    [
                        "-o",
                        "ControlMaster=auto",
                        "-o",
                        "ControlPersist=300",
                        "-o",
                        "ControlPath=/tmp/cmcp-%C",
                    ]
                )
        for opt in self.config.ssh_options:
            args.extend(["-o", validate_ssh_option(opt)])
        return args

    def _run_ssh(self, remote_script: str, *, timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
        cmd = [*self._base_ssh_args(is_scp=False), self.ssh_target, "bash", "-s"]
        return subprocess.run(
            cmd,
            input=remote_script,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )

    def _scp_upload(self, local_path: Path, remote_path: str, *, timeout: float = 120.0) -> None:
        cmd = [
            *self._base_ssh_args(is_scp=True),
            str(local_path),
            f"{self.ssh_target}:{remote_path}",
        ]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"scp upload failed: {(res.stderr or res.stdout).strip()}")

    def _scp_download(self, remote_path: str, local_path: Path, *, timeout: float = 120.0) -> bool:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            *self._base_ssh_args(is_scp=True),
            f"{self.ssh_target}:{remote_path}",
            str(local_path),
        ]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
        return res.returncode == 0 and local_path.is_file()

    def _scp_download_many(self, items: list[tuple[str, Path]], rdir: str) -> dict[str, Path]:
        if not items:
            return {}
        resolved: list[tuple[str, str, Path]] = [
            (rname, rname if rname.startswith("/") else f"{rdir}/{rname}", lpath)
            for rname, lpath in items
        ]
        if len(resolved) == 1:
            downloaded: dict[str, Path] = {}
            for rname, r_src, lpath in resolved:
                if self._scp_download(r_src, lpath):
                    downloaded[rname] = lpath
            return downloaded

        parents = {lpath.parent for _, _, lpath in resolved}
        names_match = all(PurePosixPath(r_src).name == lpath.name for _, r_src, lpath in resolved)
        if len(parents) == 1 and names_match:
            dest_dir = next(iter(parents))
            dest_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                *self._base_ssh_args(is_scp=True),
                *[f"{self.ssh_target}:{r_src}" for _, r_src, _ in resolved],
                str(dest_dir),
            ]
            subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180.0,
                shell=False,
            )

        downloaded = {}
        for rname, r_src, lpath in resolved:
            if lpath.is_file() or self._scp_download(r_src, lpath):
                downloaded[rname] = lpath
        return downloaded

    def _remote_prelude(self) -> str:
        lines = ["set -e"]
        if self.config.remote_setup_cmd:
            lines.append(self.config.remote_setup_cmd)
        if self.config.remote_comsol_bin:
            qbin = shlex.quote(self.config.remote_comsol_bin)
            lines.append(f"COMSOL_BIN={qbin}")
        else:
            lines.extend(
                [
                    "COMSOL_BIN=$(command -v comsol || true)",
                    "if [ -z \"$COMSOL_BIN\" ]; then",
                    "  for cand in /usr/local/comsol*/multiphysics/bin/glnxa64/comsol /usr/local/comsol*/multiphysics/bin/comsol; do",
                    "    if [ -x \"$cand\" ]; then COMSOL_BIN=\"$cand\"; break; fi",
                    "  done",
                    "fi",
                ]
            )
        lines.extend(_render_comsol_root_lookup())
        if self.config.remote_java_bin:
            lines.append(f"JAVA_BIN={shlex.quote(self.config.remote_java_bin)}")
        else:
            lines.append(
                "JAVA_BIN=$(command -v java || echo \"$COMSOL_ROOT/java/glnxa64/jre/bin/java\")"
            )
        return "\n".join(lines)

    def probe(self) -> dict[str, Any]:
        probe_lines = [
            self._remote_prelude(),
            "echo \"HOST=$(hostname)\"",
            "echo \"UNAME=$(uname -m)\"",
            "echo \"COMSOL_BIN=$COMSOL_BIN\"",
            "echo \"COMSOL_ROOT=$COMSOL_ROOT\"",
            "if [ -n \"$COMSOL_BIN\" ]; then (\"$COMSOL_BIN\" -version 2>&1 || \"$COMSOL_BIN\" --version 2>&1 || true) | head -n 3; fi",
            "echo \"JAVA_BIN=$JAVA_BIN\"",
            "if [ -n \"$JAVA_BIN\" ]; then \"$JAVA_BIN\" -version 2>&1 | head -n 2; fi",
            "LOGIN_PROPS_V64=$(test -f \"$HOME/.comsol/v64/login.properties\" && echo yes || echo no)",
            "echo \"LOGIN_PROPS_V64=$LOGIN_PROPS_V64\"",
        ]
        if self.config.remote_workdir:
            qwd = shlex.quote(self.config.remote_workdir)
            probe_lines.append(
                f"if mkdir -p {qwd} 2>/dev/null && test -w {qwd}; then echo REMOTE_WORKDIR_WRITABLE=yes; else echo REMOTE_WORKDIR_WRITABLE=no; fi"
            )
        probe_lines.append("command -v sbatch srun squeue sacct 2>/dev/null || true")
        script = "\n".join(probe_lines)
        try:
            proc = self._run_ssh(script, timeout=30.0)
        except Exception as exc:
            return {"ok": False, "transport": "ssh", "ssh_target": self.ssh_target, "error": str(exc)}
        out = proc.stdout.strip()
        info: dict[str, Any] = {
            "ok": proc.returncode == 0 and "COMSOL_BIN=" in out,
            "transport": "ssh",
            "scheduler": self.config.scheduler,
            "ssh_target": self.ssh_target,
            "remote_workdir": self.config.remote_workdir,
            "stdout": out,
            "stderr": proc.stderr.strip(),
        }
        slurm_cmds: set[str] = set()
        for line in out.splitlines():
            stripped = line.strip()
            if line.startswith("HOST="):
                info["remote_host"] = line.split("=", 1)[1]
            elif line.startswith("UNAME="):
                info["remote_arch"] = line.split("=", 1)[1]
            elif line.startswith("COMSOL_BIN="):
                val = line.split("=", 1)[1]
                info["remote_comsol_bin"] = val or None
                if not val:
                    info["ok"] = False
            elif line.startswith("COMSOL_ROOT="):
                info["remote_comsol_root"] = line.split("=", 1)[1] or None
            elif line.startswith("JAVA_BIN="):
                info["remote_java_bin"] = line.split("=", 1)[1] or None
            elif line.startswith("LOGIN_PROPS_V64="):
                info["login_properties_v64"] = line.split("=", 1)[1] == "yes"
            elif line.startswith("REMOTE_WORKDIR_WRITABLE="):
                writable = line.split("=", 1)[1] == "yes"
                info["remote_workdir_writable"] = writable
                if not writable:
                    info["ok"] = False
            elif stripped.startswith("/"):
                cmd_name = PurePosixPath(stripped).name
                if cmd_name in {"sbatch", "srun", "squeue", "sacct"}:
                    slurm_cmds.add(cmd_name)
        info["slurm_commands"] = sorted(slurm_cmds)
        if self.config.scheduler == "slurm":
            required = {"srun"} if self.config.slurm_mode == "srun" else {"sbatch", "squeue"}
            if self.config.slurm_use_srun_in_batch:
                required.add("srun")
            needed = ", ".join(sorted(required - slurm_cmds))
            if needed:
                info["ok"] = False
                info["error"] = (
                    f"Slurm scheduler requested (mode={self.config.slurm_mode}), "
                    f"but '{needed}' was not found on remote PATH."
                )
        return info

    def _remote_base_workdir(self) -> str:
        return self.config.remote_workdir or "/tmp/comsol_mcp_work"

    def check_remote_file(self, path: str) -> None:
        root = shlex.quote(self._remote_base_workdir())
        candidate = shlex.quote(validate_remote_path(path, self._remote_base_workdir()))
        check = self._run_ssh(
            f'set -e; root=$(realpath -e -- {root}); file=$(realpath -e -- {candidate}); '
            f'[[ "$file" == "$root/"* && -f "$file" && "$file" == {candidate} ]]',
            timeout=20,
        )
        if check.returncode:
            raise PermissionError("CAD file missing, linked or outside remote_workdir.")

    def _make_remote_job_dir(self, remote_job_dir: str | None) -> str:
        base = self._remote_base_workdir().rstrip("/")
        if remote_job_dir:
            return validate_remote_path(remote_job_dir, self.config.remote_workdir)
        return f"{base}/jobs/job_{uuid.uuid4().hex[:10]}"

    def _prepare_remote_job(self, rdir: str, class_name: str, java_source: str, local_job_dir: Path) -> None:
        local_job_dir.mkdir(parents=True, exist_ok=True)
        local_java = local_job_dir / f"{class_name}.java"
        local_java.write_text(java_source, encoding="utf-8")
        prefs_b64 = base64.b64encode(_BATCH_PREFS_TEXT.encode("utf-8")).decode("ascii")
        # Retry removal only for directories explicitly retired by this runner.
        # A checkpoint in a long queue can be old and still in active use.
        jobs = shlex.quote(self._remote_base_workdir().rstrip("/") + "/jobs")
        reap = ":" if self.config.keep_remote_jobs else (
            f"find {jobs} -mindepth 1 -maxdepth 1 -type d -name '.retired_cmcp_*' "
            "-mmin +1440 -user \"$(id -un)\" -exec rm -rf -- {} + 2>/dev/null || true"
        )
        prep_script = "\n".join(
            [
                "set -e",
                "umask 077",
                f"mkdir -p {shlex.quote(rdir)} {shlex.quote(rdir + '/prefs')}",
                reap,
                f"echo {shlex.quote(prefs_b64)} | base64 -d > {shlex.quote(rdir + '/prefs/comsol.prefs')}",
            ]
        )
        res = self._run_ssh(prep_script, timeout=30.0)
        if res.returncode != 0:
            raise RuntimeError(f"Failed to prepare remote directory '{rdir}': {(res.stderr or res.stdout).strip()}")
        self._scp_upload(local_java, f"{rdir}/{class_name}.java")

    def _execution_snippet(self, rdir: str, class_name: str, cores: int, *, with_srun: bool = False) -> str:
        srun_prefix = f"srun --ntasks=1 --cpus-per-task={cores} " if with_srun else ""
        r_java = shlex.quote(f"{rdir}/{class_name}.java")
        r_cls = shlex.quote(f"{rdir}/{class_name}.class")
        r_log = shlex.quote(f"{rdir}/batch.log")
        r_prefs = shlex.quote(f"{rdir}/prefs")
        lines = [
            f"cd {shlex.quote(rdir)}",
            f"{srun_prefix}\"$COMSOL_BIN\" compile {r_java}",
        ]
        if self.config.java_exec_mode == "client-server":
            env_parts: list[str] = []
            if self.config.remote_nodefile and self.config.comsol_host in {"localhost", "127.0.0.1"}:
                lines.append(
                    f"_MCP_CS_HOST=$(tr -d '[:space:]' < {shlex.quote(self.config.remote_nodefile)})"
                )
                env_parts.append('COMSOL_HOST="$_MCP_CS_HOST"')
            else:
                env_parts.append(f"COMSOL_HOST={shlex.quote(self.config.comsol_host)}")
            if self.config.comsol_port is not None:
                env_parts.append(f"COMSOL_PORT={shlex.quote(str(self.config.comsol_port))}")
            pf = self.config.remote_portfile or (
                str(self.config.comsol_portfile) if self.config.comsol_portfile else None
            )
            if pf:
                env_parts.append(f"COMSOL_PORTFILE={shlex.quote(pf)}")
            if self.config.comsol_user:
                env_parts.append(f"COMSOL_USER={shlex.quote(self.config.comsol_user)}")
            if self.config.comsol_password:
                env_parts.append(f"COMSOL_PASSWORD={shlex.quote(self.config.comsol_password)}")
            env_str = " ".join(env_parts)
            prefs_opt = (
                f"-Dcs.prefsdir={shlex.quote(self.config.remote_comsol_prefsdir)} "
                if self.config.remote_comsol_prefsdir
                else ""
            )
            lines.append(
                f"{env_str} {srun_prefix}\"$JAVA_BIN\" {prefs_opt}-cp \"$COMSOL_ROOT/apiplugins/*:{shlex.quote(rdir)}\" {shlex.quote(class_name)}"
            )
        else:
            lines.append(
                f"{srun_prefix}\"$COMSOL_BIN\" batch -np {cores} -nosave -prefsdir {r_prefs} "
                f"-inputfile {r_cls} -batchlog {r_log}"
            )
        return "\n".join(lines)

    def execute_java_job(
        self,
        *,
        class_name: str,
        java_source: str,
        job_dir: Path,
        remote_job_dir: str | None = None,
        extra_downloads: list[tuple[str, Path]] | None = None,
        timeout_sec: float | None = None,
    ) -> BatchJobOutcome:
        t0 = time.monotonic()
        rdir = self._make_remote_job_dir(remote_job_dir)
        cores = self.config.slurm_cpus_per_task or self.config.cores or 4
        timeout = timeout_sec or float(self.config.slurm_timeout or 3600)
        try:
            self._prepare_remote_job(rdir, class_name, java_source, job_dir)
            run_script = "\n".join(
                [
                    self._remote_prelude(),
                    self._execution_snippet(rdir, class_name, cores, with_srun=False),
                ]
            )
            proc = self._run_ssh(run_script, timeout=timeout)
        except Exception as exc:
            return BatchJobOutcome(
                ok=False,
                manifest={"ok": False, "error": str(exc)},
                elapsed_sec=time.monotonic() - t0,
                job_dir=rdir,
            )

        local_manifest = job_dir / "manifest.json"
        local_log = job_dir / "batch.log"
        self._scp_download(f"{rdir}/manifest.json", local_manifest)
        self._scp_download(f"{rdir}/batch.log", local_log)
        downloaded = self._scp_download_many(extra_downloads or [], rdir)

        return _read_manifest_outcome(
            manifest_path=local_manifest,
            batch_log_path=local_log,
            stdout=proc.stdout,
            stderr=proc.stderr,
            elapsed=time.monotonic() - t0,
            job_dir=rdir,
            downloaded=downloaded,
        )

    def inspect_remote_mph(self, remote_path: str) -> dict[str, Any]:
        rpath = validate_remote_path(remote_path, self.config.remote_workdir)
        q = shlex.quote(rpath)
        script = "\n".join(
            [
                "set -e",
                f"if [ ! -f {q} ]; then echo '__MISSING__'; exit 2; fi",
                f"SIZE=$(wc -c < {q} | tr -d ' ')",
                f"SHA=$(sha256sum {q} | awk '{{print $1}}')",
                "echo \"__SIZE__=$SIZE\"",
                "echo \"__SHA__=$SHA\"",
                "if command -v unzip >/dev/null 2>&1; then",
                f"  INFO_B64=$(unzip -p {q} modelinfo.xml 2>/dev/null | head -c {_MAX_XML_BYTES + 1} | base64 | tr -d '\\r\\n' || true)",
                f"  DMOD_B64=$(unzip -p {q} dmodel.xml 2>/dev/null | head -c {_MAX_XML_BYTES + 1} | base64 | tr -d '\\r\\n' || true)",
                "else",
                f"  INFO_B64=$(python3 -c 'import sys,zipfile,base64; z=zipfile.ZipFile(sys.argv[1]); print(base64.b64encode(z.open(\"modelinfo.xml\").read({_MAX_XML_BYTES + 1})).decode() if \"modelinfo.xml\" in z.namelist() else \"\")' {q})",
                f"  DMOD_B64=$(python3 -c 'import sys,zipfile,base64; z=zipfile.ZipFile(sys.argv[1]); print(base64.b64encode(z.open(\"dmodel.xml\").read({_MAX_XML_BYTES + 1})).decode() if \"dmodel.xml\" in z.namelist() else \"\")' {q})",
                "fi",
                "echo \"__INFO_B64__=$INFO_B64\"",
                "echo \"__DMOD_B64__=$DMOD_B64\"",
            ]
        )
        res = self._run_ssh(script, timeout=60.0)
        if res.returncode != 0:
            raise FileNotFoundError(f"Remote .mph file unavailable '{rpath}': {(res.stderr or res.stdout).strip()}")
        size_bytes = 0
        sha256 = ""
        warnings: list[str] = []

        def decode_xml(encoded: str, member: str) -> str:
            raw = base64.b64decode(encoded, validate=True)
            if len(raw) > _MAX_XML_BYTES:
                warnings.append(f"{member} exceeded 64 MiB and was truncated.")
            return raw[:_MAX_XML_BYTES].decode("utf-8", errors="replace")

        info_xml: str | None = None
        dmod_xml: str | None = None
        for line in res.stdout.splitlines():
            if line.startswith("__SIZE__="):
                size_bytes = int(line.split("=", 1)[1].strip() or 0)
            elif line.startswith("__SHA__="):
                sha256 = line.split("=", 1)[1].strip()
            elif line.startswith("__INFO_B64__="):
                b64 = line.split("=", 1)[1].strip()
                if b64:
                    info_xml = decode_xml(b64, "modelinfo.xml")
            elif line.startswith("__DMOD_B64__="):
                b64 = line.split("=", 1)[1].strip()
                if b64:
                    dmod_xml = decode_xml(b64, "dmodel.xml")
        if not dmod_xml:
            warnings.append("Remote dmodel.xml missing or unreadable; model details may be incomplete.")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
            raise ValueError("Missing or malformed remote SHA-256.")
        return inspect_mph_xml_payload(
            warnings=warnings,
            path=rpath,
            size_bytes=size_bytes,
            sha256=sha256,
            modelinfo_xml=info_xml,
            dmodel_xml=dmod_xml,
            inventory={"remote_host": self.ssh_target},
        )

    def file_sha256(self, path: str) -> str:
        rpath = validate_remote_path(path, self.config.remote_workdir)
        res = self._run_ssh(f"set -e; sha256sum {shlex.quote(rpath)} | awk '{{print $1}}'", timeout=30.0)
        if res.returncode != 0:
            raise FileNotFoundError(f"Cannot hash remote file '{rpath}': {(res.stderr or res.stdout).strip()}")
        return res.stdout.strip().splitlines()[-1].strip()

    def path_exists(self, path: str) -> bool:
        rpath = validate_remote_path(path, self.config.remote_workdir)
        res = self._run_ssh(f"test -f {shlex.quote(rpath)}", timeout=20.0)
        return res.returncode == 0

    def copy_model_file(self, src: str, dst: str) -> None:
        rsrc = validate_remote_path(src, self.config.remote_workdir)
        rdst = validate_remote_path(dst, self.config.remote_workdir)
        res = self._run_ssh(
            f"set -e; mkdir -p {shlex.quote(posixpath.dirname(rdst))}; cp -p {shlex.quote(rsrc)} {shlex.quote(rdst)}",
            timeout=60.0,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Remote copy failed: {(res.stderr or res.stdout).strip()}")

    def upload_file(self, local_path: Path, remote_path: str) -> str:
        rpath = validate_remote_path(remote_path, self.config.remote_workdir)
        rdir = posixpath.dirname(rpath)
        res = self._run_ssh(f"set -e; mkdir -p {shlex.quote(rdir)}", timeout=30.0)
        if res.returncode != 0:
            raise RuntimeError(f"Failed to create remote directory '{rdir}': {(res.stderr or res.stdout).strip()}")
        self._scp_upload(local_path, rpath)
        return rpath

    def download_file(self, remote_path: str, local_path: Path) -> Path:
        rpath = validate_remote_path(remote_path, self.config.remote_workdir)
        if not self._scp_download(rpath, local_path):
            raise FileNotFoundError(f"Failed to download remote file '{rpath}'.")
        return local_path

    def remove_job_dir(self, job_dir: str) -> None:
        try:
            norm = validate_remote_path(job_dir, self.config.remote_workdir)
        except (ValueError, PermissionError):
            return
        jobs_prefix = f"{self._remote_base_workdir().rstrip('/')}/jobs/"
        if norm.startswith(jobs_prefix) and re.fullmatch(r"[a-z]+_[0-9a-f]{8,10}", norm[len(jobs_prefix):]):
            retired = shlex.quote(f"{jobs_prefix}.retired_cmcp_{uuid.uuid4().hex}")
            self._run_ssh(f"mv -T -- {shlex.quote(norm)} {retired} && rm -rf -- {retired}", timeout=20.0)


class SlurmSshBatchRunner(SshBatchRunner):
    """Executes COMSOL Java jobs on a remote Linux Slurm cluster over SSH."""

    def _sbatch_directives(self, job_name: str, rdir: str, cores: int) -> list[str]:
        directives = [
            f"#SBATCH --job-name={validate_slurm_option('job_name', job_name)}",
            f"#SBATCH --nodes={int(self.config.slurm_nodes)}",
            f"#SBATCH --ntasks={int(self.config.slurm_ntasks)}",
            f"#SBATCH --cpus-per-task={int(cores)}",
            f"#SBATCH --time={validate_slurm_option('time', self.config.slurm_time)}",
            f"#SBATCH --output={rdir}/slurm-%j.out",
            f"#SBATCH --error={rdir}/slurm-%j.err",
        ]
        if self.config.slurm_partition:
            directives.append(
                f"#SBATCH --partition={validate_slurm_option('partition', self.config.slurm_partition)}"
            )
        if self.config.slurm_account:
            directives.append(
                f"#SBATCH --account={validate_slurm_option('account', self.config.slurm_account)}"
            )
        if self.config.slurm_mem:
            directives.append(
                f"#SBATCH --mem={validate_slurm_option('mem', self.config.slurm_mem)}"
            )
        for extra in self.config.slurm_extra_args:
            directives.append(f"#SBATCH {validate_slurm_extra_arg(extra)}")
        return directives

    def _query_sacct(self, job_id: str) -> tuple[str | None, str | None, str | None]:
        res = self._run_ssh(
            f"sacct -n -P -j {shlex.quote(job_id)} --format=JobIDRaw,State,ExitCode,Elapsed 2>/dev/null || true",
            timeout=20.0,
        )
        for line in res.stdout.splitlines():
            parts = line.strip().split("|")
            if len(parts) >= 4 and parts[0].split(".")[0] == job_id:
                return parts[1] or None, parts[2] or None, parts[3] or None
        return None, None, None

    def execute_java_job(
        self,
        *,
        class_name: str,
        java_source: str,
        job_dir: Path,
        remote_job_dir: str | None = None,
        extra_downloads: list[tuple[str, Path]] | None = None,
        timeout_sec: float | None = None,
    ) -> BatchJobOutcome:
        t0 = time.monotonic()
        rdir = self._make_remote_job_dir(remote_job_dir)
        cores = self.config.slurm_cpus_per_task or self.config.cores or 4
        timeout = timeout_sec or float(self.config.slurm_timeout or 3600)

        try:
            self._prepare_remote_job(rdir, class_name, java_source, job_dir)
        except Exception as exc:
            return BatchJobOutcome(
                ok=False,
                manifest={"ok": False, "error": str(exc)},
                elapsed_sec=time.monotonic() - t0,
                job_dir=rdir,
            )

        if self.config.slurm_mode == "srun":
            srun_parts = [
                "srun",
                f"--nodes={int(self.config.slurm_nodes)}",
                f"--ntasks={int(self.config.slurm_ntasks)}",
                f"--cpus-per-task={int(cores)}",
                f"--time={validate_slurm_option('time', self.config.slurm_time)}",
            ]
            if self.config.slurm_partition:
                srun_parts.append(
                    f"--partition={validate_slurm_option('partition', self.config.slurm_partition)}"
                )
            if self.config.slurm_account:
                srun_parts.append(
                    f"--account={validate_slurm_option('account', self.config.slurm_account)}"
                )
            if self.config.slurm_mem:
                srun_parts.append(f"--mem={validate_slurm_option('mem', self.config.slurm_mem)}")
            for extra in self.config.slurm_extra_args:
                srun_parts.append(validate_slurm_extra_arg(extra))

            exec_body = self._execution_snippet(rdir, class_name, cores, with_srun=False)
            script = "\n".join(
                [
                    self._remote_prelude(),
                    " ".join(srun_parts) + " bash -lc " + shlex.quote(exec_body),
                ]
            )
            proc = self._run_ssh(script, timeout=timeout)
            local_manifest = job_dir / "manifest.json"
            local_log = job_dir / "batch.log"
            self._scp_download(f"{rdir}/manifest.json", local_manifest)
            self._scp_download(f"{rdir}/batch.log", local_log)
            downloaded = self._scp_download_many(extra_downloads or [], rdir)
            return _read_manifest_outcome(
                manifest_path=local_manifest,
                batch_log_path=local_log,
                stdout=proc.stdout,
                stderr=proc.stderr,
                elapsed=time.monotonic() - t0,
                job_dir=rdir,
                downloaded=downloaded,
            )

        # Default: sbatch submission + squeue poll + sacct audit
        sbatch_lines = [
            "#!/bin/bash",
            *self._sbatch_directives(f"cmcp_{class_name[:12]}", rdir, cores),
            "",
            self._remote_prelude(),
            self._execution_snippet(
                rdir,
                class_name,
                cores,
                with_srun=bool(self.config.slurm_use_srun_in_batch),
            ),
        ]
        sbatch_text = "\n".join(sbatch_lines) + "\n"
        (job_dir / "job.sbatch").write_text(sbatch_text, encoding="utf-8")
        sbatch_b64 = base64.b64encode(sbatch_text.encode("utf-8")).decode("ascii")
        submit_lines = ["set -e"]
        if self.config.remote_setup_cmd:
            submit_lines.append(self.config.remote_setup_cmd)
        submit_lines.extend(
            [
                f"echo {shlex.quote(sbatch_b64)} | base64 -d > {shlex.quote(rdir + '/job.sbatch')}",
                f"chmod +x {shlex.quote(rdir + '/job.sbatch')}",
                f"sbatch --parsable {shlex.quote(rdir + '/job.sbatch')}",
            ]
        )
        submit_script = "\n".join(submit_lines)
        sub_res = self._run_ssh(submit_script, timeout=60.0)
        if sub_res.returncode != 0:
            return BatchJobOutcome(
                ok=False,
                manifest={
                    "ok": False,
                    "error": f"sbatch submission failed: {(sub_res.stderr or sub_res.stdout).strip()}",
                },
                stdout=sub_res.stdout,
                stderr=sub_res.stderr,
                elapsed_sec=time.monotonic() - t0,
                job_dir=rdir,
            )

        slurm_job_id = ""
        for raw_line in reversed(sub_res.stdout.strip().splitlines()):
            cand = raw_line.split(";", 1)[0].strip()
            if cand.isdigit():
                slurm_job_id = cand
                break
        if not slurm_job_id:
            raw_id = sub_res.stdout.strip().splitlines()[-1] if sub_res.stdout.strip() else ""
            return BatchJobOutcome(
                ok=False,
                manifest={"ok": False, "error": f"Unexpected sbatch output: {raw_id!r}"},
                stdout=sub_res.stdout,
                stderr=sub_res.stderr,
                elapsed_sec=time.monotonic() - t0,
                job_dir=rdir,
            )

        base_poll = max(0.05, float(self.config.slurm_poll_interval))
        cur_poll = base_poll
        deadline = t0 + timeout
        last_state: str | None = None
        completed_or_timed_out = False
        try:
            while time.monotonic() < deadline:
                sq = self._run_ssh(
                    f"squeue -h -j {shlex.quote(slurm_job_id)} -o '%T|%R'",
                    timeout=20.0,
                )
                if sq.returncode:
                    raise RuntimeError(f"squeue failed for job {slurm_job_id}: {sq.stderr.strip()}")
                sq_out = sq.stdout.strip()
                if not sq_out:
                    completed_or_timed_out = True
                    break
                last_state = sq_out.split("|", 1)[0].strip()
                if last_state in {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY"}:
                    completed_or_timed_out = True
                    break
                time.sleep(cur_poll)
                if base_poll >= 1.0:
                    cur_poll = min(max(base_poll, 15.0), cur_poll * 1.35)
            else:
                completed_or_timed_out = True
                self._run_ssh(f"scancel {shlex.quote(slurm_job_id)} 2>/dev/null || true", timeout=15.0)
                return BatchJobOutcome(
                    ok=False,
                    manifest={"ok": False, "error": f"Slurm job {slurm_job_id} timed out after {timeout:.0f}s."},
                    elapsed_sec=time.monotonic() - t0,
                    job_dir=rdir,
                    slurm_job_id=slurm_job_id,
                    slurm_state="TIMEOUT",
                )
        finally:
            if not completed_or_timed_out:
                try:
                    self._run_ssh(f"scancel {shlex.quote(slurm_job_id)} 2>/dev/null || true", timeout=10.0)
                except Exception:
                    pass

        sacct_state, sacct_exit, sacct_elapsed = self._query_sacct(slurm_job_id)
        final_state = sacct_state or last_state or "UNKNOWN"

        local_manifest = job_dir / "manifest.json"
        local_log = job_dir / "batch.log"
        local_slurm_out = job_dir / f"slurm-{slurm_job_id}.out"
        local_slurm_err = job_dir / f"slurm-{slurm_job_id}.err"
        manifest_ok = self._scp_download(f"{rdir}/manifest.json", local_manifest)
        if not manifest_ok and (final_state.startswith("COMPLETED") or final_state == "UNKNOWN"):
            retry_delay = 0.01 if base_poll < 0.5 else 0.75
            for _ in range(2):
                time.sleep(retry_delay)
                if self._scp_download(f"{rdir}/manifest.json", local_manifest):
                    break
        self._scp_download(f"{rdir}/batch.log", local_log)
        self._scp_download(f"{rdir}/slurm-{slurm_job_id}.out", local_slurm_out)
        self._scp_download(f"{rdir}/slurm-{slurm_job_id}.err", local_slurm_err)

        downloaded = self._scp_download_many(extra_downloads or [], rdir)

        outcome = _read_manifest_outcome(
            manifest_path=local_manifest,
            batch_log_path=local_log,
            stdout=_tail_text(local_slurm_out) or sub_res.stdout,
            stderr=_tail_text(local_slurm_err) or sub_res.stderr,
            elapsed=time.monotonic() - t0,
            job_dir=rdir,
            downloaded=downloaded,
            slurm_job_id=slurm_job_id,
            slurm_state=final_state,
            slurm_exit_code=sacct_exit,
            slurm_elapsed=sacct_elapsed,
        )
        if sacct_state and not sacct_state.startswith("COMPLETED"):
            outcome.ok = False
        if sacct_exit and sacct_exit != "0:0":
            outcome.ok = False
        return outcome


def create_batch_runner(config: ComsolMcpConfig) -> BatchRunner:
    """Instantiate the appropriate BatchRunner from ComsolMcpConfig."""
    if config.batch_transport == "ssh":
        if config.scheduler == "slurm":
            return SlurmSshBatchRunner(config)
        return SshBatchRunner(config)
    return LocalBatchRunner(config)


def render_slurm_batch_script(
    *,
    class_name: str = "MyModelJob",
    java_file: str = "MyModelJob.java",
    nodes: int = 1,
    ntasks: int = 1,
    cpus_per_task: int = 4,
    time_limit: str = "01:00:00",
    partition: str | None = None,
    account: str | None = None,
    mem: str | None = None,
    comsol_bin: str = "comsol",
    workdir: str = "$PWD",
    use_srun: bool = False,
) -> str:
    """Render a production Slurm script using `comsol compile` + `comsol batch -np N -nosave`."""
    directives = [
        "#!/bin/bash",
        f"#SBATCH --job-name=comsol_{class_name[:12]}",
        f"#SBATCH --nodes={nodes}",
        f"#SBATCH --ntasks={ntasks}",
        f"#SBATCH --cpus-per-task={cpus_per_task}",
        f"#SBATCH --time={validate_slurm_option('time', time_limit)}",
    ]
    if partition:
        directives.append(f"#SBATCH --partition={validate_slurm_option('partition', partition)}")
    if account:
        directives.append(f"#SBATCH --account={validate_slurm_option('account', account)}")
    if mem:
        directives.append(f"#SBATCH --mem={validate_slurm_option('mem', mem)}")
    step_prefix = f"srun --ntasks=1 --cpus-per-task={cpus_per_task} " if use_srun else ""
    directives.extend(
        [
            "#SBATCH --output=slurm-%j.out",
            "#SBATCH --error=slurm-%j.err",
            "",
            "set -euo pipefail",
            "umask 077",
            f"cd {workdir}",
            f"COMSOL_BIN={shlex.quote(comsol_bin)}",
            "PREFS_DIR=\"${PWD}/comsol_prefs_${SLURM_JOB_ID:-local}\"",
            "mkdir -p \"$PREFS_DIR\"",
            "cat > \"$PREFS_DIR/comsol.prefs\" <<'EOF'",
            "security.external.enable=off",
            "security.external.filepermission=all",
            "security.external.propertypermission=all",
            "security.external.runtimepermission=all",
            "EOF",
            "",
            f"{step_prefix}\"$COMSOL_BIN\" compile {shlex.quote(java_file)}",
            f"{step_prefix}\"$COMSOL_BIN\" batch -np {cpus_per_task} -nosave "
            f"-prefsdir \"$PREFS_DIR\" -inputfile {shlex.quote(Path(java_file).stem + '.class')} -batchlog batch.log",
        ]
    )
    return "\n".join(directives) + "\n"


def render_slurm_mphserver_script(
    *,
    nodes: int = 1,
    ntasks: int = 1,
    cpus_per_task: int = 4,
    time_limit: str = "02:00:00",
    partition: str | None = None,
    account: str | None = None,
    mem: str | None = None,
    comsol_bin: str = "comsol",
    portfile: str = "$PWD/comsol_mphserver.port",
    nodefile: str = "$PWD/comsol_mphserver.node",
    prefsdir: str = "$PWD/comsol_srv_prefs",
) -> str:
    """Render a Slurm sbatch script that starts `comsol mphserver` headlessly without auth timeout."""
    directives = [
        "#!/bin/bash",
        "#SBATCH --job-name=comsol_mphserver",
        f"#SBATCH --nodes={nodes}",
        f"#SBATCH --ntasks={ntasks}",
        f"#SBATCH --cpus-per-task={cpus_per_task}",
        f"#SBATCH --time={validate_slurm_option('time', time_limit)}",
    ]
    if partition:
        directives.append(f"#SBATCH --partition={validate_slurm_option('partition', partition)}")
    if account:
        directives.append(f"#SBATCH --account={validate_slurm_option('account', account)}")
    if mem:
        directives.append(f"#SBATCH --mem={validate_slurm_option('mem', mem)}")
    directives.extend(
        [
            "#SBATCH --output=slurm-mphserver-%j.out",
            "#SBATCH --error=slurm-mphserver-%j.err",
            "",
            "set -euo pipefail",
            "umask 077",
            f"COMSOL_BIN={shlex.quote(comsol_bin)}",
            *_render_comsol_root_lookup(),
            f"PORTFILE={portfile}",
            f"NODEFILE={nodefile}",
            f"PREFSDIR={prefsdir}",
            "mkdir -p \"$PREFSDIR\"",
            "rm -f \"$PORTFILE\" \"$NODEFILE\"",
            "hostname -f > \"$NODEFILE\"",
            "",
            "# NOTE: On an empty/fresh prefsdir, '-login never' exits with 'Login information not found',",
            "# while omitting '-silent -login auto' hangs waiting for interactive stdin credentials.",
            "# '-silent -login auto' seeds login.properties automatically and writes PORTFILE cleanly.",
            f"\"$COMSOL_BIN\" mphserver -silent -login auto -port 0 -portfile \"$PORTFILE\" "
            f"-multi on -autosave off -np {cpus_per_task} -prefsdir \"$PREFSDIR\" &",
            "SRV_PID=$!",
            "trap 'kill $SRV_PID 2>/dev/null || true' EXIT",
            "",
            "for i in $(seq 1 60); do",
            "  if [ -s \"$PORTFILE\" ]; then break; fi",
            "  sleep 1",
            "done",
            "if [ ! -s \"$PORTFILE\" ]; then echo 'ERROR: mphserver did not write portfile' >&2; exit 1; fi",
            "PORT=$(tr -d '[:space:]' < \"$PORTFILE\")",
            "NODE=$(tr -d '[:space:]' < \"$NODEFILE\")",
            "echo \"COMSOL mphserver ready on ${NODE}:${PORT} (prefsdir=${PREFSDIR})\"",
            "echo \"OpenJDK verify: COMSOL_HOST=127.0.0.1 COMSOL_PORT=${PORT} java -Dcs.prefsdir=${PREFSDIR} -cp \\\"${COMSOL_ROOT}/apiplugins/*:.\\\" ComsolConnectProbe\"",
            "echo \"Local tunnel: ssh -N -L 2036:${NODE}:${PORT} <user>@<login-node>\"",
            "wait $SRV_PID",
        ]
    )
    return "\n".join(directives) + "\n"


def render_slurm_mcp_http_script(
    *,
    nodes: int = 1,
    ntasks: int = 1,
    cpus_per_task: int = 4,
    time_limit: str = "04:00:00",
    partition: str | None = None,
    account: str | None = None,
    mem: str | None = None,
    comsol_bin: str = "comsol",
    mcp_port: int = 8000,
    workspace_dir: str = "$PWD",
) -> str:
    """Render a Slurm script running headless mphserver + authenticated comsol-mcp streamable-http."""
    directives = [
        "#!/bin/bash",
        "#SBATCH --job-name=comsol_mcp_http",
        f"#SBATCH --nodes={nodes}",
        f"#SBATCH --ntasks={ntasks}",
        f"#SBATCH --cpus-per-task={cpus_per_task}",
        f"#SBATCH --time={validate_slurm_option('time', time_limit)}",
    ]
    if partition:
        directives.append(f"#SBATCH --partition={validate_slurm_option('partition', partition)}")
    if account:
        directives.append(f"#SBATCH --account={validate_slurm_option('account', account)}")
    if mem:
        directives.append(f"#SBATCH --mem={validate_slurm_option('mem', mem)}")
    directives.extend(
        [
            "#SBATCH --output=slurm-mcp-%j.out",
            "#SBATCH --error=slurm-mcp-%j.err",
            "",
            "set -euo pipefail",
            "umask 077",
            f"COMSOL_BIN={shlex.quote(comsol_bin)}",
            "PORTFILE=\"${PWD}/comsol_${SLURM_JOB_ID}.port\"",
            "PREFSDIR=\"${PWD}/comsol_prefs_${SLURM_JOB_ID}\"",
            "mkdir -p \"$PREFSDIR\"",
            "rm -f \"$PORTFILE\"",
            f"\"$COMSOL_BIN\" mphserver -silent -login auto -port 0 -portfile \"$PORTFILE\" "
            f"-multi on -autosave off -np {cpus_per_task} -prefsdir \"$PREFSDIR\" &",
            "SRV_PID=$!",
            "trap 'kill $SRV_PID 2>/dev/null || true' EXIT",
            "for i in $(seq 1 60); do [ -s \"$PORTFILE\" ] && break; sleep 1; done",
            "PORT=$(tr -d '[:space:]' < \"$PORTFILE\")",
            "NODE=$(hostname -f)",
            "export COMSOL_MCP_AUTH_TOKEN=\"${COMSOL_MCP_AUTH_TOKEN:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')}\"",
            "TOKENFILE=\"${PWD}/comsol_mcp_${SLURM_JOB_ID:-local}.token\"",
            "(set -C; umask 077; printf '%s\\n' \"$COMSOL_MCP_AUTH_TOKEN\" > \"$TOKENFILE\")",
            "chmod 600 \"$TOKENFILE\"",
            "export _JAVA_OPTIONS=\"-Dcs.prefsdir=${PREFSDIR} ${_JAVA_OPTIONS:-}\"",
            "echo \"Auth token file (0600): ${TOKENFILE}\"",
            f"echo \"Tunnel: ssh -N -J <user>@<login-node> -L {mcp_port}:127.0.0.1:{mcp_port} <user>@${{NODE}}\"",
            f"comsol-mcp serve --backend live --session client-server --comsol-host 127.0.0.1 "
            f"--comsol-port \"$PORT\" --cores {cpus_per_task} --transport streamable-http "
            f"--host 127.0.0.1 --port {mcp_port} --workspace-dir {workspace_dir}",
        ]
    )
    return "\n".join(directives) + "\n"
