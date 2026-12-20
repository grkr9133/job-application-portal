"""Drives a real browser through an application form: fill it, answer its questions and,
in auto mode, submit it. In review mode it fills what it can, highlights the rest and
keeps watching while you check the form and click Submit yourself."""
from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from playwright.sync_api import Error as PWError, Locator, Page

from ..textutil import clip, normalize
from .fields import LONG_LIST, PLACEHOLDER_RE, best_option, plan_field

SCAN_JS = Path(__file__).with_name("scanner.js").read_text()

CONFIRM_RE = re.compile(
    r"thanks?( you)?,? for (applying|your application|submitting)|application (has been |was )?(successfully )?"
    r"(submitted|received|sent)|we('ve| have) received your application|successfully (submitted|applied)"
    r"|your application (is|has been) (complete|submitted|received)",
    re.I,
)
CONFIRM_URL_RE = re.compile(r"/(confirmation|thank-?you|thanks|success|submitted)(/|$)", re.I)
SUBMIT_RE = re.compile(
    r"^\s*(submit( my| your)?( application)?|send( my)? application|complete( my)? application|finish( application)?)\s*$",
    re.I,
)
NEXT_RE = re.compile(r"^\s*(next( step)?|continue|save (and|&) continue|proceed|review( application)?)\s*$", re.I)
OPEN_FORM_RES = [  # most specific first: Workday shows these in a dialog after "Apply"
    re.compile(r"^\s*autofill with resume\s*$", re.I),
    re.compile(r"^\s*apply manually\s*$", re.I),
    re.compile(r"^\s*(apply( now| for this (job|position|role)| to this job)?|start (your |my )?application|i'?m interested)\s*$", re.I),
]
CAPTCHA_RE = re.compile(r"hcaptcha\.com/captcha|recaptcha/(api2|enterprise)/bframe|challenges\.cloudflare\.com", re.I)
OPTION_SELECTOR = '[role="option"]:visible'
SUGGESTION_SELECTOR = (
    '[role="option"]:visible, [class*="dropdown-location" i]:visible, .pac-item:visible, '
    '[class*="suggestion" i] li:visible, [class*="autocomplete" i] li:visible'
)

COUNT_JS = """() => Array.from(document.querySelectorAll('input, textarea, select')).filter((el) => {
  const t = (el.getAttribute('type') || '').toLowerCase();
  if (['hidden', 'submit', 'button', 'image', 'reset'].includes(t)) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}).length"""
EMPTY_JS = """(keys) => keys.filter((k) => {
  const opts = document.querySelectorAll(`[data-jp-opt^="${k}:"]`);
  if (opts.length) return !Array.from(opts).some((o) => o.checked || o.getAttribute('aria-pressed') === 'true');
  const el = document.querySelector(`[data-jp="${k}"]`);
  if (!el || !el.isConnected) return false;  // gone: an earlier step
  if (el.type === 'checkbox') return !el.checked;
  if (el.type === 'file') {
    if (el.files && el.files.length) return false;
    const box = el.closest('div, fieldset');
    return !(box && /\\.(pdf|docx?|txt|rtf)\\b/i.test(box.innerText || ''));
  }
  if (el.tagName === 'SELECT') return !el.value;
  if ((el.getAttribute('role') || '') === 'combobox') {
    if (el.value) return false;
    const box = el.closest('[class*="container" i], [class*="control" i]');
    const chosen = box && box.querySelector('[class*="single-value" i], [class*="singleValue" i], [class*="multi-value" i]');
    return !(chosen && chosen.innerText.trim());
  }
  return !(el.value && el.value.trim());
})"""
TEXT_JS = "() => document.body ? document.body.innerText.slice(0, 30000) : ''"
PASSWORD_JS = """() => Array.from(document.querySelectorAll('input[type="password"]')).some((el) => {
  const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })"""
ERRORS_JS = """() => {
  const out = new Set();
  document.querySelectorAll('[aria-invalid="true"]').forEach((el) => {
    const label = (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('aria-label') || el.name;
    if (label) out.add(`${label.trim().slice(0, 100)}: needs attention`);
  });
  document.querySelectorAll('[role="alert"], .error, [class*="error-message" i], [class*="field-error" i]').forEach((el) => {
    const t = (el.innerText || '').trim();
    const r = el.getBoundingClientRect();
    if (t && r.width > 0 && t.length < 200) out.add(t);
  });
  return Array.from(out).slice(0, 8);
}"""
MARK_JS = """(el, color) => {
  let t = el;
  for (let i = 0; i < 4 && t && (t.offsetWidth < 2 || t.offsetHeight < 2); i++) t = t.parentElement;
  if (t) { t.style.outline = `2px solid ${color}`; t.style.outlineOffset = '2px'; }
}"""
BANNER_JS = """(markup) => {
  let host = document.getElementById('jobpilot-banner');
  if (!host) {
    host = document.createElement('div');
    host.id = 'jobpilot-banner';
    host.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;max-width:370px;';
    (document.body || document.documentElement).appendChild(host);
    host.attachShadow({ mode: 'open' });
  }
  host.shadowRoot.innerHTML = markup;
  const close = host.shadowRoot.querySelector('button');
  if (close) close.addEventListener('click', () => { window.__jpBannerClosed = true; host.remove(); });
}"""
BANNER_GONE_JS = "() => !document.getElementById('jobpilot-banner') && !window.__jpBannerClosed"
BANNER_CSS = (
    "<style>.c{font:13px/1.45 -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#111827;"
    "color:#f9fafb;border-radius:12px;padding:14px 16px;box-shadow:0 10px 30px rgba(0,0,0,.35)}"
    ".t{font-weight:650;margin:0 0 6px}p{margin:6px 0}ul{margin:4px 0 0 18px;padding:0}li{margin:2px 0;color:#fde68a}"
    ".ok{color:#86efac}button{all:unset;cursor:pointer;float:right;color:#9ca3af;font-size:15px}</style>"
)


class FillError(Exception):
    pass


@dataclass
class Materials:
    resume_pdf: Path | None = None
    cover_letter_pdf: Path | None = None
    cover_letter_text: str = ""


@dataclass
class Outcome:
    status: str  # submitted | filled | needs_you | error
    filled: int = 0
    needs: list[str] = dc_field(default_factory=list)
    message: str = ""


Answerer = Callable[[list[dict]], dict]


class ApplyEngine:
    def __init__(
        self,
        *,
        url: str,
        profile: dict,
        materials: Materials,
        answerer: Answerer | None = None,
        mode: str = "review",
        allow_consent: bool = False,
        on_log: Callable[[str], None] | None = None,
        on_confirmed: Callable[[], None] | None = None,
        max_minutes: int = 120,
    ):
        self.url = url
        self.profile = profile
        self.materials = materials
        self.answerer = answerer or (lambda questions: {})
        self.mode = mode
        self.allow_consent = allow_consent
        self.on_log = on_log or (lambda message: None)
        self.on_confirmed = on_confirmed or (lambda: None)
        self.max_seconds = max_minutes * 60
        self.fields: dict[str, dict] = {}
        self.flags: dict[str, str] = {}
        self.filled = 0
        self.passes = 0
        self.confirmed = False
        self.form_url = ""
        self.last_needs: list[str] = []

    # ------------------------------------------------------------ entry points

    def run(self, page: Page) -> Outcome:
        self._log(f"Opening {self.url}")
        page.goto(self.url, wait_until="domcontentloaded", timeout=60_000)
        self._settle(page)
        page = self.open_form(page)
        self.form_url = page.url
        return self._auto(page) if self.mode == "auto" else self._review(page)

    def open_form(self, page: Page) -> Page:
        """Click through 'Apply' buttons until a form is showing. Returns the page holding it."""
        for _ in range(3):
            if self._visible_count(page) >= 3:
                break
            button = next((b for b in (self._find_button(page, rx) for rx in OPEN_FORM_RES) if b), None)
            if button is None:
                break
            try:
                name = button.inner_text(timeout=2000).strip()
            except PWError:
                name = "Apply"
            self._log(f"Clicking “{name}”")
            before = len(page.context.pages)
            button.click(timeout=10_000)
            self._settle(page)
            if len(page.context.pages) > before:  # opened in a new tab
                page = page.context.pages[-1]
                self._settle(page)
        return page

    def scan(self, page: Page) -> list[dict]:
        """Find fields not seen before, in every frame (forms are often embedded in iframes)."""
        self.passes += 1
        found: list[dict] = []
        for i, frame in enumerate(page.frames):
            try:
                items = frame.evaluate(SCAN_JS, {"prefix": f"p{self.passes}f{i}_"})
            except PWError:
                continue
            for item in items:
                item["frame"] = frame
                self.fields[item["key"]] = item
                found.append(item)
        return found

    def fill_pass(self, page: Page) -> int:
        """Fill every new field. Returns how many new fields were found."""
        fields = self.scan(page)
        questions: list[dict] = []
        # Forms like Ashby have an unlabelled "autofill from resume" upload next to the real resume
        # field; upload once, to the labelled field.
        files = [f for f in fields if f["kind"] == "file"]
        labelled_resume = any(re.search(r"resume|\bcv\b", normalize(f["label"] + " " + f["name"] + " " + f["id"]))
                              for f in files)
        for f in fields:
            if (f["kind"] == "file" and labelled_resume and not f["required"]
                    and not normalize(f["label"] + " " + f["name"] + " " + f["id"])):
                f["plan"] = "skip"
                continue
            plan = plan_field(f, self.profile, self.materials)
            f["plan"] = plan.action
            if plan.action == "fill":
                self._fill(f, plan.value)
            elif plan.action == "file":
                self._attach(f, Path(plan.value))
            elif plan.action == "consent":
                if self.mode == "auto" and self.allow_consent:
                    self._fill(f, "Yes")
                elif f["required"]:
                    self._flag(f, "tick this yourself")
            elif plan.action == "flag":
                self._flag(f, plan.value)
            elif plan.action == "ask" and (f["label"] or f["required"]):
                questions.append(f)
        if questions:
            self._answer(questions)
        return len(fields)

    # ------------------------------------------------------------ modes

    def _review(self, page: Page) -> Outcome:
        self._fill_until_stable(page)
        self._banner(page)
        started = time.time()
        while time.time() - started < self.max_seconds:
            try:
                page.wait_for_timeout(1500)
                if page.is_closed():
                    break
                new = self.fill_pass(page)  # later steps of multi-page forms, fields revealed by answers
                if not self.confirmed and self._confirmed_now(page):
                    self.confirmed = True
                    self._log("Application submitted")
                    self.on_confirmed()
                    self._banner(page)
                elif new or page.evaluate(BANNER_GONE_JS):
                    self._banner(page)
            except PWError:
                if page.is_closed():
                    break
                continue  # the page is navigating; try again on the next tick
        return Outcome("submitted" if self.confirmed else "filled", filled=self.filled, needs=self.last_needs)

    def _auto(self, page: Page) -> Outcome:
        for step in range(1, 13):
            self._fill_until_stable(page)
            if self._password_visible(page):
                return self._needs(["Sign in or create an account on this site in the browser (JobPilot never "
                                    "types passwords), then apply again."])
            missing = self._missing(page)
            if missing:
                return self._needs(missing)
            if self._captcha(page):
                return self._needs(["The form shows a CAPTCHA that you need to solve."])
            submit = self._find_button(page, SUBMIT_RE)
            if submit is not None:
                self._log("Submitting the application")
                submit.click(timeout=10_000)
                if self._wait_confirmed(page, 30):
                    self.confirmed = True
                    self.on_confirmed()
                    return Outcome("submitted", filled=self.filled)
                if self._captcha(page):
                    return self._needs(["A CAPTCHA appeared after submitting. Solve it and submit."])
                errors = self._errors(page)
                return self._needs(errors or ["Clicked Submit but no confirmation appeared. Check whether the "
                                              "application went through (look for an email from the company)."])
            nxt = self._find_button(page, NEXT_RE)
            if nxt is None:
                return self._needs(["Couldn't find the form's Submit button."])
            self._log(f"Step {step} done, going to the next one")
            nxt.click(timeout=10_000)
            self._settle(page)
        return self._needs(["The form had more steps than expected."])

    # ------------------------------------------------------------ filling

    def _fill_until_stable(self, page: Page) -> None:
        for _ in range(4):
            if self.fill_pass(page) == 0:
                break
            page.wait_for_timeout(700)

    def _loc(self, f: dict) -> Locator:
        if f["kind"] in ("radio", "checkboxes", "buttons"):
            return f["frame"].locator(f'[data-jp-opt="{f["key"]}:0"]')
        return f["frame"].locator(f'[data-jp="{f["key"]}"]')

    def _fill(self, f: dict, value: str) -> bool:
        kind = f["kind"]
        try:
            if kind in ("text", "email", "tel", "url", "number", "date", "textarea"):
                if kind == "number":
                    m = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
                    if not m:
                        raise FillError(f"“{value}” isn't a number")
                    value = m.group(0)
                self._loc(f).fill(value, timeout=6000)
                if self._is_location(f):
                    self._pick_suggestion(f, value)
            elif kind == "combobox":
                self._fill_combobox(f, value)
            elif kind == "select":
                idx = best_option(value, f["options"])
                if idx is None:
                    raise FillError(f"no option matches “{value}”")
                self._loc(f).select_option(index=idx, timeout=6000)
            elif kind == "radio":
                idx = best_option(value, f["options"])
                if idx is None:
                    raise FillError(f"no option matches “{value}”")
                self._check(f["frame"].locator(f'[data-jp-opt="{f["key"]}:{idx}"]'), True)
            elif kind == "buttons":
                idx = best_option(value, f["options"])
                if idx is None:
                    raise FillError(f"no option matches “{value}”")
                f["frame"].locator(f'[data-jp-opt="{f["key"]}:{idx}"]').click(timeout=5000)
            elif kind == "checkboxes":
                picks = [best_option(part, f["options"]) for part in re.split(r"\s*\|\s*", value) if part.strip()]
                picks = [i for i in dict.fromkeys(picks) if i is not None]
                if not picks:
                    raise FillError(f"no option matches “{value}”")
                for idx in picks:
                    self._check(f["frame"].locator(f'[data-jp-opt="{f["key"]}:{idx}"]'), True)
            elif kind == "checkbox":
                self._check(self._loc(f), normalize(value).startswith(("yes", "true", "agree", "check", "i agree")))
            else:
                return False
        except (PWError, FillError) as exc:
            self._log(f"Couldn't fill “{f['label'] or f['name']}”: {_short(exc)}")
            if f["required"]:
                self._flag(f, "couldn't fill this automatically")
            return False
        self.filled += 1
        self._mark(f, "#16a34a")
        return True

    def _attach(self, f: dict, path: Path) -> None:
        try:
            self._loc(f).set_input_files(str(path), timeout=10_000)
        except PWError as exc:
            self._log(f"Couldn't attach {path.name}: {_short(exc)}")
            self._flag(f, f"attach {path.name}")
            return
        self.filled += 1
        self._log(f"Attached {path.name}")
        self._mark(f, "#16a34a")

    def _check(self, loc: Locator, on: bool) -> None:
        try:
            if loc.is_visible():
                loc.set_checked(on, timeout=3000)
                return
        except PWError:
            pass
        # Styled checkboxes/radios hide the real input; click it directly.
        loc.evaluate("(el, on) => { if (el.checked !== on) el.click(); }", on)

    def _options_now(self, frame, seconds: float) -> list[str]:
        loc = frame.locator(OPTION_SELECTOR)
        end = time.time() + seconds
        while True:
            try:
                if loc.count():
                    return [t.strip() for t in loc.all_inner_texts()[:100]]
            except PWError:
                return []
            if time.time() >= end:
                return []
            frame.wait_for_timeout(200)

    def _fill_combobox(self, f: dict, value: str) -> None:
        frame, loc = f["frame"], self._loc(f)
        loc.click(timeout=5000)
        texts = self._options_now(frame, 1.0)  # options listed as soon as it opens
        idx = best_option(value, texts) if texts else None
        if idx is None:  # searchable/async list: type to search
            loc.fill(value[:80], timeout=5000)
            texts = self._options_now(frame, 4.0)
            idx = best_option(value, texts) if texts else None
            if idx is None and texts and (len(texts) == 1 or self._is_location(f)):
                idx = 0
        if idx is None:
            try:
                loc.fill("", timeout=2000)
                loc.press("Escape", timeout=2000)
            except PWError:
                pass
            raise FillError(f"no option matches “{value}”")
        frame.locator(OPTION_SELECTOR).nth(idx).click(timeout=5000)

    def _probe_options(self, f: dict) -> list[str]:
        """Open a custom dropdown to read its choices, then close it."""
        try:
            self._loc(f).click(timeout=4000)
            texts = self._options_now(f["frame"], 1.2)
            self._loc(f).press("Escape", timeout=2000)
        except PWError:
            return []
        return [t for t in texts if t and not PLACEHOLDER_RE.match(t)][:80]

    def _pick_suggestion(self, f: dict, value: str) -> None:
        """Location fields often need a choice from an autocomplete list."""
        sugg = f["frame"].locator(SUGGESTION_SELECTOR)
        end = time.time() + 2.5
        while time.time() < end:
            try:
                count = sugg.count()
                if count:
                    texts = [t.strip() for t in sugg.all_inner_texts()[:20]]
                    idx = best_option(value, texts)
                    sugg.nth(0 if idx is None else idx).click(timeout=3000)
                    return
                f["frame"].wait_for_timeout(250)
            except PWError:
                return

    def _is_location(self, f: dict) -> bool:
        hay = normalize(" ".join(f.get(k) or "" for k in ("label", "name", "id")))
        return bool(re.search(r"\b(location|city|where (are you|do you) .*(based|located|live))\b", hay))

    def _answer(self, fields: list[dict]) -> None:
        for f in fields:
            if f["kind"] == "combobox" and not f["options"]:
                f["options"] = self._probe_options(f)
        questions = []
        for f in fields:
            options = [o for o in f["options"] if o and not PLACEHOLDER_RE.match(o)]
            kind = f["kind"]
            if len(options) > LONG_LIST:  # e.g. every university: Claude answers freely, we match it
                options, kind = [], f"{kind} (long list: answer with the exact name)"
            questions.append({
                "id": f["key"],
                "question": f["label"] or f["placeholder"] or f["name"] or "(unlabelled field)",
                "type": kind,
                "required": bool(f["required"]),
                "options": options or None,
            })
        try:
            answers = self.answerer(questions) or {}
        except Exception as exc:  # an AI failure shouldn't kill the whole application
            self._log(f"Couldn't get answers: {_short(exc)}")
            answers = {}
        for f in fields:
            a = answers.get(f["key"]) or {}
            value = (a.get("answer") or "").strip()
            if a.get("status") == "skip":
                continue
            if a.get("status") != "answered" or not value:
                if f["required"]:
                    self._flag(f, "needs your answer")
                continue
            self._fill(f, value)

    # ------------------------------------------------------------ checking

    def _missing(self, page: Page) -> list[str]:
        """Required fields (and fields we flagged) that are still empty."""
        keys_by_frame: dict = {}
        for key, f in self.fields.items():
            if f["required"] or key in self.flags:
                keys_by_frame.setdefault(f["frame"], []).append(key)
        missing: list[str] = []
        for frame, keys in keys_by_frame.items():
            try:
                empty = frame.evaluate(EMPTY_JS, keys)
            except PWError:
                continue
            for key in empty:
                f = self.fields[key]
                note = self.flags.get(key) or f"{f['label'] or f['name'] or 'A required field'}: needs an answer"
                if note not in missing:
                    missing.append(note)
        return missing

    def _frames_eval(self, page: Page, script: str) -> list:
        out = []
        for frame in page.frames:
            try:
                out.append(frame.evaluate(script))
            except PWError:
                continue
        return out

    def _visible_count(self, page: Page) -> int:
        return sum(self._frames_eval(page, COUNT_JS))

    def _password_visible(self, page: Page) -> bool:
        return any(self._frames_eval(page, PASSWORD_JS))

    def _errors(self, page: Page) -> list[str]:
        return [e for errs in self._frames_eval(page, ERRORS_JS) for e in errs][:8]

    def _confirmed_now(self, page: Page) -> bool:
        url = page.url
        if url != self.form_url and CONFIRM_URL_RE.search(urlparse(url).path):
            return True
        text = "\n".join(self._frames_eval(page, TEXT_JS))
        if not CONFIRM_RE.search(text):
            return False
        return url != self.form_url or self._visible_count(page) < 3

    def _wait_confirmed(self, page: Page, seconds: int) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            try:
                page.wait_for_timeout(1000)
                if self._confirmed_now(page):
                    return True
            except PWError:
                continue
        return False

    def _captcha(self, page: Page) -> bool:
        for frame in page.frames[1:]:
            url = frame.url
            challenge = CAPTCHA_RE.search(url) or ("recaptcha" in url and "anchor" in url and "size=invisible" not in url)
            if not challenge:
                continue
            try:
                box = frame.frame_element().bounding_box()
            except PWError:
                continue
            if box and box["width"] > 30 and box["height"] > 30:
                return True
        return False

    def _find_button(self, page: Page, pattern: re.Pattern) -> Locator | None:
        for frame in page.frames:
            try:
                for role in ("button", "link"):
                    loc = frame.get_by_role(role, name=pattern)
                    for i in range(min(loc.count(), 6)):
                        cand = loc.nth(i)
                        if cand.is_visible() and cand.is_enabled():
                            return cand
                inputs = frame.locator('input[type="submit"]')
                for i in range(min(inputs.count(), 6)):
                    cand = inputs.nth(i)
                    if cand.is_visible() and pattern.search(cand.get_attribute("value") or ""):
                        return cand
            except PWError:
                continue
        return None

    # ------------------------------------------------------------ feedback

    def _flag(self, f: dict, reason: str) -> None:
        self.flags[f["key"]] = f"{f['label'] or f['name'] or 'Unlabelled field'}: {reason}"
        self._mark(f, "#f59e0b")

    def _mark(self, f: dict, color: str) -> None:
        if self.mode != "review":
            return
        try:
            self._loc(f).evaluate(MARK_JS, color)
        except PWError:
            pass

    def _banner(self, page: Page) -> None:
        if self.mode != "review":
            return
        self.last_needs = self._missing(page)
        if self.confirmed:
            body = "<p class='ok'>Application submitted. You can close this window.</p>"
        else:
            needs = "".join(f"<li>{html.escape(clip(n, 140))}</li>" for n in self.last_needs[:8])
            body = (
                f"<p>Filled {self.filled} field{'s' if self.filled != 1 else ''} <span class='ok'>(outlined green)</span>.</p>"
                + (f"<p>Still needs you (orange):</p><ul>{needs}</ul>" if needs else "")
                + ("<p>Sign in or create an account first; JobPilot keeps filling after that.</p>"
                   if self._password_visible(page) else "")
                + "<p>Check everything, then submit it yourself.</p>"
            )
        markup = f"{BANNER_CSS}<div class='c'><button title='Hide'>✕</button><p class='t'>JobPilot</p>{body}</div>"
        try:
            page.evaluate(BANNER_JS, markup)
        except PWError:
            pass

    def _needs(self, items: list[str]) -> Outcome:
        for item in items:
            self._log(f"Needs you: {item}")
        return Outcome("needs_you", filled=self.filled, needs=items)

    def _settle(self, page: Page) -> None:
        for state, timeout in (("domcontentloaded", 15_000), ("networkidle", 6_000)):
            try:
                page.wait_for_load_state(state, timeout=timeout)
            except PWError:
                pass
        try:
            page.wait_for_timeout(400)
        except PWError:
            pass

    def _log(self, message: str) -> None:
        self.on_log(message)


def _short(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0][:160] if str(exc).strip() else exc.__class__.__name__
