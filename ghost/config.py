"""
One place for every knob. Everything can be overridden from .env so I don't
have to touch code to, e.g., try a cheaper model or a longer timeout.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent  # the repo root
# Where runs and the API key live. Defaults to the repo; the Claude plugin points it at a folder that
# survives plugin updates (GHOST_DATA_DIR), since the installed plugin folder is replaced on update.
DATA_DIR = Path(os.getenv("GHOST_DATA_DIR") or ROOT).expanduser().resolve()
load_dotenv(DATA_DIR / ".env")
load_dotenv(ROOT / ".env")

# The model the ghosts "think" with. Sonnet is the sweet spot for this: it can
# read screenshots well and is cheap enough to run dozens of sessions.
MODEL = os.getenv("GHOST_MODEL", "claude-sonnet-5-5")

# Effort controls how hard the model thinks before each click. Browsing a small
# store doesn't need deep reasoning, and "low" keeps each step fast + cheap.
EFFORT = os.getenv("GHOST_EFFORT", "low")

# If the model's safety filter declines a step (very unlikely on a burrito
# store, but it happens on random real sites), let the API automatically retry
# on a fallback model instead of crashing the run.
USE_FALLBACKS = os.getenv("GHOST_FALLBACKS", "1") == "1"

# Guardrails from the project brief.
MAX_STEPS = int(os.getenv("GHOST_MAX_STEPS", "15"))
RUN_TIMEOUT_S = float(os.getenv("GHOST_RUN_TIMEOUT_S", "60"))
ACTION_TIMEOUT_MS = 3000  # how long Playwright tries a single click/type

# Where every run's JSON + screenshots go.
RUNS_DIR = DATA_DIR / "runs"
PERSONAS_FILE = ROOT / "data" / "personas.json"
GROUND_TRUTH_FILE = ROOT / "data" / "ground_truth.json"

# Browser. Locally Playwright's own Chromium is used. On a Linux host (e.g. Streamlit Community Cloud)
# the container is small and has no sandbox support, so Chromium gets the usual container flags, and
# the dashboard may point CHROMIUM_PATH at the system browser if Playwright's download is unavailable.
CHROMIUM_PATH = os.getenv("GHOST_CHROMIUM_PATH") or None
BROWSER_ARGS = ["--no-sandbox", "--disable-dev-shm-usage"] if os.name == "posix" else []

# Viewports. Mobile uses Playwright's built-in iPhone profile (real user agent,
# touch, device scale) instead of just a narrow window.
DESKTOP_VIEWPORT = {"width": 1280, "height": 800}
MOBILE_DEVICE = "iPhone 13"

# Rough $ per million tokens, only used for the cost estimate printout.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

# Obviously fake test data the ghosts are told to use at checkout.
FAKE_DATA = {
    "name": "Test User",
    "first_name": "Test",
    "last_name": "User",
    "email": "test.user@example.com",
    "phone": "555-0100",
    "street": "123 Test Street",
    "city": "Testville",
    "zip": "00000",
    "card": "4242 4242 4242 4242",
    "expiry": "12/30",
    "cvc": "123",
}
