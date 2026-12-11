"""Application factory for the lightweight contract manager.

The app exposes two surfaces:

* ``/api/*``  — JSON API used by the Vue single-page application.
* ``/*``      — the built SPA (``web/dist``) with client-side routing fallback.

Set ``LEGACY_UI=1`` to additionally register the original server-rendered
blueprints (kept for rollback and for the existing pytest-style smoke checks).
"""
import json
import os

from flask import Flask, Response, jsonify, request, send_from_directory

from config import Config

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST_DIR = os.path.join(BASE_DIR, "web", "dist")


def create_app(config_class=Config):
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.from_object(config_class)

    # Make sure persistent directories exist before anything touches them.
    os.makedirs(os.path.dirname(app.config["DATABASE"]) or ".", exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    from .db import init_db, close_db

    init_db(app)
    app.teardown_appcontext(close_db)

    # Inject `current_user` and dictionary helpers into Jinja templates
    # (only relevant when the legacy UI is enabled).
    from .permissions import inject_current_user
    from .dictionaries import inject_dictionary_helpers

    app.context_processor(inject_current_user)
    app.context_processor(inject_dictionary_helpers)

    # ---- JSON API ------------------------------------------------------
    from .api import api_bp

    app.register_blueprint(api_bp)

    @app.errorhandler(404)
    def handle_404(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "接口不存在。"}), 404
        return _spa_response()

    @app.errorhandler(405)
    def handle_405(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "请求方法不被允许。"}), 405
        return _spa_response()

    @app.errorhandler(403)
    def handle_403(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "你没有权限访问该资源。"}), 403
        return _spa_response()

    @app.errorhandler(413)
    def handle_413(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "上传文件过大（单次上限 20MB）。"}), 413
        return jsonify({"error": "上传文件过大（单次上限 20MB）。"}), 413

    # ---- Legacy server-rendered UI (opt-in) ----------------------------
    if os.environ.get("LEGACY_UI") == "1":
        _register_legacy_blueprints(app)
    else:
        # The old Jinja routes are gone; keep the redirect target working.
        @app.after_request
        def _modal_redirect_signal(response):
            if (
                request.args.get("modal") == "1"
                and request.method in ("POST", "PUT", "PATCH")
                and response.status_code in (302, 303)
            ):
                target = response.headers.get("Location", "")
                html = (
                    "<!doctype html><html><body><script>"
                    "parent.postMessage({type:'cm-modal-success',url:"
                    + json.dumps(target)
                    + "}, window.location.origin);"
                    "</script></body></html>"
                )
                return Response(html, mimetype="text/html")
            return response

    @app.template_filter("short_hash")
    def short_hash(value):
        return (value or "")[:16]

    # ---- SPA -----------------------------------------------------------
    def _spa_response():
        index = os.path.join(DIST_DIR, "index.html")
        if not os.path.isfile(index):
            return (
                "<h1>前端尚未构建</h1><p>请在 <code>web/</code> 目录执行 "
                "<code>npm install &amp;&amp; npm run build</code>。</p>",
                503,
                {"Content-Type": "text/html; charset=utf-8"},
            )
        return send_from_directory(DIST_DIR, "index.html")

    @app.get("/")
    def index():
        return _spa_response()

    @app.get("/<path:path>")
    def static_or_spa(path):
        # API and unknown assets must not fall through to the SPA shell.
        if path.startswith("api/"):
            return jsonify({"error": "接口不存在。"}), 404
        absolute = os.path.join(DIST_DIR, path)
        if os.path.isfile(absolute):
            return send_from_directory(DIST_DIR, path)
        return _spa_response()

    # Daily expiry / sealed-scan reminder scan, in-process.
    if app.config.get("SCHEDULER_ENABLED"):
        from .reminders import init_scheduler

        init_scheduler(app)

    return app


def _register_legacy_blueprints(app):
    from .auth import auth_bp
    from .contracts import contracts_bp
    from .approvals import approvals_bp
    from .files import files_bp
    from .templates import templates_bp
    from .groups import groups_bp
    from .departments import departments_bp
    from .flows import flows_bp
    from .dictionaries import dictionaries_bp
    from .admin import admin_bp

    for blueprint in (
        auth_bp, contracts_bp, approvals_bp, files_bp, templates_bp,
        groups_bp, departments_bp, flows_bp, dictionaries_bp, admin_bp,
    ):
        app.register_blueprint(blueprint)

    @app.after_request
    def _modal_redirect_signal(response):
        if (
            request.args.get("modal") == "1"
            and request.method in ("POST", "PUT", "PATCH")
            and response.status_code in (302, 303)
        ):
            target = response.headers.get("Location", "")
            html = (
                "<!doctype html><html><body><script>"
                "parent.postMessage({type:'cm-modal-success',url:"
                + json.dumps(target)
                + "}, window.location.origin);"
                "</script></body></html>"
            )
            return Response(html, mimetype="text/html")
        return response
