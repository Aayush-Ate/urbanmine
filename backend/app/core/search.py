"""Free-text listing search, expanded with the catalog's buyer synonyms.

Pure matching over the in-memory listing dict; no store or network.
"""
import re

from app.core.catalog import SEARCH_SYNONYMS

_WORD = re.compile(r"[a-z0-9]+")
_ALIASES = {name.lower(): tuple(terms) for name, terms in SEARCH_SYNONYMS.items()}


def _searchable_text(listing):
    material = listing.get("material") or ""
    parts = [material, listing.get("title") or "", listing.get("description") or ""]
    expanded = []
    for term in (material.lower(), *_ALIASES.get(material.lower(), ())):
        expanded.extend(_WORD.findall(term))
        expanded.append(term)
        expanded.append(term + "s")
    return " ".join(parts + expanded).lower()


def matches_query(listing, query):
    if not query:
        return True
    needle = query.strip().lower()
    if not needle:
        return True
    text = _searchable_text(listing)
    if needle in text:
        return True
    words = set(_WORD.findall(text))
    tokens = _WORD.findall(needle)
    return bool(tokens) and all(token in words for token in tokens)
