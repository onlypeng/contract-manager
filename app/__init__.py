"""Application factory for the lightweight contract manager."""
import json
import os

from flask import Flask, Response, render_template, request

from config import Config


def create_app(config_class=Config):
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.from_object(config_class)

    # Make sure persistent directories exist before anything touches them.
    os.makedirs(os.path.dirname(app.config["DATABASE"]) or ".", exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    from .db import init_db, close_db

    init_db(app)
    app.teardown_appcontext(close_db)

    # Inject `current_user` and dictionary helpers into every template.
    from .permissions import inject_current_user
    from .dictionaries import inject_dictionary_helpers

    app.context_processor(inject_current_user)
    app.context_processor(inject_dictionary_helpers)

    # Register blueprints.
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
        auth_bp,
        contracts_bp,
        approvals_bp,
        files_bp,
        templates_bp,
        groups_bp,
        departments_bp,
        flows_bp,
        dictionaries_bp,
        admin_bp,
    ):
        app.register_blueprint(blueprint)

    # Modal forms live in an iframe. A successful POST normally redirects;
    # inside the iframe we convert that redirect into a postMessage so the
    # parent page can close the dialog and navigate. Standalone requests are
    # completely unaffected.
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

    # Friendly error pages.
    @app.errorhandler(403)
    def handle_403(_error):
        return render_template("error.html", code=403,
                               message="你没有权限访问该页面或资源。"), 403

    @app.errorhandler(404)
    def handle_404(_error):
        return render_template("error.html", code=404,
                               message="页面不存在。"), 404

    @app.errorhandler(413)
    def handle_413(_error):
        return render_template("error.html", code=413,
                               message="上传文件过大（单次上限 20MB）。"), 413

    # Lightweight template helpers.
    @app.template_filter("short_hash")
    def short_hash(value):
        return (value or "")[:16]

    # Daily expiry / sealed-scan reminder scan, in-process.
    # Disable with SCHEDULER_ENABLED=0 on extra gunicorn workers.
    if app.config.get("SCHEDULER_ENABLED"):
        from .reminders import init_scheduler

        init_scheduler(app)

    return app
