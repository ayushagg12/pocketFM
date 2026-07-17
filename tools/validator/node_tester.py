import json
import os
import re
import shutil
import subprocess

from tools.editor.file_reader import read_file_with_line_numbers


def extract_failing_files(output: str) -> set[str]:
    """Extract filenames from TS / ESLint / node error output.

    Handles both `src/foo.ts:12:5` and TypeScript's `src/foo.ts(12,5)` styles.
    """
    pattern = r"(?m)([a-zA-Z0-9_\-\./\\]+\.(?:js|jsx|ts|tsx|mjs|cjs))[:(]\d+[:,]\d+"
    return set(re.findall(pattern, output))


def get_failing_files_context(repo_path: str, files: set[str]) -> str:
    """Read the contents of the files that broke so the LLM can fix them."""
    context = ""
    for f in files:
        if not os.path.exists(os.path.join(repo_path, f)):
            continue
        context += f"\n--- {f} ---\n"
        file_content = read_file_with_line_numbers(repo_path, f)
        if len(file_content) > 15000:
            file_content = file_content[:15000] + "\n...[TRUNCATED]..."
        context += file_content
    return context


def detect_package_manager(repo_path: str) -> str | None:
    """Pick a package manager based on lockfiles, falling back to npm."""
    if os.path.exists(os.path.join(repo_path, "pnpm-lock.yaml")) and shutil.which("pnpm"):
        return "pnpm"
    if os.path.exists(os.path.join(repo_path, "yarn.lock")) and shutil.which("yarn"):
        return "yarn"
    if shutil.which("npm"):
        return "npm"
    # Fall back to whatever is installed.
    for pm in ("pnpm", "yarn"):
        if shutil.which(pm):
            return pm
    return None


def _script_command(pm: str, script: str) -> list[str]:
    """Build the command to run a package.json script for the given manager."""
    binary = shutil.which(pm) or pm
    if pm == "yarn":
        return [binary, script]
    return [binary, "run", script]


def _load_scripts(repo_path: str) -> dict:
    try:
        with open(os.path.join(repo_path, "package.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
        scripts = data.get("scripts", {})
        return scripts if isinstance(scripts, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _run(cmd: list[str], repo_path: str) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=repo_path, capture_output=True, text=True)


def run_node_validation(repo_path: str, modified_files: list[str]) -> tuple[bool, str, str]:
    """Validate a Node.js repo after a fix.

    Strategy (graceful, never blocks on environment issues):
      STEP 1  Syntax check each modified .js/.cjs/.mjs file via `node --check`.
      STEP 2  Auto-detect and run package.json `build` then `test` scripts
              (using the repo's package manager). TS/JSX files are covered here.
    Returns (passed, message, failing_file_context).
    """
    node_bin = shutil.which("node")
    if not node_bin:
        return True, "Validation skipped: 'node' executable not found on PATH.", ""

    if not os.path.exists(os.path.join(repo_path, "package.json")):
        return False, "Not a Node.js repository (no package.json found).", ""

    # --- STEP 1: Quick syntax check on plain-JS modified files ---
    for f in modified_files:
        if f.endswith((".js", ".cjs", ".mjs")) and os.path.exists(os.path.join(repo_path, f)):
            check = _run([node_bin, "--check", f], repo_path)
            if check.returncode != 0:
                err_out = (check.stdout + "\n" + check.stderr).strip()
                return False, f"STEP 1 Syntax check failed for {f}:\n{err_out}", ""

    # --- STEP 2: Run build + test scripts (the blast-radius check) ---
    scripts = _load_scripts(repo_path)
    pm = detect_package_manager(repo_path)

    if not pm:
        return True, "STEP 1 passed. Skipped script validation: no package manager found.", ""

    # If dependencies are declared but not installed, scripts cannot run reliably.
    node_modules = os.path.join(repo_path, "node_modules")
    if scripts and not os.path.exists(node_modules):
        return (
            True,
            "STEP 1 passed. Skipped build/test: node_modules is missing "
            f"(run `{pm} install` to enable full validation).",
            "",
        )

    ran_any = False
    for script in ("build", "test"):
        if script not in scripts:
            continue
        ran_any = True
        proc = _run(_script_command(pm, script), repo_path)
        if proc.returncode != 0:
            err_out = (proc.stdout + "\n" + proc.stderr).strip()
            failing_files = extract_failing_files(err_out)
            context = get_failing_files_context(repo_path, failing_files)
            return False, f"STEP 2 `{pm} run {script}` failed:\n{err_out}", context

    if not ran_any:
        return True, "STEP 1 passed. No build/test scripts found in package.json.", ""

    return True, "Validation successful. Syntax, build, and tests passed.", ""
