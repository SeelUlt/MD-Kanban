"""Adapter for the 01_tasks/<id>-<slug>/task.md course vault."""
from datetime import date
import json
from pathlib import Path
import re

import cards
import materials
from default_adapter import StandardAdapter
from vault_adapter import ChangeSet

TASKS = Path("01_tasks")
SECTION = cards.Section(TASKS)
TEMPLATE = Path("04_templates/task_template.md")
SUBMISSION = Path("04_templates/submission_template.md")
TAXONOMY = Path("05_meta/taxonomy.md")
FRONT = re.compile(r"\A\ufeff?---[ \t]*\r?\n(?P<header>.*?)^---[ \t]*(?:\r?\n|$)", re.S | re.M)
ID = re.compile(r"T-[0-9]{3,}")
FOLDER = re.compile(r"(T-[0-9]{3,})-[a-zA-Z0-9][a-zA-Z0-9_-]*")
META = re.compile(r"(?m)^(?P<key>[a-zA-Z_][\w-]*):[ \t]*(?P<value>[^\r\n]*?)[ \t]*\r?$")
IN = {"draft":"todo", "active":"doing", "blocked":"doing", "done":"done", "archived":"done"}
OUT = {"todo":"draft", "doing":"active", "done":"done"}
BLOCKED = "[blocked]"

def local(root, path):
    return path.is_relative_to(root) and not path.is_symlink() and path.resolve() == path

def one_line(value):
    value = value.strip()
    if not value or any(c in value for c in ("\r","\n","\0")):
        raise ValueError("Ожидается непустая строка.")
    return value

def scalar(raw):
    if raw.startswith('"'):
        value = json.loads(raw)
        if isinstance(value,str):
            return value
        raise ValueError("Неожиданный тип поля YAML.")
    if raw.startswith("'"):
        if re.fullmatch(r"'(?:[^']|'')*'",raw):
            return raw[1:-1].replace("''","'")
        raise ValueError("Неоднозначная строка YAML.")
    if raw.startswith(("[","{","&","*","|",">","!")):
        raise ValueError("Ожидается простое поле YAML.")
    return raw

def parse_meta(source):
    front = FRONT.match(source)
    if not front:
        raise ValueError("Не найден обязательный YAML frontmatter.")
    meta = {}
    for m in META.finditer(source, front.start("header"), front.end("header")):
        key = m["key"]
        if key in meta:
            raise ValueError(f"Дублированное поле {key}.")
        meta[key] = m
    return front, meta

def blocks(source, after=0):
    found={}
    for level,name,head,stop,_ in cards.split_sections(source):
        if level==2 and head.start()>=after:
            found.setdefault(name,[]).append((head,stop))
    return found

def block(found,name):
    seq=found.get(name,[])
    if len(seq)>1:
        raise ValueError(f"Дублирован раздел {name}.")
    return seq[0] if seq else None

def contents(source, found, key):
    part=block(found,key)
    return source[part[0].end():part[1]].strip() if part else ""

def tags_from_yaml(value):
    if not value:
        return []
    if not value.startswith("[") or not value.endswith("]"):
        raise ValueError("Ожидается список tags в формате [tag, tag].")
    values=[v.strip() for v in value[1:-1].split(",") if v.strip()]
    return [tag(v) for v in map(scalar,values)]

def tag(t):
    if not re.fullmatch(r"[\w./-]+",t):
        raise ValueError("Теги: буквы, цифры, дефис, точка или косая черта.")
    return t

def tags_from_editor(value):
    return list(dict.fromkeys(tag(x.strip()) for x in value.split(",")
                              if x.strip() and x.strip()!=BLOCKED))

def status_info(meta):
    if "status" not in meta:
        raise ValueError("Не задан status.")
    m=meta["status"]
    sm=re.fullmatch(r"""(?P<q>["']?)(?P<state>[a-z]+)(?P=q)(?:[ \t]+#[^\r\n]*)?""",m["value"])
    if not sm or sm["state"] not in IN:
        raise ValueError("Неизвестный либо неоднозначный status.")
    a,b=sm.span("state")
    return sm["state"], (m.start("value")+a,m.start("value")+b)

def parse_card(root,path,raw):
    if path.name!="task.md" or path.parent.parent!=root/TASKS or not local(root,path):
        raise ValueError("Карточка находится вне папки 01_tasks.")
    folder=FOLDER.fullmatch(path.parent.name)
    if not folder:
        raise ValueError("Папка задачи должна начинаться с T-XXX-.")
    s=raw.decode("utf-8")
    front,meta=parse_meta(s)
    if not {"id","title"}<=meta.keys():
        raise ValueError("У задачи отсутствует id или title.")
    code=scalar(meta["id"]["value"])
    if not ID.fullmatch(code) or code!=folder[1]:
        raise ValueError("ID в YAML не совпадает с папкой задачи.")
    state, span=status_info(meta)
    found=blocks(s,front.end())
    tags=tags_from_yaml(meta["tags"]["value"]) if "tags" in meta else []
    if state=="blocked":
        tags.append(BLOCKED)
    due=scalar(meta["due"]["value"]) if "due" in meta else ""
    priority=scalar(meta["priority"]["value"]) if "priority" in meta else ""
    return cards.Card(path,raw,one_line(scalar(meta["title"]["value"])),IN[state],state=="archived",SECTION,
                      ", ".join(tags),due,contents(s,found,"Цель"),contents(s,found,"Исходники"),
                      contents(s,found,"Журнал"),span,meta["title"].span("value"),
                      {"low":1,"medium":2,"high":3}.get(priority))

def newline(s):
    return "\r\n" if "\r\n" in s else "\n"

def swap(source, edits):
    for start,end,value in sorted(edits,key=lambda p:(p[0],p[1]),reverse=True):
        source=source[:start]+value+source[end:]
    return source

def normalized(text,nl):
    value=text.replace("\r\n","\n").replace("\r","\n").strip("\n")
    return re.sub(r"(?m)^([ \t]{0,3})(#{1,2})(?=[ \t])",r"\1\\\2",value).replace("\n",nl)

def set_block(source,name,text):
    nl=newline(source)
    front,_=parse_meta(source)
    value=normalized(text,nl)
    if not (part:=block(blocks(source,front.end()),name)):
        return source+(nl if source.endswith(nl) else nl*2)+f"## {name}"+nl*2+value+nl
    head,stop=part
    return source[:head.end()]+nl*2+value+(nl*2 if stop<len(source) else nl)+source[stop:]

def append_block(source,name,row,after=0):
    nl=newline(source)
    part=block(blocks(source,after),name)
    if not part:
        return source+(nl if source.endswith(nl) else nl*2)+f"## {name}"+nl*2+row+nl
    head,stop=part
    at=head.end()+len(source[head.end():stop].rstrip("\r\n"))
    if at==head.end():
        return source[:at]+nl*2+row+source[at:]
    return source[:at]+nl+row+source[at:]

def due_value(value):
    value=value.strip()
    if value:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):
            raise ValueError("Дедлайн должен быть в формате ГГГГ-ММ-ДД.")
        date.fromisoformat(value)
    return value

def put_meta(source, values):
    front,meta=parse_meta(source)
    nl=newline(source)
    inserted="".join(k+": "+v+nl for k,v in values.items() if k not in meta)
    edits=[(*meta[k].span("value"),v) for k,v in values.items() if k in meta]
    if inserted:
        edits.append((front.end("header"),front.end("header"),inserted))
    return swap(source,edits)

class CourseVaultAdapter(StandardAdapter):
    id="course-task-frontmatter"

    def accepts_tag(self, name):
        return super().accepts_tag(name) and bool(re.fullmatch(r"[\w./-]+",name))

    def supports(self,root):
        needed=[root/p for p in (TASKS,TEMPLATE,TAXONOMY,Path("index.md"))]
        if not all(p.exists() and local(root,p) for p in needed):
            return False
        if not needed[0].is_dir() or not all(p.is_file() for p in needed[1:]):
            return False
        with needed[2].open(encoding="utf-8") as f:
            s=f.read(8192)
        return bool(re.search(r"(?m)^## Статусы задач\s*$",s)) and all(
            re.search(rf"(?m)^- {state}\s*$",s) for state in IN)

    def discover(self,root):
        found={}; duplicate=set(); warns=[]
        for path in sorted((root/TASKS).glob("*/task.md")):
            if not local(root,path):
                warns.append(f"{path.relative_to(root)} — ссылка вне рабочего формата.")
                continue
            try:
                c=parse_card(root,path,path.read_bytes())
                code=FOLDER.fullmatch(path.parent.name)[1]
            except (OSError,ValueError) as e:
                warns.append(f"{path.relative_to(root)} — {e}")
                continue
            if code in found:
                duplicate.add(code)
            found[code]=c
        return [c for code,c in found.items() if code not in duplicate], warns+[
            f"{code} — дублирован ID задачи." for code in sorted(duplicate)]

    def sections(self,root,existing):
        return [SECTION]

    def section_types(self,root):
        return []

    def can_create(self,root,section):
        return (section==SECTION and self.supports(root) and
                (root/SUBMISSION).is_file() and local(root,root/SUBMISSION))

    def can_rename(self,card):
        return False

    def suggested_tag(self,section):
        return "task"

    def plan_section(self,root,name,kind):
        raise ValueError("У базы фиксированные папки верхнего уровня.")

    def plan_section_type(self,root,name):
        raise ValueError("У базы фиксированные папки верхнего уровня.")

    def _checked(self,card):
        root=card.path.parents[2]
        return parse_card(root,card.path,card.raw)

    def _state(self,card,state):
        c=self._checked(card)
        source=c.raw.decode()
        return self._single(c,swap(source,[(*c.status_span,state)]).encode())

    def plan_move(self,card,status):
        if card.archived or status not in OUT:
            raise ValueError("Нельзя переместить архивную задачу или записать неизвестный статус.")
        if status==card.status:
            return ChangeSet()
        return self._state(card,OUT[status])

    def plan_archive(self,card,archived):
        if card.archived==archived:
            return ChangeSet()
        if archived and card.status!="done":
            raise ValueError("Архивируются только завершённые задачи.")
        return self._state(card,"archived" if archived else "done")

    def plan_note(self,card,note):
        c=self._checked(card)
        if c.archived or not note.strip():
            raise ValueError("Нужна запись для неархивной задачи.")
        s=c.raw.decode()
        front,_=parse_meta(s)
        return self._single(c,append_block(s,"Журнал",cards.stamp(" ".join(note.splitlines()).strip()),front.end()).encode())

    def plan_edit(self,card,fields,note,status):
        c=self._checked(card)
        if c.archived or fields["title"]!=c.title:
            raise ValueError("Нельзя менять архив или заголовок, связанный с индексом.")
        s=c.raw.decode()
        if status is not None and status!=c.status:
            if status not in OUT:
                raise ValueError("Неизвестный статус.")
            s=swap(s,[(*c.status_span,OUT[status])])
        values={}
        if tags_from_editor(fields["tag"])!=tags_from_editor(c.tag):
            values["tags"]="["+ ", ".join(tags_from_editor(fields["tag"])) +"]"
        if fields["deadline"]!=c.deadline:
            values["due"]=due_value(fields["deadline"]) or '""'
        if values:
            s=put_meta(s,values)
        for key,name in (("description","Цель"),("sources","Исходники")):
            if fields[key]!=getattr(c,key):
                s=set_block(s,name,fields[key])
        if note.strip():
            front,_=parse_meta(s)
            s=append_block(s,"Журнал",cards.stamp(" ".join(note.splitlines()).strip()),front.end())
        parse_card(c.path.parents[2],c.path,s.encode())
        return self._single(c,s.encode())

    def new_card_path(self,root,title,section):
        if not self.can_create(root,section):
            raise ValueError("Новый файл должен использовать шаблон этой учебной базы.")
        used=set()
        for parent in (root/TASKS,root/"03_submissions"):
            if not local(root,parent):
                raise ValueError("Папка задач или сдачи указывает за пределы базы.")
            if parent.is_dir():
                for p in parent.iterdir():
                    m=re.match(r"^T-([0-9]{3,})(?:-|$)",p.name)
                    if m: used.add(int(m[1]))
        index=(root/"index.md").read_text(encoding="utf-8")
        used.update(map(int,re.findall(r"(?<!\w)T-([0-9]{3,})(?!\d)",index)))
        number=max(used,default=0)+1
        return root/TASKS/f"T-{number:03d}-md-kanban"/"task.md"

    def plan_materials(self,root,path,section,inputs,has_git):
        if section!=SECTION or not local(root,path) or path.parent.parent!=root/TASKS:
            raise ValueError("Вложения должны относиться к задаче в 01_tasks.")
        return materials.plan_to(root,path,inputs,has_git,path.parent/"data")

    def plan_create(self,root,fields,section,note,path):
        if path!=self.new_card_path(root,fields["title"],section) or not local(root,path):
            raise ValueError("Путь новой задачи изменился; откройте форму заново.")
        code=FOLDER.fullmatch(path.parent.name)[1]
        title=one_line(fields["title"])
        if any(c in title for c in "[]|"):
            raise ValueError("Название новой задачи не должно содержать [ ] или |.")
        tp,sp,idx=(root/p for p in (TEMPLATE,SUBMISSION,Path("index.md")))
        if not all(local(root,p) and p.is_file() for p in (tp,sp,idx)):
            raise ValueError("Шаблоны и индекс должны быть обычными файлами внутри базы.")
        tb,sb,ib=(p.read_bytes() for p in (tp,sp,idx))
        s=tb.decode().replace("# T-XXX — Название задачи","# "+code+" — "+title,1)
        s=put_meta(s,{"id":code,"title":json.dumps(title,ensure_ascii=False),"status":"draft",
                      "due":due_value(fields["deadline"]) or '""',
                      "tags":"["+ ", ".join(tags_from_editor(fields["tag"]) or ["task"]) +"]",
                      "submission_folder":json.dumps("03_submissions/"+code),"cloud_folder":'""'})
        s=set_block(s,"Цель",fields["description"])
        s=set_block(s,"Исходники",fields["sources"])
        s=set_block(s,"Сдача","- [submission.md](submission.md)")
        if note.strip():
            s=set_block(s,"Журнал",cards.stamp(" ".join(note.splitlines()).strip()))
        b=s.encode()
        parse_card(root,path,b)
        submission=sb.decode().replace("T-XXX",code)
        submission=re.sub(r"(?m)^https://cloud\.example\.com/[^\r\n]+","Не указана.",submission)
        index=ib.decode()
        if not block(blocks(index),"Задачи"):
            raise ValueError("В индексе не найден единственный раздел «Задачи».")
        wiki=path.relative_to(root).with_suffix("").as_posix()
        updated=append_block(index,"Задачи",f"- [[{wiki}|{code} — {title}]]").encode()
        files={path:(None,b),path.with_name("submission.md"):(None,submission.encode()),
               root/"03_submissions"/code/"README.md":(None,submission.encode()),idx:(ib,updated)}
        if not all(local(root,p) for p in files):
            raise ValueError("Недопустимый путь записи.")
        return ChangeSet(files,guards={tp:tb,sp:sb})
