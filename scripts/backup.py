#!/usr/bin/env python3
"""Back up UrbanMine state and photos to one zip, and restore from it.

JSON mode reads DATA_FILE and UPLOAD_DIR (defaults under backend/). Postgres
mode reads DATABASE_URL (urbanmine_state + urbanmine_images) and needs psycopg,
which the backend already installs for Postgres.

    python scripts/backup.py [--out backups] [--keep 14] [--no-images]
    python scripts/backup.py --restore backups/urbanmine-backup-....zip --yes

Only generated photo names are restored, so a crafted archive cannot write
outside the uploads folder. See docs/OPERATIONS.md for the restore runbook.
"""
import argparse
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
UPLOAD_NAME = re.compile(r"[A-Za-z0-9]{1,40}\.jpg")
STATE_NAME = "state.json"


def default_data_file():
    return Path(os.getenv("DATA_FILE") or (BACKEND / "data.json"))


def default_upload_dir():
    return Path(os.getenv("UPLOAD_DIR") or (BACKEND / "uploads"))


def collect_json(data_file, upload_dir, include_images=True):
    state = {}
    data_file = Path(data_file)
    if data_file.exists():
        state = json.loads(data_file.read_text())
    images = {}
    if include_images:
        upload_dir = Path(upload_dir)
        if upload_dir.exists():
            for path in sorted(upload_dir.iterdir()):
                if path.is_file() and UPLOAD_NAME.fullmatch(path.name):
                    images[path.name] = path.read_bytes()
    return state, images


def collect_postgres(database_url, include_images=True):
    try:
        import psycopg
    except ImportError:
        raise SystemExit("psycopg is needed to back up Postgres: pip install 'psycopg[binary]'")
    with psycopg.connect(database_url, autocommit=True) as conn:
        row = conn.execute("SELECT data FROM urbanmine_state WHERE id = 1").fetchone()
        state = {}
        if row:
            state = row[0] if isinstance(row[0], dict) else json.loads(row[0])
        images = {}
        if include_images:
            try:
                rows = conn.execute("SELECT id, bytes FROM urbanmine_images").fetchall()
            except Exception:
                rows = []  # table is created lazily on first image save
            images = {fid: bytes(raw) for fid, raw in rows if UPLOAD_NAME.fullmatch(fid)}
    return state, images


def write_archive(out_dir, state, images, now=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    target = out_dir / f"urbanmine-backup-{stamp}.zip"
    suffix = 2
    while target.exists():
        target = out_dir / f"urbanmine-backup-{stamp}-{suffix}.zip"
        suffix += 1
    tmp = target.with_name(target.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(STATE_NAME, json.dumps(state, indent=2))
        for fid, raw in sorted(images.items()):
            if UPLOAD_NAME.fullmatch(fid):
                zf.writestr(f"uploads/{fid}", raw)
    os.replace(tmp, target)
    return target


def prune_backups(out_dir, keep):
    if keep <= 0:
        return []
    archives = sorted(Path(out_dir).glob("urbanmine-backup-*.zip"))
    removed = []
    for old in archives[:-keep]:
        old.unlink()
        removed.append(old)
    return removed


def make_backup(out_dir, data_file=None, upload_dir=None, database_url=None,
                include_images=True, keep=0, now=None):
    if database_url is None:
        database_url = (os.getenv("DATABASE_URL") or "").strip()
    if database_url:
        state, images = collect_postgres(database_url, include_images)
    else:
        state, images = collect_json(
            data_file or default_data_file(),
            upload_dir or default_upload_dir(),
            include_images=include_images,
        )
    target = write_archive(out_dir, state, images, now=now)
    removed = prune_backups(out_dir, keep)
    return target, removed


def restore_backup(archive, data_file=None, upload_dir=None, database_url=None):
    """Write an archive back to the store. Returns (state, image_count)."""
    if database_url is None:
        database_url = (os.getenv("DATABASE_URL") or "").strip()
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        if STATE_NAME not in names:
            raise ValueError("not an UrbanMine backup: state.json missing")
        state = json.loads(zf.read(STATE_NAME))
        images = {}
        for name in names:
            if not name.startswith("uploads/"):
                continue
            fid = name[len("uploads/"):]
            if "/" in fid or "\\" in fid or not UPLOAD_NAME.fullmatch(fid):
                continue
            images[fid] = zf.read(name)

    if database_url:
        try:
            import psycopg
            from psycopg.types.json import Jsonb
        except ImportError:
            raise SystemExit("psycopg is needed to restore Postgres: pip install 'psycopg[binary]'")
        with psycopg.connect(database_url, autocommit=True) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS urbanmine_state ("
                "id INTEGER PRIMARY KEY, data JSONB NOT NULL, "
                "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
            conn.execute(
                "INSERT INTO urbanmine_state (id, data) VALUES (1, %s) "
                "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()",
                (Jsonb(state),),
            )
            if images:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS urbanmine_images ("
                    "id TEXT PRIMARY KEY, bytes BYTEA NOT NULL, "
                    "content_type TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
                for fid, raw in images.items():
                    conn.execute(
                        "INSERT INTO urbanmine_images (id, bytes, content_type) "
                        "VALUES (%s, %s, 'image/jpeg') "
                        "ON CONFLICT (id) DO UPDATE SET bytes = EXCLUDED.bytes",
                        (fid, raw),
                    )
        return state, len(images)

    data_file = Path(data_file or default_data_file())
    upload_dir = Path(upload_dir or default_upload_dir())
    upload_dir.mkdir(parents=True, exist_ok=True)
    tmp = data_file.with_name(data_file.name + ".restore.tmp")
    tmp.write_text(json.dumps(state, indent=2))
    os.replace(tmp, data_file)
    for fid, raw in images.items():
        (upload_dir / fid).write_bytes(raw)
    return state, len(images)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Back up or restore UrbanMine state.")
    parser.add_argument("--out", default=str(ROOT / "backups"), help="backup directory")
    parser.add_argument("--keep", type=int, default=14, help="keep this many newest archives (0 = all)")
    parser.add_argument("--no-images", action="store_true", help="skip photos")
    parser.add_argument("--restore", metavar="ZIP", help="restore from this archive")
    parser.add_argument("--yes", action="store_true", help="confirm restore without a prompt")
    args = parser.parse_args(argv)

    if args.restore:
        if not args.yes:
            if not sys.stdin.isatty():
                print("Refusing to restore without --yes in a non-interactive shell.", file=sys.stderr)
                return 2
            answer = input(f"Overwrite the store from {args.restore}? [y/N] ").strip().lower()
            if answer not in {"y", "yes"}:
                print("Aborted.")
                return 1
        state, count = restore_backup(args.restore)
        print(f"Restored {len(state.get('listings', []))} listings, "
              f"{len(state.get('users', []))} users and {count} photos.")
        return 0

    target, removed = make_backup(
        args.out, include_images=not args.no_images, keep=args.keep,
    )
    with zipfile.ZipFile(target) as zf:
        state = json.loads(zf.read(STATE_NAME))
        photos = sum(1 for n in zf.namelist() if n.startswith("uploads/"))
    print(f"Backup written: {target}")
    print(f"{len(state.get('listings', []))} listings, "
          f"{len(state.get('users', []))} users, {photos} photos.")
    for old in removed:
        print(f"Pruned older backup: {old}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
