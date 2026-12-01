"""Versioned Hermes skills: bundled library, drafting, isolated validation,
approval-gated install and rollback."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from . import hermes
from .config import SETTINGS
from .storage import get_skill, list_skills, now_iso, upsert_skill

ROOT = Path(__file__).resolve().parent.parent
BUNDLED_DIR = ROOT / "skills"
DRAFT_DIR = SETTINGS.data_dir / "skill_drafts"
INSTALL_DIR = SETTINGS.data_dir / "skills_installed"


def _slug(text: str) -> str:
    keep = "".join(c.lower() if c.isalnum() else "-" for c in text)
    return "-".join(p for p in keep.split("-") if p)[:60] or "skill"


def _read_manifest(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def bundled() -> list[dict[str, Any]]:
    out = []
    if BUNDLED_DIR.exists():
        for d in sorted(BUNDLED_DIR.iterdir()):
            if d.is_dir():
                man = _read_manifest(d)
                if man:
                    out.append({"path": str(d), **man})
    return out


def seed_bundled() -> int:
    """Register the bundled skills as installed versions (idempotent)."""
    count = 0
    for man in bundled():
        upsert_skill({"name": man["name"], "version": man["version"], "status": "installed",
                      "path": man["path"], "manifest": man,
                      "test_report": {"bundled": True, "passed": True},
                      "created_at": now_iso(), "notes": "bundled with the QACP server"})
        count += 1
    return count


def list_all() -> dict[str, Any]:
    return {"bundled": bundled(), "registry": list_skills()}


def draft(name: str, description: str, category: str = "energy") -> dict[str, Any]:
    if not name.strip():
        raise ValueError("name is required")
    if not description.strip():
        raise ValueError("description is required")
    spec = hermes.draft_skill_spec(name.strip()[:80], description.strip()[:600], category)
    slug = _slug(name)
    version = str(spec.get("manifest", {}).get("version", "0.1.0"))
    folder = DRAFT_DIR / f"{slug}-{version}"
    if folder.exists():
        folder = DRAFT_DIR / f"{slug}-{version}-{uuid.uuid4().hex[:6]}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "skill.py").write_text(spec.get("code", ""), encoding="utf-8")
    (folder / "test_skill.py").write_text(spec.get("tests", ""), encoding="utf-8")
    (folder / "example.json").write_text(json.dumps(spec.get("example", {}), indent=2), encoding="utf-8")
    manifest = {**spec.get("manifest", {}), "name": name.strip(), "version": version,
                "category": category, "description": description.strip(),
                "generated_by": spec.get("source", "hermes"),
                "model": spec.get("model", "none"), "created_at": now_iso(),
                "license": "proprietary (OneNess Technologies)"}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    upsert_skill({"name": manifest["name"], "version": version, "status": "draft",
                  "path": str(folder), "manifest": manifest, "test_report": {},
                  "created_at": now_iso(),
                  "notes": f"drafted by {spec.get('source')} ({spec.get('model')})"})
    return {"draft": {"name": manifest["name"], "version": version, "path": str(folder),
                      "files": sorted(p.name for p in folder.iterdir()),
                      "manifest": manifest, "status": "draft"},
            "generated_by": spec.get("source"), "model": spec.get("model"),
            "note": "draft only; call validate_skill, then install_approved_skill"}


def _find_dir(name: str, version: str) -> Path:
    rec = get_skill(name, version)
    if rec and rec.get("path") and Path(rec["path"]).exists():
        return Path(rec["path"])
    for base in (DRAFT_DIR, INSTALL_DIR):
        if not base.exists():
            continue
        for d in sorted(base.iterdir(), reverse=True):
            man = _read_manifest(d)
            if man and man.get("name") == name and (not version or man.get("version") == version):
                return d
            if d.is_dir():
                for sub in d.glob("*/manifest.json"):
                    man = _read_manifest(sub.parent)
                    if man and man.get("name") == name and (not version or man.get("version") == version):
                        return sub.parent
    raise ValueError(f"skill '{name}' {version or ''} not found")


def validate(name: str, version: str = "") -> dict[str, Any]:
    folder = _find_dir(name, version)
    test_file = folder / "test_skill.py"
    if not test_file.exists():
        raise ValueError("draft has no test_skill.py")
    work = SETTINGS.data_dir / "skill_validation" / uuid.uuid4().hex[:10]
    work.mkdir(parents=True, exist_ok=True)
    shutil.copy2(folder / "skill.py", work / "skill.py")
    shutil.copy2(test_file, work / "test_skill.py")
    if (folder / "example.json").exists():
        shutil.copy2(folder / "example.json", work / "example.json")
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(work),
           "PYTHONDONTWRITEBYTECODE": "1", "QACP_SANDBOX": "1"}
    if sys.platform == "win32":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "C:\\Windows")
    limits = {"max_seconds": 20, "max_output_bytes": 20000}
    try:
        proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "test_skill.py"],
                              cwd=str(work), env=env, capture_output=True, text=True,
                              timeout=limits["max_seconds"])
        output = (proc.stdout + proc.stderr)[-limits["max_output_bytes"]:]
        passed = proc.returncode == 0
    except subprocess.TimeoutExpired:
        output, passed = "validation timed out after 20s", False
    report = {"passed": passed, "returncode": 0 if passed else 1, "output_tail": output[-4000:],
              "isolation": {"secrets_removed": True,
                            "note": "clean temp dir, scrubbed environment, 20s limit; Python "
                                    "cannot be fully network-isolated without a container"},
              "limits": limits, "ran_at": now_iso()}
    rec = get_skill(name, version)
    upsert_skill({"name": name, "version": rec["version"] if rec else version or "0.1.0",
                  "status": "validated" if passed else "rejected", "path": str(folder),
                  "manifest": rec["manifest"] if rec else _read_manifest(folder) or {},
                  "test_report": report, "created_at": now_iso(),
                  "notes": "isolated validation passed" if passed else "isolated validation failed"})
    shutil.rmtree(work, ignore_errors=True)
    return {"name": name, "version": rec["version"] if rec else version, **report}


def install(name: str, version: str = "") -> dict[str, Any]:
    rec = get_skill(name, version)
    if not rec:
        raise ValueError(f"skill '{name}' not found in the registry")
    report = rec.get("test_report") or {}
    if rec["status"] not in {"validated", "installed"} and not report.get("passed"):
        raise ValueError("skill must pass validate_skill before install")
    folder = Path(rec["path"])
    dest = INSTALL_DIR / _slug(name) / rec["version"]
    dest.mkdir(parents=True, exist_ok=True)
    for f in ("skill.py", "test_skill.py", "manifest.json", "example.json"):
        if (folder / f).exists():
            shutil.copy2(folder / f, dest / f)
    previous = None
    for other in list_skills():
        if other["name"] == name and other["status"] == "installed" and other["version"] != rec["version"]:
            previous = other["version"]
            upsert_skill({**other, "status": "rolled_back", "notes": f"superseded by {rec['version']}"})
    upsert_skill({**rec, "status": "installed", "path": str(dest), "notes": f"installed at {now_iso()}"})
    (INSTALL_DIR / _slug(name) / "current.json").write_text(json.dumps(
        {"name": name, "version": rec["version"], "previous": previous,
         "installed_at": now_iso()}), encoding="utf-8")
    return {"name": name, "version": rec["version"], "status": "installed",
            "path": str(dest), "previous_version": previous}


def rollback(name: str) -> dict[str, Any]:
    current_file = INSTALL_DIR / _slug(name) / "current.json"
    if not current_file.exists():
        raise ValueError(f"no install record for '{name}'")
    cur = json.loads(current_file.read_text(encoding="utf-8"))
    prev = cur.get("previous")
    if not prev:
        raise ValueError("no previous version to roll back to")
    prev_rec = get_skill(name, prev)
    if not prev_rec:
        raise ValueError(f"previous version {prev} missing from the registry")
    upsert_skill({**get_skill(name, cur["version"]), "status": "rolled_back",
                  "notes": f"rolled back to {prev} at {now_iso()}"})
    upsert_skill({**prev_rec, "status": "installed",
                  "notes": f"restored by rollback at {now_iso()}"})
    current_file.write_text(json.dumps({"name": name, "version": prev,
                                        "previous": cur["version"], "installed_at": now_iso()}),
                            encoding="utf-8")
    return {"name": name, "rolled_back_from": cur["version"],
            "installed_version": prev, "status": "installed"}


def run_installed(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Execute an installed skill module in-process after approval."""
    rec = get_skill(name)
    if not rec or rec["status"] != "installed":
        raise ValueError(f"skill '{name}' is not installed")
    folder = Path(rec["path"])
    if not folder.exists():
        folder = next((Path(b["path"]) for b in bundled() if b["name"] == name), folder)
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"qacp_skill_{_slug(name)}", folder / "skill.py")
    if spec is None or spec.loader is None:
        raise ValueError("skill module could not be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "run"):
        raise ValueError("skill module has no run(payload) function")
    result = module.run(payload)
    if not isinstance(result, dict):
        raise ValueError("skill run() must return a dict")
    return result

