"""Trusted built-in/locally installed adapters only; never import vault files."""
from default_adapter import StandardAdapter
from adapter_lighthouse import LighthouseAdapter
from adapter_folder_index import FolderIndexAdapter
from adapter_course_vault import CourseVaultAdapter

DEFAULT = StandardAdapter()
FORMATS = (LighthouseAdapter(), FolderIndexAdapter(), CourseVaultAdapter())

def select_adapter(root):
    if root and root.is_dir():
        matches = [adapter for adapter in FORMATS if adapter.supports(root)]
        if len(matches) > 1:
            raise ValueError("База одновременно размечена для нескольких адаптеров.")
        if matches:
            return matches[0]
    return DEFAULT
