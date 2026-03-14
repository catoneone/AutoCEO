"""
main.py — CLI entry point for the AutoCEO Orchestration System.
Parses arguments, initializes the system, and runs the agent loop.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from utils import setup_logging


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="autoceo",
        description=(
            "Autonomous AutoCEO Orchestration System — "
            "A self-organizing team of AI agents that achieves your goal."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py --goal "Analyze the competitive landscape of LLM providers"
  python main.py --goal "Write a technical blog post about RAG systems" --max-rounds 5
  python main.py --goal "Create a business plan for a SaaS startup" --model claude-opus-4-5
        """,
    )

    parser.add_argument(
        "--goal",
        type=str,
        required=True,
        help="The objective the AI organization should achieve.",
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=10,
        metavar="N",
        help="Maximum pipeline loop iterations (default: 10).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="claude-opus-4-6",
        help="Model to use for roles and Founder (default: claude-opus-4-6).",
    )
    parser.add_argument(
        "--backend",
        type=str,
        default=None,
        choices=["claude_code", "anthropic", "openai_compat"],
        help="LLM backend. Auto-detected if not set: openai_compat (API_BASE_URL+API_KEY), anthropic (ANTHROPIC_API_KEY), or claude_code (default).",
    )
    parser.add_argument(
        "--api-base-url",
        type=str,
        default=None,
        help="Base URL for OpenAI-compatible API (e.g. https://api.deepseek.com).",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        help="API key for OpenAI-compatible API.",
    )
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        default=False,
        help="Abort the pipeline immediately if any role fails.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        default=False,
        help="Disable Rich terminal formatting (plain text output).",
    )
    parser.add_argument(
        "--output-file",
        type=str,
        default=None,
        metavar="FILE",
        help="Write the final output to this file (in addition to terminal).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        default=False,
        help="Resume from the last saved round state.",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity (default: WARNING).",
    )

    return parser.parse_args()


async def async_main(args: argparse.Namespace) -> str:
    """Async entry point."""
    import os

    # Set model environment variables before importing Config
    os.environ.setdefault("CLAUDE_MODEL", args.model)
    os.environ.setdefault("FOUNDER_MODEL", args.model)

    # Import here so env vars are set first
    from config import Config
    from loop_controller import LoopController

    config = Config(
        model_override=args.model,
        backend=args.backend,
        api_base_url=args.api_base_url,
        api_key=args.api_key,
    )
    setup_logging(args.log_level)

    controller = LoopController(
        config=config,
        fail_fast=args.fail_fast,
        no_color=args.no_color,
    )

    # Handle resume mode
    if args.resume:
        from storage import Storage
        storage = Storage(config.ROUNDS_DIR)
        latest_round = storage.get_latest_round_number()
        if latest_round > 0:
            print(
                f"[Resume] Found {latest_round} saved round(s). "
                "Resuming is handled by the LoopController reading saved state."
            )

    state = await controller.run(goal=args.goal, max_rounds=args.max_rounds)

    # Extract final output
    if state.status == "done" and state.final_output:
        final_output = state.final_output
    elif state.status == "max_rounds_reached":
        final_output = (
            f"Maximum rounds ({args.max_rounds}) reached without the goal being "
            "declared complete by the Founder Agent.\n"
            "Review the round results saved to disk for partial outputs."
        )
    elif state.status == "error":
        final_output = (
            "The orchestration system encountered an error. "
            "Check the logs for details."
        )
    else:
        final_output = state.final_output or "No output produced."

    return final_output


def main() -> None:
    """Synchronous CLI entry point."""
    args = parse_args()

    try:
        final_output = asyncio.run(async_main(args))
    except KeyboardInterrupt:
        print("\n\n[Interrupted] The agent loop was stopped by the user.", file=sys.stderr)
        sys.exit(130)
    except SystemExit:
        raise
    except Exception as exc:
        print(f"\n[FATAL ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        logging.exception("Fatal error in main()")
        sys.exit(1)

    # Write to output file if requested
    if args.output_file and final_output:
        output_path = Path(args.output_file)
        try:
            output_path.write_text(final_output, encoding="utf-8")
            print(f"\nFinal output written to: {output_path}", file=sys.stderr)
        except OSError as exc:
            print(f"\n[WARNING] Could not write to {args.output_file}: {exc}", file=sys.stderr)

    # Exit code: 0 for success/done, 1 for error/incomplete
    sys.exit(0)


if __name__ == "__main__":
    main()
