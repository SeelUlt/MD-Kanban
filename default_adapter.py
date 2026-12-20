"""Default single-card Markdown adapter. Legacy cards helpers stay compatible."""
import cards
import materials
from vault_adapter import ChangeSet
from tag_values import split_tags, valid_tag

class StandardAdapter:
    id = "standard"
    multiple_tags = True

    def explicit_tags(self, card):
        return split_tags(card.tag, self.multiple_tags)

    def accepts_tag(self, tag):
        return valid_tag(tag)

    def discover(self, root):
        return cards.discover(root)

    def sections(self, root, existing):
        return cards.sections_for(root, existing)

    def section_types(self, root):
        return cards.section_types_for(root)

    def can_create(self, root, section):
        return not section.academic or (root / cards.TEMPLATE).is_file()

    def can_rename(self, card):
        return True

    def suggested_tag(self, section):
        return "" if section.path in {cards.GENERAL, cards.PROJECTS} else section.name

    def link_base(self, card):
        return card.path.parent

    def new_card_path(self, root, title, section):
        return cards.new_card_path(root, title, section)

    def plan_materials(self, root, path, section, inputs, has_git):
        dest = (root / "raw/учеба" / section.name if section.academic
                else root / section.path / "исходники") / "md-kanban" / path.stem
        return materials.plan_to(root, path, inputs, has_git, dest)

    @staticmethod
    def _single(card, after):
        return ChangeSet({card.path: (card.raw, after)}) if after != card.raw else ChangeSet()

    def plan_move(self, card, status):
        return self._single(card, cards.moved_bytes(card, status))

    def plan_archive(self, card, archived):
        return self._single(card, cards.archived_bytes(card, archived))

    def plan_note(self, card, note):
        return self._single(card, cards.journal_bytes(card, note))

    def plan_edit(self, card, fields, note, status):
        return self._single(card, cards.updated_bytes(card, fields, note, status))

    def plan_create(self, root, fields, section, note, path):
        return ChangeSet(cards.plan_new(root, fields, section, note, path=path))

    def plan_section(self, root, name, kind):
        section, edits = cards.plan_section(root, name, kind)
        return section, ChangeSet(edits)

    def plan_section_type(self, root, name):
        kind, edits = cards.plan_section_type(root, name)
        return kind, ChangeSet(edits)
