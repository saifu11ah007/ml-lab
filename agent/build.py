"""Builds the next module of the next unfinished project in projects.md.

One run = one module: plan (first time only), write code + tests, run the tests
in a sandbox, keep the result only if every test in the project passes.
Each project lives in its own GitHub repo; publish.py pushes the result there.

Exit codes: 0 = module built, 2 = module failed its tests, 1 = could not run.
"""
import ast
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("LAB_ROOT") or Path(__file__).resolve().parent.parent)
PROJECTS_MD = ROOT / "projects.md"
STATE_FILE = ROOT / "agent" / "state.json"
MESSAGE_FILE = ROOT / ".commit-message"
GITHUB = os.environ.get("GITHUB_BASE") or "https://github.com"
OWNER = os.environ.get("OWNER", "")

TRIES_PER_RUN = 4        # rewrites allowed within one run
SIMPLIFY_AFTER = 2       # failed runs before asking for a smaller version
SKIP_AFTER = 4           # failed runs before moving on to the next module
TEST_TIMEOUT = 300       # seconds
LIBRARIES = {"numpy", "pandas", "scipy", "sklearn", "matplotlib", "networkx", "torch", "pytest"}
NAME = re.compile(r"[a-z][a-z0-9_]{1,30}")

GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
GROQ = "https://api.groq.com/openai/v1/chat/completions"


class CannotRun(Exception):
    """Nothing is wrong with the module; the run itself could not happen."""


class BadReply(Exception):
    """The model's reply was unusable; the message is sent back to it."""


# ---------- AI providers ----------

def providers():
    """Free models in order of preference. Each has its own quota.

    budget = characters of project context to send; Groq's free tier only
    allows 8K tokens per minute, counting the prompt and the reply together.
    """
    found = []
    if key := os.environ.get("GEMINI_API_KEY", "").strip():
        models = os.environ.get("GEMINI_MODELS") or "gemini-4-hydrogen,gemini-helium,gemini-flash-latest"
        for model in models.split(","):
            found.append(dict(url=os.environ.get("GEMINI_URL") or GEMINI, key=key, model=model.strip(),
                              budget=80_000, limit={"max_tokens": 32_000}))
    if key := os.environ.get("GROQ_API_KEY", "").strip():
        models = os.environ.get("GROQ_MODELS") or "openai/gpt-oss-120b"
        for model in models.split(","):
            found.append(dict(url=os.environ.get("GROQ_URL") or GROQ, key=key, model=model.strip(),
                              budget=8_000, limit={"max_completion_tokens": 4_500, "reasoning_effort": "low"}))
    if not found:
        raise CannotRun("No API key found. Add GEMINI_API_KEY and/or GROQ_API_KEY as repository secrets.")
    return found


def request(provider, prompt):
    body = {"model": provider["model"], "messages": [{"role": "user", "content": prompt}], **provider["limit"]}
    req = urllib.request.Request(
        provider["url"], json.dumps(body).encode(),
        {"Authorization": f"Bearer {provider['key']}", "Content-Type": "application/json",
         "User-Agent": "ml-lab/1.0"})
    with urllib.request.urlopen(req, timeout=300) as response:
        choice = json.load(response)["choices"][0]
    if choice.get("finish_reason") == "length":
        raise BadReply("Your reply was cut off because it was too long. Write a shorter module.")
    return choice["message"].get("content") or ""


def ask(make_prompt):
    """Try each provider until one answers. make_prompt(budget) returns the prompt."""
    for provider in providers():
        for attempt in range(2):
            try:
                reply = request(provider, make_prompt(provider["budget"]))
                print(f"  answered by {provider['model']}")
                return reply
            except urllib.error.HTTPError as error:
                detail = error.read().decode(errors="replace")[:300].replace("\n", " ")
                print(f"  {provider['model']}: HTTP {error.code} {detail}")
                if error.code != 429 and error.code < 500:
                    break
                wait = error.headers.get("retry-after", "")
                wait = float(wait) if re.fullmatch(r"[\d.]+", wait) else 30
                if wait > 90:
                    break
            except (OSError, KeyError, IndexError, TypeError, ValueError) as error:
                print(f"  {provider['model']}: {type(error).__name__}: {error}")
                wait = 10
            if attempt == 0:
                time.sleep(wait * float(os.environ.get("WAIT_SCALE") or 1))
    raise CannotRun("Every free model refused or is out of quota. The next scheduled run will try again.")


# ---------- projects.md and state ----------

def slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def read_projects():
    """'## Title' headings with the text under each one as the description."""
    text = re.sub(r"<!--.*?-->", "", PROJECTS_MD.read_text(encoding="utf-8"), flags=re.S)
    parts = re.split(r"^## +(.+)$", text, flags=re.M)[1:]
    return [dict(title=t.strip(), slug=slugify(t), about=a.strip())
            for t, a in zip(parts[::2], parts[1::2]) if slugify(t)]


def load_state():
    return json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def next_module(plan):
    return next((m for m in plan["modules"] if m["status"] == "todo"), None)


def pick_project(state):
    for project in read_projects():
        plan = state.get(project["slug"])
        if plan is None or next_module(plan):
            return project
    return None


# ---------- planning ----------

def parse_json(reply):
    start, end = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[start:end + 1])
    except ValueError as error:
        raise BadReply(f"That was not valid JSON: {error}")
    if not isinstance(data, dict):
        raise BadReply("Reply with a JSON object.")
    return data


def ask_until_valid(prompt, validate):
    problem = ""
    for _ in range(3):
        try:
            return validate(ask(lambda budget: prompt + problem))
        except BadReply as error:
            print(f"  rejected: {error}")
            problem = f"\n\nYour previous reply was rejected: {error}"
    raise CannotRun("The models did not return a usable plan.")


def invent_project():
    """Every listed project is finished, so add a new one to projects.md."""
    done = read_projects()
    prompt = f"""Suggest one new portfolio project in AI / machine learning.
It must be a Python library built from scratch that teaches or solves something specific
(no websites, no CRUD apps, no API wrappers). It must run on CPU with no internet, no downloads
and synthetic or tiny built-in data, using only: {", ".join(sorted(LIBRARIES))}.
It must be clearly different from: {"; ".join(p["title"] for p in done) or "nothing yet"}.

Reply with JSON only: {{"title": "3-6 words", "description": "2-4 sentences: what it does and its main parts"}}"""

    def validate(reply):
        data = parse_json(reply)
        title = " ".join(str(data.get("title", "")).split()).lstrip("# ")[:80]
        about = " ".join(str(data.get("description", "")).split())[:1500]
        if not slugify(title) or not about:
            raise BadReply("title and description are both required.")
        if slugify(title) in {p["slug"] for p in done}:
            raise BadReply("That project already exists.")
        return title, about

    title, about = ask_until_valid(prompt, validate)
    with PROJECTS_MD.open("a", encoding="utf-8") as file:
        file.write(f"\n## {title}\n{about}\n")


def validate_plan(reply):
    data = parse_json(reply)
    package, modules, summary = data.get("package"), data.get("modules"), data.get("summary")
    if not isinstance(package, str) or not NAME.fullmatch(package):
        raise BadReply("package must be a short snake_case name.")
    if package in sys.stdlib_module_names or package in LIBRARIES or package == "tests":
        raise BadReply(f"package name {package!r} clashes with an existing library.")
    if not isinstance(summary, str) or not summary.strip():
        raise BadReply("summary is required.")
    if not isinstance(modules, list) or not 4 <= len(modules) <= 10:
        raise BadReply("There must be 4 to 10 modules.")
    clean, seen = [], []
    for module in modules:
        if not isinstance(module, dict):
            raise BadReply("Each module must be an object.")
        name, goal, needs = module.get("name"), module.get("goal"), module.get("depends_on") or []
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in seen:
            raise BadReply(f"Module name {name!r} must be unique snake_case.")
        if not isinstance(goal, str) or not goal.strip():
            raise BadReply(f"Module {name} needs a goal.")
        if not isinstance(needs, list) or any(n not in seen for n in needs):
            raise BadReply(f"Module {name} may only depend on modules listed before it.")
        seen.append(name)
        clean.append(dict(name=name, goal=" ".join(goal.split()), depends_on=needs, status="todo", failed_runs=0))
    return dict(package=package, summary=" ".join(summary.split()), modules=clean)


def make_plan(project):
    prompt = f"""Break this AI / machine learning project into small modules, in build order.

Project: {project["title"]}
Description: {project["about"] or "(none given, use your judgement)"}

Rules:
- 6 to 9 modules. Each is one Python file of roughly 60-150 lines with one clear job,
  testable on its own in seconds on a CPU.
- No internet, downloads, API calls or datasets on disk: generate small synthetic data in code.
- Only the standard library and: {", ".join(sorted(LIBRARIES - {"pytest"}))}.
- The last module ties everything together as a runnable demo with a main() function.

Reply with JSON only:
{{"package": "snake_case_package", "summary": "2-3 sentences for the project README",
  "modules": [{{"name": "snake_case", "goal": "one specific sentence", "depends_on": ["earlier_module"]}}]}}"""
    return ask_until_valid(prompt, validate_plan)


# ---------- writing a module ----------

def outline(source):
    """Signatures and docstrings only, for when the full source does not fit."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node)
            node.body = ([ast.Expr(ast.Constant(doc.split("\n")[0]))] if doc else []) + [ast.Expr(ast.Constant(...))]
    return ast.unparse(tree)


def project_context(folder, plan, module, budget):
    built = [m["name"] for m in plan["modules"] if m["status"] == "done"]
    needed = [n for n in built if n in module["depends_on"]]
    text = ""
    for name in needed + [n for n in built if n not in needed]:
        source = (folder / plan["package"] / f"{name}.py").read_text(encoding="utf-8")
        for version in (source, outline(source)):
            block = f"\n--- {plan['package']}/{name}.py ---\n{version}\n"
            if len(text) + len(block) <= budget:
                text += block
                break
    return text or "\n(no modules yet)\n"


def module_prompt(project, plan, module, folder, previous, problem, budget):
    package = plan["package"]
    steps = "\n".join(f"- {m['name']} [{m['status']}]: {m['goal']}" for m in plan["modules"])
    retry = ""
    if problem:
        retry = f"\nYour last attempt failed:\n{problem[-2500:]}\n"
        if previous and len(previous) + len(retry) < budget * 0.75:
            retry += f"\nYour last attempt was:\n{previous}\n"
        retry += "\nFix the cause. If a test's expectation was wrong, correct the test, but do not weaken it.\n"
    simpler = "Earlier versions kept failing: write a much simpler version of this module.\n" \
        if module["failed_runs"] >= SIMPLIFY_AFTER else ""
    context = project_context(folder, plan, module, max(0, budget - len(retry)))
    return f"""You are writing one module of a Python project.

Project: {project["title"]} - {plan["summary"]}
All modules:
{steps}

Write now: {package}/{module["name"]}.py
Goal: {module["goal"]}
{simpler}
Existing code you can import (as `from {package}.other_module import ...`):
{context}{retry}
Rules:
- Real, complete, working code: no placeholders or TODOs. About 60-150 lines, type hints, short docstrings.
- Only import the standard library, {", ".join(sorted(LIBRARIES - {"pytest"}))}, and modules marked [done].
- No internet, no downloads, no files outside pytest's tmp_path. Seed all randomness.
- Tests use pytest, at least 4 test functions that check real behaviour (known values, edge cases,
  invalid input), and run in under 20 seconds in total on a CPU.

Reply in exactly this format, with no markdown fences:
<<<COMMIT>>>
one commit message line, imperative, under 70 characters
<<<CODE>>>
contents of {package}/{module["name"]}.py
<<<TESTS>>>
contents of tests/test_{module["name"]}.py
<<<END>>>"""


def unfence(text):
    match = re.fullmatch(r"\s*```\w*\n(.*?)\n?```\s*", text, flags=re.S)
    return (match.group(1) if match else text).strip() + "\n"


def check_source(source, label, allowed):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as error:
        raise BadReply(f"{label} is not valid Python: {error}")
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module]
        for name in names:
            if name.split(".")[0] not in allowed and name.split(".")[0] not in sys.stdlib_module_names:
                raise BadReply(f"{label} imports {name!r}, which is not available.")
    return tree


def parse_module(reply, package):
    match = re.search(r"<<<COMMIT>>>(.*?)<<<CODE>>>(.*?)<<<TESTS>>>(.*?)(?:<<<END>>>|\Z)", reply, flags=re.S)
    if not match:
        raise BadReply("The reply did not follow the <<<COMMIT>>> <<<CODE>>> <<<TESTS>>> <<<END>>> format.")
    lines = match.group(1).strip().splitlines()
    code, tests = unfence(match.group(2)), unfence(match.group(3))
    check_source(code, "The module", (LIBRARIES - {"pytest"}) | {package})
    tree = check_source(tests, "The test file", LIBRARIES | {package})
    count = sum(isinstance(n, ast.FunctionDef) and n.name.startswith("test_") for n in ast.walk(tree))
    if count < 3:
        raise BadReply(f"Only {count} test functions found; write at least 4.")
    return (lines[0].strip()[:72] if lines else ""), code, tests


def run_tests(folder):
    """Returns '' if the whole project's tests pass, otherwise the output."""
    pytest = ["python", "-m", "pytest", "-q", "-x", "--tb=short", "-p", "no:cacheprovider"]
    if os.environ.get("SANDBOX") == "none":  # for testing this script only
        command, cwd = [sys.executable, *pytest[1:]], folder
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
    else:  # generated code gets no network, no secrets and a read-only disk
        command = ["docker", "run", "--rm", "--network=none", "--read-only", "--tmpfs=/tmp:exec",
                   "--memory=4g", "--pids-limit=512", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                   "--user=65534", "-e", "HOME=/tmp", "-e", "MPLBACKEND=Agg", "-e", "PYTHONDONTWRITEBYTECODE=1",
                   "-v", f"{folder}:/work:ro", "-w", "/work", "ml-lab-sandbox",
                   "timeout", "-k", "5", str(TEST_TIMEOUT), *pytest]
        cwd, env = ROOT, None
    try:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=TEST_TIMEOUT + 60)
    except subprocess.TimeoutExpired:
        return f"The tests took longer than {TEST_TIMEOUT} seconds."
    if result.returncode == 0:
        return ""
    if result.returncode in (125, 126, 127):
        raise CannotRun(f"The sandbox did not start: {result.stderr[-500:]}")
    if result.returncode in (124, 137):
        return f"The tests ran out of time ({TEST_TIMEOUT} seconds) or memory."
    return (result.stdout + result.stderr).strip() or f"pytest exited with code {result.returncode}"


def fetch_project(project, plan):
    """Clone the project's repo if it has one, otherwise start with an empty folder."""
    folder = ROOT / "projects" / project["slug"]
    if folder.exists():
        raise CannotRun(f"{folder} already exists; delete it first.")
    if plan.get("repo"):
        result = subprocess.run(["git", "clone", "-q", f"{GITHUB}/{OWNER}/{plan['repo']}.git", str(folder)],
                                capture_output=True, text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if result.returncode:
            raise CannotRun(f"Could not clone {plan['repo']}: {result.stderr.strip()[-300:]}")


def build_module(project, plan, module):
    """Writes the module and its tests. Returns a commit message, or None if it never passed."""
    folder = ROOT / "projects" / project["slug"]
    code_file = folder / plan["package"] / f"{module['name']}.py"
    test_file = folder / "tests" / f"test_{module['name']}.py"
    init_file = folder / plan["package"] / "__init__.py"
    code_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.parent.mkdir(exist_ok=True)
    if not init_file.exists():
        init_file.write_text(f'"""{project["title"]}."""\n'.replace("\\", ""), encoding="utf-8")

    previous = problem = ""
    passed = False
    try:
        for attempt in range(1, TRIES_PER_RUN + 1):
            print(f"Attempt {attempt}/{TRIES_PER_RUN}")
            try:
                reply = ask(lambda budget: module_prompt(project, plan, module, folder, previous, problem, budget))
                previous = reply
                message, code, tests = parse_module(reply, plan["package"])
            except BadReply as error:
                problem = str(error)
                print(f"  rejected: {problem}")
                continue
            code_file.write_text(code, encoding="utf-8")
            test_file.write_text(tests, encoding="utf-8")
            problem = run_tests(folder)
            if not problem:
                passed = True
                print("  all tests pass")
                return message or f"Add {module['name']} to {project['title']}"
            print("  tests failed:\n" + problem[-1500:])
        return None
    finally:
        if not passed:
            code_file.unlink(missing_ok=True)
            test_file.unlink(missing_ok=True)


# ---------- project files ----------

def write_project_files(project, plan):
    """README, requirements.txt and .gitignore for the project's own repo."""
    folder = ROOT / "projects" / project["slug"]
    modules = [m for m in plan["modules"] if m["status"] != "skipped"]
    table = "\n".join(f"| `{m['name']}` | {m['goal'].replace('|', '/')} | "
                      f"{'Done' if m['status'] == 'done' else 'Planned'} |" for m in modules)
    (folder / "README.md").write_text(
        f"# {project['title']}\n\n{plan['summary']}\n\n| Module | What it does | Status |\n"
        f"| --- | --- | --- |\n{table}\n\n## Run the tests\n\n```\npip install -r requirements.txt\n"
        f"python -m pytest\n```\n", encoding="utf-8")
    used = {"pytest"}
    for file in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                used |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                used.add(node.module.split(".")[0])
    names = sorted("scikit-learn" if n == "sklearn" else n for n in used & LIBRARIES)
    (folder / "requirements.txt").write_text("\n".join(names) + "\n", encoding="utf-8")
    (folder / ".gitignore").write_text("__pycache__/\n*.pyc\n.pytest_cache/\n.venv/\n", encoding="utf-8")


# ---------- main ----------

def main():
    MESSAGE_FILE.unlink(missing_ok=True)
    state = load_state()
    project = pick_project(state)
    if project is None:
        print("Every project is finished; adding a new one")
        invent_project()
        project = pick_project(state)
    print(f"Project: {project['title']}")
    if project["slug"] not in state:
        print("Planning modules")
        state[project["slug"]] = make_plan(project)
    plan = state[project["slug"]]
    module = next_module(plan)
    print(f"Module: {module['name']} - {module['goal']}")

    fetch_project(project, plan)
    message = build_module(project, plan, module)
    if message:
        module["status"] = "done"
        write_project_files(project, plan)
    else:
        module["failed_runs"] += 1
        if module["failed_runs"] >= SKIP_AFTER:
            module["status"] = "skipped"
        message = f"Record failed build of {module['name']}"
    save_state(state)
    MESSAGE_FILE.write_text(f"{project['slug']}\n{message}\n", encoding="utf-8")
    return 0 if module["status"] == "done" else 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    try:
        sys.exit(main())
    except CannotRun as error:
        print(f"::error::{error}")
        sys.exit(1)
