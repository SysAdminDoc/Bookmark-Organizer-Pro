"""Smart collections in the main table, and the workspace that manages them."""

from __future__ import annotations

from bookmark_organizer_pro.i18n import format_message
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.smart_collections import (
    SmartCollection,
    SmartCollectionManager,
)
from bookmark_organizer_pro.ui.smart_collections import SmartCollectionsDialog


class SmartCollectionActionsMixin:
    """Open, apply and keep up with smart collections."""

    smart_collection: SmartCollection | None = None  # The one the main table shows.
    _smart_collection_manager = None

    def _smart_collections(self) -> SmartCollectionManager:
        """The collections, as they are on disk now. The CLI can change them too."""
        if self._smart_collection_manager is None:
            self._smart_collection_manager = SmartCollectionManager()
        else:
            self._smart_collection_manager.reload()
        return self._smart_collection_manager

    def _saved_smart_collections(self) -> list[SmartCollection]:
        """Every usable collection, or none when the file can't be reached."""
        try:
            return self._smart_collections().list_all()
        except OSError as exc:
            log.warning("Could not read smart collections: %s", exc)
            return []

    def _show_smart_collections(self) -> None:
        """Open the smart collection workspace."""
        try:
            manager = self._smart_collections()
        except OSError as exc:
            log.warning("Could not open smart collections: %s", exc)
            self._toast(
                format_message("Smart collections could not be opened. {error}", error=exc), "error",
            )
            return
        SmartCollectionsDialog(
            self.root, manager,
            get_bookmarks=self.bookmark_manager.get_all_bookmarks,
            post_to_ui=self._post_to_ui,
            apply=self._apply_smart_collection,
            on_change=self._smart_collections_changed,
            selected_id=self.smart_collection.id if self.smart_collection else "",
        )

    def _apply_smart_collection(self, collection: SmartCollection) -> None:
        """Show one collection in the main table. Searching narrows it further."""
        self._show_only(collection=collection)
        self._set_status(format_message("Smart collection: {name}", name=collection.name))

    def _smart_collections_changed(self) -> None:
        """Keep the table in step when the collection it shows is edited or deleted."""
        if self.smart_collection is not None:
            self.smart_collection = self._smart_collections().get(self.smart_collection.id)
            self._refresh_bookmark_list()
