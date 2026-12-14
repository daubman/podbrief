"""Records what we spend on the Anthropic API, and reads Anthropic's own numbers.

Two independent sources, because neither alone is enough:

1. **Local ledger** (`llm_spend` table). Every paid call DSPy makes is recorded
   with tokens and LiteLLM's computed cost, tagged with what asked for it
   (optimizer / judge / spot-check) and which prompt. Always available, and the
   only source that can attribute cost to a feature.
2. **Anthropic Admin API** (optional). Org-wide usage and cost straight from
   Anthropic, which catches spend this app did not make. Requires an *Admin* API
   key (`sk-ant-admin...`), created by an org owner at console.anthropic.com ->
   Settings -> Admin keys. A normal `ANTHROPIC_API_KEY` returns 401 here.
"""
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from pipeline.progress import log

ADMIN_BASE = "https://api.anthropic.com/v1/organizations"


def watermark(lm):
    """Length of an LM's history right now, to diff against later."""
    try:
        return len(lm.history)
    except Exception:
        return 0


def record(lm, start_index, source, prompt_key=None, run_id=None):
    """Roll up lm.history[start_index:] into one llm_spend row.

    DSPy writes `usage` and `cost` onto every history entry; `cost` is None when
    the call was served from the local disk cache, which is how we separate
    "free because cached" from "actually billed".
    """
    try:
        entries = list(lm.history)[start_index:]
    except Exception:
        return None
    if not entries:
        return None

    model = getattr(lm, "model", "unknown")
    # A local model costs nothing and has no pricing in LiteLLM, so `cost` comes
    # back None - the same signal a cache hit gives. Recording it would both
    # pollute the paid ledger and overstate the cache hit rate (a fully local
    # run reported "3 calls, 3 cached"). The ledger tracks paid spend only.
    if str(model).startswith("openai/") or "claude" not in str(model):
        return {"calls": len(entries), "cached_calls": 0, "cost": 0.0,
                "input": 0, "output": 0, "cache_creation": 0, "cache_read": 0,
                "local": True}

    totals = {
        "calls": 0, "cached_calls": 0, "cost": 0.0,
        "input": 0, "output": 0, "cache_creation": 0, "cache_read": 0,
    }

    for e in entries:
        totals["calls"] += 1
        cost = e.get("cost")
        if cost is None:
            totals["cached_calls"] += 1
        else:
            totals["cost"] += float(cost)
        u = e.get("usage") or {}
        totals["input"] += int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        totals["output"] += int(u.get("completion_tokens") or u.get("output_tokens") or 0)
        details = u.get("prompt_tokens_details") or {}
        totals["cache_read"] += int(
            u.get("cache_read_input_tokens") or details.get("cached_tokens") or 0
        )
        totals["cache_creation"] += int(u.get("cache_creation_input_tokens") or 0)

    try:
        from models.db import get_session, LLMSpend
        session = get_session()
        try:
            row = LLMSpend(
                provider="anthropic",
                model=str(model)[:80],
                source=source[:40],
                prompt_key=prompt_key,
                run_id=run_id,
                calls=totals["calls"],
                cached_calls=totals["cached_calls"],
                input_tokens=totals["input"],
                output_tokens=totals["output"],
                cache_creation_tokens=totals["cache_creation"],
                cache_read_tokens=totals["cache_read"],
                cost_usd=round(totals["cost"], 6),
            )
            session.add(row)
            session.commit()
        finally:
            session.close()
    except Exception as e:
        # Spend accounting must never break the thing it is measuring.
        log(f"[spend] Could not record {source} spend: {e}")
        return None

    return totals


def daily_summary(days=30):
    """Local ledger rolled up per day, per source, per model."""
    from models.db import get_session, LLMSpend
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    session = get_session()
    try:
        rows = session.query(LLMSpend).filter(LLMSpend.created_at >= cutoff).all()
        by_day = {}
        by_source = {}
        by_model = {}
        totals = {"cost_usd": 0.0, "estimated_usd": 0.0, "measured_usd": 0.0,
                  "calls": 0, "cached_calls": 0,
                  "input_tokens": 0, "output_tokens": 0,
                  "cache_read_tokens": 0, "cache_creation_tokens": 0}

        for r in rows:
            day = (r.created_at or cutoff).strftime("%Y-%m-%d")
            d = by_day.setdefault(day, {"date": day, "cost_usd": 0.0, "calls": 0,
                                        "input_tokens": 0, "output_tokens": 0,
                                        "cache_read_tokens": 0, "by_source": {}})
            d["cost_usd"] += r.cost_usd or 0
            d["calls"] += r.calls or 0
            d["input_tokens"] += r.input_tokens or 0
            d["output_tokens"] += r.output_tokens or 0
            d["cache_read_tokens"] += r.cache_read_tokens or 0
            d["by_source"][r.source] = round(
                d["by_source"].get(r.source, 0) + (r.cost_usd or 0), 6)
            if r.estimated:
                d["estimated_usd"] = round(d.get("estimated_usd", 0) + (r.cost_usd or 0), 6)

            by_source[r.source] = round(by_source.get(r.source, 0) + (r.cost_usd or 0), 6)
            by_model[r.model] = round(by_model.get(r.model, 0) + (r.cost_usd or 0), 6)

            totals["cost_usd"] += r.cost_usd or 0
            if r.estimated:
                totals["estimated_usd"] += r.cost_usd or 0
            else:
                totals["measured_usd"] += r.cost_usd or 0
            totals["calls"] += r.calls or 0
            totals["cached_calls"] += r.cached_calls or 0
            totals["input_tokens"] += r.input_tokens or 0
            totals["output_tokens"] += r.output_tokens or 0
            totals["cache_read_tokens"] += r.cache_read_tokens or 0
            totals["cache_creation_tokens"] += r.cache_creation_tokens or 0

        # Fill gaps so the chart shows real zero-spend days instead of skipping them.
        series = []
        today = datetime.now(timezone.utc).date()
        for i in range(days - 1, -1, -1):
            day = (today - timedelta(days=i)).strftime("%Y-%m-%d")
            series.append(by_day.get(day, {"date": day, "cost_usd": 0.0, "calls": 0,
                                           "input_tokens": 0, "output_tokens": 0,
                                           "cache_read_tokens": 0, "estimated_usd": 0.0,
                                           "by_source": {}}))

        totals["cost_usd"] = round(totals["cost_usd"], 4)
        totals["estimated_usd"] = round(totals["estimated_usd"], 4)
        totals["measured_usd"] = round(totals["measured_usd"], 4)
        cache_denom = totals["input_tokens"] + totals["cache_read_tokens"]
        totals["cache_hit_rate"] = (
            round(totals["cache_read_tokens"] / cache_denom, 3) if cache_denom else 0.0
        )
        return {
            "days": days,
            "series": series,
            "by_source": by_source,
            "by_model": by_model,
            "totals": totals,
        }
    finally:
        session.close()


def _admin_get(path, params):
    from config import ANTHROPIC_ADMIN_KEY
    if not ANTHROPIC_ADMIN_KEY:
        return {
            "available": False,
            "reason": ("No ANTHROPIC_ADMIN_KEY configured. Anthropic's usage and cost "
                       "endpoints require an Admin API key (sk-ant-admin...), which an "
                       "org owner creates at console.anthropic.com -> Settings -> Admin "
                       "keys. A normal API key returns 401. Local ledger is unaffected."),
        }
    qs = urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(
        f"{ADMIN_BASE}/{path}?{qs}",
        headers={"x-api-key": ANTHROPIC_ADMIN_KEY, "anthropic-version": "2023-06-01"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return {"available": True, "data": json.loads(resp.read().decode())}
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:300]
        # 401 and 403 mean different things here and need different fixes.
        if e.code == 401:
            hint = ("the key is not an Admin or organization-scoped key. Standard "
                    "sk-ant-api03-... keys cannot reach these endpoints at all.")
        elif e.code == 403:
            hint = ("the key authenticates but lacks organization read permission. "
                    "An identity-linked key scoped to an admin's account is not the "
                    "same thing as an org-scoped Admin key, and the Admin API "
                    "rejects the anthropic-workspace-id header outright, so it "
                    "cannot be scoped in per request.")
        else:
            hint = "unexpected status"
        return {"available": False,
                "reason": f"Anthropic Admin API returned {e.code} - {hint}",
                "detail": body}
    except Exception as e:
        return {"available": False, "reason": str(e)}


def anthropic_usage(days=30):
    """Org-wide token usage from Anthropic, bucketed daily."""
    starting_at = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    return _admin_get("usage_report/messages", {
        "starting_at": starting_at,
        "bucket_width": "1d",
        "group_by[]": ["model"],
        "limit": min(days, 31),
    })


def anthropic_cost(days=30):
    """Org-wide cost from Anthropic, bucketed daily (1d is the only width)."""
    starting_at = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    return _admin_get("cost_report", {
        "starting_at": starting_at,
        "limit": min(days, 31),
    })
