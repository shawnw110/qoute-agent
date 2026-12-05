"""
Quote refiller.

Runs once a day. If fewer than MIN_LEFT quotes are left to post, it asks an
AI model (free through GitHub Models, no API key needed) to write new quotes
in the same style as the ones already in quotes.txt, filters out repeats and
anything too long for a slide, and adds the rest to the bottom of quotes.txt.

Set FORCE=1 to write a batch even when there are plenty left.
It runs separately from posting, so if it fails, posting keeps going and
GitHub emails you about the failed refill.
"""

import difflib
import json
import os
import random
import re
import subprocess
import sys

import requests

# ---------------- SETTINGS ----------------
MIN_LEFT = 30          # refill when fewer than this many quotes are left (about 3 days)
NEW_PER_REFILL = 45    # how many new quotes to add each time (about 5 days)
MAX_CHARS = 80         # longer quotes are skipped so they fit on a slide
MODELS = ["openai/gpt-4.1-mini", "openai/gpt-4o-mini", "openai/gpt-4.1"]
NICHE = "motivation, hustle, discipline, staying solid, glowing up quietly"
# ------------------------------------------

ROOT = os.path.dirname(os.path.abspath(__file__))
QUOTES_FILE = os.path.join(ROOT, "quotes.txt")
STATE_FILE = os.path.join(ROOT, "state.json")
API_URL = "https://models.github.ai/inference/chat/completions"


def load_quotes():
    with open(QUOTES_FILE, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]


def quotes_left(quotes):
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            used = json.load(f).get("next_quote", 0)
    except FileNotFoundError:
        used = 0
    return len(quotes) - used


def norm(q):
    return re.sub(r"[^a-z ]", "", q.lower()).strip()


def clean(line):
    line = line.strip()
    line = re.sub(r"^\s*(\d+[.)]|[-*•])\s*", "", line)   # drop "1." or "-" in front
    line = line.strip().strip('"“”').strip()
    return line


def ask_model(examples, count):
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN is missing")
    prompt = (
        f"You write quotes for an Instagram motivation page. Topics: {NICHE}.\n"
        f"Write {count} brand new quotes in EXACTLY the same voice as these examples: "
        "casual, confident, a little slang, short and punchy, first letter capitalized, "
        "ending with ONE fitting emoji.\n\n"
        "Examples:\n" + "\n".join(examples) + "\n\n"
        "Rules:\n"
        f"- Each quote under {MAX_CHARS} characters\n"
        "- Don't repeat or reword the examples, and don't repeat yourself\n"
        "- No hashtags, no cussing, no names of real people\n"
        "- One quote per line, no numbers, no quotation marks, nothing else"
    )
    last = None
    for model in MODELS:
        try:
            r = requests.post(
                API_URL,
                headers={"Authorization": f"Bearer {token}",
                         "Content-Type": "application/json"},
                json={"model": model, "temperature": 1.0,
                      "messages": [{"role": "user", "content": prompt}]},
                timeout=120,
            )
            if r.status_code != 200:
                raise RuntimeError(f"{model}: HTTP {r.status_code} {r.text[:300]}")
            print(f"Got quotes from {model}")
            return r.json()["choices"][0]["message"]["content"]
        except Exception as e:
            print(f"Model attempt failed: {e}")
            last = e
    raise RuntimeError(f"All models failed. Last error: {last}")


def filter_new(text, existing):
    seen = [norm(q) for q in existing]
    keep = []
    for line in text.splitlines():
        q = clean(line)
        n = norm(q)
        if not q or len(q) > MAX_CHARS or len(n) < 12 or "#" in q:
            continue
        if any(difflib.SequenceMatcher(None, n, s).ratio() > 0.8 for s in seen):
            continue
        keep.append(q)
        seen.append(n)
    return keep


def git(*args):
    subprocess.run(["git", *args], cwd=ROOT, check=True)


def main():
    quotes = load_quotes()
    left = quotes_left(quotes)
    print(f"{left} quotes left to post.")
    if left >= MIN_LEFT and os.environ.get("FORCE") != "1":
        print("Plenty left, nothing to do.")
        return

    examples = random.sample(quotes, min(40, len(quotes)))
    new = []
    for _ in range(3):                      # up to 3 tries to get enough good ones
        text = ask_model(examples, NEW_PER_REFILL + 15)
        new += filter_new(text, quotes + new)
        if len(new) >= NEW_PER_REFILL:
            break
    new = new[:NEW_PER_REFILL]
    if not new:
        sys.exit("No usable quotes came back from the model.")

    with open(QUOTES_FILE, "rb") as f:
        f.seek(-1, os.SEEK_END)
        needs_newline = f.read(1) != b"\n"
    with open(QUOTES_FILE, "a", encoding="utf-8") as f:
        if needs_newline:
            f.write("\n")
        f.write("\n".join(new) + "\n")
    print(f"Added {len(new)} new quotes:")
    for q in new:
        print("  " + q)

    if os.environ.get("DRY_RUN") == "1":
        return
    git("config", "user.name", "quote-agent")
    git("config", "user.email", "quote-agent@users.noreply.github.com")
    git("add", "quotes.txt")
    git("commit", "-m", f"Refill: add {len(new)} AI-written quotes")
    git("pull", "--rebase")
    git("push")


if __name__ == "__main__":
    main()
