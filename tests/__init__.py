"""Offline test safety net.

Unless RUN_LIVE=1, point the OpenAI client at an unreachable local address with a
fake key before any module loads .env (load_dotenv never overrides existing
variables). A test that accidentally uses a real runner then fails fast instead
of making a paid API call.
"""

import os

if os.getenv("RUN_LIVE") != "1":
    os.environ["OPENAI_API_KEY"] = "sk-offline-tests-no-network"
    os.environ["OPENAI_BASE_URL"] = "http://127.0.0.1:9/v1"
    os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"
