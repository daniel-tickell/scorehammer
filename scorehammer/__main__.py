"""python -m scorehammer: the web server (SCOREHAMMER_HOST / SCOREHAMMER_PORT, default 0.0.0.0:8080)."""
import os

import uvicorn

uvicorn.run("scorehammer.app:app", host=os.environ.get("SCOREHAMMER_HOST", "0.0.0.0"),
            port=int(os.environ.get("SCOREHAMMER_PORT", "8080")))
