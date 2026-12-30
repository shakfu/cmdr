#!/usr/bin/env python3
"""Measure how well a model writes cmdr from its documentation.

For each task the model gets README.md's language sections and the modules'
help, or with --docs help only the help, and replies with a script. A script that fails gets cmdr's JSON error back,
for up to --tries attempts. The model runs nothing: this program runs the
script, in a sandbox without network that can write only its own directory.

    trial.py --agent reference                 # No model: the reference scripts.
    trial.py --agent claude --model MODEL      # Paid calls.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tasks import TASKS

ROOT = Path(__file__).resolve().parents[2]
MODULES = "csv fs glob hashlib json num re str time".split()
SECONDS = 10  # Per pipeline; a script's whole run gets three times this.


def cmdr(binary, *args, **kwargs):
    return subprocess.run([str(binary), *args], capture_output=True, text=True, timeout=60, **kwargs)


def documentation(binary, docs):
    readme = (ROOT / "README.md").read_text()
    language = readme[readme.index("## The language"):readme.index("## Using cmdr")]
    parts = [language if docs == "readme" else "", "## Commands\n", cmdr(binary, "-c", "help").stdout]
    for module in MODULES:
        found = [l for l in cmdr(binary, "-c", f"import {module}\nhelp").stdout.splitlines()
                 if l.startswith(module + ".")]
        parts.append(f"\n### After `import {module}`\n\n" + "\n".join(re.sub(" {2,}", "  ", l) for l in found) + "\n")
    return "".join(parts)


INTRO = """You write scripts in cmdr, a small command language. Its documentation follows.
Reply with one cmdr script in a ``` block and nothing else. It runs as `cmdr FILE`,
in the directory that holds the task's files. Do not call another language
through sh or run, unless the task names a program to run.

"""


def ask_claude(system, prompt, options):
    """Return the reply and its cost in dollars. No tools, settings, or MCP servers."""
    with tempfile.TemporaryDirectory() as empty:
        path = Path(empty) / "system.md"
        path.write_text(system)
        command = ["claude", "-p", "--output-format", "json", "--tools", "", "--safe-mode", "--strict-mcp-config",
                   "--no-session-persistence", "--system-prompt-file", str(path),
                   "--max-budget-usd", str(options.call_budget)]
        if options.model:
            command += ["--model", options.model]
        result = subprocess.run(command, input=prompt, capture_output=True, text=True, timeout=600, cwd=empty)
    try:
        reply = json.loads(result.stdout)
        options.spent += reply.get("total_cost_usd", 0)
    except ValueError:
        raise RuntimeError(f"claude: {result.stderr.strip() or result.stdout.strip()}"[:500]) from None
    if reply.get("is_error") or "result" not in reply:
        raise RuntimeError(f"claude: {reply.get('result') or reply.get('subtype')}"[:500])
    return reply["result"], reply.get("total_cost_usd", 0)


def script_of(reply):
    blocks = re.findall(r"^```[^\n]*\n(.*?)^```", reply, re.S | re.M)
    return blocks[-1] if blocks else reply


def sandboxed(directory):
    """A prefix that denies network, and writes outside directory."""
    if not shutil.which("sandbox-exec"):
        sys.exit("trial.py: needs macOS's sandbox-exec, since it runs scripts a model wrote")
    policy = ("(version 1)(allow default)(deny network*)(deny file-write*)"
              '(allow file-write* (subpath (param "DIR")) (literal "/dev/null"))')
    return ["sandbox-exec", "-D", f"DIR={os.path.realpath(directory)}", "-p", policy]


def run(binary, script, files, beside=False):
    """Run script in a directory of files, and from there if beside; return its
    status, stdout, stderr, and the files it left."""
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as elsewhere:
        for name, text in files.items():
            path = Path(directory) / name
            if name.endswith("/"):
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        source = Path(directory if beside else elsewhere) / "script.cmdr"
        source.write_text(script)
        command = [*sandboxed(directory), str(binary), "--errors", "json", "--limit-time", str(SECONDS), str(source)]
        env = {"PATH": "/usr/bin:/bin", "HOME": directory, "TMPDIR": directory}
        try:
            r = subprocess.run(command, cwd=directory, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, errors="replace", timeout=3 * SECONDS)
        except subprocess.TimeoutExpired:
            return 1, "", "the script ran too long", {}
        left = {str(p.relative_to(directory)): p.read_text(errors="replace")
                for p in Path(directory).rglob("*") if p.is_file()}
        left.update({f"{p.relative_to(directory)}/": "" for p in Path(directory).rglob("*") if p.is_dir()})
        return r.returncode, r.stdout, r.stderr.replace(str(source), "script.cmdr"), left


def same(name, got, want):
    if got is None:
        return False
    if name.endswith(".json"):
        try:
            return json.loads(got) == json.loads(want)
        except ValueError:
            return False
    return got.rstrip("\n") == want.rstrip("\n")


def correct(task, files, outcome):
    want = task.want(files)
    stdout, written, status = want if isinstance(want, tuple) else (want, {}, 0)
    code, out, _, left = outcome
    return (bool(code) == bool(status)
            and (stdout is None or out.rstrip("\n") == stdout.rstrip("\n"))
            and all((left.get(n) is None) if text is None else same(n, left.get(n), text)
                    for n, text in written.items()))


def attempt(task, binary, options, system):
    """Return the task's record: each script, its error, and how it ended."""
    shown = "\n".join(f"{name}: an empty directory\n" if name.endswith("/") else f"{name}:\n```\n{text}```\n" for name, text in task.data[0].items())
    prompt = f"{task.prompt}\n\nExample files; the script must also work on others like them.\n\n{shown}"
    record = {"task": task.name, "outcome": "failed", "cost": 0, "attempts": []}
    for _ in range(options.tries):
        if options.agent == "reference":
            script = task.solution
        else:
            if options.spent >= options.budget:
                return {**record, "outcome": "no reply", "error": "the budget is spent"}
            try:
                reply, cost = ask_claude(system, prompt, options)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                return {**record, "outcome": "no reply", "error": str(e)}
            record["cost"] += cost
            script = script_of(reply)
        outcomes = [run(binary, script, files) for files in task.data]
        right = [correct(task, f, o) for f, o in zip(task.data, outcomes)]
        errors = [json.loads(l) for l in outcomes[0][2].splitlines() if l.startswith('{"kind"')]
        record["attempts"].append({"script": script, "right": right, "errors": errors, "stdout": outcomes[0][1],
                                   "stderr": [o[2] for o in outcomes]})
        if all(right):
            record["outcome"] = "right"
            break
        if not outcomes[0][0]:
            # It ran on the example, so its author has no error to act on.
            record["outcome"] = "silently wrong" if not (right[0] and outcomes[1][0]) else "fails on other data"
            break
        prompt += f"\nYour script:\n```\n{script}```\nIt failed:\n{outcomes[0][2]}\nReply with the whole corrected script.\n"
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--agent", choices=["reference", "claude"], required=True)
    parser.add_argument("--model")
    parser.add_argument("--tasks", help="comma-separated names; default all")
    parser.add_argument("--set", choices=["first", "second", "third", "all"], default="all")
    parser.add_argument("--tries", type=int, default=4)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--call-budget", type=float, default=0.5, help="dollars; the most one call may cost")
    parser.add_argument("--budget", type=float, default=3, help="dollars; no call starts once this is spent")
    parser.add_argument("--docs", choices=["readme", "help"], default="readme")
    parser.add_argument("--repeat", type=int, default=1, help="runs of each task")
    parser.add_argument("--cmdr", type=Path, default=ROOT / "build-all" / "cmdr")
    parser.add_argument("--out", type=Path, help="write the records here, as JSON")
    options = parser.parse_args()
    names = options.tasks.split(",") if options.tasks else [t.name for t in TASKS if options.set in (t.set, "all")]
    if unknown := set(names) - {t.name for t in TASKS}:
        parser.error(f"unknown tasks: {', '.join(sorted(unknown))}")
    chosen = [t for t in TASKS if t.name in names for _ in range(options.repeat)]
    system = INTRO + documentation(options.cmdr, options.docs)
    options.spent = 0
    with ThreadPoolExecutor(options.jobs) as pool:
        records = list(pool.map(lambda t: attempt(t, options.cmdr, options, system), chosen))
    if options.out:
        options.out.write_text(json.dumps(records, indent=1))
    for r in records:
        kinds = " ".join(e["kind"] for a in r["attempts"] for e in a["errors"])
        print(f"{r['task']:14} {r['outcome']:20} {len(r['attempts'])}  {kinds or r.get('error', '')}")
    tally = lambda name: sum(r["outcome"] == name for r in records)
    first = sum(r["outcome"] == "right" and len(r["attempts"]) == 1 for r in records)
    print(f"\n{len(records)} runs: {first} right first time, {tally('right')} right in the end, "
          f"{tally('silently wrong')} silently wrong, {tally('fails on other data')} fail on other data, "
          f"{tally('failed')} failed, {tally('no reply')} no reply; ${sum(r['cost'] for r in records):.2f}")
    return 0 if options.agent != "reference" or first == len(records) else 1


if __name__ == "__main__":
    sys.exit(main())
