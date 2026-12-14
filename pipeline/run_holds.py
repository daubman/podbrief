"""Track which listeners' pipelines are inside an LLM-free freshness wait.

The scheduler serialises runs on the shared LLM, but a run sleeping in
_sleep_with_progress (between scoring rounds, or holding for late stories
after the script is ready) is not computing - the model is idle and a
pending run for the other listener can safely use it. Measured 2026-10-06:
user 2's ~95min late-refresh hold kept user 1's run pending past its
deadline while the model sat idle.

Keyed by user_id - a listener can only ever have one live pipeline.
"""
import threading

_lock = threading.Lock()
_holding = set()


def hold(user_id):
    with _lock:
        _holding.add(user_id)


def release(user_id):
    with _lock:
        _holding.discard(user_id)


def is_holding(user_id):
    with _lock:
        return user_id in _holding
