"""
AutoCEO — unified entry point.

Modes:
  python main.py --goal "..."                  # CLI (default)
  python main.py --goal "..." --tui            # Interactive TUI
  python main.py --telegram                    # Telegram bot
  python main.py --list-companies              # List companies
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="autoceo",
        description="AutoCEO — A self-organizing team of AI agents.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            '  python main.py --goal "Analyze LLM providers"\n'
            '  python main.py --goal "Write a blog" --company my-blog --tui\n'
            "  python main.py --telegram\n"
            "  python main.py --list-companies\n"
        ),
    )

    # Mode selection
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--tui", action="store_true", help="Interactive terminal UI")
    mode.add_argument("--telegram", action="store_true", help="Start Telegram bot")
    mode.add_argument("--list-companies", action="store_true", help="List all companies and exit")

    # Common options
    p.add_argument("--goal", type=str, default=None)
    p.add_argument("--company", type=str, default=None, metavar="ID")
    p.add_argument("--max-rounds", type=int, default=10, metavar="N")
    p.add_argument("--model", type=str, default="claude-opus-4-6")
    p.add_argument("--backend", type=str, default=None, choices=["claude_code", "anthropic", "openai_compat"])
    p.add_argument("--api-base-url", type=str, default=None)
    p.add_argument("--api-key", type=str, default=None)
    p.add_argument("--fail-fast", action="store_true")
    p.add_argument("--no-color", action="store_true")
    p.add_argument("--output-file", type=str, default=None, metavar="FILE")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--log-level", type=str, default="WARNING", choices=["DEBUG", "INFO", "WARNING", "ERROR"])

    return p.parse_args()


# -- List companies ----------------------------------------------------

def list_companies() -> None:
    companies_dir = Path(__file__).parent / "workspace" / "companies"
    if not companies_dir.exists():
        print("No companies found.")
        return
    dirs = sorted(d for d in companies_dir.iterdir() if d.is_dir())
    if not dirs:
        print("No companies found.")
        return

    print(f"{'Company ID':<45} {'Rounds':<8} {'Agents':<8} {'Profile'}")
    print("-" * 90)
    for d in dirs:
        rd = d / "rounds"
        ad = rd / "agents"
        n_rounds = len(list(rd.glob("round_*.json"))) if rd.exists() else 0
        n_agents = len([a for a in ad.iterdir() if a.is_dir()]) if ad.exists() else 0
        profile = ""
        pp = rd / "company_profile.json"
        if pp.exists():
            try:
                data = json.loads(pp.read_text())
                profile = data.get("name", "") or data.get("mission", "")[:40]
            except Exception:
                pass
        print(f"{d.name:<45} {n_rounds:<8} {n_agents:<8} {profile}")


# -- Helpers -----------------------------------------------------------

def _build_config(args: argparse.Namespace):
    os.environ.setdefault("CLAUDE_MODEL", args.model)
    os.environ.setdefault("FOUNDER_MODEL", args.model)

    from core.config import Config
    return Config(
        model_override=args.model,
        backend=args.backend,
        api_base_url=args.api_base_url,
        api_key=args.api_key,
        company_id=args.company,
        goal=args.goal,
    )


# -- CLI mode ----------------------------------------------------------

async def run_cli(args: argparse.Namespace) -> str:
    from core.utils import setup_logging
    from engine.loop_controller import LoopController

    config = _build_config(args)
    setup_logging(args.log_level)
    print(f"[Company] {config.COMPANY_ID}  →  {config.COMPANY_DIR}", file=sys.stderr)

    controller = LoopController(config=config, fail_fast=args.fail_fast, no_color=args.no_color)

    if args.resume:
        from storage.round_store import RoundStore
        n = RoundStore(config.ROUNDS_DIR).get_latest_round_number()
        if n > 0:
            print(f"[Resume] {n} saved round(s).", file=sys.stderr)

    state = await controller.run(goal=args.goal, max_rounds=args.max_rounds)

    if state.status == "done" and state.final_output:
        return state.final_output
    if state.status == "max_rounds_reached":
        return f"Max rounds ({args.max_rounds}) reached."
    if state.status == "error":
        return "Error — check logs."
    return state.final_output or "No output."


# -- TUI mode ----------------------------------------------------------

def run_tui(args: argparse.Namespace) -> None:
    from core.utils import setup_logging
    from ui.tui import AutoCEOApp

    config = _build_config(args)
    setup_logging(args.log_level)

    app = AutoCEOApp(goal=args.goal, config=config)
    app._run_params = {
        "config": config,
        "goal": args.goal,
        "max_rounds": args.max_rounds,
        "fail_fast": args.fail_fast,
    }
    app.run()


# -- Telegram mode -----------------------------------------------------

def run_telegram(args: argparse.Namespace) -> None:
    from ui.telegram_bot import main as telegram_main
    telegram_main()


# -- Entry point -------------------------------------------------------

def main() -> None:
    args = parse_args()

    if args.list_companies:
        list_companies()
        sys.exit(0)

    if args.telegram:
        run_telegram(args)
        sys.exit(0)

    if not args.goal:
        print("Error: --goal is required (unless --telegram or --list-companies).", file=sys.stderr)
        sys.exit(1)

    if args.tui:
        run_tui(args)
        sys.exit(0)

    # Default: CLI mode
    try:
        output = asyncio.run(run_cli(args))
    except KeyboardInterrupt:
        print("\n[Interrupted]", file=sys.stderr)
        sys.exit(130)
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[FATAL] {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.output_file and output:
        Path(args.output_file).write_text(output, encoding="utf-8")
        print(f"Written to: {args.output_file}", file=sys.stderr)

    sys.exit(0)


if __name__ == "__main__":
    main()
