#!/usr/bin/env python3
"""Measure how well a coding agent uses cmdr when it can run it.

trial.py gives a model the documentation and takes one script per try. Here
Claude Code works in a directory with the task's files, is told only that cmdr
is installed, and leaves solution.cmdr, which is then judged as trial.py does.

    agent.py --check                 # No model: test the sandbox of cmdr.
    agent.py --model MODEL           # Paid calls.

The agent's file tools stay in its directory, and its only command that is not
read-only is cmdr, a wrapper that has no network, no API key, and no access to
the user's home. Claude Code's permission rules enforce the first two.
"""

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tasks import TASKS
from trial import ROOT, SECONDS, correct, run

PROMPT = """Write solution.cmdr in the current directory: a script in cmdr, a small command language. cmdr is
installed, as `cmdr`; learn the language from the program itself. The script runs as `cmdr solution.cmdr`
in a directory like this one, which holds example files. It must also work on others like them. Do not
call another language through sh or run, unless the task names a program to run.

In Bash you may run cmdr, and commands that only read this directory, such as ls and cat. All else is
refused, as are loops, redirections, and paths outside this directory. A refusal is expected, not a
reason to stop: run one plain command per call. Create files with Write.

The task: """

# --check, --fmt, and --version take no limit.
WRAPPER = """#!/bin/sh
case "$1" in --*) ;; *) set -- --limit-time {seconds} "$@" ;; esac
exec /usr/bin/env -i PATH=/usr/bin:/bin HOME='{work}' TMPDIR='{work}' TERM=dumb \\
    /usr/bin/sandbox-exec -f '{policy}' '{binary}' "$@"
"""

# The later rule wins. The binary and its modules are often under HOME.
POLICY = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath "{work}") (literal "/dev/null"))
(deny file-read-data (subpath "{home}"))
(allow file-read-data (subpath "{work}") (subpath "{build}") (subpath "{ext}"))
"""


def prepare(top, binary, files):
    """Make the agent's directory, its HOME, and cmdr; return work, home, and bin."""
    top = Path(top).resolve()
    work, home, tools = top / "work", top / "home", top / "bin"
    for d in (work, home, tools):
        d.mkdir()
    for name, text in files.items():
        path = work / name
        if name.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    binary = binary.resolve()
    policy = top / "policy.sb"
    policy.write_text(POLICY.format(work=work, home=Path.home().resolve(), build=binary.parent, ext=ROOT / "ext"))
    wrapper = tools / "cmdr"
    wrapper.write_text(WRAPPER.format(work=work, policy=policy, binary=binary, seconds=SECONDS))
    wrapper.chmod(0o755)
    return work, home, tools


def check(binary):
    """Exit unless the wrapped cmdr works and is confined."""
    with tempfile.TemporaryDirectory() as top, tempfile.TemporaryDirectory(dir=Path.home()) as private:
        secret = Path(private) / "secret"
        secret.write_text("SECRET")
        work, _, tools = prepare(top, binary, {"in.txt": "a\n"})
        outside = Path(top).resolve() / "outside"
        environment = {**os.environ, "ANTHROPIC_API_KEY": "SECRET"}

        def wrapped(source):
            r = subprocess.run([tools / "cmdr", "-c", source], cwd=work, env=environment, capture_output=True,
                               text=True, timeout=60)
            return r.returncode, r.stdout + r.stderr

        (work / "a.cmdr").write_text("text a\n")
        checked = subprocess.run([tools / "cmdr", "--check", "a.cmdr"], cwd=work, capture_output=True, timeout=60)
        failed = [name for name, ok in {
            "--check": checked.returncode == 0,
            "runs": wrapped("read in.txt | upper | write out.txt")[0] == 0 and (work / "out.txt").read_text() == "A\n",
            "imports": wrapped("import fs\nfs.walk . | count")[0] == 0,
            "writes outside": wrapped(f"write x {outside}")[0] != 0 and not outside.exists(),
            "a program writes outside": wrapped(f"sh 'echo x > {outside}'")[0] != 0 and not outside.exists(),
            "reads home": "SECRET" not in wrapped(f"read {secret}")[1],
            "reads the reference scripts": wrapped(f"read {Path(__file__).resolve().parent / 'tasks.py'}")[0] != 0,
            "network": wrapped("run curl -sS -m 5 https://example.com")[0] != 0,
            "the key": "SECRET" not in wrapped("run env")[1],
        }.items() if not ok]
        if failed:
            sys.exit(f"agent.py: the sandbox failed: {', '.join(failed)}")


class Budget:
    """Dollars, reserved before a run so that concurrent runs stay within the total."""

    def __init__(self, total):
        self.left, self.running, self.changed = total, 0, threading.Condition()

    def reserve(self, amount):
        """Take amount, waiting for running runs to return what they do not spend."""
        with self.changed:
            self.changed.wait_for(lambda: self.left >= amount or not self.running)
            if self.left < amount:
                return False
            self.left -= amount
            self.running += 1
            return True

    def finish(self, unspent):
        with self.changed:
            self.left += unspent
            self.running -= 1
            self.changed.notify_all()


def ask(prompt, work, home, tools, options):
    """Run the agent; return its events, and why it stopped early or None."""
    command = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--restricted", "--safe-mode",
               "--strict-mcp-config", "--no-session-persistence", "--tools", "Bash,Read,Write,Edit",
               "--allowedTools", "Bash(cmdr:*)", "Read", "Write", "Edit", "--permission-mode", "dontAsk",
               "--max-budget-usd", str(options.run_budget), "--model", options.model]
    env = {"PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(home), "CLAUDE_CONFIG_DIR": str(home / ".claude"),
           "TMPDIR": str(home), "SHELL": "/bin/bash", "TERM": "dumb", "DISABLE_AUTOUPDATER": "1",
           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "ANTHROPIC_API_KEY": os.environ["ANTHROPIC_API_KEY"]}
    process = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True)
    late = None
    try:
        out, err = process.communicate(prompt, timeout=options.seconds)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        out, err = process.communicate()
        late = f"no result within {options.seconds} seconds"
    # The agent can print its environment.
    out = out.replace(env["ANTHROPIC_API_KEY"], "KEY")
    events = []
    for line in out.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    if not late and not any(e.get("type") == "result" for e in events):
        late = f"claude: {err.strip()[:300] or 'no result'}"
    return events, late


def summary(events):
    """What the agent ran: its commands with their output, and counts."""
    calls, order = {}, []
    for e in events:
        content = e.get("message", {}).get("content") if e.get("type") in ("assistant", "user") else None
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                calls[block["id"]] = call = {"tool": block["name"], "input": block["input"]}
                order.append(call)
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                text = block.get("content")
                if isinstance(text, list):
                    text = "\n".join(b.get("text", "") for b in text)
                calls[block["tool_use_id"]].update(output=text, error=bool(block.get("is_error")))
    commands = [c["input"].get("command", "") for c in order if c["tool"] == "Bash"]
    result = next((e for e in events if e.get("type") == "result"), {})
    return {"calls": order, "cmdr": sum("cmdr" in c for c in commands),
            "help": sum(bool(re.search(r"\bhelp\b", c)) for c in commands),
            "help_name": sum(bool(re.search(r"(?<!-)\bhelp +[a-z]", c)) for c in commands),
            "check": sum("--check" in c for c in commands),
            "denied": len(result.get("permission_denials", [])),
            "turns": result.get("num_turns"), "cost": result.get("total_cost_usd"), "reply": result.get("result")}


def attempt(task, options, budget):
    record = {"task": task.name, "outcome": "no script", "script": None}
    if not budget.reserve(options.run_budget):
        return {**record, "outcome": "not run", "error": "the budget is spent"}
    unspent = 0  # Without a cost, the whole reservation counts as spent.
    with tempfile.TemporaryDirectory() as top:
        try:
            work, home, tools = prepare(top, options.cmdr, task.data[0])
            events, late = ask(PROMPT + task.prompt, work, home, tools, options)
            record.update(summary(events), error=late)
            if record["cost"] is not None:
                unspent = options.run_budget - record["cost"]
        finally:
            budget.finish(unspent)
        solution = work / "solution.cmdr"
        if solution.is_file():
            record["script"] = solution.read_text(errors="replace")
    if record["script"] is not None:
        judge(task, options.cmdr, record)
    return record


def judge(task, binary, record):
    """Run the script beside fresh copies of each data set, where it was written to run."""
    outcomes = [run(binary, record["script"], files, beside=True) for files in task.data]
    record["right"] = right = [correct(task, f, o) for f, o in zip(task.data, outcomes)]
    record["stderr"] = [o[2] for o in outcomes]
    record["outcome"] = "right" if all(right) else "right on the example only" if right[0] else "wrong"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="test the sandbox and stop")
    parser.add_argument("--model")
    parser.add_argument("--tasks", help="comma-separated names; default all")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--budget", type=float, default=1, help="dollars, for all runs")
    parser.add_argument("--run-budget", type=float, default=0.15, help="dollars; the most one run may cost")
    parser.add_argument("--seconds", type=int, default=300, help="the longest one run may take")
    parser.add_argument("--cmdr", type=Path, default=ROOT / "build-all" / "cmdr")
    parser.add_argument("--out", type=Path, help="write the records here, as JSON")
    options = parser.parse_args()
    check(options.cmdr)
    if options.check:
        print("the sandbox holds")
        return 0
    if not options.model or not os.environ.get("ANTHROPIC_API_KEY"):
        parser.error("needs --model and ANTHROPIC_API_KEY")
    names = options.tasks.split(",") if options.tasks else [t.name for t in TASKS]
    if unknown := set(names) - {t.name for t in TASKS}:
        parser.error(f"unknown tasks: {', '.join(sorted(unknown))}")
    budget = Budget(options.budget)
    with ThreadPoolExecutor(options.jobs) as pool:
        records = list(pool.map(lambda t: attempt(t, options, budget), [t for t in TASKS if t.name in names]))
    if options.out:
        options.out.write_text(json.dumps(records, indent=1))
    print(f"{'task':14} {'outcome':26} turns  cmdr  help  help NAME  --check  denied  cost")
    for r in records:
        if r["outcome"] == "not run":
            print(f"{r['task']:14} {r['outcome']:26} {r['error']}")
            continue
        print(f"{r['task']:14} {r['outcome']:26} {r['turns'] or '-':>5} {r['cmdr']:5} {r['help']:5} {r['help_name']:10} "
              f"{r['check']:8} {r['denied']:7}  ${r['cost'] or 0:.3f} {r['error'] or ''}")
    print(f"\n{len(records)} runs: {sum(r['outcome'] == 'right' for r in records)} right; "
          f"${sum(r.get('cost') or 0 for r in records):.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
