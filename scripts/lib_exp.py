"""Shared experiment plumbing: power before the run, a manifest after it.

Written after three segment results in one week looked significant and then
evaporated. The diagnosis was not carelessness in any single run; it was that
nothing in the tooling forced the two questions that would have caught them:

  BEFORE  what effect can this design actually detect?
          Measured per-story sd of the paired difference was 1.18. At n=77 with
          one draw per cell the smallest detectable effect is ~0.38 facts, and
          every effect being argued over was 0.09 to 0.44 - at or under the
          floor. `power()` prints that up front so an underpowered run is a
          decision rather than an accident.

  AFTER   what exactly produced this number?
          Results lived in bare .jsonl files with no record of which script,
          which prompt file, which model or which commit made them, so a result
          could not be re-run or trusted a week later. `manifest()` writes that
          next to the data.

Neither helper computes a verdict. That stays in the pre-registration.
"""
import datetime
import hashlib
import json
import os
import subprocess


def detectable_effect(sd, n, draws=1, power=0.8, alpha=0.05):
    """Smallest paired effect detectable, in the metric's own units.

    Averaging `draws` generations per cell cuts the per-story sd by sqrt(draws)
    - which is the whole reason a 77-story population became usable.
    """
    if n <= 1 or sd <= 0:
        return float("inf")
    eff_sd = sd / (draws ** 0.5)
    # z(1-alpha/2) + z(power) = 1.96 + 0.84 for the usual 5%/80%.
    z = 1.96 + (0.84 if power >= 0.8 else 0.52)
    return z * eff_sd / (n ** 0.5)


def required_n(sd, effect, draws=1, power=0.8):
    if effect <= 0 or sd <= 0:
        return float("inf")
    eff_sd = sd / (draws ** 0.5)
    z = 1.96 + (0.84 if power >= 0.8 else 0.52)
    return (z * eff_sd / effect) ** 2


def report_power(sd, n, draws=1, label=""):
    """Print the design's resolution before spending an hour on the M5."""
    d = detectable_effect(sd, n, draws)
    print(f"POWER{(' ' + label) if label else ''}: "
          f"n={n} draws={draws} per-story sd={sd:.2f} "
          f"-> smallest detectable effect {d:.3f}")
    if draws == 1:
        better = detectable_effect(sd, n, 3)
        print(f"  at draws=3 this would be {better:.3f}; "
              f"one draw per cell is a sample of size 1 per condition")
    return d


def _git_sha():
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL, timeout=5).decode().strip()
    except Exception:
        return "unknown"


def _file_digest(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError:
        return None


def manifest(out_path, **fields):
    """Write <out_path>.manifest.json describing how the result was produced.

    Records the candidate prompt's DIGEST rather than its path, because a path
    says nothing a week later about which text was actually tested.
    """
    meta = {
        "written_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "git_sha": _git_sha(),
        "endpoint": os.getenv("DSPY_TASK_LM_BASE_URL", ""),
        "result_file": out_path,
    }
    for k, v in fields.items():
        if k.endswith("_file") and isinstance(v, str) and os.path.exists(v):
            meta[k] = v
            meta[k + "_sha256_12"] = _file_digest(v)
        else:
            meta[k] = v
    path = out_path + ".manifest.json"
    try:
        with open(path, "w") as f:
            json.dump(meta, f, indent=1, sort_keys=True)
    except OSError:
        return None
    return path


def paired_stats(diffs):
    """mean, sd, se and 95% CI of a list of paired differences."""
    import statistics as st
    n = len(diffs)
    if n < 2:
        return None
    m = st.mean(diffs)
    sd = st.stdev(diffs)
    se = sd / (n ** 0.5)
    return {"n": n, "mean": m, "sd": sd, "se": se,
            "ci_low": m - 1.96 * se, "ci_high": m + 1.96 * se,
            "excludes_zero": abs(m) > 1.96 * se}
