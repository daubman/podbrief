"""Headless-Chromium fetch for publishers whose bot gate rejects curl_cffi.

Measured 2026-09-30: nytimes.com answers curl_cffi's Chrome impersonation with
a 774-byte DataDome challenge (status 403) BEFORE the subscriber cookie is ever
evaluated - the stored credential is valid and never gets used. TLS
impersonation passes most bot checks but not DataDome's; a real browser does.

Scope of use is deliberately narrow:

  - `_http_get` only calls this when site_auth has a live credential for the
    host AND the cheap path already failed. Nothing else pays the startup cost.
  - One browser fetch at a time, process-wide (`_lock`). The scorer's thread
    pool would otherwise launch several Chromium processes at once.
  - The credential's `daily_cap` still bounds calls: `cookie_for` consumed one
    unit before this was ever invoked.

The cookie is a real person's subscription session. It is loaded into a fresh
browser context scoped to the credential's registered domain, never logged,
and the context is destroyed after the one page load.
"""
import threading

_lock = threading.Semaphore(1)

# A challenge page is tiny and names itself. An article never does.
_CHALLENGE_MARKERS = ("captcha-delivery", "datadome")

# Media a text extractor will never read. Blocking them is a measurable speedup
# on a page that wants to download megabytes before it settles.
_BLOCK_TYPES = frozenset({"image", "media", "font"})


# Anti-bot tokens, not session tokens. A stored copy is hours-to-days stale by
# the time a fetch replays it, and presenting one flags the session instead of
# authenticating it - measured 2026-09-30: the same nytimes.com fetch returned
# DataDome's 403 challenge WITH the saved `datadome` cookie and 200 without it.
# The gate re-mints these itself once the browser passes.
_ANTIBOT_COOKIES = frozenset({"datadome", "__cf_bm"})


def _cookie_objects(cookie_header, domain):
    """'k=v; k2=v2' -> playwright cookie dicts, scoped to the credential domain.

    Leading dot makes the cookie valid for subdomains (www.nytimes.com needs
    the cookie minted on nytimes.com). Domain comes from the credential row,
    NOT from parsing the URL, so a redirect cannot widen where it is sent.
    """
    out = []
    for part in (cookie_header or "").split(";"):
        name, sep, value = part.strip().partition("=")
        if not name or not sep or name.lower() in _ANTIBOT_COOKIES:
            continue
        out.append({
            "name": name,
            "value": value.strip(),
            "domain": "." + domain.lstrip("."),
            "path": "/",
            "secure": True,
            "sameSite": "Lax",
        })
    return out


def _is_challenge(html):
    if not html:
        return True
    low = html[:8000].lower()
    return any(m in low for m in _CHALLENGE_MARKERS) and len(html) < 20000


def get(url, cookie, domain, timeout=45):
    """Render one URL in headless Chromium and return (status, html).

    `status` is the last document response's status when we can observe it, or
    200 when the settled DOM is clearly a real page - the challenge reload means
    the original goto() response object can belong to the 403 challenge.

    Returns (status, "") on any failure. The caller records the credential as
    failed; importing playwright is attempted inside the call so a box without
    the package degrades to the pre-browser behaviour rather than crashing the
    fetch path.
    """
    if not cookie or not domain:
        return 0, ""
    with _lock:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return 0, ""
        try:
            with sync_playwright() as p:
                # Headed, not headless, and with the automation flags stripped:
                # measured 2026-09-30, DataDome challenges BOTH playwright
                # headless modes AND a headed launch that still advertises
                # automation (--enable-automation / the blink AutomationControlled
                # feature), but passes headed with both removed - including under
                # xvfb. On the server the display is Xvfb (compose `command`).
                launch_args = dict(
                    args=["--disable-blink-features=AutomationControlled"],
                    ignore_default_args=["--enable-automation"],
                )
                try:
                    browser = p.chromium.launch(channel="chromium",
                                                headless=False,
                                                **launch_args)
                except Exception:
                    # No display (local dev without a window server): headless
                    # still works on sites whose gate is weaker than DataDome's.
                    browser = p.chromium.launch(headless=True, **launch_args)
                try:
                    context = browser.new_context(
                        locale="en-US",
                        timezone_id="America/New_York",
                    )
                    context.add_init_script(
                        "Object.defineProperty(navigator, 'webdriver',"
                        " {get: () => undefined})")
                    context.add_cookies(_cookie_objects(cookie, domain))
                    page = context.new_page()
                    page.route(
                        "**/*",
                        lambda r: r.abort()
                        if r.request.resource_type in _BLOCK_TYPES
                        else r.continue_(),
                    )
                    status = 0
                    resp = page.goto(url, wait_until="domcontentloaded",
                                     timeout=timeout * 1000)
                    if resp is not None:
                        status = resp.status
                    html = page.content()
                    # A passed bot check reloads the real article in place. Give
                    # it a few seconds; the challenge page, if it wins, is small
                    # and self-labelling.
                    for _ in range(4):
                        if not _is_challenge(html):
                            break
                        page.wait_for_timeout(2500)
                        html = page.content()
                        if page.url != url:
                            url = page.url
                    if _is_challenge(html):
                        return status or 403, html
                    return 200, html
                finally:
                    browser.close()
        except Exception:
            return 0, ""
