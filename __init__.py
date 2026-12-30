"""arc-tools: native ComfyUI nodes for architectural design workflows."""
import sys

from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS
from .controls import project_constants

WEB_DIRECTORY = "./web"

# Embedded execution and command-line clients also work without a prompt server.
_server = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
if hasattr(_server, "add_on_prompt_handler"):
    _server.add_on_prompt_handler(project_constants)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
