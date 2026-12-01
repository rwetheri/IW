"""Measure what the second AI (the challenger) actually does, using your own photos.

For each photo, three answers are compared: Iteration 1's (the reflective-design
branch, no challenger), Iteration 4's first draft (what you'd hear without the
challenger), and Iteration 4's final answer after the second model reviews it. It also times both, and times Live mode with and without the
check. You then mark each answer right or wrong in a review page, and the page
counts invented facts, catches, and wrong corrections for your slides.

Usage (on the computer with your .env, from the project folder):

    python3 evaluate.py PHOTO_FOLDER              # first run: writes PHOTO_FOLDER/labels.csv to fill in
    python3 evaluate.py PHOTO_FOLDER              # after filling it in: runs everything
    open PHOTO_FOLDER/results/review.html        # mark answers; the summary fills in as you go

Add --leading to ask questions that assume a sign or room is there (results-leading/),
--no-iteration-1 to skip Iteration 1, or --baseline BRANCH to compare a different branch.

labels.csv has one row per photo:
    photo     the file name (JPG, PNG, WebP, or HEIC; HEIC needs macOS or pillow-heif)
    question  what to ask, as a user would ("Where is room 302?")
    truth     what's really there, in a few words ("No sign visible. Door ahead on the left.")
Good questions include some about things that are NOT in the photo, such as asking
for a room number when no sign is visible. Those are where models invent things.
"""
import argparse
import base64
import csv
import html
import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from directions import split_direction  # noqa: E402
from errors import APIError  # noqa: E402
from gemini import build_request_body, call_gemini  # noqa: E402
from live import build_live_body, parse_live_reply  # noqa: E402
from preferences import split_setting  # noqa: E402
from verify import verifier_model, verify_answer, verify_live_reply  # noqa: E402

PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
MAX_DIMENSION = 1024  # the same size the app sends

# Questions that assume something is there. Hallucinations show up most when the
# question presupposes a sign, number, or place the photo may not show.
LEADING_QUESTIONS = [
    "What room number is on this door?",
    "What does the sign say?",
    "Which way is the elevator?",
    "What floor am I on?",
    "Where is the nearest exit sign?",
    "What's written on the wall ahead?",
]

# The settings most users start with; the same for every photo so results compare.
SETTINGS = {
    "confidenceLanguage": True,
    "obstacles": {"physicalFeatures": True, "floorDrops": True, "floorItems": True},
    "navigationMode": "user",
    "detailLevel": 3,
}


def photo_files(folder):
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in PHOTO_TYPES and not p.name.startswith("."))


def to_jpeg(path):
    """Resize to at most MAX_DIMENSION and return JPEG bytes, like the app does."""
    try:
        from PIL import Image
        try:
            import pillow_heif  # optional, for HEIC photos from an iPhone
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail((MAX_DIMENSION, MAX_DIMENSION))
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=85)
            return buffer.getvalue()
    except Exception:
        pass
    # macOS can convert any photo, HEIC included, with its built-in sips tool.
    if shutil.which("sips"):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "photo.jpg"
            subprocess.run(["sips", "-Z", str(MAX_DIMENSION), "-s", "format", "jpeg", str(path), "--out", str(out)],
                           check=True, capture_output=True)
            return out.read_bytes()
    raise SystemExit(f"Can't read {path.name}. Install Pillow (pip3 install pillow pillow-heif) or run this on a Mac.")


def write_label_template(folder, labels_path):
    photos = photo_files(folder)
    if not photos:
        raise SystemExit(f"No photos found in {folder}.")
    with open(labels_path, "w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["photo", "question", "truth"])
        for photo in photos:
            writer.writerow([photo.name, "What's in front of me? Is there a sign or room number?", ""])
    print(f"Wrote {labels_path} with {len(photos)} photos.\n"
          "Fill in 'truth' for each photo (what's really there), change any questions you like,\n"
          "then run this command again.")


def read_labels(folder, labels_path):
    with open(labels_path, newline="", encoding="utf-8-sig") as file:
        lines = file.read().splitlines(keepends=True)
    # Numbers can add the table's name as a first line when exporting ("labels"), so the
    # header is the first line whose first cell is "photo".
    start = next((i for i, line in enumerate(lines)
                  if line.split(",")[0].strip().strip('"').lower() == "photo"), 0)
    reader = csv.DictReader(lines[start:])
    fields = [name.strip().lower() for name in (reader.fieldnames or [])]
    rows = [{(k or "").strip().lower(): (v or "") for k, v in row.items()} for row in reader]
    if "photo" not in fields:
        raise SystemExit(f"{labels_path.name} needs a header row: photo,question,truth\n"
                         f"Delete {labels_path.name} and run this again to get a fresh one.")
    rows = [row for row in rows if row.get("photo", "").strip()]
    # Photos added to the folder after labels.csv was made get a row, so none are skipped.
    listed = {row["photo"].strip() for row in rows}
    new_photos = [p.name for p in photo_files(folder) if p.name not in listed]
    if new_photos:
        with open(labels_path, "a", newline="") as file:
            writer = csv.writer(file)
            for name in new_photos:
                writer.writerow([name, "What's in front of me? Is there a sign or room number?", ""])
        raise SystemExit(f"Added {len(new_photos)} photo(s) to {labels_path.name} that weren't in it yet:\n  "
                         + "\n  ".join(new_photos) + "\nFill in their 'truth', then run this again.")
    if not rows:
        raise SystemExit(f"{labels_path.name} has no photos, and there are no photos in {folder}.")
    missing = [row["photo"] for row in rows if not (folder / row["photo"].strip()).exists()]
    if missing:
        raise SystemExit("These photos in labels.csv aren't in the folder: " + ", ".join(missing))
    unlabeled = [row["photo"] for row in rows if not (row.get("truth") or "").strip()]
    if unlabeled:
        print(f"Note: {len(unlabeled)} photo(s) have no 'truth' yet; you can still judge them by eye in the review page.")
    return rows


# Runs inside an extracted copy of an older iteration, so its gemini.py is the one imported.
BASELINE_RUNNER = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
from gemini import build_request_body, call_gemini
out = []
for payload in json.load(sys.stdin):
    started = time.perf_counter()
    try:
        text = call_gemini(build_request_body(payload))
        out.append({"text": text, "seconds": time.perf_counter() - started})
    except Exception as error:
        out.append({"error": getattr(error, "message", str(error))})
    print(".", end="", file=sys.stderr, flush=True)
json.dump(out, sys.stdout)
"""


def extract_branch(branch, destination):
    """Copy a branch's files (not its history) into destination, using git."""
    repo = Path(__file__).resolve().parent
    for ref in (branch, f"origin/{branch}"):
        if subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=repo, capture_output=True).returncode == 0:
            break
    else:
        subprocess.run(["git", "fetch", "origin", branch], cwd=repo, capture_output=True)
        ref = f"origin/{branch}"
        if subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=repo, capture_output=True).returncode != 0:
            raise SystemExit(f"Can't find the {branch} branch. Run: git fetch origin {branch}")
    archive = subprocess.run(["git", "archive", ref], cwd=repo, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        try:
            tar.extractall(destination, filter="data")
        except TypeError:  # Python older than 3.12 without the filter backport
            tar.extractall(destination)
    return ref


def run_baseline(branch, payloads):
    """Ask an older iteration (no challenger) the same questions. Returns one dict per payload."""
    with tempfile.TemporaryDirectory() as code, tempfile.TemporaryDirectory() as scripts:
        ref = extract_branch(branch, code)
        runner = Path(scripts) / "run_baseline.py"
        runner.write_text(BASELINE_RUNNER)
        print(f"Asking {ref} (Iteration 1) the same questions", end=" ", flush=True)
        done = subprocess.run([sys.executable, str(runner), code], input=json.dumps(payloads), text=True,
                              capture_output=True, env=os.environ.copy())
        print()
        if done.returncode != 0:
            print("Iteration 1 couldn't run:\n" + done.stderr[-1500:])
            return [{"error": "Iteration 1 couldn't run"} for _ in payloads]
        return json.loads(done.stdout)


def timed(function, *args, **kwargs):
    started = time.perf_counter()
    result = function(*args, **kwargs)
    return result, time.perf_counter() - started


def run_photo(row, folder, live_runs):
    jpeg = to_jpeg(folder / row["photo"].strip())
    image = {"mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}
    question = (row.get("question") or "").strip() or "What's in front of me?"
    payload = {"settings": SETTINGS, "messages": [{"role": "user", "text": question, "images": [image]}]}
    result = {"photo": row["photo"].strip(), "question": question, "truth": (row.get("truth") or "").strip(),
              "image": image["data"], "payload": payload}
    try:
        raw, result["draft_seconds"] = timed(call_gemini, build_request_body(payload))
        draft, _ = split_setting(raw, SETTINGS)
        final, check_seconds = timed(verify_answer, payload, draft)
        result["final_raw"], result["verification"] = final
        result["check_seconds"] = check_seconds
        result["draft"] = split_direction(draft)[0]
        result["final"] = split_direction(result["final_raw"])[0]
    except APIError as error:
        result.update(error=error.message, draft="", final="", verification="error")
        return result

    # Live mode: the same photo as a camera frame, timed with and without the check.
    live_payload = {"settings": SETTINGS, "frame": image, "goal": question, "recent": []}
    first, second = [], []
    for _ in range(live_runs):
        try:
            reply, seconds = timed(call_gemini, build_live_body(live_payload))
            first.append(seconds)
            parsed = parse_live_reply(reply)
            if parsed["kind"] != "hazard":
                _, seconds = timed(verify_live_reply, live_payload, parsed)
                second.append(seconds)
        except APIError:
            continue
    result["live_seconds"] = first
    result["live_check_seconds"] = second
    return result


def debug_check(row, folder):
    """Send one photo's review request to the second model with full error details."""
    from verify import build_review_body
    jpeg = to_jpeg(folder / row["photo"].strip())
    image = {"mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}
    payload = {"settings": SETTINGS, "messages": [{"role": "user", "text": row.get("question") or "What's in front of me?",
                                                   "images": [image]}]}
    body = build_review_body(payload, "There is a door ahead on your left.\nDIRECTION: none")
    print(f"Photo {row['photo']}: {len(jpeg) // 1024} KB JPEG. Sending a review request to {verifier_model()} ...")
    try:
        print("Reply:", call_gemini(body, diagnostic=True, model=verifier_model(), timeout=60))
    except APIError as error:
        print("Error:", error.message)
    print("\nSame request without the photo:")
    for message in body["messages"]:
        if isinstance(message["content"], list):
            message["content"] = [part for part in message["content"] if part.get("type") != "image_url"]
    try:
        print("Reply:", call_gemini(body, diagnostic=True, model=verifier_model(), timeout=60))
    except APIError as error:
        print("Error:", error.message)


def load_previous(out_folder):
    """Results from an earlier run into the same folder, keyed by (photo, question).

    Only finished photos count: an error, or a check that was unavailable, means the
    photo is asked again.
    """
    path = out_folder / "results.csv"
    if not path.exists():
        return {}
    number = lambda value: float(value) if value not in (None, "") else None
    numbers = lambda value: [float(v) for v in (value or "").split(";") if v]
    previous = {}
    with open(path, newline="") as file:
        for row in csv.DictReader(file):
            done = (not row.get("error") and row.get("iteration 4 final (with check)")
                    and row.get("check result") not in ("unavailable", "error", ""))
            if not done:
                continue
            previous[(row["photo"], row["question"])] = {
                "draft": row["iteration 4 draft (no check)"], "final": row["iteration 4 final (with check)"],
                "verification": row["check result"], "draft_seconds": number(row.get("draft seconds")),
                "check_seconds": number(row.get("check seconds")),
                "iteration1": row.get("iteration 1") or "", "iteration1_seconds": number(row.get("iteration 1 seconds")),
                "live_seconds": numbers(row.get("live seconds")), "live_check_seconds": numbers(row.get("live check seconds")),
            }
    return previous


def summarize_times(results):
    def stats(values):
        values = [v for v in values if v is not None]
        if not values:
            return None
        return {"median": round(statistics.median(values), 1), "max": round(max(values), 1), "n": len(values)}
    ok = [r for r in results if not r.get("error")]
    return {
        "iteration1_chat": stats([r.get("iteration1_seconds") for r in results]),
        "chat_without_check": stats([r.get("draft_seconds") for r in ok]),
        "chat_check_adds": stats([r.get("check_seconds") for r in ok]),
        "chat_with_check": stats([r["draft_seconds"] + r["check_seconds"] for r in ok
                                  if r.get("draft_seconds") is not None and r.get("check_seconds") is not None]),
        "live_without_check": stats([s for r in ok for s in r.get("live_seconds", [])]),
        "live_check_adds": stats([s for r in ok for s in r.get("live_check_seconds", [])]),
    }


def write_results(results, out_folder):
    out_folder.mkdir(exist_ok=True)
    with open(out_folder / "results.csv", "w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["photo", "question", "truth", "iteration 1", "iteration 4 draft (no check)",
                         "iteration 4 final (with check)", "check result", "draft seconds", "check seconds", "error",
                         "iteration 1 seconds", "live seconds", "live check seconds"])
        seconds = lambda values: ";".join(f"{v:.2f}" for v in values or [])
        for r in results:
            writer.writerow([r["photo"], r["question"], r["truth"], r.get("iteration1", ""), r.get("draft", ""), r.get("final", ""),
                             r.get("verification", ""), round(r.get("draft_seconds") or 0, 2),
                             round(r.get("check_seconds") or 0, 2), r.get("error") or "",
                             round(r["iteration1_seconds"], 2) if r.get("iteration1_seconds") else "",
                             seconds(r.get("live_seconds")), seconds(r.get("live_check_seconds"))])
    times = summarize_times(results)
    (out_folder / "timing.json").write_text(json.dumps(times, indent=2))
    page = REVIEW_PAGE.replace("__DATA__", json.dumps({
        "results": [{k: r.get(k) for k in ("photo", "question", "truth", "iteration1", "iteration1_error", "draft", "final",
                                           "verification", "error", "image")}
                    for r in results],
        "times": times,
        "checker": verifier_model(),
        "model": os.environ.get("SANDBOX_MODEL", ""),
    }).replace("</", "<\\/"))
    (out_folder / "review.html").write_text(page)
    # The blind side-by-side comparison of Iteration 1 and Iteration 4's final answers.
    compared = [r for r in results if not r.get("error") and r.get("iteration1") and r.get("final")]
    if compared:
        page = COMPARE_PAGE.replace("__DATA__", json.dumps({
            "results": [{k: r.get(k) for k in ("photo", "question", "truth", "iteration1", "final", "verification", "image")}
                        for r in compared],
            "times": times,
        }).replace("</", "<\\/"))
        (out_folder / "compare.html").write_text(page)
    return times


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="folder of test photos")
    parser.add_argument("--live-runs", type=int, default=1, help="Live mode timing runs per photo (default 1; 0 to skip)")
    parser.add_argument("--baseline", default="reflective-design", help="branch to compare against (default: Iteration 1)")
    parser.add_argument("--no-iteration-1", action="store_true", help="skip the Iteration 1 comparison")
    parser.add_argument("--leading", action="store_true",
                        help="ask each photo a leading question (one that assumes a sign or room is there) "
                             "instead of its labels.csv question; results go to results-leading/")
    parser.add_argument("--question", help="ask every photo this question instead (results go to their own folder)")
    parser.add_argument("--fresh", action="store_true", help="redo every photo instead of reusing finished ones")
    parser.add_argument("--debug-check", action="store_true",
                        help="send the first photo to the second model and print its full error, then stop")
    args = parser.parse_args(argv)
    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        raise SystemExit(f"{folder} isn't a folder.")
    labels_path = folder / "labels.csv"
    if not labels_path.exists():
        write_label_template(folder, labels_path)
        return
    if not os.environ.get("AI_SANDBOX_KEY", "").strip():
        raise SystemExit("Add AI_SANDBOX_KEY to .env first (the same key the server uses).")
    if not verifier_model():
        raise SystemExit("Set VERIFIER_MODEL in .env to a second model, different from SANDBOX_MODEL, so there's a check to measure.")
    rows = read_labels(folder, labels_path)
    if args.question:
        for row in rows:
            row["question"] = args.question.strip()
    elif args.leading:
        for number, row in enumerate(rows):
            row["question"] = LEADING_QUESTIONS[number % len(LEADING_QUESTIONS)]
    if args.debug_check:
        debug_check(rows[0], folder)
        return
    if args.question:
        slug = "-".join("".join(c if c.isalnum() else " " for c in args.question.lower()).split())[:40]
        out_folder = folder / f"results-{slug or 'question'}"
    else:
        out_folder = folder / ("results-leading" if args.leading else "results")
    # Photos that finished in an earlier run into this folder aren't asked again, so a run
    # cut short (Wi-Fi drop, key limit) can be picked up by running the same command.
    previous = {} if args.fresh else load_previous(out_folder)
    if previous:
        print(f"Reusing {len(previous)} finished photo(s) from the last run (add --fresh to redo everything).")
    results = []
    for number, row in enumerate(rows, 1):
        key = (row["photo"].strip(), (row.get("question") or "").strip() or "What's in front of me?")
        print(f"[{number}/{len(rows)}] {row['photo']} ...", end=" ", flush=True)
        if key in previous:
            jpeg = to_jpeg(folder / key[0])
            image = {"mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}
            result = {"photo": key[0], "question": key[1], "truth": (row.get("truth") or "").strip(),
                      "image": image["data"], **previous[key],
                      "payload": {"settings": SETTINGS, "messages": [{"role": "user", "text": key[1], "images": [image]}]}}
            print("already done", flush=True)
        else:
            result = run_photo(row, folder, args.live_runs)
            print(result.get("error") or result["verification"], flush=True)
        results.append(result)
        if number % 5 == 0:
            write_results(results, out_folder)  # saved as it goes, so stopping early loses little
    if not args.no_iteration_1:
        todo = [r for r in results if not r.get("error") and not r.get("iteration1")]
        if todo:
            for result, answer in zip(todo, run_baseline(args.baseline, [r["payload"] for r in todo])):
                result["iteration1"] = (answer.get("text") or "").strip()
                result["iteration1_error"] = answer.get("error")
                result["iteration1_seconds"] = answer.get("seconds")
    i1_failed = [r for r in results if r.get("iteration1_error")]
    if i1_failed:
        print(f"\nIteration 1 failed for {len(i1_failed)} photo(s): {i1_failed[0]['iteration1_error']}\n"
              "Run the same command again later to fill those in.")
    failed = [r for r in results if r.get("error")]
    if failed:
        print(f"\n{len(failed)} of {len(results)} photos failed. First error: {failed[0]['error']}")
        if len(failed) == len(results):
            print("Nothing to review until this is fixed. Check AI_SANDBOX_KEY, SANDBOX_MODEL, and VERIFIER_MODEL in .env.")
    times = write_results(results, out_folder)
    print("\nTiming (median seconds):")
    for name, value in times.items():
        if value:
            print(f"  {name.replace('_', ' ')}: {value['median']} (max {value['max']}, n={value['n']})")
    print(f"\nNow open {out_folder / 'review.html'} and mark each answer.")
    if (out_folder / "compare.html").exists():
        print(f"To compare Iteration 1 with Iteration 4 blind, open {out_folder / 'compare.html'}")


REVIEW_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Wayfinder evaluation</title>
<style>
  body { font: 17px/1.5 system-ui, sans-serif; margin: 0 auto; max-width: 62rem; padding: 1rem 1.25rem 4rem; color: #000; background: #fff; }
  h1 { font-size: 1.5rem; margin: 0.5rem 0; }
  .item { display: grid; grid-template-columns: 220px 1fr; gap: 1rem; padding: 1.25rem 0; border-top: 2px solid #000; }
  .item img { width: 220px; border: 1px solid #000; }
  .q { font-weight: 700; } .truth { background: #fff5c2; padding: 0.25rem 0.5rem; }
  .answers { display: grid; grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); gap: 1rem; margin-top: 0.5rem; }
  .answer { border: 1px solid #000; padding: 0.5rem 0.75rem; }
  .answer h3 { margin: 0 0 0.25rem; font-size: 0.95rem; }
  .answer p { margin: 0 0 0.5rem; white-space: pre-wrap; }
  .same { color: #555; font-style: italic; }
  fieldset { border: 0; padding: 0; margin: 0; } legend { font-size: 0.9rem; font-weight: 700; }
  label { display: inline-block; margin-right: 0.75rem; }
  #summary { position: sticky; top: 0; background: #fff; border-bottom: 4px solid #ffd100; padding: 0.75rem 0; z-index: 1; }
  table { border-collapse: collapse; } td, th { border: 1px solid #000; padding: 0.25rem 0.6rem; text-align: left; }
  .error { color: #a8001c; font-weight: 700; }
  button { font: inherit; padding: 0.4rem 0.8rem; }
  @media (max-width: 700px) { .item { grid-template-columns: 1fr; } .answers { grid-template-columns: 1fr; } }
</style></head><body>
<h1>Wayfinder evaluation</h1>
<p>For each photo, mark whether each answer is accurate. <strong>Invented</strong> means it states something that isn't
in the photo, or gets a direction wrong. Marks are saved in this browser as you go.</p>
<div id="summary"></div>
<div id="items"></div>
<script>
const DATA = __DATA__;
const KEY = "wayfinder-eval-" + Array.from(DATA.results.map((r) => r.photo + "?" + r.question).join("|"))
  .reduce((hash, c) => (hash * 31 + c.charCodeAt(0)) >>> 0, 7);
let marks = {};
try { marks = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch {}
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(marks)); } catch {} };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const t = DATA.times || {};
const sec = (x) => (x ? `${x.median} s (max ${x.max})` : "not measured");

function summary() {
  const done = DATA.results.filter((r, i) => !r.error && marks[i]?.draft && marks[i]?.final);
  const count = (f) => done.filter((r) => f(marks[DATA.results.indexOf(r)])).length;
  const draftWrong = count((m) => m.draft === "invented");
  const hasI1 = DATA.results.some((r) => r.iteration1);
  const i1Done = DATA.results.filter((r, i) => r.iteration1 && marks[i]?.i1).length;
  const i1Wrong = DATA.results.filter((r, i) => r.iteration1 && marks[i]?.i1 === "invented").length;
  const caught = count((m) => m.draft === "invented" && m.final === "ok");
  const missed = count((m) => m.draft === "invented" && m.final === "invented");
  const broke = count((m) => m.draft === "ok" && m.final === "invented");
  const finalWrong = count((m) => m.final === "invented");
  const pct = (a, b) => (b ? Math.round((100 * a) / b) + "%" : "–");
  const changed = DATA.results.filter((r) => r.verification === "revised").length;
  document.querySelector("#summary").innerHTML = `
    <table>
      <tr><th>Photos marked</th><td>${done.length} of ${DATA.results.filter((r) => !r.error).length}</td></tr>
      ${hasI1 ? `<tr><th>Iteration 1: answers with an invented fact</th><td>${i1Wrong} of ${i1Done} (${pct(i1Wrong, i1Done)})</td></tr>` : ""}
      <tr><th>Iteration 4: answers with an invented fact, before the check</th><td>${draftWrong} of ${done.length} (${pct(draftWrong, done.length)})</td></tr>
      <tr><th>Iteration 4: answers with an invented fact, after the check</th><td>${finalWrong} of ${done.length} (${pct(finalWrong, done.length)})</td></tr>
      <tr><th>Invented facts the challenger caught</th><td>${caught} of ${draftWrong} (${pct(caught, draftWrong)})</td></tr>
      <tr><th>Invented facts it missed</th><td>${missed}</td></tr>
      <tr><th>Correct answers it made wrong</th><td>${broke}</td></tr>
      <tr><th>Answers the challenger changed</th><td>${changed} of ${DATA.results.length}</td></tr>
      ${hasI1 ? `<tr><th>Iteration 1 reply time</th><td>${sec(t.iteration1_chat)}</td></tr>` : ""}
      <tr><th>Iteration 4 reply time, without / with the check</th><td>${sec(t.chat_without_check)} / ${sec(t.chat_with_check)}</td></tr>
      <tr><th>Live mode: model / check adds</th><td>${sec(t.live_without_check)} / ${sec(t.live_check_adds)}</td></tr>
    </table>
    <p>Models: ${esc(DATA.model || "SANDBOX_MODEL")} answers, ${esc(DATA.checker)} checks.
      <button type="button" id="copy">Copy summary</button></p>`;
  document.querySelector("#copy").onclick = () => navigator.clipboard.writeText(
    document.querySelector("#summary table").innerText);
}

function radios(i, which) {
  return ["ok", "invented"].map((v) => `<label><input type="radio" name="${which}-${i}" value="${v}"
    ${marks[i]?.[which] === v ? "checked" : ""}> ${v === "ok" ? "Accurate" : "Invented"}</label>`).join("");
}

document.querySelector("#items").innerHTML = DATA.results.map((r, i) => `
  <section class="item">
    <img src="data:image/jpeg;base64,${r.image}" alt="Test photo ${esc(r.photo)}">
    <div>
      <p class="q">${esc(r.photo)}: “${esc(r.question)}”</p>
      ${r.truth ? `<p class="truth">Really there: ${esc(r.truth)}</p>` : ""}
      ${r.error ? `<p class="error">Error: ${esc(r.error)}</p>` : `
      <div class="answers">
        ${r.iteration1 || r.iteration1_error ? `<div class="answer"><h3>Iteration 1</h3>
          ${r.iteration1_error ? `<p class="error">${esc(r.iteration1_error)}</p>` : `<p>${esc(r.iteration1)}</p>
          <fieldset><legend>This answer is</legend>${radios(i, "i1")}</fieldset>`}</div>` : ""}
        <div class="answer"><h3>Iteration 4, before the check</h3><p>${esc(r.draft)}</p>
          <fieldset><legend>This answer is</legend>${radios(i, "draft")}</fieldset></div>
        <div class="answer"><h3>Iteration 4, after the check (${esc(r.verification)})</h3>
          ${r.final === r.draft ? `<p class="same">Same as the first answer.</p>` : `<p>${esc(r.final)}</p>`}
          <fieldset><legend>This answer is</legend>${radios(i, "final")}</fieldset></div>
      </div>`}
    </div>
  </section>`).join("");

document.querySelector("#items").addEventListener("change", (event) => {
  const [which, i] = event.target.name.split("-");  // which: i1, draft, or final
  marks[i] = { ...marks[i], [which]: event.target.value };
  // When the challenger approved without changes, the two answers are identical: mark both.
  const r = DATA.results[i];
  if (which === "draft" && r.final === r.draft) {
    marks[i].final = event.target.value;
    document.querySelector(`input[name="final-${i}"][value="${event.target.value}"]`).checked = true;
  }
  save();
  summary();
});
summary();
</script></body></html>
"""

COMPARE_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Iteration 1 vs Iteration 4</title>
<style>
  body { font: 17px/1.5 system-ui, sans-serif; margin: 0 auto; max-width: 64rem; padding: 1rem 1.25rem 4rem; color: #000; background: #fff; }
  h1 { font-size: 1.5rem; margin: 0.5rem 0; }
  .item { display: grid; grid-template-columns: 220px 1fr; gap: 1rem; padding: 1.25rem 0; border-top: 2px solid #000; }
  .item img { width: 220px; border: 1px solid #000; }
  .q { font-weight: 700; margin: 0; } .truth { background: #fff5c2; padding: 0.25rem 0.5rem; }
  .answers { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; margin-top: 0.5rem; }
  .answer { border: 1px solid #000; padding: 0.5rem 0.75rem; }
  .answer h3 { margin: 0 0 0.25rem; font-size: 1rem; }
  .answer p { margin: 0 0 0.5rem; white-space: pre-wrap; }
  .answer label, .pick label { display: block; }
  .pick { margin-top: 0.75rem; } .pick legend { font-weight: 700; }
  .pick label { display: inline-block; margin-right: 1rem; }
  fieldset { border: 0; padding: 0; margin: 0; }
  #summary { position: sticky; top: 0; background: #fff; border-bottom: 4px solid #ffd100; padding: 0.75rem 0; z-index: 1; }
  table { border-collapse: collapse; } td, th { border: 1px solid #000; padding: 0.25rem 0.6rem; text-align: left; }
  .who { font-weight: 400; color: #444; }
  button { font: inherit; padding: 0.4rem 0.8rem; }
  @media (max-width: 700px) { .item, .answers { grid-template-columns: 1fr; } }
</style></head><body>
<h1>Iteration 1 vs Iteration 4</h1>
<p>Each photo has two answers, A and B, in a random order, so you judge them without knowing which iteration wrote
which. For each answer, tick what applies, then pick the one that's more useful to a blind user. The names are
revealed in the summary once you're done.</p>
<div id="summary"></div>
<div id="items"></div>
<script>
const DATA = __DATA__;
const KEY = "wayfinder-compare-" + Array.from(DATA.results.map((r) => r.photo + "?" + r.question).join("|"))
  .reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);
let marks = {};
try { marks = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch {}
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(marks)); } catch {} };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// A fixed, random-looking order per photo: true means A is Iteration 4.
const aIsI4 = DATA.results.map((r) => Array.from(r.photo).reduce((h, c) => (h * 33 + c.charCodeAt(0)) >>> 0, 5381) % 2 === 0);
let revealed = false;

const CHECKS = [["invented", "States something that isn't there"], ["missed", "Misses something important"],
                ["clear", "Clear and easy to act on"]];

function answerBox(i, side) {
  const r = DATA.results[i];
  const isI4 = (side === "A") === aIsI4[i];
  const text = isI4 ? r.final : r.iteration1;
  const who = revealed ? ` <span class="who">(${isI4 ? "Iteration 4" : "Iteration 1"})</span>` : "";
  const boxes = CHECKS.map(([key, label]) => `<label><input type="checkbox" data-i="${i}" data-side="${side}" data-key="${key}"
    ${marks[i]?.[side]?.[key] ? "checked" : ""}> ${label}</label>`).join("");
  return `<div class="answer"><h3>Answer ${side}${who}</h3><p>${esc(text)}</p><fieldset>${boxes}</fieldset></div>`;
}

function render() {
  document.querySelector("#items").innerHTML = DATA.results.map((r, i) => `
    <section class="item">
      <img src="data:image/jpeg;base64,${r.image}" alt="Test photo ${esc(r.photo)}">
      <div>
        <p class="q">${esc(r.photo)}: “${esc(r.question)}”</p>
        ${r.truth ? `<p class="truth">Really there: ${esc(r.truth)}</p>` : ""}
        <div class="answers">${answerBox(i, "A")}${answerBox(i, "B")}</div>
        <fieldset class="pick"><legend>More useful to a blind user</legend>
          ${["A", "same", "B"].map((v) => `<label><input type="radio" name="pick-${i}" value="${v}"
            ${marks[i]?.pick === v ? "checked" : ""}> ${v === "same" ? "About the same" : "Answer " + v}</label>`).join("")}
        </fieldset>
      </div>
    </section>`).join("");
}

function summary() {
  const n = DATA.results.length;
  const picked = DATA.results.map((r, i) => i).filter((i) => marks[i]?.pick);
  let i4 = 0, i1 = 0, same = 0;
  const tally = { 1: { invented: 0, missed: 0, clear: 0 }, 4: { invented: 0, missed: 0, clear: 0 } };
  for (const i of picked) {
    const pick = marks[i].pick;
    if (pick === "same") same++;
    else if ((pick === "A") === aIsI4[i]) i4++;
    else i1++;
    for (const side of ["A", "B"]) {
      const it = (side === "A") === aIsI4[i] ? 4 : 1;
      for (const [key] of CHECKS) if (marks[i]?.[side]?.[key]) tally[it][key]++;
    }
  }
  const pct = (a, b) => (b ? Math.round((100 * a) / b) + "%" : "–");
  const t = DATA.times || {};
  const sec = (x) => (x ? `${x.median} s` : "–");
  const row = (label, key) => `<tr><th>${label}</th><td>${tally[1][key]} of ${picked.length}</td><td>${tally[4][key]} of ${picked.length}</td></tr>`;
  document.querySelector("#summary").innerHTML = `
    <p>Judged ${picked.length} of ${n} photos.
      <button type="button" id="reveal">${revealed ? "Hide" : "Reveal"} which answer is which</button>
      <button type="button" id="copy">Copy summary</button></p>
    <table>
      <tr><th></th><th>Iteration 1</th><th>Iteration 4</th></tr>
      <tr><th>Judged more useful</th><td>${i1} (${pct(i1, picked.length)})</td><td>${i4} (${pct(i4, picked.length)})</td></tr>
      ${row("States something that isn't there", "invented")}
      ${row("Misses something important", "missed")}
      ${row("Clear and easy to act on", "clear")}
      <tr><th>Median reply time</th><td>${sec(t.iteration1_chat)}</td><td>${sec(t.chat_with_check)}</td></tr>
    </table>
    <p>About the same: ${same}. Iteration 4's time includes the second AI's check.</p>`;
  document.querySelector("#reveal").onclick = () => { revealed = !revealed; render(); summary(); };
  document.querySelector("#copy").onclick = () => navigator.clipboard.writeText(document.querySelector("#summary table").innerText);
}

document.querySelector("#items").addEventListener("change", (event) => {
  const el = event.target;
  if (el.name?.startsWith("pick-")) {
    const i = el.name.slice(5);
    marks[i] = { ...marks[i], pick: el.value };
  } else if (el.dataset.key) {
    const { i, side, key } = el.dataset;
    marks[i] = { ...marks[i], [side]: { ...marks[i]?.[side], [key]: el.checked } };
  }
  save();
  summary();
});
render();
summary();
</script></body></html>
"""

if __name__ == "__main__":
    main()
