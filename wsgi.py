"""WSGI entry point used by gunicorn and the local development server."""
from app import create_app

app = create_app()

if __name__ == "__main__":
    # Local development only. Production uses:
    #   gunicorn -w 1 -b 0.0.0.0:8000 wsgi:app
    app.run(host="0.0.0.0", port=8000, debug=False)
