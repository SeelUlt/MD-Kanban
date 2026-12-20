"""Shared base settings and creation of standard Markdown knowledge bases."""

import json
from pathlib import Path
import re

from vault_fs import apply_section
from git_sync import GitError, git, github_auth, repository, remote_info

COLORS_FILE = Path('.md-kanban-colors.json')
COLOR = re.compile(r'#[0-9a-fA-F]{6}\Z')


def read_colors(root):
    path = root / COLORS_FILE
    if path.is_symlink():
        raise ValueError('Файл цветов должен находиться внутри базы.')
    if not path.exists():
        return None, {}
    raw = path.read_bytes()
    try:
        values = json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise ValueError('Некорректный JSON файла цветов разделов.') from exc
    if not isinstance(values, dict) or any(not isinstance(key, str) or not isinstance(value, str)
                                           or not COLOR.fullmatch(value) for key, value in values.items()):
        raise ValueError('Файл цветов должен содержать пары «путь раздела — #RRGGBB».')
    return raw, values


def color_bytes(values):
    return (json.dumps(values, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()


TEMPLATE_TEXT = '''# Название задания или контрольной точки

## Требования из письменного источника

После заполнения требования неизменяемы. Устные договорённости не учитываются. Неизвестные сведения — «не указано».

- Дисциплина: не указано
- Дата записи: не указано
- Источник: не указано (ссылка на оригинал в `raw/учеба/<дисциплина>/`, относительно карточки)
- Что нужно сделать: не указано
- Что нужно сдать и в каком виде: не указано
- Срок: не указано
- Критерии приёмки: не указано

## Выполнение

- Статус: todo
- Следующий шаг: не указано
- Связанные материалы: не указано
- Вопросы преподавателю: не указано
'''

STANDARD_FILES = {
    'index.md': '# Разделы базы знаний\n\n- [Учебные задания](projects/учеба/index.md)\n- [Проекты](projects/)\n- [Проверенные знания](wiki/темы/)\n- [Исходные материалы](raw/учеба/)\n- [Шаблоны](templates/)\n',
    'AGENTS.md': '''# Работа с базой знаний

Прочитай `обо_мне.md` и `index.md`, затем относящиеся к задаче карточки. Сохраняй исходные файлы и существующие формулировки требований.

Одна задача — один Markdown-файл. Учебные карточки хранятся в `projects/учеба/задания/<дисциплина>/`, проекты — в `projects/<проект>/`. Для учебных заданий используй `templates/задание.md`, добавляй ссылку в `projects/учеба/index.md`, сохраняй оригиналы в `raw/учеба/<дисциплина>/`.

Карточка начинается с `# Название`, содержит `## Выполнение` и ровно одну строку `- Статус: todo`, `- Статус: doing` или `- Статус: done`. При переносе меняй только значение статуса. Поля `Тег`, `Дедлайн`, `Описание`, `Материалы`, `Журнал` хранятся под одноимёнными заголовками третьего уровня в `## Канбан`. Материалы — относительные Markdown-ссылки. Оценки срочности и важности от 1 до 10 можно записать в разделе выполнения. Сохраняй служебные отметки MD Kanban об архиве и типах разделов.

Файл `.md-kanban-colors.json` хранит цвета разделов для синхронизации. Не добавляй пароли, токены и `.env` в базу и Git. Перед коммитом проверяй diff. Для больших файлов и архивов используй Git LFS при его наличии.
''',
    'README.md': '# База знаний\n\nНавигация по базе — [index.md](index.md). Правила для агентов — [AGENTS.md](AGENTS.md).\n',
    'обо_мне.md': '# Обо мне\n\n## Цели и интересы\n\n## Предпочтения\n',
    'log.md': '# Журнал изменений базы\n',
    'projects/учеба/index.md': '# Учебные задания и контрольные точки\n',
    'projects/учеба/задания/.gitkeep': '',
    'raw/учеба/.gitkeep': '',
    'wiki/темы/.gitkeep': '',
    'templates/задание.md': TEMPLATE_TEXT,
    '.gitignore': '.env\n.env.*\n!.env.example\ntoken.txt\ngithub-token\n__pycache__/\n.venv/\n',
}


def standard_base(root):
    """Create the template only in a folder with no user files."""
    root = root.resolve()
    if not root.is_dir() or any(root.iterdir()):
        raise ValueError('Для новой базы выберите пустую папку.')
    edits = {root / name: (None, value.encode()) for name, value in STANDARD_FILES.items()}
    apply_section(edits)
    return {path: after for path, (_, after) in edits.items()}


def validate_remote(value):
    from urllib.parse import urlsplit
    if value and Path(value).is_absolute() and Path(value).is_dir():
        return value
    if not value or any(char.isspace() for char in value) or value.startswith('-'):
        raise ValueError('Введите корректный адрес Git-репозитория.')
    parsed = urlsplit(value)
    if parsed.scheme in {'https', 'http', 'ssh'} and parsed.hostname and not parsed.password and not parsed.query and not parsed.fragment:
        if parsed.scheme in {'https', 'http'} and parsed.username:
            raise ValueError('Вводите токен отдельно от адреса репозитория.')
        return value
    if re.fullmatch(r'[\w.-]+@[\w.-]+:[^\s]+', value):
        return value
    raise ValueError('Поддерживаются HTTPS, SSH и абсолютный путь к локальному Git-репозиторию.')


def configured_remote(root):
    if not root or not (root / '.git').exists():
        return ''
    try:
        return remote_info(root)[2]
    except GitError:
        try:
            return git(root, 'remote', 'get-url', 'origin').strip()
        except GitError:
            return ''


def has_remote(root):
    return bool(configured_remote(root))


def configure_remote(root, url, login, token):
    """Set a remote and select its default branch, without merging files."""
    url = validate_remote(url)
    repository(root)
    branch = git(root, 'branch', '--show-current').strip()
    remote = git(root, 'config', '--get', f'branch.{branch}.remote', accepted=(0, 1)).strip()
    remote = remote if remote and remote != '.' else 'origin'
    names = git(root, 'remote').splitlines()
    old_url = configured_remote(root)
    if old_url == url:
        target = git(root, 'config', '--get', f'branch.{branch}.merge', accepted=(0, 1)).strip()
        if target.startswith('refs/heads/'):
            return
    refs = git(root, 'ls-remote', '--symref', url, 'HEAD', 'refs/heads/*', auth=github_auth(url, login, token))
    default = next((line.split('\t')[0].removeprefix('ref: ') for line in refs.splitlines()
                    if line.startswith('ref: refs/heads/') and line.endswith('\tHEAD')), None)
    branches = {line.split('\t')[-1] for line in refs.splitlines() if '\trefs/heads/' in line}
    target = f'refs/heads/{branch}'
    if target not in branches and branches:
        if default is None:
            raise GitError('У удалённого репозитория не определена основная ветка.')
        target = default
    if remote not in names:
        git(root, 'remote', 'add', remote, url)
    elif old_url != url:
        git(root, 'remote', 'set-url', remote, url)
        git(root, 'config', '--unset-all', f'remote.{remote}.pushurl', accepted=(0, 5))
    git(root, 'config', f'branch.{branch}.remote', remote)
    git(root, 'config', f'branch.{branch}.merge', target)


def prepare_base(root, mode, url, login, token, report=lambda *_: None):
    """Set up a folder chosen explicitly by the user. Return generated files."""
    root = root.resolve()
    if not root.is_dir():
        raise ValueError('Выберите существующую папку.')
    if url:
        url = validate_remote(url)
    empty = not any(root.iterdir())
    if mode == 'new':
        if not empty:
            raise ValueError('Для новой базы выберите пустую папку.')
        if url and git(root, 'ls-remote', '--heads', url, auth=github_auth(url, login, token)).strip():
            raise ValueError('Репозиторий уже содержит файлы. Выберите его в режиме существующей базы.')
        report('Создаём стандартную структуру…', -1)
        generated = standard_base(root)
        git(root, 'init', '-b', 'main')
        if url:
            git(root, 'remote', 'add', 'origin', url)
            git(root, 'config', 'branch.main.remote', 'origin')
            git(root, 'config', 'branch.main.merge', 'refs/heads/main')
        return generated
    if empty and url:
        report('Клонируем репозиторий в выбранную папку…', -1)
        git(root, 'clone', '--progress', '--origin', 'origin', '--', url, '.',
            auth=github_auth(url, login, token), report=report, timeout=900)
        if not git(root, 'rev-parse', '--verify', 'HEAD', accepted=(0, 128)).strip():
            configure_remote(root, url, login, token)
        return {}
    if empty:
        raise ValueError('Папка пуста. Выберите «Создать новую базу» или укажите репозиторий для клонирования.')
    if url and not (root / '.git').exists():
        if git(root, 'ls-remote', '--heads', url, auth=github_auth(url, login, token)).strip():
            raise ValueError('Для клонирования существующего репозитория выберите пустую папку. Для локальной копии выберите корень её Git-репозитория.')
        git(root, 'init', '-b', 'main')
    if url:
        configure_remote(root, url, login, token)
    return {}


def training_base(root):
    """Seed the disposable standard-format tutorial."""
    standard_base(root)
    apply_section({root / "projects/Практика/index.md": (None, "# Практика\n".encode()),
                   root / "projects/Практика/пример.md": (None, "# Пример карточки\n\n## Выполнение\n\n- Статус: doing\n".encode())})
