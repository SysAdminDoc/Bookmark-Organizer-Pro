"""Export commands for the bop CLI."""

from __future__ import annotations

import argparse
from pathlib import Path

from bookmark_organizer_pro.cli_commands.base import CommandBase
from bookmark_organizer_pro.i18n import format_plural


class ExportCommandsMixin(CommandBase):
    """File, ZIP, encrypted, Obsidian, EPUB, feed, OPDS, graph and Zotero exports."""

    def _cmd_export(self, ns: argparse.Namespace):
        """Export bookmarks"""
        filepath = ns.file
        skip_unsafe = bool(getattr(ns, "skip_unsafe_links", False))
        left_out = 0

        if filepath.endswith(".html"):
            left_out = self.bookmark_manager.export_html(filepath, skip_unsafe_links=skip_unsafe)
        elif filepath.endswith(".json"):
            self.bookmark_manager.export_json(filepath)
        elif filepath.endswith(".csv"):
            self.bookmark_manager.export_csv(filepath)
        elif filepath.endswith(".md"):
            self.bookmark_manager.export_markdown(filepath)
        elif filepath.endswith(".xbel"):
            from bookmark_organizer_pro.io_formats import XBELHandler
            XBELHandler.export(self.bookmark_manager.get_all_bookmarks(), filepath)
        else:
            print(f"Note: unrecognized extension; writing HTML to {filepath}.html")
            filepath += ".html"
            left_out = self.bookmark_manager.export_html(filepath, skip_unsafe_links=skip_unsafe)

        count = len(self.bookmark_manager.get_all_bookmarks()) - left_out
        print(format_plural("✓ Exported {count} bookmark to {path}", "✓ Exported {count} bookmarks to {path}",
                            count, count=count, path=filepath))
        if left_out:
            print(format_plural("  left out {count} javascript: or data: link",
                                "  left out {count} javascript: or data: links", left_out, count=left_out))
        return 0

    def _cmd_zip_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.zip_export import ZipExporter
        ze = ZipExporter()
        target = ns.target
        out_path = Path(ns.path) if ns.path else None
        if target == "all":
            ok, path = ze.export_collection(self.bookmark_manager.get_all_bookmarks(), out_path=out_path)
            if not ok:
                return self._failure(f"ZIP export failed: {path}")
            print(f"wrote: {path}")
        else:
            try:
                bid = int(target)
            except ValueError:
                return self._usage_error("error: bookmark ID must be an integer")
            bm = self.bookmark_manager.get_bookmark(bid)
            if not bm:
                return self._failure("Bookmark not found")
            ok, path = ze.export_one(bm, out_path=out_path)
            if not ok:
                return self._failure(f"ZIP export failed: {path}")
            print(f"wrote: {path}")
        return 0

    def _cmd_encrypt(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.encryption import encrypt_to_file
        from bookmark_organizer_pro.services.settings_store import active_library_file
        import getpass as _getpass
        passphrase = ns.passphrase
        src = Path(ns.src) if ns.src else active_library_file()
        dst = Path(ns.dst) if ns.dst else None
        use_recovery = getattr(ns, 'recovery', True)
        if not passphrase:
            passphrase = _getpass.getpass("Passphrase: ")
        if not passphrase:
            return self._usage_error("error: passphrase required")
        try:
            out_path = dst or src.with_suffix(src.suffix + ".enc")
            rk = encrypt_to_file(passphrase, src.read_bytes(), out_path, recovery=use_recovery)
            print(f"encrypted -> {out_path}")
            if rk:
                print(f"\nRECOVERY KEY (save this, it can decrypt without the passphrase):\n  {rk}\n")
        except Exception as e:
            return self._failure(f"Encryption failed: {e}")
        return 0

    def _cmd_decrypt(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.encryption import EncryptedStore
        import getpass as _getpass
        passphrase = ns.passphrase
        src_val = ns.src
        dst = Path(ns.dst) if ns.dst else None
        recovery_key = getattr(ns, 'recovery_key', None)

        if recovery_key and passphrase:
            # Recovery mode has no passphrase, so its one or two positional
            # values are source and optional destination respectively.
            if src_val and dst is None:
                dst = Path(src_val)
            src_val = passphrase
            passphrase = None
        elif passphrase and not src_val:
            src_val = passphrase
            passphrase = None

        if not src_val:
            return self._usage_error("usage: decrypt [passphrase] <src> [dst]")

        src = Path(src_val)

        if recovery_key:
            try:
                out_path = dst or src.with_suffix("")
                EncryptedStore.decrypt_recovery_file(src, recovery_key, out_path)
                print(f"decrypted (recovery key) -> {out_path}")
            except Exception as e:
                return self._failure(f"Decryption failed: {e}")
            return 0

        if not passphrase:
            passphrase = _getpass.getpass("Passphrase: ")
        if not passphrase:
            return self._usage_error("error: passphrase required")
        try:
            store = EncryptedStore(passphrase)
            was_legacy = EncryptedStore.format_version(src.read_bytes()) in (1, 2)
            out = store.decrypt_file(src, dst)
            store.close()
            print(f"decrypted -> {out}")
            if was_legacy and EncryptedStore.format_version(src.read_bytes()) not in (1, 2):
                print(f"upgraded {src.name} to the current encrypted format")
        except Exception as e:
            return self._failure(f"Decryption failed: {e}")
        return 0

    def _cmd_obsidian_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.obsidian_export import export_collection
        if not ns.vault_path:
            return self._usage_error(
                "usage: obsidian-export <vault_path> [--tag TAG] "
                "[--category CAT] [--since DATE]"
            )
        vault = Path(ns.vault_path).expanduser()
        bms = self.bookmark_manager.get_all_bookmarks()
        paths = export_collection(bms, vault, tag_filter=ns.tag,
                                  category_filter=ns.category, since=ns.since)
        print(f"Exported {len(paths)} bookmarks to {vault}")

    def _cmd_epub_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.epub_export import export_epub
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_epub(bms, output_path=output, title=ns.title, language=ns.language)
        print(f"EPUB exported: {path} ({len(bms)} bookmarks)")

    def _cmd_atom_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_atom
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_atom(bms, title=ns.title, output_path=output)
        print(f"Atom feed exported: {path} ({len(bms)} entries)")

    def _cmd_json_feed(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_json_feed
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_json_feed(bms, title=ns.title, output_path=output)
        print(f"JSON Feed exported: {path} ({len(bms)} items)")

    def _cmd_opds_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_opds
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_opds(bms, title=ns.title, output_path=output,
                           catalog_url=ns.catalog_url)
        print(f"OPDS feed exported: {path} ({len(bms)} entries)")

    def _cmd_opds2_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.feed_export import export_opds2
        bms = self.bookmark_manager.get_all_bookmarks()
        if ns.tag:
            tag_l = ns.tag.lower()
            bms = [b for b in bms if any(t.lower() == tag_l for t in b.tags)]
        output = Path(ns.output) if ns.output else None
        path = export_opds2(bms, title=ns.title, output_path=output,
                            catalog_url=ns.catalog_url)
        print(f"OPDS 2.0 feed exported: {path} ({len(bms)} entries)")

    def _cmd_graph_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.bookmark_graph import export_bookmark_graph_json
        output = Path(ns.output) if ns.output else None
        limit = ns.limit
        bookmarks = self.bookmark_manager.get_all_bookmarks()
        path = export_bookmark_graph_json(bookmarks, output_path=output, max_bookmarks=limit)
        print(f"Graph exported: {path} ({min(len(bookmarks), max(0, limit))} bookmarks)")

    def _cmd_zotero_export(self, ns: argparse.Namespace):
        from bookmark_organizer_pro.services.zotero_interop import export_zotero_rdf
        output = Path(ns.output) if ns.output else None
        bms = self.bookmark_manager.get_all_bookmarks()
        path = export_zotero_rdf(bms, output_path=output)
        print(f"Zotero RDF export: {path} ({len(bms)} items)")
