"""Dark, branded Swagger UI at /docs (replaces FastAPI's default page; the OpenAPI schema is unchanged)."""
from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.responses import HTMLResponse

FAVICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E"
           "%3Crect width='64' height='64' rx='14' fill='%2310b981'/%3E"
           "%3Cpath d='M14 44 L20 22 L28 34 L32 18 L36 34 L44 22 L50 44 Z' fill='%230b1020'/%3E%3C/svg%3E")

SWAGGER_PARAMS = {
    "docExpansion": "none",            # sections collapsed: the page opens as a clean index
    "defaultModelsExpandDepth": -1,    # hide the big "Schemas" block at the bottom
    "displayRequestDuration": True,    # show how long each call took
    "filter": True,                    # search box for endpoints
    "tryItOutEnabled": True,           # parameters are editable straight away
    "persistAuthorization": True,
    "syntaxHighlight": {"theme": "monokai"},
    "deepLinking": True,
}

CSS = """
:root {
  --bg: #0b1020; --panel: #121a2e; --panel-2: #18223a; --border: #24304d; --text: #e6e9f2;
  --muted: #94a0b8; --accent: #10b981; --accent-2: #22d3ee; --get: #3b82f6; --post: #10b981;
  --put: #f59e0b; --delete: #ef4444; --ws: #a855f7;
}
html, body { background: var(--bg) !important; }
body { margin: 0; font-family: Inter, "Segoe UI", system-ui, -apple-system, sans-serif; }
.swagger-ui, .swagger-ui .info, .swagger-ui .opblock-tag, .swagger-ui table thead tr th,
.swagger-ui table thead tr td, .swagger-ui .parameter__name, .swagger-ui .parameter__type,
.swagger-ui .response-col_status, .swagger-ui .response-col_links, .swagger-ui .tab li,
.swagger-ui .opblock .opblock-section-header h4, .swagger-ui label, .swagger-ui .model-title,
.swagger-ui .model, .swagger-ui section.models h4, .swagger-ui .opblock-description-wrapper p,
.swagger-ui .opblock-external-docs-wrapper p, .swagger-ui .opblock-title_normal p,
.swagger-ui .markdown p, .swagger-ui .markdown li, .swagger-ui .renderedMarkdown p,
.swagger-ui .renderedMarkdown li, .swagger-ui .info li, .swagger-ui .info p, .swagger-ui .info table,
.swagger-ui .response-control-media-type__title, .swagger-ui .parameter__in,
.swagger-ui .parameter__extension, .swagger-ui .prop-format, .swagger-ui .btn,
.swagger-ui .responses-inner h4, .swagger-ui .responses-inner h5, .swagger-ui .scheme-container .schemes > label,
.swagger-ui .opblock-summary-description, .swagger-ui .opblock .opblock-summary-operation-id,
.swagger-ui .info .title, .swagger-ui h1, .swagger-ui h2, .swagger-ui h3, .swagger-ui h4, .swagger-ui h5,
.swagger-ui td, .swagger-ui th { color: var(--text) !important; }
.swagger-ui .parameter__in, .swagger-ui .prop-format, .swagger-ui .parameter__type,
.swagger-ui .opblock-summary-description, .swagger-ui .opblock-tag small { color: var(--muted) !important; }

/* hero header */
.ok-hero { background: radial-gradient(1200px 300px at 10% -40%, rgba(16,185,129,.35), transparent),
           radial-gradient(900px 300px at 90% -60%, rgba(34,211,238,.25), transparent), var(--bg);
           border-bottom: 1px solid var(--border); padding: 28px 0 22px; }
.ok-hero .wrap { max-width: 1460px; margin: 0 auto; padding: 0 20px; display: flex; align-items: center; gap: 16px; }
.ok-hero .logo { width: 48px; height: 48px; border-radius: 12px; background: var(--accent);
                 display: grid; place-items: center; box-shadow: 0 0 30px rgba(16,185,129,.45); }
.ok-hero h1 { margin: 0; font-size: 26px; letter-spacing: .2px; color: var(--text); }
.ok-hero p { margin: 4px 0 0; color: var(--muted); font-size: 14px; }
.ok-hero .pills { margin-left: auto; display: flex; gap: 8px; flex-wrap: wrap; }
.ok-pill { font-size: 12px; padding: 6px 10px; border-radius: 999px; border: 1px solid var(--border);
           color: var(--text); background: var(--panel); text-decoration: none; }
.ok-pill b { color: var(--accent); }
.ok-pill:hover { border-color: var(--accent); }
.swagger-ui .topbar { display: none; }

/* info block */
.swagger-ui .wrapper { max-width: 1460px; }
.swagger-ui .info { margin: 26px 0; background: var(--panel); border: 1px solid var(--border);
                    border-radius: 14px; padding: 22px 26px; }
.swagger-ui .info .title small { background: var(--accent) !important; }
.swagger-ui .info .title small pre { color: #062016 !important; background: transparent !important; border: none !important; font-weight: 700; }
.swagger-ui .info a, .swagger-ui a.nostyle, .swagger-ui .markdown a, .swagger-ui .renderedMarkdown a { color: var(--accent-2) !important; }
.swagger-ui .markdown code, .swagger-ui .renderedMarkdown code, .swagger-ui .info code {
  background: #0e1628 !important; color: #7dd3fc !important; border: 1px solid var(--border);
  border-radius: 6px; padding: 1px 6px; font-size: 12.5px; }
.swagger-ui .info table, .swagger-ui .markdown table { border-collapse: collapse; }
.swagger-ui .markdown table td, .swagger-ui .markdown table th, .swagger-ui .info table td,
.swagger-ui .info table th { border: 1px solid var(--border); padding: 6px 10px; }

/* filter + servers bar */
.swagger-ui .scheme-container { background: var(--panel) !important; box-shadow: none;
                                border: 1px solid var(--border); border-radius: 14px; margin: 0 0 18px; }
.swagger-ui .filter-container { margin: 0 0 10px; }
.swagger-ui .filter .operation-filter-input { background: var(--panel); border: 1px solid var(--border);
  color: var(--text); border-radius: 10px; padding: 12px 14px; }
.swagger-ui .filter .operation-filter-input::placeholder { color: var(--muted); }

/* section (tag) headers */
.swagger-ui .opblock-tag-section { background: var(--panel); border: 1px solid var(--border);
                                   border-radius: 14px; margin: 0 0 14px; padding: 4px 14px; }
.swagger-ui .opblock-tag { border-bottom: none !important; font-size: 19px; font-weight: 650; }
.swagger-ui .opblock-tag:hover { background: transparent; }
.swagger-ui .opblock-tag small { font-size: 13px; font-weight: 400; }
.swagger-ui .opblock-tag svg, .swagger-ui .expand-operation svg, .swagger-ui .arrow { fill: var(--muted) !important; }

/* operations */
.swagger-ui .opblock { background: var(--panel-2) !important; border: 1px solid var(--border) !important;
                       border-radius: 10px; box-shadow: none; margin: 0 0 10px; }
.swagger-ui .opblock .opblock-summary { border-bottom: 1px solid transparent; padding: 8px 10px; }
.swagger-ui .opblock .opblock-summary-method { border-radius: 7px; min-width: 76px; font-weight: 700;
                                              letter-spacing: .4px; text-shadow: none; }
.swagger-ui .opblock .opblock-summary-path, .swagger-ui .opblock .opblock-summary-path__deprecated {
  color: var(--text) !important; font-family: "JetBrains Mono", Consolas, monospace; font-size: 14px; }
.swagger-ui .opblock.opblock-get { border-left: 4px solid var(--get) !important; }
.swagger-ui .opblock.opblock-get .opblock-summary-method { background: var(--get); }
.swagger-ui .opblock.opblock-post { border-left: 4px solid var(--post) !important; }
.swagger-ui .opblock.opblock-post .opblock-summary-method { background: var(--post); color: #062016; }
.swagger-ui .opblock.opblock-put { border-left: 4px solid var(--put) !important; }
.swagger-ui .opblock.opblock-put .opblock-summary-method { background: var(--put); }
.swagger-ui .opblock.opblock-delete { border-left: 4px solid var(--delete) !important; }
.swagger-ui .opblock.opblock-delete .opblock-summary-method { background: var(--delete); }
.swagger-ui .opblock .opblock-section-header { background: #0f172a !important; box-shadow: none;
                                               border-top: 1px solid var(--border); }
.swagger-ui .opblock-body, .swagger-ui .opblock-description-wrapper, .swagger-ui .opblock .tab-header,
.swagger-ui .responses-wrapper, .swagger-ui .parameters-container { background: transparent !important; }
.swagger-ui .opblock:hover { border-color: #33426a !important; }

/* inputs, tables, buttons */
.swagger-ui input[type=text], .swagger-ui input[type=password], .swagger-ui input[type=search],
.swagger-ui input[type=email], .swagger-ui input[type=file], .swagger-ui textarea, .swagger-ui select {
  background: #0e1628 !important; color: var(--text) !important; border: 1px solid var(--border) !important;
  border-radius: 8px; }
.swagger-ui select { background-image: none !important; }
.swagger-ui table tbody tr td { border-color: var(--border) !important; }
.swagger-ui .parameters-col_description .markdown p { color: var(--muted) !important; }
.swagger-ui .parameter__name.required:after { color: #f87171; }
.swagger-ui .parameter__name.required span { color: #f87171 !important; }
.swagger-ui .btn { background: transparent; border: 1px solid var(--border); border-radius: 8px; box-shadow: none; }
.swagger-ui .btn:hover { border-color: var(--accent); }
.swagger-ui .btn.execute { background: var(--accent) !important; border-color: var(--accent) !important;
                           color: #062016 !important; font-weight: 700; }
.swagger-ui .btn.cancel { border-color: var(--delete) !important; color: #fca5a5 !important; }
.swagger-ui .btn.try-out__btn { border-color: var(--accent-2); color: var(--accent-2) !important; }
.swagger-ui .copy-to-clipboard { background: var(--panel) !important; }

/* code / responses */
.swagger-ui .highlight-code > .microlight, .swagger-ui .microlight, .swagger-ui pre,
.swagger-ui .responses-inner .highlight-code pre {
  background: #070b16 !important; border: 1px solid var(--border); border-radius: 10px !important;
  font-family: "JetBrains Mono", Consolas, monospace !important; font-size: 12.5px; }
.swagger-ui .response-col_status { font-weight: 700; color: var(--accent) !important; }
.swagger-ui .request-url pre { color: #7dd3fc !important; }
.swagger-ui .model-box, .swagger-ui section.models { background: var(--panel) !important;
                                                   border-color: var(--border) !important; }
.swagger-ui .model-toggle:after { filter: invert(1); }
.swagger-ui .loading-container .loading:after { color: var(--muted); }
.swagger-ui .responses-table .response .response-col_description__inner div.markdown { background: transparent; }
.swagger-ui .tab li:first-of-type:after { background: var(--border); }
.swagger-ui .opblock .opblock-summary-operation-id { color: var(--muted) !important; }

/* scrollbars */
::-webkit-scrollbar { width: 10px; height: 10px; }
::-webkit-scrollbar-track { background: var(--bg); }
::-webkit-scrollbar-thumb { background: #26324f; border-radius: 6px; }
::-webkit-scrollbar-thumb:hover { background: #33426a; }
"""

HERO = """
<div class="ok-hero"><div class="wrap">
  <div class="logo"><svg width="28" height="28" viewBox="0 0 64 64"><path d="M14 44 L20 22 L28 34 L32 18 L36 34 L44 22 L50 44 Z" fill="#0b1020"/></svg></div>
  <div><h1>OpinionKings Sports Data API</h1>
       <p>Live scores, exchange prices and history from OddsPapi, served by our backend. No vendor key needed.</p></div>
  <div class="pills">
    <a class="ok-pill" href="#/OddsPapi%20-%20Contracts%3A%20one%20match%20on%20one%20exchange%20(check%20against%20Kalshi)"><b>REST</b> /contracts</a>
    <a class="ok-pill" href="#/Backend%20-%20Live%20WebSocket"><b>WS</b> live feeds</a>
    <a class="ok-pill" href="/redoc"><b>ReDoc</b></a>
    <a class="ok-pill" href="/openapi.json"><b>JSON</b> schema</a>
  </div>
</div></div>
"""


def install(app: FastAPI) -> None:
    """Serve the themed Swagger page at /docs. Create the app with docs_url=None before calling this."""

    @app.get("/docs", include_in_schema=False)
    async def swagger_ui() -> HTMLResponse:
        page = get_swagger_ui_html(openapi_url=app.openapi_url, title=f"{app.title} - API docs",
                                   oauth2_redirect_url="/docs/oauth2-redirect", swagger_favicon_url=FAVICON,
                                   swagger_ui_parameters=SWAGGER_PARAMS)
        html = page.body.decode()
        html = html.replace("</head>", f"<style>{CSS}</style></head>", 1)
        html = html.replace('<div id="swagger-ui">', HERO + '<div id="swagger-ui">', 1)
        return HTMLResponse(html)

    @app.get("/docs/oauth2-redirect", include_in_schema=False)
    async def swagger_redirect() -> HTMLResponse:
        return get_swagger_ui_oauth2_redirect_html()
