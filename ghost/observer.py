"""
The ghost's eyes.

Each step we give the model two views of the page:
  1. a screenshot of what's on screen (what a human would see), and
  2. a numbered list of the interactive elements currently on screen.

Why the numbered list? Asking an LLM for pixel coordinates is flaky - it's
often off by 20-50px and clicks the wrong thing. Instead I tag each element
with a data-ghost-id attribute and the model just says "click 7". Playwright
then finds [data-ghost-id="7"] exactly. This is the "set-of-marks" idea.

Design choice: I only list elements that are actually inside the viewport. If
I listed the whole page, a ghost could "see" a footer link without scrolling,
which no real person can. Off-screen elements are summarized as
"N more below - scroll to see them", so scrolling stays a real decision.
"""

from pathlib import Path

# Runs inside the browser. Returns the visible interactive elements and a count
# of what's above/below the fold.
EXTRACT_JS = r"""
() => {
  const SELECTOR = 'a[href], button, input, select, textarea, [role="button"], [onclick]';
  const vh = window.innerHeight, vw = window.innerWidth;
  const out = [];
  let above = 0, below = 0, nextId = 1;

  // Clear tags from the previous step so IDs always match the current list.
  document.querySelectorAll('[data-ghost-id]').forEach(el => el.removeAttribute('data-ghost-id'));

  const labelFor = (el) => {
    // Try the things a person (or screen reader) would use as the name.
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    if (el.id) {
      const lab = document.querySelector(`label[for="${el.id}"]`);
      if (lab) return lab.innerText.trim();
    }
    const wrapLabel = el.closest('label');
    if (wrapLabel) return wrapLabel.innerText.trim();
    const text = (el.innerText || '').trim();
    if (text) return text;
    return (el.getAttribute('placeholder') || el.getAttribute('title') || el.value || '').trim();
  };

  for (const el of document.querySelectorAll(SELECTOR)) {
    const r = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || style.visibility === 'hidden' || style.display === 'none') continue;
    if (el.closest('[aria-hidden="true"]') || el.disabled) continue;
    if (r.bottom < 0) { above++; continue; }
    if (r.top > vh || r.left > vw || r.right < 0) { below++; continue; }

    const id = nextId++;
    el.setAttribute('data-ghost-id', String(id));
    const tag = el.tagName.toLowerCase();
    let type = tag === 'a' ? 'link' : tag;
    if (tag === 'input') type = 'input:' + (el.type || 'text');
    if (el.getAttribute('role') === 'button' && tag !== 'button') type = 'button';

    const item = { id, type, label: labelFor(el).replace(/\s+/g, ' ').slice(0, 80) };
    if (tag === 'select') {
      item.options = Array.from(el.options).map(o => o.text.trim());
      item.value = el.options[el.selectedIndex] ? el.options[el.selectedIndex].text.trim() : '';
    } else if (tag === 'input' || tag === 'textarea') {
      item.value = el.value;
      if (el.placeholder) item.placeholder = el.placeholder;
    }
    out.push(item);
  }
  return {
    elements: out,
    above, below,
    title: document.title,
    page_tag: document.body ? (document.body.dataset.page || null) : null,
    scroll_y: Math.round(window.scrollY),
    page_height: document.documentElement.scrollHeight,
    viewport_height: vh,
  };
}
"""


def observe(page, screenshot_path: Path) -> dict:
    """Tag elements, grab a screenshot, and return everything the brain needs."""
    info = page.evaluate(EXTRACT_JS)
    # Viewport only, like a real screen. scale="css" keeps phone screenshots at
    # 390px wide instead of 3x retina size: same content, ~9x fewer pixels to send.
    page.screenshot(path=str(screenshot_path), scale="css")
    info["url"] = page.url
    info["screenshot"] = str(screenshot_path)
    return info


def format_elements(info: dict) -> str:
    """Turn the element list into compact text for the prompt.

    Example line:  [7] button "Add to cart"
    Empty labels are shown as (no text) on purpose: that's exactly the problem
    with unlabeled icons, and the ghost should experience it.
    """
    lines = []
    for el in info["elements"]:
        label = f'"{el["label"]}"' if el["label"] else "(no text)"
        line = f'[{el["id"]}] {el["type"]} {label}'
        if "options" in el:
            line += f' options={el["options"]} selected="{el.get("value", "")}"'
        elif "value" in el:
            line += f' value="{el["value"]}"'
        lines.append(line)
    if not lines:
        lines.append("(no clickable elements on screen)")
    if info["above"]:
        lines.append(f"... {info['above']} more elements above (scroll up to see them)")
    if info["below"]:
        lines.append(f"... {info['below']} more elements below (scroll down to see them)")
    return "\n".join(lines)
