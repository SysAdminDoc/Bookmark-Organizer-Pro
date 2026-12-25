"""URL canonicalization for deduplication.

Academic-grade URL normalization inspired by:
- URL Normalization for De-duplication of Web Pages (ACM CIKM 2009)
- BrowserBookmarkChecker's URL canonicalization pipeline
"""

from urllib.parse import parse_qs, unquote_plus, urlencode, urlparse, urlunparse


# Tracking parameters to strip during normalization (60+ entries)
TRACKING_PARAMS = frozenset({
    # Google Analytics / Ads
    'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content',
    'utm_id', 'utm_source_platform', 'utm_creative_format', 'utm_marketing_tactic',
    'gclid', 'gclsrc', 'dclid', 'gbraid', 'wbraid', '_ga', '_gl', '_gid',
    # Facebook / Meta
    'fbclid', 'fb_action_ids', 'fb_action_types', 'fb_source', 'fb_ref',
    'action_object_map', 'action_type_map', 'action_ref_map',
    # Microsoft
    'msclkid', 'mkt_tok',
    # Twitter / X
    'twclid',
    # Instagram
    'igshid', 'igsh',
    # YouTube
    'si', 'feature', 'pp', 'embeds_referring_euri', 'source_ve_path',
    # Mailchimp
    'mc_cid', 'mc_eid',
    # HubSpot
    'hsa_cam', 'hsa_grp', 'hsa_mt', 'hsa_src', 'hsa_ad', 'hsa_acc',
    'hsa_net', 'hsa_ver', 'hsa_la', 'hsa_ol', 'hsa_kw', 'hsa_tgt',
    # Generic tracking
    'ref', 'source', 'ref_src', 'ref_url', 'referrer',
    'clickid', 'click_id', 'campaign_id', 'ad_id', 'adgroup_id',
    'yclid', '_hsenc', '_hsmi', '_openstat', 'spm',
})

# Default index filenames to strip from paths
INDEX_FILES = frozenset({
    'index.html', 'index.htm', 'index.php', 'index.asp', 'index.aspx',
    'index.jsp', 'index.shtml', 'index.cfm', 'default.html', 'default.htm',
    'default.asp', 'default.aspx',
})


def strip_tracking_params(url: str) -> str:
    """The URL as the user gave it, minus known tracking parameters.

    Case, ``www.``, a trailing slash, parameter order and the fragment all stay,
    because a single-page app routes on parts :func:`normalize_url` throws
    away. Nothing is re-encoded: kept parameters keep their original spelling,
    and a URL with nothing to strip comes back unchanged.
    """
    raw = str(url or "").strip()
    try:
        parsed = urlparse(raw)
    except ValueError:
        return raw
    if not parsed.query:
        return raw
    pairs = parsed.query.split("&")
    kept = [
        pair for pair in pairs
        if unquote_plus(pair.split("=", 1)[0]).lower() not in TRACKING_PARAMS
    ]
    if len(kept) == len(pairs):
        return raw
    return urlunparse(parsed._replace(query="&".join(kept)))


def normalize_url(url: str) -> str:
    """Normalize a URL for canonical deduplication.

    This is a matching key, never the address to store: see
    :func:`strip_tracking_params` for that.

    Applies RFC 3986 normalization plus practical web heuristics:
    - Lowercase scheme and host
    - Strip www. prefix
    - Remove default ports (80 for http, 443 for https)
    - Remove trailing slash
    - Remove an in-page fragment (#section), keeping a route (#/... or #!...)
    - Remove tracking/analytics query parameters
    - Sort remaining query parameters
    - Remove default index files (index.html, etc.)
    - Upgrade http to https
    """
    if url is None:
        return ""

    raw = str(url).strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
    except Exception:
        return raw.lower().rstrip('/')

    if not parsed.scheme and not parsed.netloc:
        if any(ch.isspace() for ch in raw):
            return raw.lower().rstrip('/')
        reparsed = urlparse(f"https://{raw}")
        if reparsed.hostname:
            parsed = reparsed
        else:
            return raw.lower().rstrip('/')

    scheme = (parsed.scheme or 'https').lower()
    host = (parsed.hostname or '').lower()
    if not host:
        return raw.lower().rstrip('/')
    if host.startswith('www.'):
        host = host[4:]
    try:
        port = parsed.port
    except ValueError:
        port = None

    # Remove default ports
    if (scheme == 'http' and port == 80) or (scheme == 'https' and port == 443):
        port = None

    # Normalize scheme for dedup only — the original bookmark URL is untouched.
    # http and https variants of the same page should be considered duplicates.
    if scheme == 'http':
        scheme = 'https'

    # Build netloc
    netloc = host
    if port:
        netloc = f"{host}:{port}"

    # Normalize path
    path = parsed.path or '/'

    # Remove default index files
    path_lower = path.lower()
    for idx_file in INDEX_FILES:
        if path_lower.endswith('/' + idx_file):
            path = path[:-(len(idx_file))]
            break

    # Remove trailing slash
    path = path.rstrip('/') or ''

    # Filter and sort query parameters
    if parsed.query:
        params = parse_qs(parsed.query, keep_blank_values=True)
        filtered = {
            k: v for k, v in params.items()
            if k.lower() not in TRACKING_PARAMS
        }
        query = urlencode(sorted(filtered.items()), doseq=True)
    else:
        query = ''

    # A fragment starting "/" or "!" is a single-page app's route, a different
    # page at the same address, so it stays in the key. Any other fragment is
    # an anchor within the page and is dropped, as is an empty route.
    fragment = ''
    if parsed.fragment.startswith(('/', '!')):
        fragment = parsed.fragment.rstrip('/')
        if fragment in {'', '!'}:
            fragment = ''
    return urlunparse((scheme, netloc, path, parsed.params, query, fragment))
