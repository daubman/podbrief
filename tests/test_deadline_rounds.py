"""The rounds loop must never cost an episode.

The pipeline used to fetch ONCE at the start, so everything published between
that fetch and delivery was invisible. Measured over 14 morning runs: a 1.2-4.2
hour blind window each, 1087 stories published inside them. Rounds close that.

Every safety property here is one that, if it broke, would produce no episode
rather than a worse one - so they are pinned rather than trusted.
"""
import ast
import inspect

from pipeline import orchestrator as orch


def _fn_src(fn):
    src = inspect.getsource(fn)
    tree = ast.parse(src).body[0]
    if (isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)):
        tree.body = tree.body[1:]
    return ast.unparse(tree)


def test_no_deadline_means_exactly_one_round():
    """The safety property the whole design rests on: with no deadline the loop
    executes once and behaves as the pipeline always has. A manual run, a
    backfill and a recovery run all take this path."""
    src = _fn_src(orch.run_daily_pipeline)
    assert "if not deadline_ts:" in src
    # the break must come before any waiting
    assert src.index("if not deadline_ts:") < src.index("_sleep_with_progress")


def test_the_reserve_is_measured_against_what_reaches_the_SCRIPT():
    """THE UNITS BUG, pinned. The first version multiplied a rate measured
    against `used_story_ids` (46-95 stories, the ones that reach the script) by
    `len(get_curated_stories())` (316-365, the pre-filter pool). The reserve came
    out 526 min against 173 available, so an extra round was arithmetically
    impossible and the feature ran and did nothing on 2026-09-15.

    The constant and the quantity it multiplies must refer to the same thing."""
    src = _fn_src(orch.run_daily_pipeline)
    assert "get_curated_stories" not in src, (
        "the reserve must not be driven by the pre-filter pool")
    # The call now also carries the date, so the SLOT can be derived - morning
    # and afternoon differ ~3x in used stories and taking the max across both
    # charged a morning run with an afternoon outlier, which is why the rounds
    # loop never fired. And it carries the POOL, because every under-prediction
    # in the record was a pool-jump day history could not see. The unit being
    # multiplied is unchanged.
    assert "_reserve_minutes(user_id, episode_date, pool_size=len(scored))" in src
    assert orch.SCRIPT_MIN_PER_USED_STORY == 1.20
    assert orch.POOL_USED_RATIO == 0.15


def test_the_used_count_is_predicted_from_history_not_from_the_pool():
    """`used_story_ids` is only known after scripting, so it has to be
    predicted. It is stable per listener (39-95), which is what makes history a
    sound predictor where the pre-filter pool - correlation +0.533 against
    +0.840 - is not."""
    src = _fn_src(orch._expected_used_stories)
    assert "used_story_ids" in src
    assert "order_by" in src and "limit(3)" in src
    assert "max(counts)" in src, "take the high-water mark, not the mean"


def test_a_listener_with_no_history_gets_a_conservative_default():
    assert orch._expected_used_stories(-1) == orch.DEFAULT_USED_STORIES
    assert orch.DEFAULT_USED_STORIES >= 95


def test_the_reserve_never_under_predicted_in_the_backtest():
    """Backtested on the 27 pool-known runs since 09-16: rate 1.20 with the
    0.15 pool floor under-predicted ZERO times (worst +37 min headroom, mean
    over-prediction 87). Every under-prediction any tighter rate produced was a
    pool-jump day - the pool term, not the rate, is what covers those. These
    are not adjustable by taste."""
    assert orch.SCRIPT_MIN_PER_USED_STORY >= 1.079 + 0.6 * 0.191 - 0.01
    assert orch.POOL_USED_RATIO >= 0.15 - 0.001
    assert orch.TTS_RESERVE_MIN >= 9.6      # worst TTS observed
    assert orch.UPLOAD_RESERVE_MIN >= 10.1  # upload has spiked this high
    assert orch.SAFETY_MARGIN_MIN >= 25.0


def test_a_failed_reserve_calculation_finishes_the_episode():
    """Any exception in the round control must break to scripting, never
    propagate. The pipeline has a history of subtle failures and this loop sits
    in front of everything that produces audio."""
    src = _fn_src(orch.run_daily_pipeline)
    assert "except Exception" in src
    tail = src[src.index("Round control failed"):]
    assert "break" in tail[:400]


def test_the_wait_is_adaptive_not_a_fixed_gap():
    """A fixed 35-minute gap needed ~58 min of slack before it could fire, which
    on a normal morning is slack that does not exist - the 2026-09-15 run had
    none by any defensible reserve. Spending whatever slack there IS as wait
    time converts any surplus into freshness instead of needing a block."""
    src = _fn_src(orch.run_daily_pipeline)
    assert "ROUND_GAP_MIN" not in src, "fixed gaps are gone"
    assert "wait_min" in src and "slack" in src
    # the wait must account for scoring whatever arrives during it
    assert "per_min_cost" in src


def test_a_pointless_wait_is_refused():
    """fetch_rss sends If-None-Match, so a quick re-fetch mostly returns 304.
    Waiting five minutes buys nothing and spends the deadline."""
    assert orch.MIN_WAIT_MIN >= 10
    assert orch.MIN_SLACK_FOR_ROUND_MIN >= orch.MIN_WAIT_MIN
    src = _fn_src(orch.run_daily_pipeline)
    assert "MIN_WAIT_MIN" in src and "MIN_SLACK_FOR_ROUND_MIN" in src


def test_rounds_are_capped():
    assert orch.MAX_ROUNDS <= 6
    assert "MAX_ROUNDS" in _fn_src(orch.run_daily_pipeline)


def test_waiting_reports_progress_and_respects_the_deadline():
    """app.py's watchdog alerts when progress stops advancing; a silent
    35-minute sleep would trip it every round. The wait also has to end if the
    deadline arrives."""
    src = _fn_src(orch._sleep_with_progress)
    assert "prog.update" in src
    assert "deadline" in src and "return" in src


def test_there_is_an_off_switch():
    """A change this close to the pipeline needs to be disableable without a
    deploy."""
    src = _fn_src(orch.run_daily_pipeline)
    assert 'PIPELINE_ROUNDS' in src


def test_the_deadline_is_read_in_the_users_timezone():
    """`scheduled_for` is local to the listener. Reading it as UTC would shift
    every deadline by four or five hours."""
    # app.py imports flask_apscheduler, which the test venv does not carry, so
    # read the source rather than the module.
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text()
    fn = src[src.index("def _deadline_for_run"):src.index("def _run_job")]
    assert "ZoneInfo" in fn
    assert "astimezone" in fn and "timezone.utc" in fn
    assert 'strptime(run.scheduled_for, "%Y-%m-%d %H:%M")' in fn


def test_the_reserve_scores_itself_against_what_the_run_needed():
    """A reserve nobody checks drifts. The units bug was invisible for a whole
    run precisely because nothing compared the prediction to the outcome."""
    src = _fn_src(orch._record_reserve_accuracy)
    assert "reserve_actual" in src and "reserve_error" in src
    assert "UNDER-PREDICTED" in src, "an under-prediction must be loud"


def test_the_inputs_a_future_model_needs_are_stored():
    """Stage durations cannot explain themselves. 2026-09-15's scoring took
    127 min because 316 stories arrived; that is only recoverable later if the
    COUNT is stored beside the duration."""
    src = _fn_src(orch.run_daily_pipeline)
    for field in ("new_per_round", "stories_scored", "reserve_predicted",
                  "waited_min"):
        assert field in src, f"{field} must be recorded for trending"


def test_the_deadline_leaves_room_for_the_next_listener():
    """Runs are SERIALISED, so spending one listener's slack delays the next.
    3 of 18 runs to 2026-09-15 were already late - all afternoon, EP413 by 164
    minutes - so a freshness feature that pushes an already-late episode later
    is a regression, not an improvement."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text()
    fn = src[src.index("def _deadline_for_run"):src.index("def _run_job")]
    assert "_estimate_pipeline_duration(other.id, sequence=idx)" in fn
    assert "must_finish_by" in fn
    assert "if limit < own:" in fn, "must take the EARLIER of the two"


def test_the_coupling_reserves_room_slot_by_slot():
    """Morning and afternoon are different workloads - user 2's median is 92 min
    in the morning and 145 in the afternoon. Reserving user 2's afternoon duration
    against user 1's MORNING deadline would pull it two hours earlier than
    needed and suppress every freshness round."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text()
    fn = src[src.index("def _deadline_for_run"):src.index("def _run_job")]
    assert "sequence=idx" in fn, "the coupling must use the matching slot"
    assert "enumerate(sched" in fn
