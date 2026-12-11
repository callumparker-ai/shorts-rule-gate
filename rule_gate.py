"""Shorts rule gate: check a short video clip against a written rulebook before a human is asked to approve it.

A clip comes in as JSON (its timed transcript plus a few facts about it). The gate runs the free, exact checks first
and stops at the first failure, so the paid AI check only runs on clips that could actually pass. A clip that passes
every rule is put in the approval queue. Nothing is ever posted from here: a person approves each one.

    python rule_gate.py examples/good_clip.json                 # all checks, including the Claude one
    python rule_gate.py examples/good_clip.json --no-ai         # free checks only
    python rule_gate.py examples/good_clip.json --today 2026-12-11   # replay a past day
    python rule_gate.py --queue                                 # what is waiting for approval
    python rule_gate.py --approve <clip key>                    # a person approves one

Rules, in the order they run (cheapest first):
  LENGTH        between MIN_SECONDS and MAX_SECONDS
  ORDER         recorded no more than MAX_AGE_DAYS ago (old clips go stale)
  FIRST_SECOND  the on-screen hook is actually SPOKEN at the start: the first sentence shares at least half the hook's
                content words and starts by FIRST_WORD_BY seconds
  SPEECH        at least MIN_SPEECH_SHARE of the clip is speech, with no silent gap over MAX_GAP seconds
  ENDING        ends on a finished sentence, never mid-thought
  FRESH         not the same moment as anything posted in the last FRESH_DAYS days (shared 5-word runs)
  CONTENT       Claude: the clip makes one complete point (the situation, then the lesson). Structured output via a
                tool, so the answer is always a yes/no plus a reason, never free text to parse
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUEUE = HERE / "queue" / "approvals.jsonl"
POSTED = HERE / "examples" / "posted.json"

MIN_SECONDS, MAX_SECONDS = 15.0, 30.0
MAX_AGE_DAYS = 10
FIRST_WORD_BY = 2.5
HOOK_SHARE = 0.5
MIN_SPEECH_SHARE = 0.80
MAX_GAP = 2.0
FRESH_DAYS = 30
MOMENT_OVERLAP = 0.15
MODEL = "claude-sonnet-4-5"

STOP_WORDS = set("a an the and or but so to of in on at for with is are was were be it this that i you we he she they "
                 "my your our its if then than as by from up down out about".split())


# ------------------------------------------------------------------------------------------------ helpers
def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in STOP_WORDS}


def first_sentence(words: list[dict], max_words: int = 14) -> tuple[str, float]:
    """The first spoken sentence and the time its first word starts."""
    out = []
    for w in words:
        out.append(w["w"])
        if re.search(r"[.!?]$", w["w"]) or len(out) >= max_words:
            break
    return " ".join(out), (words[0]["start"] if words else 0.0)


def grams(text: str, n: int = 5) -> set[str]:
    w = re.findall(r"[a-z0-9']+", (text or "").lower())
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def said(clip: dict) -> str:
    return " ".join(w["w"] for w in clip.get("words", []))


# ------------------------------------------------------------------------------------------------ the rules
def check_length(clip, **_):
    d = float(clip["duration"])
    if not MIN_SECONDS <= d <= MAX_SECONDS:
        return f"{d:.1f} s is outside {MIN_SECONDS:.0f} to {MAX_SECONDS:.0f} s"


def check_order(clip, today=None, **_):
    age = ((today or dt.date.today()) - dt.date.fromisoformat(clip["recorded"])).days
    if age > MAX_AGE_DAYS:
        return f"recorded {age} days ago (limit {MAX_AGE_DAYS})"


def check_first_second(clip, **_):
    sentence, start = first_sentence(clip["words"])
    hook = content_words(clip.get("hook", ""))
    if start > FIRST_WORD_BY:
        return f"first word starts at {start:.1f} s (must start by {FIRST_WORD_BY} s)"
    if hook:
        share = len(hook & content_words(sentence)) / len(hook)
        if share < HOOK_SHARE:
            return f"hook is not spoken first: only {share:.0%} of its words are in {sentence!r}"


def check_speech(clip, **_):
    words, dur = clip["words"], float(clip["duration"])
    edges = [0.0] + [t for w in words for t in (w["start"], w["end"])] + [dur]
    gaps = [edges[i + 1] - edges[i] for i in range(0, len(edges) - 1, 2)]
    if gaps and max(gaps) > MAX_GAP:                 # the more specific problem first: it says where to cut
        return f"a {max(gaps):.1f} s silence (limit {MAX_GAP} s)"
    spoken = sum(w["end"] - w["start"] for w in words)
    if dur and spoken / dur < MIN_SPEECH_SHARE:
        return f"only {spoken / dur:.0%} speech (needs {MIN_SPEECH_SHARE:.0%})"


def check_ending(clip, **_):
    last = clip["words"][-1]["w"] if clip["words"] else ""
    if not re.search(r"[.!?]$", last):
        return f"ends mid-sentence on {last!r}"


def check_fresh(clip, posted=None, today=None, **_):
    since = ((today or dt.date.today()) - dt.timedelta(days=FRESH_DAYS)).isoformat()
    mine = grams(said(clip))
    for p in posted or []:
        if p["posted"] < since:
            continue
        theirs = grams(p["transcript"])
        if mine and theirs and len(mine & theirs) / min(len(mine), len(theirs)) >= MOMENT_OVERLAP:
            return f"same moment as {p['title']!r} (posted {p['posted']})"


CONTENT_TOOL = {
    "name": "save_verdict",
    "description": "Save whether this short clip makes one complete point.",
    "input_schema": {
        "type": "object",
        "properties": {
            "complete": {"type": "boolean",
                         "description": "True only if the clip sets up a situation AND lands a lesson, with no missing "
                                        "context a new viewer would need"},
            "why": {"type": "string", "description": "One sentence"},
        },
        "required": ["complete", "why"],
    },
}


def ask_claude(transcript: str) -> dict:
    """One structured call: the model must answer through the tool, so the result is always {complete, why}."""
    from anthropic import Anthropic
    client = Anthropic()
    msg = client.messages.create(
        model=MODEL, max_tokens=300, tools=[CONTENT_TOOL], tool_choice={"type": "tool", "name": "save_verdict"},
        messages=[{"role": "user", "content": "Here is the full transcript of a short vertical video clip. Judge it "
                                              "as a stranger scrolling past would.\n\n" + transcript}])
    return next(b.input for b in msg.content if b.type == "tool_use")


def check_content(clip, ai=ask_claude, **_):
    verdict = ai(said(clip))
    if not verdict.get("complete"):
        return f"not one complete point: {verdict.get('why', '')}"


RULES = [("LENGTH", check_length), ("ORDER", check_order), ("FIRST_SECOND", check_first_second),
         ("SPEECH", check_speech), ("ENDING", check_ending), ("FRESH", check_fresh), ("CONTENT", check_content)]


def check(clip: dict, posted=None, ai=ask_claude, use_ai=True, today=None) -> list[tuple[str, str]]:
    """[(RULE, why)] for the first rule that fails, or [] if the clip passes every rule."""
    for name, rule in RULES:
        if name == "CONTENT" and not use_ai:
            continue
        why = rule(clip, posted=posted, ai=ai, today=today)
        if why:
            return [(name, why)]          # stop at the first failure: cheaper, and one clear reason
    return []


# ------------------------------------------------------------------------------------------------ approval queue
def queue_rows() -> list[dict]:
    if not QUEUE.exists():
        return []
    return [json.loads(line) for line in QUEUE.read_text(encoding="utf-8").splitlines() if line.strip()]


def add_to_queue(clip: dict) -> None:
    if any(r["key"] == clip["key"] for r in queue_rows()):
        return
    QUEUE.parent.mkdir(parents=True, exist_ok=True)
    with open(QUEUE, "a", encoding="utf-8") as f:
        f.write(json.dumps({"key": clip["key"], "hook": clip.get("hook", ""), "status": "waiting",
                            "added": dt.datetime.now().isoformat(timespec="seconds")}) + "\n")


def approve(key: str) -> bool:
    rs = queue_rows()
    hit = False
    for r in rs:
        if r["key"] == key and r["status"] == "waiting":
            r["status"], r["approved"], hit = "approved", dt.datetime.now().isoformat(timespec="seconds"), True
    QUEUE.write_text("".join(json.dumps(r) + "\n" for r in rs), encoding="utf-8")
    return hit


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("clip", nargs="?", help="clip JSON file")
    ap.add_argument("--no-ai", action="store_true", help="free checks only")
    ap.add_argument("--queue", action="store_true", help="show the approval queue")
    ap.add_argument("--approve", metavar="KEY")
    ap.add_argument("--today", help="YYYY-MM-DD, to replay an old day (default: today)")
    a = ap.parse_args(argv)
    if a.queue:
        for r in queue_rows():
            print(f"{r['status']:9} {r['key']}  {r['hook']}")
        return 0
    if a.approve:
        print("approved" if approve(a.approve) else "not found or not waiting")
        return 0
    if not a.clip:
        ap.error("give a clip file, --queue or --approve")
    clip = json.loads(Path(a.clip).read_text(encoding="utf-8"))
    posted = json.loads(POSTED.read_text(encoding="utf-8")) if POSTED.exists() else []
    today = dt.date.fromisoformat(a.today) if a.today else None
    problems = check(clip, posted=posted, use_ai=not a.no_ai, today=today)
    if problems:
        for name, why in problems:
            print(f"HELD  {name}: {why}")
        return 1
    add_to_queue(clip)
    print(f"PASSED every rule: {clip['key']} is waiting for approval")
    return 0


if __name__ == "__main__":
    sys.exit(main())
