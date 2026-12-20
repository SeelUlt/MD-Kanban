"""Git operations for a selected repository. The Qt worker calls this module."""

import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Timer
from urllib.parse import urlsplit

from vault_fs import file_digest


class GitError(RuntimeError):
    pass


def output_safe(value: str, token: str = "") -> str:
    if token:
        value = value.replace(token, "[скрыто]")
    return re.sub(r"(https?://)[^/\s]+@", r"\1", value)


def git(root, *args, report=None, auth=None, accepted=(0,), timeout=180, stdin=None):
    environment = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
                       GIT_EDITOR="true", GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C.UTF-8")
    paths = environment.get("PATH", os.defpath).split(os.pathsep)
    common_paths = (str(Path.home() / ".local/bin"), "/usr/local/bin", "/usr/bin", "/bin")
    environment["PATH"] = os.pathsep.join(dict.fromkeys((*paths, *common_paths)))
    environment.pop("GIT_ASKPASS", None)
    environment.pop("SSH_ASKPASS", None)
    with TemporaryDirectory(prefix="md-kanban-git-") as directory:
        options = ["-c", "core.quotepath=false"]
        if args[0] != "check-ignore":
            options.insert(0, "--literal-pathspecs")
        if auth:
            login, token = auth
            askpass = Path(directory) / "askpass"
            askpass.write_text(
                "#!/bin/sh\n"
                "case \"$1\" in\n"
                " *\" for 'https://github.com'\"*|*\"@github.com'\"*) ;;\n"
                " *) exit 1 ;;\n"
                "esac\n"
                "case \"$1\" in\n"
                " Username*) printf '%s\\n' \"$MD_KANBAN_LOGIN\" ;;\n"
                " Password*) printf '%s\\n' \"$MD_KANBAN_TOKEN\" ;;\n"
                " *) exit 1 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            askpass.chmod(0o700)
            environment.update(GIT_ASKPASS=str(askpass), MD_KANBAN_LOGIN=login, MD_KANBAN_TOKEN=token)
            options += ["-c", "credential.helper=", "-c", "credential.useHttpPath=false",
                        "-c", "http.followRedirects=false"]
        command = ["git", "-C", str(root), *options, *args]
        try:
            if report is None:
                result = subprocess.run(command, env=environment, capture_output=True, input=stdin,
                                        text=True, encoding="utf-8", errors="replace", timeout=timeout)
                if result.returncode not in accepted:
                    raise GitError(output_safe(result.stderr.strip() or result.stdout.strip(), auth[1] if auth else ""))
                return result.stdout
            output = []
            with subprocess.Popen(command, env=environment, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                  errors="replace", start_new_session=True) as process:
                expired = []
                def interrupt():
                    expired.append(True)
                    try:
                        os.killpg(process.pid, 9)
                    except ProcessLookupError:
                        pass
                timer = Timer(timeout, interrupt)
                timer.start()
                try:
                    for raw_line in process.stdout:
                        line = output_safe(raw_line.strip(), auth[1] if auth else "")
                        if line:
                            output.append(line)
                            if len(output) > 24:
                                output.pop(0)
                            progress = re.search(r"(\d{1,3})%", line)
                            report(line, min(int(progress[1]), 100) if progress else -1)
                    code = process.wait()
                finally:
                    timer.cancel()
            if expired:
                raise GitError("Git превысил время ожидания. Проверьте соединение и повторите.")
            if code not in accepted:
                raise GitError("\n".join(output[-8:]) or f"Git завершился с кодом {code}.")
            return "\n".join(output)
        except subprocess.TimeoutExpired as exc:
            raise GitError("Git превысил время ожидания.") from exc
        except FileNotFoundError as exc:
            raise GitError("Git не найден в системе.") from exc


def repository(root: Path):
    actual = Path(git(root, "rev-parse", "--show-toplevel").strip()).resolve()
    if actual != root:
        raise GitError("Выберите корневую папку Git-репозитория базы.")
    if not git(root, "branch", "--show-current").strip():
        raise GitError("Переключитесь на ветку Git, чтобы сохранять изменения.")
    for state in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "rebase-merge", "rebase-apply"):
        location = root / git(root, "rev-parse", "--git-path", state).strip()
        if location.exists():
            raise GitError("Сначала завершите текущую операцию Git в базе.")
    return actual


def remote_info(root: Path, push=False):
    branch = git(root, "branch", "--show-current").strip()
    remote = git(root, "config", "--get", f"branch.{branch}.remote", accepted=(0, 1)).strip()
    target = git(root, "config", "--get", f"branch.{branch}.merge", accepted=(0, 1)).strip()
    if not remote or remote == "." or not target.startswith("refs/heads/"):
        raise GitError("У текущей ветки Git нет настроенной удалённой ветки (upstream).")
    flags = ["--push"] if push else []
    urls = git(root, "remote", "get-url", *flags, "--all", remote).splitlines()
    if len(urls) != 1:
        raise GitError("Для этой операции нужен один адрес удалённого репозитория.")
    return remote, target, urls[0]


def github_auth(url: str, login: str, token: str):
    if not token:
        return None
    remote = urlsplit(url)
    if remote.scheme == "https" and remote.netloc.lower() == "github.com":
        if not login:
            raise GitError("Введите логин GitHub в настройках.")
        return login, token
    return None


def dirty_paths(root: Path, paths):
    if not paths:
        return set()
    values = git(root, "status", "--porcelain=v1", "--no-renames", "-z", "--untracked-files=all", "--", *paths)
    return {entry[3:] for entry in values.split("\0") if entry}


def ignored_paths(root: Path, paths):
    if not paths:
        return set()
    entries = "".join("./" + path + "\0" for path in paths)
    values = git(root, "check-ignore", "-z", "--stdin", accepted=(0, 1), stdin=entries)
    return {entry.removeprefix("./") for entry in values.split("\0") if entry}



def require_lfs_if_configured(root: Path):
    hook_name = git(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push").strip()
    hook = Path(hook_name)
    attributes = root / ".gitattributes"
    script = hook.read_bytes() if hook.is_file() else b""
    uses_lfs = (b"git lfs pre-push" in script or b"git-lfs" in script
                or (attributes.is_file() and b"filter=lfs" in attributes.read_bytes()))
    if uses_lfs:
        try:
            git(root, "lfs", "version", timeout=10)
        except GitError as exc:
            raise GitError(
                "Git LFS недоступен. В терминале Linux Mint выполните sudo apt install git-lfs, "
                "затем git lfs version и повторите синхронизацию."
            ) from exc



def require_lfs_for_paths(root: Path, paths):
    values = git(root, "check-attr", "-z", "filter", "--", *paths).split("\0")
    if "lfs" not in values[2::3]:
        return
    try:
        git(root, "lfs", "version", timeout=10)
    except GitError as exc:
        raise GitError("Для вложений нужен Git LFS. Установи пакет git-lfs и повтори сохранение.") from exc
    process = git(root, "config", "--get", "filter.lfs.process", accepted=(0, 1))
    clean = git(root, "config", "--get", "filter.lfs.clean", accepted=(0, 1))
    if not process.strip() and not clean.strip():
        raise GitError("Для вложений настрой Git LFS в базе командой git lfs install --local.")

def fetch_upstream(root, login, token, report):
    remote, target, url = remote_info(root)
    auth = github_auth(url, login, token)
    report("Проверяем удалённую ветку…", -1)
    if not git(root, "ls-remote", "--heads", remote, target, auth=auth).strip():
        if git(root, "ls-remote", "--heads", remote, auth=auth).strip():
            raise GitError("Удалённая ветка не найдена. Проверьте адрес и настройки ветки.")
        return None, 0, 0, auth
    if not git(root, "rev-parse", "--verify", "HEAD", accepted=(0, 128)).strip():
        raise GitError("Удалённая база уже содержит коммиты. Клонируйте её в пустую папку.")
    git(root, "fetch", "--progress", "--no-tags", "--no-recurse-submodules",
        remote, target, auth=auth, report=report)
    revision = git(root, "rev-parse", "--verify", "FETCH_HEAD^{commit}").strip()
    ahead, behind = map(int, git(root, "rev-list", "--left-right", "--count", f"HEAD...{revision}").split())
    return revision, ahead, behind, auth


def integrate_for_push(root, revision, ahead, behind, auth, report):
    if not behind:
        return False
    if git(root, "status", "--porcelain=v1", "--untracked-files=no"):
        raise GitError("Удалённая ветка обновилась. Сначала сохрани текущие правки Git, затем повтори облачное сохранение.")
    if ahead:
        report("Проверяем слияние локальных и удалённых коммитов…", -1)
        try:
            git(root, "merge-tree", "--write-tree", "--name-only", "HEAD", revision)
        except GitError as exc:
            details = str(exc)
            if "CONFLICT (" in details:
                files = [line for line in details.splitlines() if line.startswith("CONFLICT (")]
                raise GitError(
                    "Нужно разрешить конфликты Git. Рабочие файлы сохранены без изменений.\n"
                    + "\n".join(files)
                ) from exc
            raise
    report("Объединяем историю веток…", -1)
    mode = "--ff" if ahead else "--ff-only"
    git(root, "merge", mode, "--no-edit", "--no-autostash", revision, auth=auth, report=report)
    return True

def git_author(root):
    """Return the effective configured author for a base, or the global defaults for a new base."""
    is_repository = bool(root and root.is_dir() and (root / ".git").exists())
    root = root if root and root.is_dir() else Path.cwd()
    scope = [] if is_repository else ["--global"]
    return tuple(git(root, "config", *scope, "--get", field, accepted=(0, 1, 128)).strip()
                 for field in ("user.name", "user.email"))


def validate_git_author(name, email):
    if any(char in name + email for char in "\r\n\x00<>"):
        raise ValueError("Имя и email автора Git должны быть однострочными, без угловых скобок.")
    if email and (email.count("@") != 1 or any(char.isspace() for char in email)
                  or not all(email.split("@"))):
        raise ValueError("Введите корректный email автора Git, например name@example.com.")


def configure_git_author(root, name, email):
    """Persist explicitly supplied author fields only in the chosen repository."""
    validate_git_author(name, email)
    if not name and not email:
        return
    if not (root / ".git").exists():
        git(root, "init", "-b", "main")
    repository(root)
    for field, value, current in zip(("user.name", "user.email"), (name, email), git_author(root)):
        if value and value != current:
            git(root, "config", "--local", field, value)


def has_commit_identity(root):
    return all(git(root, "var", variable, accepted=(0, 128)).strip()
               for variable in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"))


def ensure_commit_identity(root, allow_local_default):
    """Preserve a configured author; fill missing local settings for an offline base."""
    if has_commit_identity(root):
        return False
    if allow_local_default:
        for key, value in (("user.name", "MD Kanban"), ("user.email", "md-kanban@localhost")):
            if not git(root, "config", "--get", key, accepted=(0, 1)).strip():
                git(root, "config", "--local", key, value)
        if has_commit_identity(root):
            return True
    raise GitError("Git требует имя и email автора коммита. Заполните поля автора в настройках "
                   "MD Kanban или выполните в корне базы:\n"
                   "git config --local user.name \"Ваше имя\"\n"
                   "git config --local user.email \"ваш@email\"")


def run_sync(root: Path, action: str, pending: dict, login: str, token: str, report, committed,
             allow_local_default=False):
    repository(root)
    if action == "pull":
        require_lfs_if_configured(root)
        revision, ahead, behind, auth = fetch_upstream(root, login, token, report)
        if revision is None:
            return "Удалённый репозиторий пуст"
        if ahead and behind:
            raise GitError("Локальная и удалённая ветки разошлись. Облако проверит возможность слияния.")
        if behind:
            git(root, "merge", "--ff-only", "--no-autostash", revision, auth=auth, report=report)
            return "Локальная копия обновлена"
        return "Локальная копия актуальна"
    skipped = []
    eligible = []
    dirty = dirty_paths(root, list(pending))
    ignored = ignored_paths(root, list(pending))
    for relative, details in pending.items():
        path = root / relative
        if (not path.is_relative_to(root) or not path.is_file() or path.is_symlink()
                or path.resolve() != path or details["blocked"] or relative in ignored):
            skipped.append(relative)
        elif file_digest(path) != details["digest"]:
            skipped.append(relative)
        elif relative not in dirty:
            continue
        else:
            eligible.append(relative)
    if eligible:
        staged = git(root, "diff", "--cached", "--name-only", "-z", "--", *eligible).split("\0")
        skipped.extend(path for path in eligible if path in staged)
        eligible = [path for path in eligible if path not in staged]
    configured_default = False
    if eligible:
        require_lfs_for_paths(root, eligible)
        configured_default = ensure_commit_identity(root, allow_local_default)
        tracked = set(git(root, "ls-files", "-z", "--", *eligible).split("\0"))
        untracked = [path for path in eligible if path not in tracked]
        report("Создаём локальный коммит…", -1)
        if untracked:
            git(root, "add", "--intent-to-add", "--", *untracked)
        git(root, "commit", "--only", "-m", "Обновить карточки в MD Kanban", "--", *eligible, report=report)
        committed(eligible, True)
    clean = [path for path in pending if path not in skipped and path not in dirty]
    if clean:
        committed(clean, False)
    message = "Локальный коммит создан" if eligible else "Копия не имеет изменений"
    if configured_default:
        message += " · автор настроен в локальном Git-репозитории"
    if action == "push":
        require_lfs_if_configured(root)
        revision, ahead, behind, auth = fetch_upstream(root, login, token, report)
        integrated = integrate_for_push(root, revision, ahead, behind, auth, report)
        remote, target, url = remote_info(root, push=True)
        if not git(root, "rev-parse", "--verify", "HEAD", accepted=(0, 128)).strip():
            return "Добавьте карточку или создайте начальный коммит, затем повторите сохранение."
        report("Отправляем коммиты…", -1)
        try:
            output = git(root, "push", "--progress", remote, f"HEAD:{target}",
                         auth=github_auth(url, login, token), report=report, timeout=900)
        except GitError as exc:
            if "non-fast-forward" in str(exc) or "(fetch first)" in str(exc):
                raise GitError("Удалённая ветка изменилась во время отправки. Повтори облачное сохранение.") from exc
            raise
        if "Everything up-to-date" in output:
            message = "Локальная копия обновлена" if integrated else "Облачная копия актуальна"
        else:
            message = "Ветки объединены, коммиты отправлены" if integrated else "Коммиты отправлены"
    if skipped:
        message += f". Пропущено файлов с внешними изменениями или исключениями Git: {len(skipped)}"
    return message
