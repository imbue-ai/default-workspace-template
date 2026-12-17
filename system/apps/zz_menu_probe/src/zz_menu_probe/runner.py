from flask import Flask
from imbue.app_sdk.shell_modules import register_shell_module_routes

app = Flask(__name__)
register_shell_module_routes(app)

PAGE = """<!doctype html><html><body><p id="target">Right-click me</p>
<script type="module">
  import { installElementContextMenu } from "/_static/context_menu.js";
  installElementContextMenu();
</script></body></html>"""


@app.get("/")
def index() -> str:
    return PAGE
