"""Format-neutral, stable naming and color choices for board tags."""
import hashlib
import re

DEFAULT_TAG_COLOR = "#7da6c9"
PALETTE = ("#4e9b90", "#8c70b8", "#ca6976", "#527fbe",
           "#aa7353", "#9d8a34", "#448caa", "#668e63")
RESERVED = {"[blocked]"}

def tag_key(name):
    return name.strip().casefold()

def unique_tags(values):
    out={}
    for v in values:
        v=v.strip()
        if v:
            out.setdefault(tag_key(v),v)
    return list(out.values())

def split_tags(value, multiple=True):
    return unique_tags(re.split(r"\s*,\s*",value) if multiple else [value])

def color_key(name):
    return "tag:"+tag_key(name)

def default_tag_color(name):
    if not name:
        return DEFAULT_TAG_COLOR
    key=hashlib.sha256(tag_key(name).encode()).digest()[0]
    return PALETTE[key%len(PALETTE)]

def first_color_tag(tags):
    return next((t for t in tags if tag_key(t) not in {"task",*RESERVED}),
                next((t for t in tags if tag_key(t) not in RESERVED),""))

def valid_tag(name):
    return bool(name and len(name)<=64 and tag_key(name) not in RESERVED
                and not any(c in name for c in ",\r\n\x00"))
