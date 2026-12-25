"""AI tag suggestions."""

from __future__ import annotations

import hashlib
import re
import json
from typing import Dict, Iterable, List, Optional

from bookmark_organizer_pro.ai import AIConfigManager, create_ai_client
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.models import Bookmark
from bookmark_organizer_pro.utils.safe import sanitize_for_prompt
from bookmark_organizer_pro.services.tag_linter import _slug as normalize_tag
from bookmark_organizer_pro.services.ai_operation import (
    AIBudget,
    AIBudgetExceeded,
    AICancellationToken,
    AIOperation,
    AIOperationCancelled,
    call_ai,
    operation_scope,
)


class AITagSuggester:
    """Generate tag suggestions using AI"""

    _MAX_CACHE = 2048

    # Pages that never carry useful topical tags. Tagging them is how a library
    # fills up with "403", "cloudflare", and "accept-cookies" tags.
    #
    # An interstitial's title is essentially nothing but the wall itself, while
    # an article ABOUT one of these topics carries real words around the phrase.
    # Matching a bare substring cannot tell "403 Forbidden" from "The Forbidden
    # City travel guide", so a match only suppresses when almost nothing is left
    # of the title once the matched phrase and site name are removed.
    _UNTAGGABLE_PATTERNS = (
        (re.compile(r"^\s*(?:error\s+)?(?:40[13489]|429|50[023])\b"), "http-error-page"),
        (re.compile(r"\b(?:http\s+)?error\s+(?:40[13489]|429|50[023])\b"), "http-error-page"),
        (re.compile(r"\b(?:page\s+not\s+found|404\s+not\s+found)\b"), "http-error-page"),
        (re.compile(r"\b(?:40[13]\s+forbidden|access\s+denied|access\s+forbidden)\b"), "http-error-page"),
        (re.compile(r"\b(?:sign\s*in|log\s*in|login)\s+(?:to\s+continue|required)\b"), "login-wall"),
        (re.compile(r"\b(?:please\s+(?:sign|log)\s*in|authentication\s+required)\b"), "login-wall"),
        (re.compile(r"\b(?:just\s+a\s+moment|checking\s+your\s+browser|attention\s+required)\b"), "captcha"),
        (re.compile(r"\b(?:are\s+you\s+(?:a\s+)?(?:human|robot)\??|verify\s+you\s+are\s+(?:a\s+)?human)\b"), "captcha"),
        (re.compile(r"\b(?:enable\s+javascript\s+and\s+cookies|please\s+verify\s+you\s+are\s+human)\b"), "captcha"),
        (re.compile(r"\b(?:accept\s+(?:all\s+)?cookies|(?:we\s+use|this\s+site\s+uses)\s+cookies"
                    r"(?:\s+to\s+[a-z\s]{0,40})?)"), "cookie-wall"),
    )

    # A title still counts as an interstitial if this little survives the match.
    _RESIDUE_LIMIT = 12

    # Extracted text longer than this belongs to a real page; cookie banners and
    # login footers appear on plenty of perfectly taggable articles.
    _INTERSTITIAL_TEXT_LIMIT = 800

    # Site-name tails such as " - Example News" carry no topical meaning.
    _SITE_SUFFIX = re.compile(r"\s*[|–—-]\s*[^|–—-]{1,40}$")

    def __init__(self, ai_config: AIConfigManager):
        self.ai_config = ai_config
        self._cache: Dict[str, List[str]] = {}

    @classmethod
    def _wall_reason(cls, text: str, *, require_short_residue: bool = True) -> Optional[str]:
        """Reason this text is a wall rather than content, or None.

        ``require_short_residue`` distinguishes the two callers. A title has to
        be almost nothing but the wall phrase, because articles discuss these
        topics. A page body short enough to be an interstitial needs no such
        test: there is no article there to protect.
        """
        candidate = str(text or "").strip().lower()
        if not candidate:
            return None
        stripped = cls._SITE_SUFFIX.sub("", candidate) or candidate
        for pattern, reason in cls._UNTAGGABLE_PATTERNS:
            match = pattern.search(stripped)
            if not match:
                continue
            if not require_short_residue:
                return reason
            residue = (stripped[: match.start()] + " " + stripped[match.end():])
            residue = re.sub(r"[^a-z0-9]+", " ", residue).strip()
            if len(residue) <= cls._RESIDUE_LIMIT:
                return reason
        return None

    @classmethod
    def untaggable_reason(cls, title: Optional[str] = "", page_text: Optional[str] = None) -> Optional[str]:
        """Return why a page cannot carry topical tags, or None when it can.

        The title is judged on its own, and extracted text only counts when
        there is barely any of it: a long article is still taggable even though
        its footer says "we use cookies" or "sign in to continue".
        """
        reason = cls._wall_reason(title)
        if reason:
            return reason
        text = str(page_text or "").strip()
        if text and len(text) <= cls._INTERSTITIAL_TEXT_LIMIT:
            return cls._wall_reason(text, require_short_residue=False)
        return None

    def _vocabulary(self, existing_tags: Optional[List[str]]) -> List[str]:
        seen: Dict[str, None] = {}
        for tag in existing_tags or []:
            slug = normalize_tag(str(tag))
            if slug:
                seen.setdefault(slug, None)
        return list(seen)

    def _build_prompt(self, bookmark: Bookmark, vocabulary: List[str], mode: str, limit: int) -> str:
        # A capped, vocabulary-anchored prompt. Asking for tags that must NOT
        # duplicate existing ones guarantees a new tag on every bookmark.
        shown = vocabulary[:200]
        if mode == "existing-only" and shown:
            instruction = (
                f"Choose at most {limit} tags for this bookmark, using ONLY tags from the "
                f"allowed list. Never invent a tag. Return an empty array if none apply."
            )
        elif mode == "existing-only":
            instruction = "Return an empty array: no tags exist yet and new tags are not allowed."
        elif mode == "prefer-existing" and shown:
            instruction = (
                f"Choose at most {limit} tags for this bookmark. Strongly prefer reusing tags "
                f"from the existing list; only invent a tag when nothing existing fits."
            )
        else:
            instruction = f"Suggest at most {limit} tags for this bookmark."
        vocabulary_block = (
            "Existing tags: " + json.dumps(shown) if shown else "Existing tags: none yet"
        )
        return f"""{instruction}
Tags must be lowercase, one or two words, and describe the content, topic, or purpose.

{vocabulary_block}

URL: {sanitize_for_prompt(bookmark.url, 500)}
Title: {sanitize_for_prompt(bookmark.title, 200)}
Domain: {sanitize_for_prompt(bookmark.domain, 100)}
Notes: {sanitize_for_prompt(bookmark.notes[:200] if bookmark.notes else 'None', 200)}

Return only a JSON array of tag strings: ["tag1", "tag2", ...]"""

    @staticmethod
    def constrain(tags: Iterable[str], vocabulary: Iterable[str], mode: str, limit: int) -> List[str]:
        """Normalize, filter, and cap model-proposed tags.

        Shared by every tagging path so one setting governs them all: the
        single-bookmark suggester, the batch processor, and the desktop
        enrichment run.
        """
        allowed = {normalize_tag(str(t)) for t in vocabulary}
        result: List[str] = []
        for raw in tags:
            slug = normalize_tag(str(raw))
            if not slug or slug in result:
                continue
            if mode == "existing-only" and slug not in allowed:
                continue
            result.append(slug)
            if len(result) >= max(1, int(limit)):
                break
        return result

    def suggest_tags(
        self,
        bookmark: Bookmark,
        existing_tags: List[str] = None,
        *,
        page_text: Optional[str] = None,
        operation: AIOperation | None = None,
        cancel_token: AICancellationToken | None = None,
        budget: AIBudget | None = None,
        job_ledger=None,
    ) -> List[str]:
        """Get AI-suggested tags for a bookmark"""
        provider = getattr(self.ai_config, "get_provider", lambda: "")
        backend = provider() if callable(provider) else ""
        mode = self.ai_config.get_tag_vocabulary_mode()
        limit = self.ai_config.get_max_suggested_tags()
        vocabulary = self._vocabulary(existing_tags)
        with operation_scope(
            "tag_suggestion",
            operation=operation,
            token=cancel_token,
            budget=budget,
            job_ledger=job_ledger,
            backend=str(backend or ""),
            bookmark_id=getattr(bookmark, "id", None),
            url_or_domain=getattr(bookmark, "domain", ""),
        ) as owned_operation:
            owned_operation.check()

            suppressed = self.untaggable_reason(bookmark.title, page_text)
            if suppressed:
                owned_operation.fail(f"tagging skipped: {suppressed}", retryable=False)
                log.info(f"Skipped tag suggestion for {bookmark.url}: {suppressed}")
                return []

            # The vocabulary is part of the answer in every mode except "free",
            # so a library whose tags changed must not be served an older list.
            vocabulary_fingerprint = hashlib.sha256(
                "\0".join(sorted(vocabulary)).encode("utf-8")
            ).hexdigest()[:16] if mode != "free" else "free"
            cache_key = f"{mode}:{limit}:{vocabulary_fingerprint}:{bookmark.url}:{bookmark.title}"
            if cache_key in self._cache:
                return self._cache[cache_key]

            try:
                client = create_ai_client(self.ai_config)
                prompt = self._build_prompt(bookmark, vocabulary, mode, limit)
                response_text = call_ai(
                    client.complete,
                    prompt,
                    system="You are a tag suggestion assistant. Respond only with a JSON array of strings.",
                    max_tokens=200,
                    temperature=0.3,
                    operation=owned_operation,
                )
                owned_operation.check()
                if response_text:
                    arr_match = re.search(r'\[[\s\S]*?\]', response_text)
                    if arr_match:
                        tags = json.loads(arr_match.group())
                        if isinstance(tags, list):
                            cleaned = self.constrain(tags, vocabulary, mode, limit)
                            if len(self._cache) >= self._MAX_CACHE:
                                try:
                                    self._cache.pop(next(iter(self._cache)))
                                except StopIteration:
                                    pass
                            self._cache[cache_key] = cleaned
                            return cleaned
            except (AIOperationCancelled, AIBudgetExceeded):
                raise
            except Exception as e:
                owned_operation.fail(e)
                log.warning(f"AI tag suggestion failed for {bookmark.url}: {e}")

            # Fallback: generate from content
            return self.constrain(
                self._generate_fallback_tags(bookmark), vocabulary, mode, limit
            )
    
    def _generate_fallback_tags(self, bookmark: Bookmark) -> List[str]:
        """Generate tags without AI"""
        tags = set()
        
        # From domain
        domain_parts = bookmark.domain.replace('.', ' ').split()
        for part in domain_parts:
            if len(part) > 3 and part not in ['www', 'com', 'org', 'net', 'edu']:
                tags.add(part.lower())
        
        # From title words
        stop_words = {'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of', 'with', 'by'}
        words = re.findall(r'\b[a-zA-Z]{4,}\b', bookmark.title.lower())
        for word in words[:5]:
            if word not in stop_words:
                tags.add(word)
        
        return list(tags)[:7]
