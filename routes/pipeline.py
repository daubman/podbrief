from flask import Blueprint, jsonify, request
from models.db import get_session, User
from routes.helpers import _run_in_thread, _pipeline_threads

pipeline_bp = Blueprint('pipeline', __name__)


@pipeline_bp.route("/api/pipeline/fetch/<int:user_id>/<date>", methods=["POST"])
def api_fetch_stories(user_id, date):
    from pipeline.aggregator import fetch_all_stories
    from pipeline import progress as prog

    def run():
        try:
            stories = fetch_all_stories(user_id, date)
            prog.update(user_id, date, "fetch_done", f"Fetched {len(stories)} stories", 100)
        except Exception as e:
            prog.update(user_id, date, "error", str(e))

    if not _run_in_thread(user_id, date, run):
        return jsonify({"started": False, "error": "Pipeline already running"}), 409
    return jsonify({"started": True})


@pipeline_bp.route("/api/pipeline/score/<int:user_id>/<date>", methods=["POST"])
def api_score_stories(user_id, date):
    from pipeline.scorer import score_stories
    from pipeline import progress as prog

    def run():
        from pipeline import enrichment
        enrichment.stop_and_join()
        try:
            scored = score_stories(user_id, date)
            prog.update(user_id, date, "score_done", f"Scored {len(scored)} stories", 100)
        except Exception as e:
            prog.update(user_id, date, "error", f"Scoring failed: {e}")

    if not _run_in_thread(user_id, date, run):
        return jsonify({"started": False, "error": "Pipeline already running"}), 409
    return jsonify({"started": True})


@pipeline_bp.route("/api/pipeline/script/<int:user_id>/<date>", methods=["POST"])
def api_generate_script(user_id, date):
    from pipeline.scriptwriter import generate_script
    from pipeline import progress as prog

    session = get_session()
    user = session.get(User, user_id)
    user_name = user.name if user else "Listener"
    session.close()

    def run():
        try:
            script = generate_script(user_id, date, user_name)
            if script:
                prog.update(user_id, date, "script_done", script["title"], 100)
            else:
                prog.update(user_id, date, "error", "No script generated")
        except Exception as e:
            prog.update(user_id, date, "error", f"Script failed: {e}")

    if not _run_in_thread(user_id, date, run):
        return jsonify({"started": False, "error": "Pipeline already running"}), 409
    return jsonify({"started": True})


@pipeline_bp.route("/api/pipeline/tts/<int:user_id>/<date>", methods=["POST"])
def api_generate_audio(user_id, date):
    from pipeline.tts import generate_audio
    from pipeline import progress as prog
    voice = request.json.get("voice") if request.json else None

    def run():
        try:
            path = generate_audio(user_id, date, voice=voice)
            prog.update(user_id, date, "tts_done", f"Audio ready: {path}", 100)
        except Exception as e:
            prog.update(user_id, date, "error", f"TTS failed: {e}")

    if not _run_in_thread(user_id, date, run):
        return jsonify({"started": False, "error": "Pipeline already running"}), 409
    return jsonify({"started": True})


@pipeline_bp.route("/api/pipeline/upload/<int:user_id>/<date>", methods=["POST"])
def api_upload_episode(user_id, date):
    from pipeline.uploader import upload_episode
    from pipeline import progress as prog

    def run():
        try:
            prog.update(user_id, date, "uploading", "Uploading to Spotify...", 50)
            episode_id = upload_episode(user_id, date)
            prog.update(user_id, date, "upload_done", f"Uploaded: {episode_id}", 100)
        except Exception as e:
            prog.update(user_id, date, "error", f"Upload failed: {e}")

    if not _run_in_thread(user_id, date, run):
        return jsonify({"started": False, "error": "Pipeline already running"}), 409
    return jsonify({"started": True})


@pipeline_bp.route("/api/pipeline/run/<int:user_id>/<date>", methods=["POST"])
def api_run_pipeline(user_id, date):
    # Check if ANY pipeline is running - scheduled or manual
    for key, t in list(_pipeline_threads.items()):
        if t.is_alive():
            return jsonify({"started": False, "error": f"Pipeline already running ({key})"}), 409

    skip_upload = request.json.get("skip_upload", False) if request.json else False
    voice = request.json.get("voice") if request.json else None
    from pipeline.orchestrator import run_daily_pipeline
    from pipeline import progress as prog

    def run():
        from pipeline import enrichment
        enrichment.stop_and_join()
        try:
            result = run_daily_pipeline(user_id, date, skip_upload=skip_upload, voice=voice)
            prog.update(user_id, date, "done", f"Pipeline complete: {result.get('status', 'ok')}", 100)
        except Exception as e:
            prog.update(user_id, date, "error", f"Pipeline failed: {e}")

    if not _run_in_thread(user_id, date, run):
        return jsonify({"started": False, "error": "Pipeline already running"}), 409
    return jsonify({"started": True})


@pipeline_bp.route("/api/enrichment/status", methods=["GET"])
def api_enrichment_status():
    from pipeline import enrichment
    return jsonify(enrichment.status())


@pipeline_bp.route("/api/pipeline/progress/<int:user_id>/<date>", methods=["GET"])
def api_pipeline_progress(user_id, date):
    from pipeline import progress as prog
    return jsonify(prog.get(user_id, date))
