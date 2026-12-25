#!/usr/bin/env python3
"""Create, verify and restore local RF983 media-library backups."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import stat
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

FORMAT = "rf983-media-backup-v1"
CHUNK_SIZE = 1024 * 1024
MAX_FILES = 100_000
MAX_TOTAL_BYTES = 2 * 1024**4


def _file_identity(info: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        info.st_dev, info.st_ino, info.st_size,
        info.st_mtime_ns, info.st_ctime_ns, stat.S_IMODE(info.st_mode),
    )


def _open_media_file(path: Path) -> tuple[int, tuple[int, int, int, int, int, int]]:
    """Open one regular media file without following a final-component symlink."""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"media source changed to a non-regular file: {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        identity = _file_identity(opened)
        if not stat.S_ISREG(opened.st_mode) or identity != _file_identity(before):
            raise ValueError(f"media source changed while opening: {path.name}")
        return descriptor, identity
    except Exception:
        os.close(descriptor)
        raise


def _stable_media_digest(path: Path) -> tuple[str, int, tuple[int, int, int, int, int, int]]:
    descriptor, identity = _open_media_file(path)
    try:
        digest = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(descriptor, CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
        after = os.fstat(descriptor)
        current_path = path.lstat()
        if (_file_identity(after) != identity
                or _file_identity(current_path) != identity
                or size != after.st_size):
            raise ValueError(f"media source changed while hashing: {path.name}")
        return digest.hexdigest(), size, identity
    finally:
        os.close(descriptor)


def _add_stable_media_file(
    archive: tarfile.TarFile,
    path: Path,
    arcname: str,
    expected_identity: tuple[int, int, int, int, int, int],
) -> None:
    """Archive the same regular file that was hashed for the manifest."""
    descriptor, identity = _open_media_file(path)
    try:
        if identity != expected_identity:
            raise ValueError(f"media source was replaced after hashing: {path.name}")
        info = os.fstat(descriptor)
        member = tarfile.TarInfo(arcname)
        member.size = info.st_size
        member.mode = stat.S_IMODE(info.st_mode)
        member.mtime = int(info.st_mtime)
        with os.fdopen(os.dup(descriptor), "rb") as stream:
            archive.addfile(member, stream)
        after = os.fstat(descriptor)
        current_path = path.lstat()
        if (_file_identity(after) != expected_identity
                or _file_identity(current_path) != expected_identity):
            raise ValueError(f"media source changed while archiving: {path.name}")
    finally:
        os.close(descriptor)


def _media_files(source: Path) -> tuple[Path, list[Path]]:
    if source.is_symlink():
        raise ValueError("media root must not be a symbolic link")
    root = source.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("media source must be a directory")
    files: list[Path] = []
    def walk_error(error: OSError) -> None:
        raise error

    for current, directories, names in os.walk(root, followlinks=False, onerror=walk_error):
        current_path = Path(current)
        for name in list(directories):
            path = current_path / name
            if path.is_symlink():
                raise ValueError(f"symbolic links are not allowed in media: {path.relative_to(root)}")
            if not path.is_dir():
                raise ValueError(f"non-directory entry in media tree: {path.relative_to(root)}")
        for name in names:
            path = current_path / name
            if path.is_symlink():
                raise ValueError(f"symbolic links are not allowed in media: {path.relative_to(root)}")
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"only regular media files can be backed up: {path.relative_to(root)}")
            files.append(path)
    files.sort(key=lambda item: item.relative_to(root).as_posix())
    if len(files) > MAX_FILES:
        raise ValueError("media library exceeds the 100,000-file safety limit")
    total = sum(path.stat().st_size for path in files)
    if total > MAX_TOTAL_BYTES:
        raise ValueError("media library exceeds the 2 TiB safety limit")
    return root, files


def _media_tree_identity(root: Path) -> tuple[tuple[str, str, tuple[int, int, int, int, int, int]], ...]:
    """Capture every directory and file identity in the media tree."""
    entries: list[tuple[str, str, tuple[int, int, int, int, int, int]]] = []
    root_info = root.lstat()
    if not stat.S_ISDIR(root_info.st_mode):
        raise ValueError("media root changed to a non-directory")
    entries.append(("d", ".", _file_identity(root_info)))
    def walk_error(error: OSError) -> None:
        raise error

    for current, directories, names in os.walk(root, followlinks=False, onerror=walk_error):
        current_path = Path(current)
        directories.sort()
        names.sort()
        for name in directories:
            path = current_path / name
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"media directory changed during backup: {path.relative_to(root)}")
            entries.append(("d", path.relative_to(root).as_posix(), _file_identity(info)))
        for name in names:
            path = current_path / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"media file changed during backup: {path.relative_to(root)}")
            entries.append(("f", path.relative_to(root).as_posix(), _file_identity(info)))
    return tuple(entries)


def _safe_member_name(name: str) -> bool:
    if not name or "\\" in name or name.startswith("/"):
        return False
    path = PurePosixPath(name)
    return len(path.parts) >= 2 and not any(part in {"", ".", ".."} for part in path.parts) and path.parts[:1] == ("media",)


def verify_media_backup(bundle: Path) -> dict:
    with tarfile.open(bundle, mode="r:") as archive:
        members = archive.getmembers()
        if len(members) > MAX_FILES + 1:
            raise ValueError("media archive exceeds the member-count safety limit")
        names = [member.name for member in members]
        if len(names) != len(set(names)):
            raise ValueError("media archive contains duplicate member names")
        manifest_members = [member for member in members if member.name == "manifest.json"]
        if len(manifest_members) != 1 or not manifest_members[0].isfile():
            raise ValueError("media archive must contain exactly one regular manifest.json")
        if manifest_members[0].size > 16 * 1024 * 1024:
            raise ValueError("media manifest exceeds the 16 MiB safety limit")
        media_members = [member for member in members if member.name != "manifest.json"]
        for member in media_members:
            if not member.isfile() or not _safe_member_name(member.name):
                raise ValueError("media archive contains an unsafe or unsupported member")
            if member.size < 0:
                raise ValueError("media archive contains an invalid file size")
        total_size = sum(member.size for member in media_members)
        if total_size > MAX_TOTAL_BYTES:
            raise ValueError("media archive exceeds the 2 TiB safety limit")
        stream = archive.extractfile(manifest_members[0])
        if stream is None:
            raise ValueError("media manifest cannot be read")
        try:
            manifest = json.loads(stream.read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("media manifest is not valid UTF-8 JSON") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise ValueError("unsupported media backup format")
        entries = manifest.get("files")
        if not isinstance(entries, list) or len(entries) != len(media_members):
            raise ValueError("media manifest file list is incomplete")
        expected: dict[str, dict] = {}
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("invalid media manifest entry")
            name, digest, size = item.get("path"), item.get("sha256"), item.get("bytes")
            if not isinstance(name, str) or not _safe_member_name(name):
                raise ValueError("unsafe path in media manifest")
            if name in expected:
                raise ValueError("duplicate path in media manifest")
            if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise ValueError("invalid media checksum in manifest")
            if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                raise ValueError("invalid media file size in manifest")
            expected[name] = {"sha256": digest, "bytes": size}
        if set(expected) != {member.name for member in media_members}:
            raise ValueError("media archive and manifest paths do not match")
        for member in media_members:
            metadata = expected[member.name]
            if member.size != metadata["bytes"]:
                raise ValueError(f"media size mismatch: {member.name}")
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"media member cannot be read: {member.name}")
            digest = hashlib.sha256()
            count = 0
            with source:
                for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
                    digest.update(chunk)
                    count += len(chunk)
            if count != metadata["bytes"] or digest.hexdigest() != metadata["sha256"]:
                raise ValueError(f"media checksum mismatch: {member.name}")
        file_count = manifest.get("file_count")
        manifest_total = manifest.get("total_bytes")
        if isinstance(file_count, bool) or not isinstance(file_count, int) or file_count != len(media_members):
            raise ValueError("media manifest file count does not match")
        if isinstance(manifest_total, bool) or not isinstance(manifest_total, int) or manifest_total != total_size:
            raise ValueError("media manifest total size does not match")
        return manifest


def create_media_backup(source: Path, destination: Path, keep: int = 4) -> Path:
    if keep < 1:
        raise ValueError("keep must be at least 1")
    root, files = _media_files(source)
    initial_tree_identity = _media_tree_identity(root)
    listed_files = {path.relative_to(root).as_posix() for path in files}
    snapshotted_files = {
        name for kind, name, _identity in initial_tree_identity if kind == "f"
    }
    if listed_files != snapshotted_files:
        raise ValueError("media file inventory changed before backup snapshot")
    if destination.is_symlink():
        raise ValueError("media backup destination must not be a symbolic link")
    destination_root = destination.resolve()
    if destination_root == root or root in destination_root.parents:
        raise ValueError("media backup destination must be outside the media source")
    destination.mkdir(parents=True, exist_ok=True)
    entries = []
    source_identities = []
    for path in files:
        digest, size, identity = _stable_media_digest(path)
        entries.append({
            "path": "media/" + path.relative_to(root).as_posix(),
            "sha256": digest,
            "bytes": size,
        })
        source_identities.append(identity)
    manifest = {
        "format": FORMAT,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "file_count": len(entries),
        "total_bytes": sum(item["bytes"] for item in entries),
        "files": entries,
    }
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = destination / f"rf983-media-{stamp}.tar"
    descriptor, temporary_name = tempfile.mkstemp(prefix=".rf983-media-", suffix=".tmp", dir=destination)
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with tarfile.open(temporary, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for path, item, identity in zip(files, entries, source_identities):
                _add_stable_media_file(archive, path, item["path"], identity)
            raw_manifest = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            info = tarfile.TarInfo("manifest.json")
            info.size = len(raw_manifest)
            info.mode = 0o600
            info.mtime = int(datetime.now(timezone.utc).timestamp())
            archive.addfile(info, io.BytesIO(raw_manifest))
        os.chmod(temporary, 0o600)
        # Reject additions, removals, renames, directory changes or file
        # replacement during the backup window before publishing any archive.
        if _media_tree_identity(root) != initial_tree_identity:
            raise ValueError("media tree changed while backup was being created")
        # Verify the actual archive before publishing it atomically.
        verify_media_backup(temporary)
        if _media_tree_identity(root) != initial_tree_identity:
            raise ValueError("media tree changed while backup archive was being verified")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    backups = sorted(destination.glob("rf983-media-*.tar"))
    for old in backups[:-keep]:
        old.unlink()
    return target


def restore_media_backup(bundle: Path, destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("restore destination already exists; choose a new empty path")
    manifest = verify_media_backup(bundle)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.rf983-restore-", dir=destination.parent))
    try:
        with tarfile.open(bundle, mode="r:") as archive:
            for member in archive.getmembers():
                if member.name == "manifest.json":
                    continue
                relative = PurePosixPath(member.name).relative_to("media")
                target = staging.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError(f"cannot read media member: {member.name}")
                with source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=CHUNK_SIZE)
                os.chmod(target, 0o640)
        restored_files = [path for path in staging.rglob("*") if path.is_file()]
        if len(restored_files) != manifest["file_count"]:
            raise ValueError("restored media tree is incomplete")
        os.chmod(staging, 0o750)
        os.replace(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create", help="create an uncompressed local media archive")
    create.add_argument("--source", default=os.environ.get("RF983_MEDIA_ROOT", "/var/lib/rf983/media"))
    create.add_argument("--destination", default=os.environ.get("RF983_MEDIA_BACKUP_DIR", "/var/backups/rf983/media"))
    create.add_argument("--keep", type=int, default=4)
    verify = subparsers.add_parser("verify", help="verify archive paths, sizes and SHA-256 checksums")
    verify.add_argument("bundle")
    restore = subparsers.add_parser("restore", help="restore into a new destination directory")
    restore.add_argument("bundle")
    restore.add_argument("--destination", required=True)
    args = parser.parse_args()
    try:
        if args.command == "create":
            result = create_media_backup(Path(args.source), Path(args.destination), args.keep)
            print(f"Media backup created: {result}")
        elif args.command == "verify":
            report = verify_media_backup(Path(args.bundle))
            print(f"Media backup verified: {report['file_count']} files, {report['total_bytes']} bytes")
        else:
            restore_media_backup(Path(args.bundle), Path(args.destination))
            print("Media backup verified and restored to a new directory.")
    except (OSError, ValueError, KeyError, tarfile.TarError) as exc:
        print(f"Media backup failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
