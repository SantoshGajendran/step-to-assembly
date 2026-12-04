"""W2: SQLite + SQLAlchemy projects index, migrations, derived states, export tracking & folder rescan."""

from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    text,
)
from sqlalchemy.orm import Session, declarative_base, relationship, sessionmaker

from .project_bundle import (
    AsmProjManifest,
    AsmProjProjectPayload,
    read_asmproj_raw,
    utc_now_iso,
)

Base = declarative_base()
CURRENT_INDEX_SCHEMA_VERSION = 1


class SchemaMeta(Base):
    __tablename__ = "schema_meta"
    key = Column(String(64), primary_key=True)
    value = Column(String(256), nullable=False)


class ProjectRow(Base):
    __tablename__ = "projects"

    id = Column(String(64), primary_key=True)
    name = Column(String(256), nullable=False, index=True)
    file_path = Column(Text, nullable=False, unique=True)
    state = Column(String(32), nullable=False, default="New", index=True)
    source_step_name = Column(String(256), nullable=False, default="")
    source_sha256 = Column(String(128), nullable=False, default="")
    source_file_hash = Column(String(64), nullable=False, default="")
    created_at = Column(String(64), nullable=False)
    modified_at = Column(String(64), nullable=False, index=True)
    last_opened_at = Column(String(64), nullable=True)
    last_exported_at = Column(String(64), nullable=True)
    step_count = Column(Integer, nullable=False, default=0)
    part_count = Column(Integer, nullable=False, default=0)
    sequenced_percent = Column(Integer, nullable=False, default=0)
    unresolved_count = Column(Integer, nullable=False, default=0)
    save_count = Column(Integer, nullable=False, default=1)
    thumbnail_path = Column(Text, nullable=True)
    tags_json = Column(Text, nullable=False, default="[]")
    notes = Column(Text, nullable=False, default="")
    is_archived = Column(Boolean, nullable=False, default=False)
    trashed_at = Column(String(64), nullable=True)
    original_path = Column(Text, nullable=True)
    file_size_bytes = Column(Integer, nullable=False, default=0)

    exports = relationship("ExportRow", back_populates="project", cascade="all, delete-orphan")
    activities = relationship("ActivityRow", back_populates="project", cascade="all, delete-orphan")


class ExportRow(Base):
    __tablename__ = "exports"

    id = Column(String(64), primary_key=True)
    project_id = Column(String(64), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    export_type = Column(String(32), nullable=False)
    file_path = Column(Text, nullable=False)
    exported_at = Column(String(64), nullable=False, index=True)
    settings_snapshot_json = Column(Text, nullable=False, default="{}")

    project = relationship("ProjectRow", back_populates="exports")


class ActivityRow(Base):
    __tablename__ = "activity_log"

    id = Column(String(64), primary_key=True)
    project_id = Column(String(64), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    action = Column(String(32), nullable=False)
    detail = Column(Text, nullable=False, default="")
    created_at = Column(String(64), nullable=False, index=True)

    project = relationship("ProjectRow", back_populates="activities")


class WatchFolderRow(Base):
    __tablename__ = "watch_folders"

    id = Column(String(64), primary_key=True)
    folder_path = Column(Text, nullable=False, unique=True)
    enabled = Column(Boolean, nullable=False, default=True)
    added_at = Column(String(64), nullable=False)


def derive_project_state(
    *,
    file_exists: bool,
    is_archived: bool,
    unresolved_count: int,
    missing_source: bool,
    last_exported_at: Optional[str],
    modified_at: str,
    save_count: int,
    has_sequence_edits: bool,
) -> str:
    """Derive canonical project state: Missing | Archived | Needs review | Exported | Edited | New."""
    if not file_exists:
        return "Missing"
    if is_archived:
        return "Archived"
    if unresolved_count > 0 or missing_source:
        return "Needs review"
    if last_exported_at and last_exported_at >= modified_at:
        return "Exported"
    if save_count > 1 or has_sequence_edits or last_exported_at is not None:
        return "Edited"
    return "New"


def _count_payload_metrics(
    manifest: AsmProjManifest, payload: AsmProjProjectPayload
) -> tuple[int, int, int, int, bool]:
    """Return (step_count, part_count, sequenced_percent, unresolved_count, has_sequence_edits)."""
    active_steps = (
        payload.recorded_sequence.steps
        if payload.recorded_sequence and payload.recorded_sequence.steps
        else payload.steps
    )
    step_count = len(active_steps)
    parts = [p for s in active_steps for p in s.parts]
    part_count = len(parts)
    unresolved = sum(1 for p in parts if getattr(p, "suggested", False))
    seq_pct = 100 if (payload.recorded_sequence and part_count > 0) else (100 if step_count > 0 and part_count > 0 else 0)
    has_edits = bool(payload.recorded_sequence and len(payload.recorded_sequence.steps) > 0)
    return step_count, part_count, seq_pct, unresolved, has_edits


class ProjectsIndex:
    """SQLite + SQLAlchemy index manager for .asmproj projects."""

    def __init__(self, db_path: Path, thumb_cache_dir: Path, default_watch_dir: Optional[Path] = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.thumb_cache_dir = Path(thumb_cache_dir)
        self.thumb_cache_dir.mkdir(parents=True, exist_ok=True)

        self.engine = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            future=True,
            connect_args={"check_same_thread": False},
        )
        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self._init_and_migrate()
        if default_watch_dir is not None:
            self.add_watch_folder(default_watch_dir)

    def close(self) -> None:
        self.engine.dispose()

    def _init_and_migrate(self) -> None:
        Base.metadata.create_all(self.engine)
        with self.SessionLocal() as db:
            meta = db.get(SchemaMeta, "schema_version")
            if meta is None:
                db.add(SchemaMeta(key="schema_version", value=str(CURRENT_INDEX_SCHEMA_VERSION)))
                db.commit()
            else:
                ver = int(meta.value)
                if ver < CURRENT_INDEX_SCHEMA_VERSION:
                    meta.value = str(CURRENT_INDEX_SCHEMA_VERSION)
                    db.commit()

    def add_watch_folder(self, folder: Path) -> None:
        fp = str(Path(folder).resolve())
        with self.SessionLocal() as db:
            existing = db.query(WatchFolderRow).filter(WatchFolderRow.folder_path == fp).first()
            if not existing:
                db.add(
                    WatchFolderRow(
                        id=str(uuid.uuid4()),
                        folder_path=fp,
                        enabled=True,
                        added_at=utc_now_iso(),
                    )
                )
                db.commit()

    def list_watch_folders(self) -> list[dict[str, Any]]:
        with self.SessionLocal() as db:
            rows = db.query(WatchFolderRow).order_by(WatchFolderRow.added_at.asc()).all()
            return [
                {"id": r.id, "folder_path": r.folder_path, "enabled": r.enabled, "added_at": r.added_at}
                for r in rows
            ]

    def _log_activity(self, db: Session, project_id: str, action: str, detail: str = "") -> None:
        db.add(
            ActivityRow(
                id=str(uuid.uuid4()),
                project_id=project_id,
                action=action,
                detail=detail,
                created_at=utc_now_iso(),
            )
        )

    def upsert_from_asmproj(
        self,
        asmproj_path: Path,
        *,
        action: Optional[str] = None,
        mark_opened: bool = False,
    ) -> dict[str, Any]:
        asmproj_path = Path(asmproj_path).resolve()
        manifest, payload, _, thumb_bytes, _, _, _ = read_asmproj_raw(asmproj_path)
        thumb_path_str: Optional[str] = None
        if thumb_bytes:
            tp = self.thumb_cache_dir / f"{manifest.project_id}.png"
            tp.write_bytes(thumb_bytes)
            thumb_path_str = str(tp)

        step_cnt, part_cnt, seq_pct, unresolved_cnt, has_edits = _count_payload_metrics(manifest, payload)
        missing_src = (
            manifest.source_model.embed_mode == "linked"
            and bool(manifest.source_model.linked_path)
            and not Path(manifest.source_model.linked_path).exists()
        )
        file_size = asmproj_path.stat().st_size if asmproj_path.exists() else 0

        with self.SessionLocal() as db:
            row = db.get(ProjectRow, manifest.project_id)
            if row is None:
                # Also check if another row had the same file_path
                by_path = db.query(ProjectRow).filter(ProjectRow.file_path == str(asmproj_path)).first()
                if by_path:
                    db.delete(by_path)
                    db.flush()
                row = ProjectRow(
                    id=manifest.project_id,
                    name=manifest.name,
                    file_path=str(asmproj_path),
                    created_at=manifest.created_at,
                    modified_at=manifest.modified_at,
                )
                db.add(row)

            row.name = manifest.name
            row.file_path = str(asmproj_path)
            row.source_step_name = manifest.source_model.filename
            row.source_sha256 = manifest.source_model.sha256
            row.source_file_hash = manifest.source_model.file_hash
            row.created_at = manifest.created_at
            row.modified_at = manifest.modified_at
            if mark_opened:
                row.last_opened_at = utc_now_iso()
            row.step_count = step_cnt
            row.part_count = part_cnt
            row.sequenced_percent = seq_pct
            row.unresolved_count = unresolved_cnt
            row.save_count = manifest.save_count
            if thumb_path_str:
                row.thumbnail_path = thumb_path_str
            row.tags_json = json.dumps(manifest.tags)
            row.notes = manifest.notes or manifest.description
            row.file_size_bytes = file_size
            row.state = derive_project_state(
                file_exists=asmproj_path.exists(),
                is_archived=bool(row.is_archived),
                unresolved_count=unresolved_cnt,
                missing_source=missing_src,
                last_exported_at=row.last_exported_at,
                modified_at=manifest.modified_at,
                save_count=manifest.save_count,
                has_sequence_edits=has_edits,
            )
            if action:
                self._log_activity(db, row.id, action, str(asmproj_path.name))
            db.commit()
            db.refresh(row)
            return self._serialize_project(row)

    def record_export(
        self,
        project_id: Optional[str],
        source_file_hash: str,
        export_type: str,
        out_file_path: Path,
        settings_snapshot: dict[str, Any],
    ) -> None:
        now = utc_now_iso()
        with self.SessionLocal() as db:
            row = db.get(ProjectRow, project_id) if project_id else None
            if row is None and source_file_hash:
                row = (
                    db.query(ProjectRow)
                    .filter(ProjectRow.source_file_hash == source_file_hash, ProjectRow.trashed_at.is_(None))
                    .order_by(ProjectRow.modified_at.desc())
                    .first()
                )
            if row is None:
                return
            db.add(
                ExportRow(
                    id=str(uuid.uuid4()),
                    project_id=row.id,
                    export_type=export_type,
                    file_path=str(out_file_path),
                    exported_at=now,
                    settings_snapshot_json=json.dumps(settings_snapshot),
                )
            )
            row.last_exported_at = now
            row.state = derive_project_state(
                file_exists=Path(row.file_path).exists(),
                is_archived=bool(row.is_archived),
                unresolved_count=row.unresolved_count,
                missing_source=False,
                last_exported_at=now,
                modified_at=row.modified_at,
                save_count=row.save_count,
                has_sequence_edits=True,
            )
            self._log_activity(db, row.id, "exported", f"{export_type.upper()}: {out_file_path.name}")
            db.commit()

    def rescan_folders(self, extra_folders: Optional[list[Path]] = None) -> dict[str, Any]:
        """Scan watch folders for .asmproj files, detect moved/renamed files by UUID, and flag missing."""
        if extra_folders:
            for ef in extra_folders:
                self.add_watch_folder(ef)

        folders = [Path(w["folder_path"]) for w in self.list_watch_folders() if w["enabled"]]
        found_files: list[Path] = []
        for fld in folders:
            if fld.exists():
                found_files.extend(fld.rglob("*.asmproj"))

        seen_ids: set[str] = set()
        moved = 0
        updated = 0
        for fp in found_files:
            if fp.name.endswith(".recovery.asmproj"):
                continue
            try:
                with self.SessionLocal() as db:
                    manifest, _, _, _, _, _, _ = read_asmproj_raw(fp)
                    existing = db.get(ProjectRow, manifest.project_id)
                    if existing and existing.file_path != str(fp.resolve()):
                        moved += 1
                        self._log_activity(db, existing.id, "moved", f"{existing.file_path} -> {fp}")
                        db.commit()
                self.upsert_from_asmproj(fp)
                seen_ids.add(manifest.project_id)
                updated += 1
            except Exception:
                continue

        missing_count = 0
        with self.SessionLocal() as db:
            all_rows = db.query(ProjectRow).filter(ProjectRow.trashed_at.is_(None)).all()
            for row in all_rows:
                if row.id not in seen_ids and not Path(row.file_path).exists():
                    if row.state != "Missing":
                        row.state = "Missing"
                        self._log_activity(db, row.id, "missing", row.file_path)
                    missing_count += 1
            db.commit()

        return {"scanned_folders": len(folders), "indexed": updated, "moved": moved, "missing": missing_count}

    def rebuild_from_disk(self) -> dict[str, Any]:
        """Wipe index rows and rebuild cleanly from .asmproj files in watch folders."""
        with self.SessionLocal() as db:
            db.query(ExportRow).delete()
            db.query(ActivityRow).delete()
            db.query(ProjectRow).delete()
            db.commit()
        return self.rescan_folders()

    def _serialize_project(self, row: ProjectRow, include_details: bool = False) -> dict[str, Any]:
        outdated_export = bool(
            row.last_exported_at and row.modified_at > row.last_exported_at
        )
        data: dict[str, Any] = {
            "id": row.id,
            "name": row.name,
            "file_path": row.file_path,
            "state": row.state,
            "source_step_name": row.source_step_name,
            "source_sha256": row.source_sha256,
            "source_file_hash": row.source_file_hash,
            "created_at": row.created_at,
            "modified_at": row.modified_at,
            "last_opened_at": row.last_opened_at,
            "last_exported_at": row.last_exported_at,
            "outdated_export": outdated_export,
            "step_count": row.step_count,
            "part_count": row.part_count,
            "sequenced_percent": row.sequenced_percent,
            "unresolved_count": row.unresolved_count,
            "save_count": row.save_count,
            "thumbnail_path": row.thumbnail_path,
            "tags": json.loads(row.tags_json or "[]"),
            "notes": row.notes,
            "is_archived": row.is_archived,
            "trashed_at": row.trashed_at,
            "file_size_bytes": row.file_size_bytes,
        }
        if include_details:
            data["exports"] = [
                {
                    "id": ex.id,
                    "export_type": ex.export_type,
                    "file_path": ex.file_path,
                    "exported_at": ex.exported_at,
                    "is_outdated": row.modified_at > ex.exported_at,
                    "settings_snapshot": json.loads(ex.settings_snapshot_json or "{}"),
                }
                for ex in sorted(row.exports, key=lambda x: x.exported_at, reverse=True)
            ]
            data["activities"] = [
                {
                    "id": ac.id,
                    "action": ac.action,
                    "detail": ac.detail,
                    "created_at": ac.created_at,
                }
                for ac in sorted(row.activities, key=lambda x: x.created_at, reverse=True)[:50]
            ]
        return data

    def list_projects(
        self,
        *,
        include_trashed: bool = False,
        state_filter: Optional[str] = None,
        search: Optional[str] = None,
        sort_by: str = "modified_at",
    ) -> list[dict[str, Any]]:
        with self.SessionLocal() as db:
            q = db.query(ProjectRow)
            if not include_trashed:
                q = q.filter(ProjectRow.trashed_at.is_(None))
            if state_filter and state_filter != "All":
                q = q.filter(ProjectRow.state == state_filter)
            rows = q.all()

            items = [self._serialize_project(r) for r in rows]
            if search:
                s = search.lower().strip()
                items = [
                    it
                    for it in items
                    if s in it["name"].lower()
                    or s in it["source_step_name"].lower()
                    or s in it["notes"].lower()
                    or any(s in t.lower() for t in it["tags"])
                ]

            if sort_by == "name":
                items.sort(key=lambda x: x["name"].lower())
            elif sort_by == "created_at":
                items.sort(key=lambda x: x["created_at"], reverse=True)
            elif sort_by == "progress":
                items.sort(key=lambda x: x["sequenced_percent"], reverse=True)
            else:
                items.sort(key=lambda x: x["modified_at"], reverse=True)
            return items

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        with self.SessionLocal() as db:
            row = db.get(ProjectRow, project_id)
            if row is None:
                return None
            return self._serialize_project(row, include_details=True)

    def get_summary_and_activity(self) -> dict[str, Any]:
        today_prefix = datetime.now(timezone.utc).date().isoformat()
        with self.SessionLocal() as db:
            rows = db.query(ProjectRow).filter(ProjectRow.trashed_at.is_(None)).all()
            exports_cnt = db.query(ExportRow).count()
            acts = db.query(ActivityRow).order_by(ActivityRow.created_at.desc()).limit(25).all()
            proj_names = {r.id: r.name for r in rows}
            return {
                "total_projects": len(rows),
                "edited_today": sum(1 for r in rows if r.modified_at.startswith(today_prefix)),
                "needing_review": sum(1 for r in rows if r.state == "Needs review"),
                "total_exports": exports_cnt,
                "storage_bytes": sum(r.file_size_bytes for r in rows),
                "recent_activity": [
                    {
                        "id": a.id,
                        "project_id": a.project_id,
                        "project_name": proj_names.get(a.project_id, ""),
                        "action": a.action,
                        "detail": a.detail,
                        "created_at": a.created_at,
                    }
                    for a in acts
                ],
            }

    def update_metadata(
        self,
        project_id: str,
        *,
        name: Optional[str] = None,
        tags: Optional[list[str]] = None,
        notes: Optional[str] = None,
        is_archived: Optional[bool] = None,
    ) -> Optional[dict[str, Any]]:
        with self.SessionLocal() as db:
            row = db.get(ProjectRow, project_id)
            if row is None:
                return None
            if name is not None and name.strip() and name != row.name:
                old_name = row.name
                row.name = name.strip()
                self._log_activity(db, row.id, "renamed", f"{old_name} -> {row.name}")
            if tags is not None:
                row.tags_json = json.dumps(tags)
            if notes is not None:
                row.notes = notes
            if is_archived is not None:
                row.is_archived = is_archived
                self._log_activity(db, row.id, "archived" if is_archived else "unarchived")
            row.state = derive_project_state(
                file_exists=Path(row.file_path).exists(),
                is_archived=bool(row.is_archived),
                unresolved_count=row.unresolved_count,
                missing_source=False,
                last_exported_at=row.last_exported_at,
                modified_at=row.modified_at,
                save_count=row.save_count,
                has_sequence_edits=True,
            )
            db.commit()
            db.refresh(row)
            return self._serialize_project(row, include_details=True)

    def move_to_trash(self, project_id: str, trash_dir: Path) -> Optional[dict[str, Any]]:
        trash_dir.mkdir(parents=True, exist_ok=True)
        with self.SessionLocal() as db:
            row = db.get(ProjectRow, project_id)
            if row is None:
                return None
            src = Path(row.file_path)
            row.original_path = str(src)
            if src.exists():
                dest = trash_dir / src.name
                if dest.exists():
                    dest = trash_dir / f"{src.stem}_{uuid.uuid4().hex[:6]}{src.suffix}"
                shutil.move(str(src), str(dest))
                row.file_path = str(dest)
            row.trashed_at = utc_now_iso()
            self._log_activity(db, row.id, "trashed", row.name)
            db.commit()
            db.refresh(row)
            return self._serialize_project(row)

    def restore_from_trash(self, project_id: str) -> Optional[dict[str, Any]]:
        with self.SessionLocal() as db:
            row = db.get(ProjectRow, project_id)
            if row is None:
                return None
            cur = Path(row.file_path)
            if row.original_path and cur.exists():
                orig = Path(row.original_path)
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(cur), str(orig))
                row.file_path = str(orig)
            row.trashed_at = None
            row.original_path = None
            self._log_activity(db, row.id, "restored", row.name)
            db.commit()
            db.refresh(row)
            return self._serialize_project(row)

    def delete_permanently(self, project_id: str, delete_exports: bool = False) -> dict[str, Any]:
        removed_files: list[str] = []
        with self.SessionLocal() as db:
            row = db.get(ProjectRow, project_id)
            if row is None:
                return {"deleted": False, "removed_files": []}
            fp = Path(row.file_path)
            for cand in [fp, fp.with_name(fp.name + ".bak"), fp.with_name(fp.name + ".lock")]:
                if cand.exists():
                    cand.unlink()
                    removed_files.append(str(cand))
            if delete_exports:
                for ex in row.exports:
                    ep = Path(ex.file_path)
                    if ep.exists():
                        ep.unlink()
                        removed_files.append(str(ep))
            db.delete(row)
            db.commit()
        return {"deleted": True, "removed_files": removed_files}
