import os

import uvicorn

from .server import create_mcp

if __name__ == "__main__":
    service = os.environ["SERVICE"]
    if service == "research-agent":
        from .research import create_agent

        app = create_agent()
    else:
        app = create_mcp(service)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ["PORT"]), access_log=False)
