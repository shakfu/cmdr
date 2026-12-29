"""Tasks for trial.py: a prompt, two data sets, the expected outcome, and a
reference script. The model sees the first data set only; the second catches a
script that prints the first one's answer."""

import csv
import hashlib
import io
import json
from dataclasses import dataclass


@dataclass
class Task:
    name: str
    prompt: str
    data: tuple      # Two dicts of file name to text.
    want: object     # files -> stdout, or (stdout, {file: text}, status); None is unchecked.
    solution: str
    set: str = "first"  # Help and errors were tuned on the first set; the second is unseen.


def lines(*xs):
    return "".join(f"{x}\n" for x in xs)


def num(x):
    return f"{x:.15g}"


def by_code(files):
    codes = [l.split()[1] for l in files["access.log"].splitlines()]
    return lines(*(f"{c} {codes.count(c)}" for c in sorted(set(codes))))


def ledger(files):
    try:
        total = sum(float(l) for l in files["amounts.txt"].splitlines())
    except ValueError:
        return None, {"total.txt": None}, 1
    return None, {"total.txt": num(total)}, 0


def shout(files):
    out = [l.upper() for l in files["in.txt"].splitlines() if l.strip()]
    return None, {"out.txt": "\n".join(out)}, 0


def template(files):
    text = files["letter.txt"]
    for key, value in json.loads(files["values.json"]).items():
        text = text.replace("{{" + key + "}}", value)
    return text


def settings(files):
    for line in files["app.conf"].splitlines():
        if line.startswith("timeout="):
            return lines(line.split("=", 1)[1])
    return lines(30)


def orders(files):
    return lines(*(f"{o['id']} {num(sum(i['qty'] * i['price'] for i in o['items']))}"
                   for o in json.loads(files["orders.json"])))


def config_diff(files):
    a, b = (dict(l.split("=", 1) for l in files[n].splitlines()) for n in ("old.env", "new.env"))
    return lines(*(f"{k}: {a[k]} -> {b[k]}" for k in sorted(a) if k in b and a[k] != b[k]))


def json_update(files):
    package = json.loads(files["package.json"])
    package["version"] = files["VERSION"].strip()
    return None, {"package.json": json.dumps(package)}, 0


def failed_logs(files):
    logs = {n: t for n, t in files.items() if n.startswith("logs/") and n.endswith(".log")}
    return None, {n.replace("logs/", "failed/"): t if "FAIL" in t else None for n, t in logs.items()}, 0


def durations(files):
    total = 0
    for line in files["times.txt"].splitlines():
        h, m, s = map(int, line.split(":"))
        total += 3600 * h + 60 * m + s
    return lines(total)


def common_word(files):
    words = files["essay.txt"].lower().split()
    return lines(max(set(words), key=words.count))


def json_files(files):
    def valid(text):
        try:
            json.loads(text)
            return "valid"
        except ValueError:
            return "invalid"
    return lines(*(f"{n[5:]}: {valid(files[n])}" for n in sorted(files) if n.endswith(".json")))


def dearest(files):
    row = max(csv.DictReader(io.StringIO(files["menu.csv"])), key=lambda r: float(r["price"]))
    return lines(f"{row['dish']} {row['price']}")


def overlay(files):
    merged = {**json.loads(files["base.json"]), **json.loads(files["local.json"])}
    return lines(*(f"{k}={merged[k]}" for k in sorted(merged)))


SUM_CSV = lambda f: lines(num(sum(int(r["qty"]) for r in csv.DictReader(io.StringIO(f["stock.csv"])))))

TASKS = [
    Task("count-errors", "Print how many lines of app.log contain ERROR.",
         ({"app.log": "INFO up\nERROR disk\nWARN slow\nERROR net\n"}, {"app.log": "INFO up\nINFO ok\n"}),
         lambda f: lines(sum("ERROR" in l for l in f["app.log"].splitlines())),
         "read app.log | filter ERROR | count\n"),
    Task("sum-column", "stock.csv has a header row. Print the sum of its qty column.",
         ({"stock.csv": 'item,qty\nbolt,3\n"nut, hex",4\n'}, {"stock.csv": 'qty,item\n10,"a,b"\n5,c\n1,d\n'}),
         SUM_CSV,
         "import csv\nimport dict\nread stock.csv | csv.dicts | each { dict.get qty } | sum\n"),
    Task("top-scores", "Each line of scores.txt is NAME SCORE. Print the names of the 3 highest scores, highest first, one per line. No scores are equal.",
         ({"scores.txt": "ann 7\nbob 12\ncy 3\ndee 101\n"}, {"scores.txt": "x 5\ny 50\nz 9\nw 8\nv 1\n"}),
         lambda f: lines(*[l.split()[0] for l in sorted(f["scores.txt"].splitlines(), key=lambda l: -int(l.split()[1]))][:3]),
         "import lists\nimport str\nread scores.txt | lines | lists.sort-n-by { words | nth 2 } | str.reverse | head 3 | each { words | first }\n"),
    Task("json-field", "Print the port of the server object in config.json.",
         ({"config.json": '{"name": "a", "server": {"host": "h", "port": 8080}}'}, {"config.json": '{"server": {"port": 9}}'}),
         lambda f: lines(json.loads(f["config.json"])["server"]["port"]),
         "import json\nread config.json | json.get server port\n"),
    Task("active-users", "users.json is an array of objects with name (a string) and active (true or false). Print the names of the active users, sorted, one per line.",
         ({"users.json": '[{"name": "zoe", "active": true}, {"name": "al", "active": false}, {"name": "bo", "active": true}]'},
          {"users.json": '[{"active": true, "name": "q"}, {"active": true, "name": "c d"}, {"active": true, "name": "a"}]'}),
         lambda f: lines(*sorted(u["name"] for u in json.loads(f["users.json"]) if u["active"])),
         "import json\nread users.json | json.values | keep { (u) json.get $u active | equals true } | each { json.text name } | sort\n"),
    Task("status-counts", "Each line of access.log is PATH CODE. For each distinct CODE, print CODE and how many lines have it, as in: 200 5. Sort by CODE.",
         ({"access.log": "/a 200\n/b 404\n/c 200\n/d 500\n/e 200\n"}, {"access.log": "/a 301\n/200 404\n/c 301\n"}),
         by_code,
         "read access.log | lines | each { words | nth 2 } | as codes\ndistinct $codes | each { (c) $codes | keep { equals $c } | count | with { (n) text $c $n } }\n"),
    Task("shout", "Write the lines of in.txt that are not blank, in upper case, to out.txt. What is printed does not matter.",
         ({"in.txt": "one\n\ntwo words\n"}, {"in.txt": "\n\nx\n   \ny z\n"}),
         shout,
         "read in.txt | lines | compact | map upper | unlines | write out.txt\n"),
    Task("optional-file", "Print the contents of note.txt, or the word none if the file does not exist.",
         ({"other.txt": "x\n"}, {"note.txt": "hello\nthere\n"}),
         lambda f: f.get("note.txt", "none\n"),
         "import fs\nif note.txt { fs.exists } { read } else { (_) text none }\n"),
    Task("average", "temps.txt has one number per line. Print their mean, rounded to 2 decimals.",
         ({"temps.txt": "10\n11\n13\n"}, {"temps.txt": "1.5\n2.25\n9\n4\n5\n-3\n"}),
         lambda f: lines(num(round(sum(map(float, f["temps.txt"].split())) / len(f["temps.txt"].split()), 2))),
         "import num\nread temps.txt | mean | num.round 2\n"),
    Task("longest-line", "Print the longest line of poem.txt. No two lines are equally long.",
         ({"poem.txt": "a b\nlonger line here\nmid one\n"}, {"poem.txt": "the longest is first\nx\nyy\n"}),
         lambda f: lines(max(f["poem.txt"].splitlines(), key=len)),
         "import lists\nread poem.txt | lines | lists.sort-n-by { length } | last\n"),
    Task("validate", "For each line of ids.txt, print ok and the line if it is exactly two capital letters followed by three digits, else bad and the line, as in: ok AB123.",
         ({"ids.txt": "AB123\nab123\nABC123\n"}, {"ids.txt": "ZZ999\nZZ9999\nQ1\nXY000\n"}),
         lambda f: lines(*(("ok " if len(l) == 5 and l[:2].isalpha() and l[:2].isupper() and l[2:].isdigit() else "bad ") + l
                           for l in f["ids.txt"].splitlines())),
         "read ids.txt | lines | each { if { matches '^[A-Z]{2}[0-9]{3}$' } { (l) text ok $l } else { (l) text bad $l } }\n"),
    Task("template", "letter.txt has placeholders such as {{name}}. values.json is an object of strings. Print letter.txt with each placeholder replaced by the value under that key.",
         ({"letter.txt": "Dear {{name}},\n{{item}} ships to {{city}}. Bye {{name}}\n", "values.json": '{"name": "Al", "item": "Bolt", "city": "Rome"}'},
          {"letter.txt": "{{x}}{{y}} {{x}}\n", "values.json": '{"y": "why?", "x": "a \\"b\\" c"}'}),
         template,
         "import json\nread values.json | as values\njson.keys $values | fold $(read letter.txt) { (acc k) replace $acc $(concat '{{' $k '}}') $(json.text $values $k) }\n"),
    Task("checksums", "manifest.txt has lines of FILE SHA256, where the digest is in hex. Print the name of each FILE whose contents do not have that digest, in order, one per line.",
         tuple({**f, "manifest.txt": lines(*(f"{n} {hashlib.sha256((t + ('x' if n in bad else '')).encode()).hexdigest()}" for n, t in f.items()))}
               for f, bad in (({"a.txt": "one\n", "b.txt": "two\n", "c.txt": "three\n"}, {"b.txt"}),
                              ({"p.txt": "", "q.txt": "z"}, {"p.txt", "q.txt"}))),
         lambda f: lines(*(n for n, d in (l.split() for l in f["manifest.txt"].splitlines())
                           if hashlib.sha256(f[n].encode()).hexdigest() != d)),
         "import hashlib\nread manifest.txt | lines | each { words } | keep { (p) first $p | hashlib.sha256-file | not { equals $(last $p) } } | each { first }\n"),
    Task("exit-status", "Run sh check.sh. Print its exit status, then its standard output, as in: 3: disk full. The script prints one line and may fail.",
         ({"check.sh": "echo disk full\nexit 3\n"}, {"check.sh": "echo noise >&2\necho all good\n"}),
         lambda f: "3: disk full\n" if "exit 3" in f["check.sh"] else "0: all good\n",
         "run-with $(list) sh check.sh | with { (r) format '{}: {}' $(nth $r 1) $(nth $r 2 | trim) }\n"),
    Task("line-counts", "For each .txt file in the directory docs, sorted by name, print its name without the directory, then its number of lines, as in: a.txt 3.",
         ({"docs/b.txt": "1\n2\n", "docs/a.txt": "x\n", "docs/c.md": "no\n"}, {"docs/z.txt": "1\n2\n3\n", "docs/txt": "a\n", "docs/m.txt": "\n\n"}),
         lambda f: lines(*(f"{n[5:]} {f[n].count(chr(10))}" for n in sorted(f) if n.endswith(".txt"))),
         "files docs | keep { ends-with .txt } | each { (p) text $(path-basename $p) $(read $p | lines | count) }\n"),
    Task("setting", "app.conf has KEY=VALUE lines and comment lines that start with #. Print the value of timeout, or 30 if it is not set.",
         ({"app.conf": "# timeout=5\nhost=h\ntimeout=12\n"}, {"app.conf": "host=h\n#timeout=9\nread_timeout=4\n"}),
         settings,
         "read app.conf | lines | keep { starts-with timeout= } | if { nonempty } { first | strip-prefix timeout= } else { (_) text 30 }\n"),
    Task("first-seen", "Print the lines of tags.txt without repeats, keeping the order in which each first appears.",
         ({"tags.txt": "red\nblue\nred\ngreen\nblue\n"}, {"tags.txt": "b\na\na\nb\nab\n"}),
         lambda f: lines(*dict.fromkeys(f["tags.txt"].splitlines())),
         "import dict\nread tags.txt | lines | each { (t) list $t 1 } | dict.from-items | dict.keys\n"),
    Task("order-totals", "orders.json is an array of orders. Each has an id, which is a number or a string, and items, an array of objects with qty and price. For each order, print its id and the sum of qty times price over its items, as in: 7 12.5.",
         ({"orders.json": '[{"id": 7, "items": [{"qty": 2, "price": 5}, {"qty": 1, "price": 2.5}]}, {"id": 8, "items": [{"qty": 3, "price": 1}]}]'},
          {"orders.json": '[{"items": [{"price": 0.5, "qty": 4}, {"price": 10, "qty": 10}, {"price": 1, "qty": 1}], "id": "x9"}]'}),
         orders,
         "import json\nread orders.json | json.values | each { (o) text $(json.load $o id) $(json.values $o items | each { (i) mul $(json.get $i qty) $(json.get $i price) } | sum) }\n"),
    Task("env-diff", "old.env and new.env have KEY=VALUE lines. For each KEY in both files whose VALUE differs, print KEY: OLD -> NEW, as in: PORT: 80 -> 81. Sort by KEY. A VALUE may contain =.",
         ({"old.env": "PORT=80\nHOST=a\nGONE=1\nOPTS=x=1\n", "new.env": "HOST=a\nPORT=81\nNEW=2\nOPTS=x=2\n"},
          {"old.env": "B=1\nA=1\n", "new.env": "A=2\nB=3\nC=4\n"}),
         config_diff,
         "import dict\nimport re\ndef env { (p) read $p | lines | each { re.groups '^([^=]*)=(.*)$' | rest } | dict.from-items }\nenv old.env | as old\nenv new.env | as new\ndict.keys $old | sort | keep { (k) dict.has $new $k } | keep { (k) dict.get $new $k | not { equals $(dict.get $old $k) } } | each { (k) format '{}: {} -> {}' $k $(dict.get $old $k) $(dict.get $new $k) }\n"),
    Task("guarded-write", "amounts.txt should have one number per line. Write their sum to total.txt. If any line is not a number, fail with a nonzero exit status and do not create total.txt.",
         ({"amounts.txt": "1\n2.5\n3\n"}, {"amounts.txt": "1\ntwo\n3\n"}),
         ledger,
         "read amounts.txt | sum | write total.txt\n"),

    Task("json-update", "package.json is an object with a version key, a string. Set it to the contents of the file VERSION, without its newline, and write package.json back. Keep the other keys. What is printed does not matter.",
         ({"package.json": '{"name": "a", "version": "1.0.0", "deps": [1, 2]}', "VERSION": "1.1.0\n"},
          {"package.json": '{"version": "0", "x": {"version": "9"}}', "VERSION": "2.0.0-rc1\n"}),
         json_update,
         "import json\nread package.json | json.set version $(read VERSION | trim | json.str) | write package.json\n", "second"),
    Task("failed-logs", "Copy each .log file in the directory logs that contains FAIL to the directory failed, under the same name. failed does not exist yet. What is printed does not matter.",
         ({"logs/a.log": "ok\n", "logs/b.log": "x\nFAIL y\n", "logs/n.txt": "FAIL\n"}, {"logs/p.log": "FAIL\n", "logs/q.log": "FAIL\nok\n", "logs/r.log": "fail\n"}),
         failed_logs,
         "import fs\nfs.mkdir failed\nfiles logs | keep { ends-with .log } | keep { read | contains FAIL } | for { (p) fs.copy $p $(path-join failed $(path-basename $p)) }\n", "second"),
    Task("durations", "Each line of times.txt is a duration, HH:MM:SS. Print their total in seconds.",
         ({"times.txt": "00:01:30\n01:00:05\n"}, {"times.txt": "10:09:08\n00:00:00\n00:59:59\n"}),
         durations,
         "read times.txt | lines | each { split : | fold 0 { (t n) mul $t 60 | add $n } } | sum\n", "second"),
    Task("bars", "Each line of votes.txt is NAME COUNT. For each, print NAME, a space, and COUNT # characters, as in: ann ###. COUNT is at least 1.",
         ({"votes.txt": "ann 3\nbob 1\n"}, {"votes.txt": "x 12\ny 2\nz 5\n"}),
         lambda f: lines(*(f"{n} {'#' * int(c)}" for n, c in (l.split() for l in f["votes.txt"].splitlines()))),
         "import str\nread votes.txt | lines | each { words | with { (w) text $(first $w) $(str.repeat '#' $(last $w)) } }\n", "second"),
    Task("side-by-side", "Line N of ages.txt is the age of the person on line N of names.txt. Print each as in: Ann Lee is 40.",
         ({"names.txt": "Ann Lee\nBo\n", "ages.txt": "40\n7\n"}, {"names.txt": "A\nB C\nD\n", "ages.txt": "1\n2\n3\n"}),
         lambda f: lines(*(f"{n} is {a}" for n, a in zip(f["names.txt"].splitlines(), f["ages.txt"].splitlines()))),
         "import lists\nlists.zip $(read names.txt | lines) $(read ages.txt | lines) | each { (p) format '{} is {}' $(first $p) $(last $p) }\n", "second"),
    Task("dearest", "menu.csv has a header row with dish and price among its columns. Print the dish with the highest price, then its price, as in: soup 4.5. No prices are equal.",
         ({"menu.csv": "dish,price\nsoup,4.5\nsteak,20\npie,7\n"}, {"menu.csv": 'id,price,dish\n1,9.75,"fish, fried"\n2,10.5,stew\n3,2,tea\n'}),
         dearest,
         "import csv\nimport dict\nimport lists\nread menu.csv | csv.dicts | lists.sort-n-by { dict.get price } | last | with { (r) text $(dict.get $r dish) $(dict.get $r price) }\n", "second"),
    Task("probes", "For each NAME, a line of hosts.txt, run sh probe.sh NAME. Print NAME: up if it exits with status 0, else NAME: down.",
         ({"hosts.txt": "web\ndb\n", "probe.sh": 'echo checking $1\n[ "$1" = web ]\n'}, {"hosts.txt": "a\nb\nc\n", "probe.sh": 'echo oops >&2\ncase $1 in b) exit 7;; esac\n'}),
         lambda f: "web: up\ndb: down\n" if "web" in f["hosts.txt"] else "a: up\nb: down\nc: up\n",
         "read hosts.txt | lines | each { (h) run-with $(list) sh probe.sh $h | first | if { equals 0 } { (_) concat $h ': up' } else { (_) concat $h ': down' } }\n", "second"),
    Task("common-word", "Print the word that occurs most often in essay.txt, in lower case. Words are separated by spaces and newlines, and case does not matter. No other word occurs as often.",
         ({"essay.txt": "The cat saw the dog\nand THE bird\n"}, {"essay.txt": "b a B\nc b a\n"}),
         common_word,
         "import lists\nread essay.txt | lower | words | as all\ndistinct $all | lists.sort-n-by { (w) $all | keep { equals $w } | count } | last\n", "second"),
    Task("json-files", "For each .json file in the directory data, sorted by name, print its name without the directory and whether it holds valid JSON, as in: a.json: valid or a.json: invalid.",
         ({"data/b.json": "{\"x\": 1}", "data/a.json": "{x: 1}", "data/c.txt": "{}"}, {"data/m.json": "[1, 2", "data/n.json": "[]", "data/o.json": "\"s\""}),
         json_files,
         "import json\nfiles data | keep { ends-with .json } | each { (p) concat $(path-basename $p) ': ' $(read $p | if { json.valid } { (_) text valid } else { (_) text invalid }) }\n", "second"),
    Task("overlay", "base.json and local.json are objects whose values are strings. Print KEY=VALUE for each KEY in either, sorted by KEY. Where both have a KEY, use the VALUE in local.json.",
         ({"base.json": '{"port": "80", "host": "a"}', "local.json": '{"port": "81", "debug": "yes"}'},
          {"base.json": '{"z": "1", "y": "two words"}', "local.json": '{"a": "=", "z": ""}'}),
         overlay,
         "import json\nimport dict\ndict.merge $(read base.json | json.load) $(read local.json | json.load) | as all\ndict.keys $all | sort | each { (k) concat $k = $(dict.get $all $k) }\n", "second"),
]
