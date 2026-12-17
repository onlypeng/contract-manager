"""Application factory for the lightweight contract manager.

The app exposes two surfaces:

* ``/api/*``  — JSON API used by the Vue single-page application.
* ``/*``      — the built SPA (``web/dist``) with client-side routing fallback.
"""
import os

from flask import Flask, current_app, jsonify, request, send_from_directory

from config import Config, secret_key_is_insecure

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST_DIR = os.path.join(BASE_DIR, "web", "dist")


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    from .logging_config import configure_logging
    configure_logging(app)

    # Refuse to boot a production deployment signed with a placeholder key.
    # Local development keeps working with the bundled dev key, but logs a
    # loud warning so it is hard to miss.
    if secret_key_is_insecure(app.config["SECRET_KEY"]):
        if app.config.get("PRODUCTION"):
            raise RuntimeError(
                "SECRET_KEY is a default/weak value but PRODUCTION=1. "
                "Set a strong random SECRET_KEY (e.g. python -c "
                "\"import secrets;print(secrets.token_hex(32))\") before starting."
            )
        app.logger.warning(
            "SECRET_KEY is a default or weak value; only use this for local development."
        )

    # Make sure persistent directories exist before anything touches them.
    os.makedirs(os.path.dirname(app.config["DATABASE"]) or ".", exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    from .db import init_db, close_db

    init_db(app)
    app.teardown_appcontext(close_db)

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
        limit_mb = int(current_app.config.get("MAX_CONTENT_LENGTH", 0) / (1024 * 1024))
        message = (
            f"上传内容过大（单次请求上限 {limit_mb}MB），请减少文件数量或缩小文件后重试。"
        )
        return jsonify({"error": message}), 413

    # ---- Security headers (defence in depth) ---------------------------
    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; "
            # No 'unsafe-inline' for scripts: the SPA uses only external
            # modules. The print page (the one place with inline JS) sets a
            # per-response CSP carrying a one-time nonce instead.
            "script-src 'self'; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "frame-src 'self' blob:; "
            "worker-src 'self' blob:; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'self'",
        )
        return response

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
