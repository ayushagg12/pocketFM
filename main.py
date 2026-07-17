import os
import sys
import subprocess
import logging
from dotenv import load_dotenv

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

from core.orchestrator import AgentOrchestrator

# Initialize Rich Console
console = Console()

# --- 1. SETUP LOGGING ---
# Suppress the default logger to rely on Rich for main flow, but keep it for tools
logging.basicConfig(
    level=logging.WARNING, # Only show warnings/errors from background modules
    format='%(message)s'
)
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

# --- 2. HELPER FUNCTIONS ---
def resolve_local_repo(repo_input: str) -> str:
    """Validate the user-supplied local path and return its absolute form."""
    local_path = os.path.abspath(os.path.expanduser(repo_input.strip().strip('"').strip("'")))

    if not os.path.isdir(local_path):
        console.print(f"[bold red]❌ Path does not exist or is not a directory:[/bold red] {local_path}")
        sys.exit(1)

    console.print(f"[yellow]ℹ️  Using local repository at:[/yellow] {local_path}")
    return local_path

def ensure_node_repo(local_path: str):
    """Fail fast when the target repository is not a Node.js project."""
    if not os.path.exists(os.path.join(local_path, "package.json")):
        console.print("[bold red]❌ This runner supports Node.js repositories only. No package.json found.[/bold red]")
        sys.exit(1)

def check_git_safety(local_path: str):
    """Warn before mutating the user's working tree.

    The agent applies diffs and uses `git reset --hard` / `git clean -fd` to revert
    failed attempts, so it needs a git repo and a clean tree to avoid losing work.
    """
    is_git = os.path.isdir(os.path.join(local_path, ".git"))
    if not is_git:
        console.print(
            "[bold yellow]⚠️  This folder is not a git repository.[/bold yellow] "
            "Failed attempts cannot be auto-reverted, so changes may be left behind."
        )
        confirm = Prompt.ask("Continue anyway?", choices=["y", "n"], default="n")
        if confirm != "y":
            sys.exit(0)
        return

    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=local_path, capture_output=True, text=True
    )
    if status.stdout.strip():
        console.print(
            "[bold yellow]⚠️  You have uncommitted changes.[/bold yellow] "
            "The agent's revert step (`git reset --hard`) will DISCARD them if a fix attempt fails."
        )
        confirm = Prompt.ask("Continue anyway?", choices=["y", "n"], default="n")
        if confirm != "y":
            console.print("[dim]Commit or stash your changes first, then re-run.[/dim]")
            sys.exit(0)

# --- 3. MAIN EXECUTION LOGIC ---
def main():
    console.print(Panel.fit("[bold blue]🤖 AGENTIC PR BUILDER: AUTONOMOUS BUG FIXER (Node.js)[/bold blue]", border_style="blue"))

    # Check API Key
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        console.print("[bold red]❌ API Key is missing! Set OPENAI_API_KEY in your .env file.[/bold red]")
        sys.exit(1)

    # Get User Inputs
    console.print("\n[bold cyan]📁 STEP 1: TARGET REPOSITORY[/bold cyan]")
    repo_input = Prompt.ask("Paste the LOCAL path to your Node.js repo (e.g., C:\\Users\\you\\my-app)").strip()
    if not repo_input:
        console.print("[bold red]❌ Repo path is required. Exiting.[/bold red]")
        sys.exit(1)

    console.print("\n[bold cyan]🐛 STEP 2: ISSUE DESCRIPTION[/bold cyan]")
    console.print("[dim]Paste the exact issue text (Press Enter twice to finish):[/dim]")
    issue_lines = []
    while True:
        line = input()
        if line == "":
            break
        issue_lines.append(line)
    issue_description = "\n".join(issue_lines)
    
    if not issue_description.strip():
        console.print("[bold red]❌ Issue description is required. Exiting.[/bold red]")
        sys.exit(1)

    local_repo_path = ""

    try:
        # Prepare Workspace
        console.print("\n[bold cyan]📦 STEP 3: PREPARING WORKSPACE[/bold cyan]")
        local_repo_path = resolve_local_repo(repo_input)
        ensure_node_repo(local_repo_path)
        check_git_safety(local_repo_path)

        # Handover to Agent
        console.print("\n[bold cyan]🧠 STEP 4: HANDING OVER TO THE AGENT[/bold cyan]")
        
        # Smart base_url detection: Use GitHub Models if using a GitHub PAT, otherwise use default OpenAI
        base_url = os.environ.get("OPENAI_BASE_URL")
        if not base_url and api_key.startswith("ghp_"):
            base_url = "https://models.inference.ai.azure.com"

        agent = AgentOrchestrator(
            repo_path=local_repo_path, 
            api_key=api_key, 
            base_url=base_url 
        )
        
        # Start the Autonomous Loop
        agent.run(issue_description)
        
    except KeyboardInterrupt:
        console.print("\n[bold yellow]🛑 Agent stopped manually by user (Ctrl+C).[/bold yellow]")
    except Exception as e:
        console.print(f"\n[bold red]❌ A fatal error occurred: {e}[/bold red]")
    finally:
        # NOTE: We operate on the user's own local repo, so we never delete it.
        # Any applied fix stays in their working tree for them to review with `git diff`.
        if local_repo_path:
            console.print(f"\n[dim]♻️  Changes (if any) are in your working tree at: {local_repo_path}[/dim]")
            console.print("[dim]   Review them with `git diff`, then commit or `git checkout .` to discard.[/dim]")

    console.print("\n[bold green]🎯 Mission Accomplished. Exiting program.[/bold green]")

if __name__ == "__main__":
    main()
