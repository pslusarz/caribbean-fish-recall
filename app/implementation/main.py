from fasthtml.common import fast_app, serve, Title, NotStr, Div, Link, Style
from dotenv import load_dotenv
from starlette.middleware.base import BaseHTTPMiddleware
import os

from app.implementation.components.index_page import INDEX_BODY
from app.implementation.api import api

load_dotenv()

if os.environ.get("DATABASE_URL"):
    print("Main: DATABASE_URL found in environment.")
else:
    print("Main: DATABASE_URL NOT found. Using local SQLite.")

# public/photos/*.webp is served at /photos/*.webp, and the icons below at the
# root. Queen angelfish favicon: favicon.ico carries 16/32/48px (transparent
# circle), icon-192.png is the hi-res transparent version, and
# apple-touch-icon.png is opaque (iOS fills transparency with black) on the
# page's own #04202e background. No web manifest -- FastHTML's static route
# doesn't serve the .webmanifest extension.
#
# pico=False plus the explicit stylesheet below: newer FastHTML (seen in
# 0.15.2) points its default Pico link at a fork (@sveti/blades) instead of
# the official @picocss/pico package. The page was built and checked against official Pico, so
# that link is kept here by hand instead of following the new default.
app, rt = fast_app(
    static_path="public",
    pico=False,
    hdrs=(
        Link(rel="stylesheet", href="https://cdn.jsdelivr.net/npm/@picocss/pico@latest/css/pico.min.css"),
        Style(":root { --pico-font-size: 100%; }"),
        Link(rel="icon", href="/favicon.ico", sizes="48x48"),
        Link(rel="icon", href="/icon-192.png", type="image/png", sizes="192x192"),
        Link(rel="apple-touch-icon", href="/apple-touch-icon.png"),
    ),
)

# Mount the FastAPI JSON API (the migrated lustereczko custom tools) under /api.
# FastHTML's app is Starlette-based, same as FastAPI, so a plain ASGI mount works.
app.mount("/api", api)


class PhotoCacheMiddleware(BaseHTTPMiddleware):
    """FastHTML's static_path serving (a per-file FileResponse route, not a
    StaticFiles mount) sets ETag/Last-Modified but no Cache-Control, so
    browsers revalidate every photo over the network on every view instead
    of serving straight from disk. Photo content is immutable once added
    (a changed image gets a new filename/seq, per seed_data conventions) --
    unlike "/", which changes with every UI deploy and must stay
    uncached, so this only touches /photos/*."""

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/photos/"):
            response.headers["Cache-Control"] = "public, max-age=2592000"
        return response


app.add_middleware(PhotoCacheMiddleware)


@rt("/")
def get():
    return Title("Caribbean Fish Recall"), Div(
        NotStr(INDEX_BODY),
        style="background:#04202e; min-height:100vh; padding:1px 0;",
    )


@rt("/claim/{token}")
def get_claim(token: str):
    # Same page shell as "/" -- the transfer-link flow is entirely
    # client-side (index_page.py's JS detects the /claim/ path itself and
    # runs the preview/confirm flow), so the server doesn't need to look at
    # `token` at all here; it's only read by the frontend from the URL.
    return Title("Caribbean Fish Recall"), Div(
        NotStr(INDEX_BODY),
        style="background:#04202e; min-height:100vh; padding:1px 0;",
    )


if __name__ == "__main__":
    serve()
