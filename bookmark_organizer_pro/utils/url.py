"""URL canonicalization for deduplication.

Academic-grade URL normalization inspired by:
- URL Normalization for De-duplication of Web Pages (ACM CIKM 2009)
- BrowserBookmarkChecker's URL canonicalization pipeline
"""

from functools import lru_cache
from typing import FrozenSet, List
from urllib.parse import parse_qs, unquote_plus, urlencode, urlparse, urlunparse


# The one table every cleaner and the duplicate check share.
#
# Stripped on every host: these names carry click and campaign IDs and are
# not used for page content anywhere worth worrying about.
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
    # Mailchimp
    'mc_cid', 'mc_eid',
    # HubSpot
    'hsa_cam', 'hsa_grp', 'hsa_mt', 'hsa_src', 'hsa_ad', 'hsa_acc',
    'hsa_net', 'hsa_ver', 'hsa_la', 'hsa_ol', 'hsa_kw', 'hsa_tgt',
    # Generic click IDs
    'clickid', 'click_id', 'yclid', '_hsenc', '_hsmi', '_openstat', 'spm',
})

# Any name starting with one of these is tracking on every host too.
TRACKING_PREFIXES = ('utm_', 'hsa_')

# Names that are real page parameters on many sites (``ref`` picks a branch on
# GitHub, ``source`` and ``feature`` filter plenty of search pages) and are
# tracking only on the hosts named here. A host also covers its subdomains.
_AMAZON_TRACKING = frozenset({
    'ref', 'ref_', 'pf_rd_i', 'pf_rd_m', 'pf_rd_p', 'pf_rd_r', 'pf_rd_s', 'pf_rd_t',
    'pd_rd_i', 'pd_rd_r', 'pd_rd_w', 'pd_rd_wg', 'content-id', 'crid', 'sprefix', 'qid',
})
_TWITTER_TRACKING = frozenset({'ref_src', 'ref_url', 's', 't'})
HOST_TRACKING_PARAMS = {
    'youtube.com': frozenset({'si', 'feature', 'pp', 'embeds_referring_euri', 'source_ve_path'}),
    'youtu.be': frozenset({'si', 'feature'}),
    'spotify.com': frozenset({'si'}),
    'twitter.com': _TWITTER_TRACKING,
    'x.com': _TWITTER_TRACKING,
    'medium.com': frozenset({'source'}),
    'reddit.com': frozenset({'share_id', 'ref', 'ref_source', 'rdt'}),
    'facebook.com': frozenset({'ref', 'fref', 'hc_ref', '__tn__', '__cft__', 'mibextid'}),
    'linkedin.com': frozenset({'trk', 'trackingid', 'refid', 'lipi'}),
    'tiktok.com': frozenset({'_r', '_t', 'is_from_webapp', 'sender_device', 'is_copy_url', 'refer'}),
    'producthunt.com': frozenset({'ref'}),
    'google.com': frozenset({'ved', 'ei', 'usg', 'oq', 'gs_lcp', 'gs_lp', 'sclient', 'sxsrf', 'aqs', 'rlz'}),
    'amazon.com': _AMAZON_TRACKING,
    'amazon.ca': _AMAZON_TRACKING,
    'amazon.co.uk': _AMAZON_TRACKING,
    'amazon.de': _AMAZON_TRACKING,
    'amazon.fr': _AMAZON_TRACKING,
    'amazon.com.au': _AMAZON_TRACKING,
}


@lru_cache(maxsize=1024)
def host_tracking_params(host: str) -> FrozenSet[str]:
    """The ambiguous names that count as tracking on ``host``."""
    host = str(host or '').lower().rstrip('.')
    names: set = set()
    for listed, params in HOST_TRACKING_PARAMS.items():
        if host == listed or host.endswith('.' + listed):
            names.update(params)
    return frozenset(names)


def is_tracking_param(name: str, host: str = '') -> bool:
    """Whether the query parameter ``name`` is tracking on ``host``."""
    key = str(name or '').lower()
    return (
        key in TRACKING_PARAMS
        or key.startswith(TRACKING_PREFIXES)
        or key in host_tracking_params(host)
    )


def tracking_params_in(url: str) -> List[str]:
    """The tracking parameter names :func:`strip_tracking_params` would remove."""
    try:
        parsed = urlparse(str(url or '').strip())
    except ValueError:
        return []
    names: List[str] = []
    for pair in parsed.query.split('&') if parsed.query else ():
        name = unquote_plus(pair.split('=', 1)[0])
        if is_tracking_param(name, parsed.hostname or '') and name not in names:
            names.append(name)
    return names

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
    a blank one included, and a URL with nothing to strip comes back unchanged.
    """
    raw = str(url or "").strip()
    try:
        parsed = urlparse(raw)
    except ValueError:
        return raw
    if not parsed.query:
        return raw
    host = parsed.hostname or ""
    pairs = parsed.query.split("&")
    kept = [
        pair for pair in pairs
        if not is_tracking_param(unquote_plus(pair.split("=", 1)[0]), host)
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
            if not is_tracking_param(k, host)
        }
        query = urlencode(sorted(filtered.items()), doseq=True)
    else:
        query = ''

    # A fragment starting "/" or "!", or holding a "/" anywhere (Gmail's
    # "#inbox/<id>"), is a web app's route, a different page at the same
    # address, so it stays in the key. Any other fragment is an anchor within
    # the page and is dropped, as is an empty route and a ":~:text=" highlight.
    fragment = ''
    route = parsed.fragment.split(':~:', 1)[0]
    if route.startswith(('/', '!')) or '/' in route:
        fragment = route.rstrip('/')
        if fragment in {'', '!'}:
            fragment = ''
    return urlunparse((scheme, netloc, path, parsed.params, query, fragment))
