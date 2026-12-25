"""Whether files can be saved, found out before anything is paid for (D58). Nothing is created."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class FolderError(Exception):
    """A file couldn't be saved where the user asked."""


def _require_writable(folder: Path, what: str) -> None:
    try:
        # A real file: permissions alone don't show a read-only disk.
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as err:
        raise FolderError(
            f"can't write to the folder {folder}, needed for {what} ({err.strerror})"
        ) from None


def require_folder(folder: Path, what: str) -> None:
    """For a folder that is made if it doesn't exist: the nearest one that does must be writable."""
    while not os.path.lexists(folder) and folder != folder.parent:
        folder = folder.parent
    _require_writable(folder, what)


def require_file(path: Path, what: str) -> None:
    """For a file that will be written to, in a folder that is made if it doesn't exist."""
    if path.is_dir():
        raise FolderError(f"{path}, needed for {what}, is a folder")
    if path.exists() and not os.access(path, os.W_OK):
        raise FolderError(f"can't write to the file {path}, needed for {what}")
    require_folder(path.parent, what)


def require_deck(path: Path) -> None:
    """For the deck, which replaces any old one. Its folder isn't made, as it may be mistyped."""
    if path.is_dir():
        raise FolderError(f"{path}, given for the deck, is a folder")
    folder = path.resolve().parent
    if not folder.is_dir():
        raise FolderError(f"the folder {folder}, given for the deck, doesn't exist")
    _require_writable(folder, "the deck")
    try:
        tempfile.gettempdir()  # the deck is put together there
    except OSError as err:
        raise FolderError(f"there is no folder for temporary files ({err.strerror})") from None
