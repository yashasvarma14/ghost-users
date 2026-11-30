"""
The ghost's brain: one Claude call per step.

Design decisions:
- Each step is a fresh, single-turn request (persona + goal + short text
  history + current element list + current screenshot). I don't resend all old
  screenshots, because that would make step 15 cost ~15x step 1, and the text
  history already says what happened.
- The model must answer by calling exactly one tool (click, type, ...). Every
  tool also has required `thought` and `frustration` fields, so I get the
  in-character quote and the 1-5 score on every single step. `strict: true`
  makes the API guarantee those fields are there and well-typed.
- Persona traits go into the system prompt as concrete behavior rules (not
  just "you are 68"), and patience is ALSO enforced in code by agent.py, so it
  changes behavior even if the model ignores the prompt a bit.
"""

import base64
from pathlib import Path

import anthropic

from ghost import config

# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

# Every tool shares these two fields.
_COMMON = {
    "thought": {
        "type": "string",
        "description": "One or two short sentences, first person, in character, about what you see "
                       "and why you're doing this. e.g. \"Where's the cart? I expected it top right.\"",
    },
    "frustration": {
        "type": "integer",
        "enum": [1, 2, 3, 4, 5],
        "description": "How frustrated you feel right now. 1 = calm, 3 = annoyed, 5 = about to quit.",
    },
    # The model tells us WHAT went wrong; agent.py turns that into the official
    # frustration score using the persona's traits (see ghost/agent.py).
    "obstacle": {
        "type": "string",
        "enum": ["none", "couldnt_find", "unclear_label", "blocked", "error", "other"],
        "description": "What went wrong since your last turn, if anything: couldnt_find = what you need isn't "
                       "where you expected; unclear_label = you have to guess what a button/icon/label means; "
                       "blocked = something covers or prevents what you're trying to do; error = an error "
                       "message or your last action failed; none = it went as expected.",
    },
}


def _tool(name, description, props=None):
    props = {**(props or {}), **_COMMON}
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": props,
            "required": list(props.keys()),
            "additionalProperties": False,
        },
    }


TOOLS = [
    _tool("click", "Click/tap an element from the numbered list.",
          {"element_id": {"type": "integer", "description": "The [number] of the element."}}),
    _tool("type", "Type text into an input field (replaces what's there).",
          {"element_id": {"type": "integer"}, "text": {"type": "string"}}),
    # Not in the original brief's tool list - I added it after finding that typing
    # one field per step made the 9-field form on Variant B eat ~60% of the
    # 15-step budget, so B failed for budget reasons instead of UX reasons.
    _tool("fill_form", "Fill in several visible form fields in one go (text inputs or dropdowns). "
          "Use this for forms instead of typing one field per turn. Only include fields you can see.",
          {"fields": {"type": "array", "items": {
              "type": "object",
              "properties": {"element_id": {"type": "integer"},
                             "text": {"type": "string", "description": "Text to type, or option to pick."}},
              "required": ["element_id", "text"],
              "additionalProperties": False}}}),
    _tool("select", "Choose an option in a dropdown.",
          {"element_id": {"type": "integer"}, "option": {"type": "string", "description": "Visible option text."}}),
    _tool("scroll", "Scroll the page to see more.",
          {"direction": {"type": "string", "enum": ["up", "down"]}}),
    _tool("go_back", "Press the browser back button."),
    _tool("finish", "Stop because you believe you've completed the goal, or you're sure it can't be done.",
          {"success": {"type": "boolean"}, "reason": {"type": "string"}}),
    _tool("give_up", "Quit in frustration, like a real user closing the tab.",
          {"reason": {"type": "string"}}),
]

# ---------------------------------------------------------------------------
# Persona -> prompt
# ---------------------------------------------------------------------------

TECH_RULES = {
    "low": "You are not comfortable with technology. You read every label literally and slowly. "
           "Icons without words mean nothing to you, and you never guess what an unlabeled icon does. "
           "You don't know web conventions (like the cart being top-right or links hiding in footers). "
           "When two buttons have vague names you are genuinely unsure which one is right, and you "
           "worry about paying by accident.",
    "medium": "You're an average web user. You know common patterns but don't hunt for hidden features. "
              "Vague labels slow you down.",
    "high": "You're very comfortable online and expect standard conventions (cart top-right, clear primary "
            "button). You find workarounds fast, but you notice and call out anything non-standard.",
}
PATIENCE_RULES = {
    "low": "You have very little patience. If you can't spot what you need on the first screen you scroll "
           "at most once, then you start to think the site is broken. Anything that blocks you is infuriating.",
    "medium": "You'll try a couple of alternatives when stuck, then give up if nothing works.",
    "high": "You are patient and keep trying different things before giving up, even when annoyed.",
}

DEVICE_RULES = {
    "mobile": "You're on a phone. The screen is small, you tap with your thumb, and you don't love scrolling.",
    "desktop": "You're on a laptop with a mouse.",
}


def build_system_prompt(persona: dict, goal: str) -> str:
    fake = config.FAKE_DATA
    low_tech_extra = ("\nBecause you're not confident with technology, you would rather go back or give up "
                      "than click something you don't understand." if persona["tech_comfort"] == "low" else "")
    return f"""You are role-playing a real person using a website, as part of a usability test.
Stay in character the whole time. Act like this person would, including their mistakes.

WHO YOU ARE
{persona['name']}, age {persona['age']}. {persona['description']}
Behavior: {persona['behavior_notes']}
Tech comfort: {persona['tech_comfort']}. {TECH_RULES[persona['tech_comfort']]}
Patience: {persona['patience']}. {PATIENCE_RULES[persona['patience']]}
Device: {persona['device']}. {DEVICE_RULES[persona['device']]}

YOUR GOAL
{goal}

HOW THIS WORKS
Each turn you get a screenshot of what's on your screen and a numbered list of the clickable things
currently visible. Do exactly ONE action per turn by calling one tool. Only use element numbers from
the current list. You only see what's on screen; scroll if you think something is further down.
Judge the page like this person would: if a label is vague to them, treat it as vague.

RULES
- Never enter real personal or payment info. Use only this obviously fake test data:
  name "{fake['name']}" (first "{fake['first_name']}", last "{fake['last_name']}"), email {fake['email']},
  phone {fake['phone']}, address {fake['street']}, {fake['city']} {fake['zip']},
  card {fake['card']}, expiry {fake['expiry']}, CVC {fake['cvc']}.
- Call `finish` with success=true only when the page shows the goal is done (e.g. an order confirmation).
- Call `give_up` when this person would realistically quit.
- `thought` is what this person would mutter out loud: short, first person, specific about what's
  on the page.

OBSTACLES AND MOOD
Every turn, honestly report the `obstacle` you just ran into (or "none"). If you had to GUESS what
something means, that is "unclear_label", even if your guess turns out right. Your current frustration
level is shown to you each turn; let it color your thoughts, and give up if this person would.{low_tech_extra}"""


def build_user_content(step: int, max_steps: int, obs: dict, elements_text: str, history: list[str],
                       frustration: int = 1) -> list:
    img_b64 = base64.standard_b64encode(Path(obs["screenshot"]).read_bytes()).decode()
    hist = "\n".join(history[-10:]) if history else "(this is your first look at the site)"
    text = f"""STEP {step} of at most {max_steps}
Current page: {obs['title']} ({obs['url']})
Your frustration right now: {frustration}/5

What you've done so far:
{hist}

Clickable things on your screen right now:
{elements_text}

Choose your next action by calling one tool."""
    return [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img_b64}},
        {"type": "text", "text": text},
    ]


# ---------------------------------------------------------------------------
# The actual brains
# ---------------------------------------------------------------------------

class ClaudeBrain:
    def __init__(self, persona: dict, goal: str, model: str | None = None):
        self.client = anthropic.Anthropic(max_retries=3)
        self.model = model or config.MODEL
        self.system = build_system_prompt(persona, goal)
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "calls": 0}

    def _call(self, content):
        kwargs = dict(
            model=self.model,
            max_tokens=4000,
            # The system prompt + tools are identical every step for this persona,
            # so cache them. (If they're below the model's minimum cache size this
            # silently does nothing - no harm.)
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            tools=TOOLS,
            # Sonnet 5.5 doesn't allow *forcing* a tool, so: auto + one tool max,
            # and the prompt says to always call one.
            tool_choice={"type": "auto", "disable_parallel_tool_use": True},
            output_config={"effort": config.EFFORT},
            messages=[{"role": "user", "content": content}],
        )
        if config.USE_FALLBACKS:
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
        resp = self.client.beta.messages.create(**kwargs)
        u = resp.usage
        self.usage["input_tokens"] += (u.input_tokens or 0) + (u.cache_creation_input_tokens or 0)
        self.usage["output_tokens"] += u.output_tokens or 0
        self.usage["cache_read_input_tokens"] += u.cache_read_input_tokens or 0
        self.usage["calls"] += 1
        return resp

    def decide(self, step, max_steps, obs, elements_text, history, frustration=1) -> dict:
        """Returns {"action": name, "args": {...}, "thought": str, "frustration": int}."""
        content = build_user_content(step, max_steps, obs, elements_text, history, frustration)
        resp = self._call(content)
        if resp.stop_reason == "refusal":
            return {"action": "give_up", "args": {"reason": "model declined this step"},
                    "thought": "(the model declined to continue)", "frustration": 3, "error": "refusal"}

        tool_use = next((b for b in resp.content if b.type == "tool_use"), None)
        if tool_use is None:
            # Rare: the model answered in plain text. Nudge once and retry.
            content[-1]["text"] += "\n\nIMPORTANT: respond ONLY by calling exactly one of the tools."
            resp = self._call(content)
            tool_use = next((b for b in resp.content if b.type == "tool_use"), None)
        if tool_use is None:
            return {"action": "no_action", "args": {}, "thought": "(no action chosen)", "frustration": 3,
                    "error": "model did not call a tool"}

        args = dict(tool_use.input)
        thought = args.pop("thought", "")
        frustration = int(args.pop("frustration", 3))
        obstacle = args.pop("obstacle", "none")
        return {"action": tool_use.name, "args": args, "thought": thought, "frustration": frustration,
                "obstacle": obstacle}

    def cost_usd(self) -> float:
        p_in, p_out = config.PRICES.get(self.model, (2.0, 10.0))
        return (self.usage["input_tokens"] * p_in
                + self.usage["cache_read_input_tokens"] * p_in * 0.1
                + self.usage["output_tokens"] * p_out) / 1e6


class MockBrain:
    """A dumb rule-based stand-in for Claude, so I can test the browser plumbing
    (observing, clicking, typing, logging) without an API key or spending money.
    It just looks for obvious labels. It is NOT used for any results."""

    def __init__(self, persona: dict, goal: str, model=None):
        self.model = "mock"
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "calls": 0}
        self.typed = set()

    def _find(self, obs, *words, types=("link", "button")):
        for el in obs["elements"]:
            if el["type"] in types and any(w.lower() in el["label"].lower() for w in words):
                return el["id"]
        return None

    def decide(self, step, max_steps, obs, elements_text, history, frustration=1) -> dict:
        self.usage["calls"] += 1
        page = obs.get("page_tag")
        say = lambda a, args, t, f=1: {"action": a, "args": args, "thought": t, "frustration": f}
        if page == "confirmation":
            return say("finish", {"success": True, "reason": "Order confirmed"}, "Done, order placed!")
        if page == "checkout":
            fake = config.FAKE_DATA
            fill = {"full name": fake["name"], "first": fake["first_name"], "last": fake["last_name"],
                    "email": fake["email"], "phone": fake["phone"], "street": fake["street"],
                    "city": fake["city"], "zip": fake["zip"], "card": fake["card"], "expiry": fake["expiry"]}
            for el in obs["elements"]:
                if el["type"].startswith("input") and not el.get("value") and el["id"] not in self.typed:
                    for key, val in fill.items():
                        if key in el["label"].lower():
                            self.typed.add(el["id"])
                            return say("type", {"element_id": el["id"], "text": val}, f"Filling in {key}.")
                if el["type"] == "select" and el.get("value", "").startswith("Choose"):
                    return say("select", {"element_id": el["id"], "option": el["options"][1]}, "Picking a spot.")
            close = self._find(obs, "×")
            if close and any("Place order" in h and "failed" in h for h in history):
                return say("click", {"element_id": close}, "Closing this popup.", 3)
            btn = self._find(obs, "Place order")
            if btn:
                return say("click", {"element_id": btn}, "Placing the order.")
            return say("scroll", {"direction": "down"}, "Looking for the order button.")
        if page == "cart":
            btn = self._find(obs, "Checkout", "Proceed")
            return say("click", {"element_id": btn}, "Going to checkout.") if btn else say("scroll", {"direction": "down"}, "Hmm.")
        if page == "item":
            if not any("Add to cart" in h for h in history):
                return say("click", {"element_id": self._find(obs, "Add to cart")}, "Adding it.")
            btn = self._find(obs, "cart")
            return say("click", {"element_id": btn}, "To the cart.") if btn else say("scroll", {"direction": "down"}, "Where's the cart?", 3)
        btn = self._find(obs, "Classic Burrito")
        return say("click", {"element_id": btn}, "Burrito, obviously.") if btn else say("give_up", {"reason": "?"}, "?", 5)

    def cost_usd(self) -> float:
        return 0.0
