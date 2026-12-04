"""Documented .asmproj zip project bundle format, atomic safe writes, locks, autosave & migrations."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import socket
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .models import (
    AssemblyNode,
    AssemblyStep,
    ProjectFile,
    ProjectSettings,
    RecordedSequence,
)

CURRENT_FORMAT_VERSION = 1
APP_VERSION = "0.2.0"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_sha256_full(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class AsmProjSourceModel(BaseModel):
    filename: str
    sha256: str
    file_hash: str
    size_bytes: int = 0
    embed_mode: Literal["embedded", "linked"] = "embedded"
    linked_path: Optional[str] = None


class AsmProjManifest(BaseModel):
    format_version: int = CURRENT_FORMAT_VERSION
    app_version: str = APP_VERSION
    project_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    author: str = Field(default_factory=getpass.getuser)
    created_at: str = Field(default_factory=utc_now_iso)
    modified_at: str = Field(default_factory=utc_now_iso)
    save_count: int = 1
    source_model: AsmProjSourceModel


class AsmProjProjectPayload(BaseModel):
    steps: list[AssemblyStep] = Field(default_factory=list)
    recorded_sequence: Optional[RecordedSequence] = None
    locks: list[str] = Field(default_factory=list)
    named_variants: dict[str, RecordedSequence] = Field(default_factory=dict)
    role_overrides: dict[str, str] = Field(default_factory=dict)
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    library_overrides: dict[str, Any] = Field(default_factory=dict)
    user_data: dict[str, Any] = Field(default_factory=dict)


class AsmProjUiState(BaseModel):
    selected_step: Optional[int] = None
    selected_step_id: Optional[str] = None
    camera: Optional[dict[str, Any]] = None
    filters: dict[str, Any] = Field(default_factory=dict)
    search_text: str = ""
    panel_layout: dict[str, Any] = Field(default_factory=dict)


class ModelDiffReport(BaseModel):
    matched_count: int = 0
    new_parts: list[str] = Field(default_factory=list)
    removed_parts: list[str] = Field(default_factory=list)
    changed_parts: list[str] = Field(default_factory=list)


def migrate_project_payload(
    manifest_raw: dict[str, Any], project_raw: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], Optional[int]]:
    """Run sequential migrations for older .asmproj format versions."""
    ver = int(manifest_raw.get("format_version", 1))
    migrated_from: Optional[int] = None
    if ver < CURRENT_FORMAT_VERSION:
        migrated_from = ver
        # Future version migrations step sequentially here (v0 -> v1, etc.)
        if "settings" not in project_raw or project_raw["settings"] is None:
            project_raw["settings"] = {}
        manifest_raw["format_version"] = CURRENT_FORMAT_VERSION
    for seq_key in ("steps",):
        for idx, st in enumerate(project_raw.get(seq_key) or []):
            if isinstance(st, dict) and not st.get("step_id"):
                st["step_id"] = f"step-{idx + 1}-{uuid.uuid4().hex[:8]}"
    rec = project_raw.get("recorded_sequence")
    if isinstance(rec, dict):
        for idx, st in enumerate(rec.get("steps") or []):
            if isinstance(st, dict) and not st.get("step_id"):
                st["step_id"] = f"rec-{idx + 1}-{uuid.uuid4().hex[:8]}"
    return manifest_raw, project_raw, migrated_from


def _verify_asmproj_zip(zip_path: Path) -> None:
    """Verify zip CRC and required JSON files before committing atomic swap."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise zipfile.BadZipFile(f"Corrupted zip entry: {bad}")
        names = set(zf.namelist())
        if "manifest.json" not in names or "project.json" not in names:
            raise ValueError("Invalid .asmproj bundle: missing manifest.json or project.json")
        AsmProjManifest.model_validate_json(zf.read("manifest.json").decode("utf-8"))
        AsmProjProjectPayload.model_validate_json(zf.read("project.json").decode("utf-8"))


def save_asmproj(
    target_path: Path,
    manifest: AsmProjManifest,
    payload: AsmProjProjectPayload,
    ui_state: AsmProjUiState,
    *,
    step_source_path: Optional[Path] = None,
    thumbnail_bytes: Optional[bytes] = None,
    force_embed: bool = False,
    create_backup: bool = True,
) -> Path:
    """Write .asmproj safely via temp file + verification + .bak rotation + atomic replace."""
    target_path = Path(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f".{target_path.name}.tmp.{uuid.uuid4().hex[:8]}")

    embed = force_embed or (manifest.source_model.embed_mode == "embedded")
    if force_embed:
        manifest = manifest.model_copy(
            update={
                "source_model": manifest.source_model.model_copy(update={"embed_mode": "embedded"})
            }
        )

    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", manifest.model_dump_json(indent=2))
            zf.writestr("project.json", payload.model_dump_json(indent=2))
            zf.writestr("ui_state.json", ui_state.model_dump_json(indent=2))
            if thumbnail_bytes:
                zf.writestr("thumbnail.png", thumbnail_bytes)
            if embed and step_source_path and step_source_path.exists():
                arc_name = f"source/{Path(manifest.source_model.filename).name}"
                zf.write(step_source_path, arcname=arc_name)

        _verify_asmproj_zip(tmp_path)

        if create_backup and target_path.exists():
            bak_path = target_path.with_name(target_path.name + ".bak")
            if bak_path.exists():
                bak_path.unlink()
            os.replace(target_path, bak_path)

        os.replace(tmp_path, target_path)
        return target_path
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def lock_path_for(asmproj_path: Path) -> Path:
    return asmproj_path.with_name(asmproj_path.name + ".lock")


def check_lock(asmproj_path: Path) -> Optional[dict[str, Any]]:
    lp = lock_path_for(asmproj_path)
    if not lp.exists():
        return None
    try:
        info = json.loads(lp.read_text(encoding="utf-8"))
        pid = int(info.get("pid", -1))
        if pid != os.getpid() and _pid_is_alive(pid):
            return info
    except Exception:
        return None
    return None


def acquire_lock(asmproj_path: Path) -> None:
    lp = lock_path_for(asmproj_path)
    info = {
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "user": getpass.getuser(),
        "opened_at": utc_now_iso(),
    }
    lp.write_text(json.dumps(info, indent=2), encoding="utf-8")


def release_lock(asmproj_path: Path) -> None:
    lp = lock_path_for(asmproj_path)
    if lp.exists():
        try:
            info = json.loads(lp.read_text(encoding="utf-8"))
            if int(info.get("pid", -1)) == os.getpid():
                lp.unlink()
        except Exception:
            pass


def is_file_readonly(path: Path) -> bool:
    return path.exists() and not os.access(path, os.W_OK)


def read_asmproj_raw(
    asmproj_path: Path,
    *,
    extract_source_dir: Optional[Path] = None,
) -> tuple[AsmProjManifest, AsmProjProjectPayload, AsmProjUiState, Optional[bytes], Optional[Path], Optional[int], bool]:
    """
    Read and validate an .asmproj bundle.
    Returns (manifest, payload, ui_state, thumbnail_bytes, extracted_step_path, migrated_from_ver, newer_version_readonly).
    """
    if not asmproj_path.exists():
        raise FileNotFoundError(f"Project file not found: {asmproj_path}")

    with zipfile.ZipFile(asmproj_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise zipfile.BadZipFile(f"Corrupted archive entry: {bad}")
        names = set(zf.namelist())
        if "manifest.json" not in names or "project.json" not in names:
            raise ValueError("Corrupted project: missing manifest.json or project.json")

        manifest_raw = json.loads(zf.read("manifest.json").decode("utf-8"))
        project_raw = json.loads(zf.read("project.json").decode("utf-8"))
        ver = int(manifest_raw.get("format_version", 1))
        newer_readonly = ver > CURRENT_FORMAT_VERSION
        migrated_from: Optional[int] = None
        if ver < CURRENT_FORMAT_VERSION:
            manifest_raw, project_raw, migrated_from = migrate_project_payload(
                manifest_raw, project_raw
            )

        manifest = AsmProjManifest.model_validate(manifest_raw)
        payload = AsmProjProjectPayload.model_validate(project_raw)

        ui_state = AsmProjUiState()
        if "ui_state.json" in names:
            ui_state = AsmProjUiState.model_validate_json(zf.read("ui_state.json").decode("utf-8"))

        thumb_bytes = zf.read("thumbnail.png") if "thumbnail.png" in names else None

        extracted_step: Optional[Path] = None
        if extract_source_dir is not None:
            source_entries = [n for n in names if n.startswith("source/") and not n.endswith("/")]
            if source_entries:
                extract_source_dir.mkdir(parents=True, exist_ok=True)
                dest = extract_source_dir / Path(source_entries[0]).name
                if not dest.exists():
                    dest.write_bytes(zf.read(source_entries[0]))
                extracted_step = dest

        return manifest, payload, ui_state, thumb_bytes, extracted_step, migrated_from, newer_readonly


def diff_assembly_against_project(
    tree: AssemblyNode, recorded: Optional[RecordedSequence], steps: list[AssemblyStep]
) -> ModelDiffReport:
    """Compare existing project part references (part_no + instance_path) against a STEP tree."""
    current_keys: dict[tuple[str, str], str] = {}
    for u in tree.children:
        current_keys[(u.part_no or u.step_name, u.instance_path or "")] = u.id

    proj_parts = (
        [p for s in recorded.steps for p in s.parts]
        if recorded and recorded.steps
        else [p for s in steps for p in s.parts]
    )
    proj_keys = {(p.part_no, p.instance_path or "") for p in proj_parts}
    matched = sum(1 for k in proj_keys if k in current_keys)
    removed = sorted(f"{pn} ({ip})" if ip else pn for pn, ip in proj_keys if (pn, ip) not in current_keys)
    new_parts = sorted(
        f"{pn} ({ip})" if ip else pn for pn, ip in current_keys if (pn, ip) not in proj_keys
    )
    return ModelDiffReport(
        matched_count=matched,
        new_parts=new_parts,
        removed_parts=removed,
        changed_parts=[],
    )


def migrate_legacy_project_json(
    legacy_json_path: Path,
    out_asmproj_path: Path,
    *,
    step_source_path: Optional[Path] = None,
    embed_step: bool = True,
) -> Path:
    """Convert an older <step>.project.json into a versioned .asmproj bundle losslessly."""
    pf = ProjectFile.model_validate_json(legacy_json_path.read_text(encoding="utf-8"))
    sha = (
        compute_sha256_full(step_source_path)
        if step_source_path and step_source_path.exists()
        else pf.file_hash
    )
    size_b = step_source_path.stat().st_size if step_source_path and step_source_path.exists() else 0
    manifest = AsmProjManifest(
        name=out_asmproj_path.stem,
        description=f"Migrated from {legacy_json_path.name}",
        source_model=AsmProjSourceModel(
            filename=pf.filename,
            sha256=sha,
            file_hash=pf.file_hash,
            size_bytes=size_b,
            embed_mode="embedded" if (embed_step and step_source_path and step_source_path.exists()) else "linked",
            linked_path=str(step_source_path) if step_source_path else None,
        ),
    )
    payload = AsmProjProjectPayload(
        steps=pf.steps,
        recorded_sequence=pf.recorded_sequence,
        settings=pf.settings,
    )
    return save_asmproj(
        out_asmproj_path,
        manifest,
        payload,
        AsmProjUiState(),
        step_source_path=step_source_path,
        create_backup=False,
    )


def register_windows_asmproj_association(launch_cmd: str) -> dict[str, Any]:
    """Optionally register .asmproj in HKCU (no admin required) on Windows."""
    if os.name != "nt":
        return {"registered": False, "reason": "Windows only"}
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.asmproj") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "StepToAssembly.Project")
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Classes\StepToAssembly.Project"
    ) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "STEP-to-Assembly Project")
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Classes\StepToAssembly.Project\shell\open\command"
    ) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'{launch_cmd} "%1"')
    return {"registered": True, "prog_id": "StepToAssembly.Project"}
