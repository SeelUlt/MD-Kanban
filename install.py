"""Install MD Kanban and its desktop launchers for the current Linux user."""

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import venv


SOURCE = Path(__file__).resolve().parent
FILES = ("tag_values.py", "tag_widgets.py", "test_adapter_tag_picker.py", "vault_adapter.py", "vault_fs.py", "vault_transaction.py", "adapter_registry.py",
         "default_adapter.py", "adapter_lighthouse.py", "adapter_folder_index.py", "adapter_test_fixtures.py",
         "adapter_course_vault.py", "test_adapter_course_vault.py", "ADAPTER-COURSE.md",
         "test_adapter_contract.py", "cards.py", "git_sync.py", "glass.py", "main.py", "materials.py", "base_setup.py",
         "requirements.txt", "md-kanban.png", "README.md", "INSTALL.md", "ARCHITECTURE.md", "install.py",
         "test_md_kanban.py", "test_final_features.py", ".gitignore", "SECURITY.md",
         "skills/md-kanban-adapter/SKILL.md", "LICENSE", "THIRD_PARTY_NOTICES.md",
         "licenses/GPL-3.0.txt", "licenses/LGPL-3.0.txt", "spec.md", "docs/demo.md",
         "docs/history.md", "docs/security-checklist.md", "examples/p1/todo.md",
         "examples/p1/task.md", "examples/p1/done.md", "examples/p1/notes.md",
         "tools/generate_assets.py")
MARKER = "X-MDKanban-Managed=true"


def data_home():
    configured = Path(os.environ.get("XDG_DATA_HOME", ""))
    return configured if configured.is_absolute() else Path.home() / ".local/share"


def desktop_dir():
    if shutil.which("xdg-user-dir"):
        result = subprocess.run(["xdg-user-dir", "DESKTOP"], check=True,
                                capture_output=True, text=True)
        path = Path(result.stdout.strip())
        if path.is_absolute() and path != Path.home():
            return path
    return Path.home() / "Desktop"


def desktop_arg(value):
    # Exec has a general string escape layer, a quoting layer and field codes.
    value = str(value).replace("%", "%%")
    value = "".join("\\" + char if char in '\\"$`' else char for char in value)
    return '"' + value.replace("\\", "\\\\") + '"'


def launcher_contents(command, icon):
    icon_path = str(icon).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
    return "\n".join(("[Desktop Entry]", "Type=Application", "Name=MD Kanban",
                      "Comment=Markdown-доска задач", "Exec=/usr/bin/env " + " ".join(map(desktop_arg, command)),
                      "Icon=" + icon_path, "Terminal=false", "Categories=Office;ProjectManagement;",
                      MARKER, ""))


def prepare_release(destination, reuse_runtime=None):
    digest = hashlib.sha256()
    digest.update(sys.implementation.cache_tag.encode())
    for name in FILES:
        digest.update((SOURCE / name).read_bytes())
    release = destination / "releases" / digest.hexdigest()[:16]
    python = release / ".venv/bin/python"
    ready = release / ".ready"
    if ready.is_file() and python.is_file():
        return release, python

    release.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        target = release / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / name, target)
    if reuse_runtime:
        runtime = reuse_runtime.resolve()
        expected = (SOURCE / "requirements.txt").read_text().strip().split("==", 1)[-1]
        actual = subprocess.check_output([runtime / "bin/python", "-c", "import PySide6; print(PySide6.__version__)"], text=True).strip()
        if actual != expected:
            raise ValueError("Версия PySide6 в существующем окружении отличается от requirements.txt.")
        shutil.copytree(runtime, python.parents[1], symlinks=True, dirs_exist_ok=True)
    else:
        venv.EnvBuilder(with_pip=True).create(python.parents[1])
        subprocess.run([python, "-m", "pip", "install", "-r", release / "requirements.txt"], check=True)
    subprocess.run([python, release / "main.py", "--help"], check=True, stdout=subprocess.DEVNULL)
    ready.touch()
    return release, python


def install(base, start, reuse_runtime=None):
    if platform.system() != "Linux" or sys.version_info < (3, 11):
        raise ValueError("Для установки нужны Linux и Python 3.11 или новее.")
    if base and not base.is_dir():
        raise ValueError(f"Папка {base} не существует.")
    if any(char in str(base) + str(data_home()) for char in "\n\r"):
        raise ValueError("Пути к базе и приложению должны быть однострочными.")

    destination = data_home() / "md-kanban"
    desktop = desktop_dir() / "md-kanban.desktop"
    menu = data_home() / "applications/md-kanban.desktop"
    for launcher in (desktop, menu):
        if launcher.is_symlink() or (launcher.exists() and MARKER not in launcher.read_text(encoding="utf-8").splitlines()):
            raise ValueError(f"Ярлык уже занят другим файлом: {launcher}.")
    release, python = prepare_release(destination, reuse_runtime)
    command = [python, release / "main.py"]
    if base:
        command.extend(("--initial-base", base))
    config = launcher_contents(command, release / "md-kanban.png")
    for launcher in (desktop, menu):
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_text(config, encoding="utf-8")
        launcher.chmod(0o755)
    if shutil.which("gio"):
        subprocess.run(["gio", "set", str(desktop), "metadata::trusted", "true"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    print(f"Ярлык на рабочем столе: {desktop}")
    if not start:
        return
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise ValueError("Ярлыки установлены. Для запуска нужно войти в графическую сессию Linux Mint.")

    log = destination / "launch.log"
    with log.open("ab") as output:
        process = subprocess.Popen(command, cwd=release, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=output, start_new_session=True)
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        print(f"MD Kanban запущен (PID {process.pid}). Журнал запуска: {log}")
    else:
        raise ValueError(f"MD Kanban закрылся сразу после запуска. Журнал: {log}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, help="Начальная папка базы знаний (необязательно)")
    parser.add_argument("--reuse-runtime", type=Path, help="Переиспользовать готовое совместимое виртуальное окружение без скачивания")
    parser.add_argument("--no-launch", action="store_true", help="Установить без открытия окна")
    args = parser.parse_args()
    try:
        install(args.base.expanduser().resolve() if args.base else None, not args.no_launch, args.reuse_runtime)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
