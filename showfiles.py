"""Rotating local backups and offline show transfer. Standard library only."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import show_validation

FILES = ("config.json", "presets.json", "nodes.json", "looks.json", "chasers.json", "timelines.json", "light_types.json")
ROOT = Path(__file__).resolve().parent / "config"


def backup(path, *, required=False):
    if path.name not in FILES or not path.is_file():
        return
    folder = path.parent / "backups"
    try:
        folder.mkdir(exist_ok=True)
        dest = folder / f"{path.stem}-{time.time_ns()}.json"
        with tempfile.NamedTemporaryFile(dir=folder, delete_on_close=False) as stage:
            with path.open("rb") as source:
                shutil.copyfileobj(source, stage)
            stage.close()
            os.replace(stage.name, dest)
        for old in sorted(folder.glob(f"{path.stem}-[0-9]*.json"))[:-20]:
            if old.stem[len(path.stem)+1:].isdigit():
                old.unlink()
        return dest
    except OSError as exc:
        if required:
            raise
        print(f"Backup failed for {path.name}: {exc}")


def project_data(root):
    files = {}
    for name in FILES:
        path = root / name
        if path.is_file():
            value = json.loads(path.read_text(encoding="utf-8"))
            if name == "config.json":
                value.pop("server", None)
                value.pop("output", None)
                value.pop("qlc", None)
            files[name] = value
    return {"light_controller": 1, "files": files}


def export_show(root, target):
    data = project_data(root)
    with target.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)


def project_versions(root):
    folder = root / "backups"
    return sorted((p for p in folder.glob("project-*.json")
                   if p.stem[8:].isdigit() and p.is_file() and not p.is_symlink()), reverse=True)


def checkpoint(root, *, force=False):
    """Capture saved libraries on the saver thread, at most once per 15 minutes."""
    if not all((root / name).is_file() for name in ("config.json", "timelines.json")):
        return
    versions = project_versions(root)
    stamp = time.time_ns()
    if not force and versions and 0 <= stamp - int(versions[0].stem[8:]) < 900_000_000_000:
        return
    folder = root / "backups"
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / f"project-{stamp}.json"
        export_show(root, path)
        read_project(path)
        os.replace(path, folder / path.name)
    for old in versions[9:]:
        old.unlink(missing_ok=True)


def stage_version(root, key):
    source = next((p for p in project_versions(root) if p.stem[8:] == key), None)
    if not source or source.stat().st_size > show_validation.MAX_TRANSFER:
        raise ValueError("Project backup unavailable.")
    stage_project(root, source.read_bytes())


def read_project(source):
    if source.stat().st_size > show_validation.MAX_TRANSFER:
        raise ValueError("Show exceeds 32 MiB")
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid show")
    files = data.get("files")
    if data.get("light_controller") != 1 or not isinstance(files, dict) or not files:
        raise ValueError("Invalid show")
    for name, value in files.items():
        if name not in FILES or not isinstance(value, list if name in ("looks.json", "chasers.json", "light_types.json") else dict):
            raise ValueError(f"Invalid file: {name}")
        show_validation.library(name, value)
    return files


def stage_project(root, body):
    pending = root / "pending-project.json"
    with tempfile.TemporaryDirectory(dir=root) as folder:
        staged = Path(folder) / pending.name
        staged.write_bytes(body)
        files = read_project(staged)
        if not {"config.json", "timelines.json"} <= files.keys():
            raise ValueError("A project needs configuration and timelines.")
        os.replace(staged, pending)


def apply_pending(root):
    pending = root / "pending-project.json"
    if pending.is_file():
        import_show(root, pending)
        pending.unlink()


def import_show(root, source):
    files = read_project(source)
    if "config.json" in files:
        path = root / "config.json"
        current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for key in ("server", "output", "qlc"):
            files["config.json"].pop(key, None)
            if key in current:
                files["config.json"][key] = current[key]
    root.mkdir(parents=True, exist_ok=True)
    # Stage and back up the entire set before replacing the first file.
    with tempfile.TemporaryDirectory(dir=root) as folder:
        staged = Path(folder)
        previous = {}
        for name, value in files.items():
            (staged / name).write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")
            previous[name] = backup(root / name, required=True)
        replaced = []
        try:
            for name in files:
                os.replace(staged / name, root / name)
                replaced.append(name)
        except OSError:
            for name in reversed(replaced):
                if previous[name] is None:
                    (root / name).unlink()
                else:
                    shutil.copyfile(previous[name], staged / name)
                    os.replace(staged / name, root / name)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Transfer trusted shows with Light Controller closed.")
    parser.add_argument("action", choices=("export", "import"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    if args.action == "export":
        export_show(ROOT, args.file)
    elif args.replace:
        import_show(ROOT, args.file)
    else:
        parser.error("Import replaces included files. Close the controller and add --replace.")
