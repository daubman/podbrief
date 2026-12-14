"""Subscriber sessions for domains that gate their articles.

Keyed on DOMAIN and consulted by the single shared fetch path, so a story is
still fetched exactly ONCE for everybody: `article_cache` stores the body on the
Story (`user_id = 0`) and every listener reads that row. A per-user credential
would either refetch the same article per listener or make the stored body
depend on whose run happened first.

Three properties this file exists to guarantee, because the credential belongs
to a real person's paid account:

  SCOPED   the cookie is attached only when the request host matches the
           registered domain (or a subdomain of it). It is never sent anywhere
           else, and `cookie_for` is the only way to read one.
  CAPPED   `daily_cap` bounds fetches per day. A subscriber does not open 300
           articles; a burst that looks like scraping is what gets a person's
           login flagged, and that risk lands on them, not on us.
  SELF-DISABLING  repeated failures flip the row to `stale` so an expired
           session stops being replayed against the publisher forever.
"""
import datetime
from urllib.parse import urlparse

# Sent only alongside a credential, so the request looks like the browser the
# session was minted in rather than a bare API client.
LOGGED_IN_HEADERS = {
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}

# After this many consecutive failures the session is treated as expired rather
# than retried. Replaying a dead cookie is both useless and conspicuous.
MAX_CONSECUTIVE_FAILURES = 5


def host_of(url):
    try:
        return (urlparse(url).hostname or "").lower().lstrip(".")
    except Exception:
        return ""


def _matches(domain, host):
    """Exact host or a subdomain of it - never a suffix coincidence.

    "nytimes.com" must match "www.nytimes.com" but NOT "notnytimes.com".
    """
    domain = (domain or "").lower().lstrip(".")
    if not domain or not host:
        return False
    return host == domain or host.endswith("." + domain)


def cookie_for(url, session=None):
    """Cookie header for this URL, or None. Consumes one unit of the daily cap.

    Returns None rather than raising for every refusal - no credential, wrong
    host, disabled, stale, or capped - because the caller's correct behaviour is
    identical in all of them: fetch anonymously.
    """
    host = host_of(url)
    if not host:
        return None
    from models.db import DomainCredential, get_session
    own = session is None
    s = get_session() if own else session
    try:
        today = datetime.date.today().isoformat()
        for row in s.query(DomainCredential).filter(
                DomainCredential.enabled == True).all():  # noqa: E712
            if not _matches(row.domain, host):
                continue
            if row.status == "stale":
                return None
            if (row.used_date or "") != today:
                row.used_date = today
                row.used_today = 0
            if (row.used_today or 0) >= (row.daily_cap or 120):
                return None
            row.used_today = (row.used_today or 0) + 1
            if own:
                s.commit()
            return row.cookies
        return None
    except Exception:
        return None
    finally:
        if own:
            s.close()


def domain_for(url, session=None):
    """The registered credential domain covering this URL, or None.

    The browser path needs the domain to scope the cookies it sets; `cookie_for`
    returns only the header value. No cap is consumed here - `cookie_for` already
    charged for this fetch.
    """
    host = host_of(url)
    if not host:
        return None
    from models.db import DomainCredential, get_session
    own = session is None
    s = get_session() if own else session
    try:
        for row in s.query(DomainCredential).filter(
                DomainCredential.enabled == True).all():  # noqa: E712
            if _matches(row.domain, host) and row.status != "stale":
                return row.domain
        return None
    except Exception:
        return None
    finally:
        if own:
            s.close()


def record_result(url, ok, session=None):
    """Mark a credentialed fetch as having worked or not."""
    host = host_of(url)
    if not host:
        return
    from models.db import DomainCredential, get_session
    own = session is None
    s = get_session() if own else session
    try:
        for row in s.query(DomainCredential).all():
            if not _matches(row.domain, host):
                continue
            now = datetime.datetime.utcnow()
            if ok:
                row.last_ok_at = now
                row.consecutive_failures = 0
                row.status = "ok"
            else:
                row.last_failed_at = now
                row.consecutive_failures = (row.consecutive_failures or 0) + 1
                if row.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    row.status = "stale"
            if own:
                s.commit()
            return
    except Exception:
        pass
    finally:
        if own:
            s.close()


def status_summary():
    """What the UI may see. Never includes the cookie itself."""
    from models.db import DomainCredential, get_session
    s = get_session()
    try:
        out = []
        today = datetime.date.today().isoformat()
        for r in s.query(DomainCredential).order_by(DomainCredential.domain).all():
            out.append({
                "id": r.id,
                "domain": r.domain,
                "label": r.label,
                "enabled": bool(r.enabled),
                "status": r.status,
                "daily_cap": r.daily_cap,
                "used_today": (r.used_today or 0) if r.used_date == today else 0,
                "consecutive_failures": r.consecutive_failures or 0,
                "last_ok_at": r.last_ok_at.isoformat() if r.last_ok_at else None,
                "added": r.created_at.isoformat() if r.created_at else None,
                "cookie_present": bool(r.cookies),
            })
        return out
    finally:
        s.close()
