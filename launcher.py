"""Local hot-update launcher for BTC 5M Quant Simulator (stdlib only).

Keeps heavy third-party dependencies (Python, numpy, scipy, web3, predict_sdk)
inside the PyInstaller EXE while automatically syncing and loading updated local
.py source files from APP_ROOT into a content-addressed snapshot directory on
every launch. Falls back cleanly to the previous snapshot or built-in frozen
modules if a source file has a syntax error or if source files are absent.
"""
import hashlib
import importlib.abc
import importlib.util
import json
import multiprocessing
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

APP_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
HOT_ROOT = (
    Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share")))
    / "BTCReplay"
    / "hot_runtime"
)
EXCLUDED_FILES = {"launcher.py", "config.py", "config.example.py"}
EXCLUDED_DIRS = {
    "__pycache__",
    "assets",
    "有效策略",
    "淘汰策略",
    ".git",
    "venv",
    ".venv",
    "build",
    "dist",
    "recorded_data",
}
ENV_RUNTIME_DIR = "BTC_HOT_RUNTIME_DIR"


class _LocalFirstFinder(importlib.abc.MetaPathFinder):
    """Meta-path finder placed before PyiFrozenImporter to load hot-updated .py files."""

    def __init__(self, runtime_dir: Path):
        self.runtime_dir = Path(runtime_dir).resolve()
        self._modules: dict[str, tuple[Path, bool]] = {}
        self._scan()

    def _scan(self) -> None:
        if not self.runtime_dir.is_dir():
            return
        for entry in sorted(self.runtime_dir.iterdir(), key=lambda p: p.name):
            if entry.is_file() and entry.suffix == ".py":
                self._modules[entry.stem] = (entry, False)
            elif (
                entry.is_dir()
                and entry.name not in EXCLUDED_DIRS
                and (entry / "__init__.py").is_file()
            ):
                self._scan_package(entry, entry.name)

    def _scan_package(self, pkg_dir: Path, pkg_name: str) -> None:
        init_py = pkg_dir / "__init__.py"
        if init_py.is_file():
            self._modules[pkg_name] = (init_py, True)
        for entry in sorted(pkg_dir.iterdir(), key=lambda p: p.name):
            if entry.name == "__pycache__":
                continue
            if entry.is_file() and entry.suffix == ".py" and entry.name != "__init__.py":
                self._modules[f"{pkg_name}.{entry.stem}"] = (entry, False)
            elif entry.is_dir() and (entry / "__init__.py").is_file():
                self._scan_package(entry, f"{pkg_name}.{entry.name}")

    def find_spec(self, fullname, path, target=None):
        info = self._modules.get(fullname)
        if info is None:
            return None
        file_path, is_pkg = info
        return importlib.util.spec_from_file_location(
            fullname,
            str(file_path),
            submodule_search_locations=[str(file_path.parent)] if is_pkg else None,
        )


def install_local_runtime(runtime_dir: Path) -> None:
    """Install _LocalFirstFinder at sys.meta_path[0] ahead of PyiFrozenImporter."""
    resolved = Path(runtime_dir).resolve()
    resolved_str = str(resolved)
    sys.meta_path[:] = [
        f
        for f in sys.meta_path
        if not (isinstance(f, _LocalFirstFinder) and f.runtime_dir == resolved)
    ]
    sys.meta_path.insert(0, _LocalFirstFinder(resolved))
    if resolved_str in sys.path:
        sys.path.remove(resolved_str)
    sys.path.insert(0, resolved_str)


def _scan_source_files(source_dir: Path) -> dict[str, Path]:
    """Return {relative_posix_path: absolute_path} for local app Python sources."""
    files: dict[str, Path] = {}
    if not source_dir.is_dir():
        return files
    for entry in sorted(source_dir.iterdir(), key=lambda p: p.name):
        if entry.is_file() and entry.suffix == ".py" and entry.name not in EXCLUDED_FILES:
            files[entry.name] = entry
        elif (
            entry.is_dir()
            and entry.name not in EXCLUDED_DIRS
            and (entry / "__init__.py").is_file()
        ):
            for py in sorted(entry.rglob("*.py"), key=lambda p: p.as_posix()):
                if "__pycache__" in py.parts:
                    continue
                files[py.relative_to(source_dir).as_posix()] = py
    return files


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_manifest(hot_root: Path) -> dict:
    manifest_path = hot_root / "manifest.json"
    if not manifest_path.is_file():
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_manifest(hot_root: Path, data: dict) -> None:
    hot_root.mkdir(parents=True, exist_ok=True)
    target = hot_root / "manifest.json"
    tmp = hot_root / f".manifest.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def _valid_build_dir(builds_dir: Path, build_hash: str | None) -> Path | None:
    if not build_hash:
        return None
    candidate = builds_dir / build_hash
    if candidate.is_dir() and (candidate / "btc_simulator_gui.py").is_file():
        return candidate
    return None


def _prune_builds(builds_dir: Path, keep_hashes: set[str]) -> None:
    if not builds_dir.is_dir():
        return
    others: list[tuple[float, Path]] = []
    for entry in builds_dir.iterdir():
        if not entry.is_dir():
            continue
        if entry.name.startswith(".tmp_"):
            try:
                if time.time() - entry.stat().st_mtime > 300:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                pass
            continue
        if entry.name in keep_hashes:
            continue
        try:
            others.append((entry.stat().st_mtime, entry))
        except OSError:
            pass
    others.sort(key=lambda pair: pair[0], reverse=True)
    for _, old_dir in others[1:]:
        try:
            shutil.rmtree(old_dir, ignore_errors=True)
        except OSError:
            pass


def _create_splash(changed: list[str]):
    """Create a small dark-themed centered Tk splash window."""
    try:
        import tkinter as tk

        splash = tk.Tk()
        splash.overrideredirect(True)
        splash.configure(bg="#2b4a68")
        splash.attributes("-topmost", True)
        w, h = 420, 155
        sw = splash.winfo_screenwidth()
        sh = splash.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        splash.geometry(f"{w}x{h}+{x}+{y}")

        card = tk.Frame(splash, bg="#091828", padx=20, pady=16)
        card.place(x=1, y=1, width=w - 2, height=h - 2)

        accent = tk.Frame(card, bg="#0ae8f3", height=2)
        accent.pack(fill="x", pady=(0, 10))

        title = tk.Label(
            card,
            text="BTC 5M QUANT · 检查更新",
            bg="#091828",
            fg="#0ae8f3",
            font=("Microsoft YaHei UI", 12, "bold"),
            anchor="w",
        )
        title.pack(fill="x")

        preview = ", ".join(changed[:4])
        if len(changed) > 4:
            preview += f" 等共 {len(changed)} 项"
        status_var = tk.StringVar(value=f"检测到 {len(changed)} 个源码变更，正在校验并同步…")
        status_lbl = tk.Label(
            card,
            textvariable=status_var,
            bg="#091828",
            fg="#f1f6ff",
            font=("Microsoft YaHei UI", 10),
            anchor="w",
            justify="left",
        )
        status_lbl.pack(fill="x", pady=(10, 4))

        detail_var = tk.StringVar(value=preview)
        detail_lbl = tk.Label(
            card,
            textvariable=detail_var,
            bg="#091828",
            fg="#96aec9",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            wraplength=w - 44,
            justify="left",
        )
        detail_lbl.pack(fill="x")

        splash.update()
        return splash, status_var, detail_var
    except Exception:
        return None, None, None


def _destroy_splash(splash) -> None:
    if splash is None:
        return
    try:
        splash.destroy()
    except Exception:
        pass


def _show_error(title: str, message: str, show_ui: bool) -> None:
    print(f"[{title}] {message}", file=sys.stderr)
    if not show_ui:
        return
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        try:
            messagebox.showerror(title, message, parent=root)
        finally:
            root.destroy()
    except Exception:
        pass


def sync_hot_runtime(
    source_dir: Path, hot_root: Path, show_ui: bool = True
) -> tuple[Path | None, bool, list[str]]:
    """Sync local .py sources into a content-addressed snapshot directory.

    Returns (runtime_dir_or_none, just_updated, changed_rel_paths).
    """
    source_files = _scan_source_files(source_dir)
    if "btc_simulator_gui.py" not in source_files:
        return None, False, []

    file_hashes: dict[str, str] = {}
    for rel, path in source_files.items():
        try:
            file_hashes[rel] = _sha256_file(path)
        except OSError:
            continue
    if "btc_simulator_gui.py" not in file_hashes:
        return None, False, []

    digest_input = "\n".join(f"{k}:{v}" for k, v in sorted(file_hashes.items())).encode("utf-8")
    bundle_hash = hashlib.sha256(digest_input).hexdigest()[:12]

    builds_dir = hot_root / "builds"
    manifest = _load_manifest(hot_root)
    old_active = manifest.get("active")
    old_previous = manifest.get("previous")
    old_files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}

    active_dir = _valid_build_dir(builds_dir, bundle_hash)
    if old_active == bundle_hash and active_dir is not None:
        return active_dir, False, []

    added_or_mod = [k for k, v in file_hashes.items() if old_files.get(k) != v]
    removed = [k for k in old_files.keys() if k not in file_hashes]
    changed = sorted(set(added_or_mod + removed))

    splash = status_var = detail_var = None
    if show_ui and changed:
        splash, status_var, detail_var = _create_splash(changed)

    # Validate syntax of every scanned .py file before activating the snapshot.
    for rel in sorted(file_hashes.keys()):
        src = source_files[rel]
        try:
            code_text = src.read_text(encoding="utf-8-sig")
            compile(code_text, rel, "exec")
        except SyntaxError as exc:
            _destroy_splash(splash)
            fallback = _valid_build_dir(builds_dir, old_active) or _valid_build_dir(
                builds_dir, old_previous
            )
            fallback_note = (
                "将自动使用上一个可用版本启动。"
                if fallback is not None
                else "将自动回退到 EXE 内置版本启动。"
            )
            _show_error(
                "源码更新校验失败",
                f"文件：{rel}\n位置：第 {exc.lineno or '?'} 行\n错误：{exc.msg}\n\n{fallback_note}",
                show_ui,
            )
            return fallback, False, []
        except Exception as exc:
            _destroy_splash(splash)
            fallback = _valid_build_dir(builds_dir, old_active) or _valid_build_dir(
                builds_dir, old_previous
            )
            fallback_note = (
                "将自动使用上一个可用版本启动。"
                if fallback is not None
                else "将自动回退到 EXE 内置版本启动。"
            )
            _show_error(
                "源码读取失败",
                f"文件：{rel}\n错误：{type(exc).__name__}: {exc}\n\n{fallback_note}",
                show_ui,
            )
            return fallback, False, []

    # Copy validated files into content-addressed snapshot directory.
    builds_dir.mkdir(parents=True, exist_ok=True)
    target_dir = builds_dir / bundle_hash
    if _valid_build_dir(builds_dir, bundle_hash) is None:
        tmp_dir = builds_dir / f".tmp_{bundle_hash}_{os.getpid()}"
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        try:
            tmp_dir.mkdir(parents=True, exist_ok=True)
            for rel in sorted(file_hashes.keys()):
                dst = tmp_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_files[rel], dst)
            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            os.replace(tmp_dir, target_dir)
        except Exception as exc:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            _destroy_splash(splash)
            fallback = _valid_build_dir(builds_dir, old_active) or _valid_build_dir(
                builds_dir, old_previous
            )
            _show_error(
                "源码同步失败",
                f"无法写入热更新目录：\n{type(exc).__name__}: {exc}\n\n将使用上一可用版本启动。",
                show_ui,
            )
            return fallback, False, []

    new_previous = old_active if (old_active and old_active != bundle_hash) else old_previous
    new_manifest = {
        "active": bundle_hash,
        "previous": new_previous,
        "files": file_hashes,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_manifest(hot_root, new_manifest)

    keep = {h for h in (bundle_hash, new_previous) if h}
    _prune_builds(builds_dir, keep)

    if splash is not None and status_var is not None:
        try:
            status_var.set(f"✓ 已更新 {len(changed)} 个源码文件，正在启动…")
            if detail_var is not None:
                detail_var.set(f"版本：{bundle_hash}")
            splash.update()
            time.sleep(0.3)
        except Exception:
            pass
        _destroy_splash(splash)

    return target_dir, True, changed


def _rollback_manifest(hot_root: Path) -> str | None:
    manifest = _load_manifest(hot_root)
    prev = manifest.get("previous")
    builds_dir = hot_root / "builds"
    if prev and _valid_build_dir(builds_dir, prev) is not None:
        manifest["active"] = prev
        manifest["rolled_back_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            _save_manifest(hot_root, manifest)
            return prev
        except Exception:
            return None
    return None


def main() -> None:
    # Fast-path for multiprocessing spawn worker processes inside frozen EXE.
    if "--multiprocessing-fork" in sys.argv:
        env_dir = os.environ.get(ENV_RUNTIME_DIR, "").strip()
        if env_dir and Path(env_dir).is_dir():
            install_local_runtime(Path(env_dir))
        multiprocessing.freeze_support()
        return

    multiprocessing.freeze_support()
    show_ui = len(sys.argv) <= 1

    runtime_dir, just_updated, _changed = sync_hot_runtime(APP_ROOT, HOT_ROOT, show_ui=show_ui)
    if runtime_dir is not None:
        os.environ[ENV_RUNTIME_DIR] = str(runtime_dir)
        install_local_runtime(runtime_dir)

    try:
        import btc_simulator_gui

        btc_simulator_gui.main()
    except Exception:
        tb = traceback.format_exc()
        HOT_ROOT.mkdir(parents=True, exist_ok=True)
        log_path = HOT_ROOT / "last_error.log"
        try:
            log_path.write_text(
                f"[{time.strftime('%Y-%m-%d %H:%M:%S')}]\n{tb}\n", encoding="utf-8"
            )
        except Exception:
            pass
        rolled_to = _rollback_manifest(HOT_ROOT) if just_updated else None
        rollback_note = (
            f"\n\n已自动回滚到上一版本（{rolled_to}），下次启动将恢复可用版本。"
            if rolled_to
            else ""
        )
        _show_error(
            "量化模拟器启动失败",
            f"程序运行出错，详细日志已写入：\n{log_path}{rollback_note}\n\n{tb[-600:]}",
            show_ui,
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()
