from urllib.parse import urlencode
from uuid import UUID


def link_to_workspace(page_url: str, workspace_id: UUID, **query: str) -> str:
    """The person can open the link in another browser, so the link itself names the workspace."""
    separator = "&" if "?" in page_url else "?"
    return f"{page_url}{separator}{urlencode({'workspace_id': workspace_id, **query})}"
