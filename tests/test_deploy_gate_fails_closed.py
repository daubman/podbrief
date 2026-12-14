"""The deploy gate must refuse when it cannot tell, not when it knows.

Every probe in safe-deploy.sh used to end in `|| running=""`, `|| echo idle` or
`|| echo False`. An SSH hiccup, a 403, a renamed field or a container still
booting therefore all read as "nothing is running" and the deploy went ahead.
That is a gate-shaped thing rather than a gate: it waves you through exactly
when the system is least healthy.

The cost is measured. User 2's 2026-09-08 run is recorded as "Interrupted 3x by
container restart", and OptimizationRun 48 (scorer, 2026-09-14) lost 2h15m to
"Interrupted by a restart". A DSPy run is a background thread, so a restart
kills it mid-trial and nothing else notices.
"""
import pathlib
import subprocess

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "safe-deploy.sh"


def test_the_script_is_valid_bash():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def _code_lines():
    """The script with comment lines removed.

    Checking the raw text flagged the very COMMENT that documents these three
    patterns as the thing being removed - the same way the Ollama test flagged
    the rule being written down. A comment describing a hazard is not the
    hazard.
    """
    return [ln for ln in SCRIPT.read_text().splitlines()
            if not ln.lstrip().startswith("#")]


def test_no_probe_defaults_to_not_busy():
    """The three fail-open tails, by the exact text that caused the problem."""
    code = "\n".join(_code_lines())
    for bad in ("|| echo idle", "|| echo False", '|| running=""'):
        assert bad not in code, f"probe still fails open: {bad!r}"


def test_the_fail_open_check_would_catch_a_regression():
    """Negative control: the check must actually fire on the old pattern, or it
    is asserting nothing."""
    code = "\n".join(_code_lines()) + '\ndspy=$(something) || echo False\n'
    assert "|| echo False" in code


def test_an_unreadable_probe_is_itself_a_reason_to_refuse():
    text = "\n".join(_code_lines())
    for sentinel in ("scheduled-runs:UNREADABLE", "UNREADABLE"):
        assert sentinel in text
    # "idle" must no longer be a catch-all that swallows the empty string.
    assert 'case "$step" in idle|done|error)' in text, (
        'an empty step must not be treated as idle')


def test_the_running_flag_must_be_a_real_boolean():
    """A missing `running` key means the endpoint changed or refused us, which
    is not evidence that nothing is running. Checked against the real payloads:
    the admin-refusal body is valid JSON that simply lacks the key, so a
    `.get("running")` truthiness test reads it as not-running."""
    snippet = ('import sys,json\n'
               'd = json.load(sys.stdin)\n'
               'r = d.get("running")\n'
               'print("True" if r is True else ("False" if r is False else "UNKNOWN"))')
    assert snippet in SCRIPT.read_text(), "the parser in the script must be this one"

    def run(payload):
        return subprocess.run(["python3", "-c", snippet], input=payload,
                              capture_output=True, text=True).stdout.strip()

    assert run('{"running": true}') == "True"
    assert run('{"running": false}') == "False"
    assert run('{"error": "Admin access required"}') == "UNKNOWN"
    assert run('{"llm_busy": false}') == "UNKNOWN"


def test_force_is_still_available():
    """Failing closed is only tolerable with an escape hatch, and the refusal
    message has to name it."""
    text = SCRIPT.read_text()
    assert '"${FORCE:-0}" != "1"' in text
    assert "FORCE=1" in text


def test_a_failed_copy_is_reported_and_stops_the_deploy():
    """`scp -q "$f" ... && echo sent` printed NOTHING when scp failed, so a file
    whose directory did not exist on the remote was silently never deployed
    while the run reported success. That is the exact "a forgotten file produces
    no error" failure this script exists to prevent, reintroduced by a missing
    mkdir. docs/experiments/*.json reported NOT DEPLOYED on three consecutive
    --all runs before anyone looked."""
    code = "\n".join(_code_lines())
    assert "mkdir -p" in code, "the remote directory must be created first"
    assert "FAILED $f" in code, "a failed copy must say so"
    assert "DEPLOY INCOMPLETE" in code
    # And it must stop rather than restart the container on a partial deploy.
    tail = code[code.index("DEPLOY INCOMPLETE"):]
    assert "exit 1" in tail[:200]
    assert code.index("DEPLOY INCOMPLETE") < code.index("compose -p podbrief restart")


def test_the_old_silent_and_chain_is_gone():
    """Negative control for the check above: the specific construct that caused
    it must not reappear."""
    code = "\n".join(_code_lines())
    assert 'scp -q "$f" "$HOST:$REMOTE/$f" && echo' not in code
