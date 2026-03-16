"""Telegram bot interface for AutoCEO."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from core.config import Config
from core.utils import setup_logging
from engine.loop_controller import LoopController
from storage.round_store import RoundStore
from ui.telegram import TelegramUI

logger = logging.getLogger(__name__)

# Per-chat state
_chats: dict[int, dict] = {}


def _state(chat_id: int) -> dict:
    if chat_id not in _chats:
        _chats[chat_id] = {"company_id": None, "controller": None, "task": None, "goal": None}
    return _chats[chat_id]


# -- Commands ----------------------------------------------------------

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "🏢 *AutoCEO*\n\n"
        "/new `<goal>` — Create company & start\n"
        "/list — List companies\n"
        "/company `<id>` — Switch company\n"
        "/status — Run status\n"
        "/stop — Stop run\n\n"
        "Or send a message to give CEO feedback.",
        parse_mode="Markdown",
    )


async def cmd_new(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cid = update.effective_chat.id
    s = _state(cid)

    goal = " ".join(context.args) if context.args else ""
    if not goal:
        await update.message.reply_text("Usage: /new `<goal>`", parse_mode="Markdown")
        return
    if s["task"] and not s["task"].done():
        await update.message.reply_text("A run is active. /stop first.")
        return

    cfg = Config(goal=goal)
    s["company_id"] = cfg.COMPANY_ID
    s["goal"] = goal

    await update.message.reply_text(
        f"🆕 Company: `{cfg.COMPANY_ID}`\n🎯 {goal}\n\nStarting...",
        parse_mode="Markdown",
    )

    async def send(text: str, parse_mode: str = "Markdown") -> None:
        try:
            await context.bot.send_message(chat_id=cid, text=text, parse_mode=parse_mode)
        except Exception as e:
            logger.warning("Send failed: %s", e)

    ui = TelegramUI(send_func=send)
    ctrl = LoopController(config=cfg, ui=ui)
    s["controller"] = ctrl
    s["task"] = asyncio.create_task(_run(ctrl, goal, 10, send))


async def _run(ctrl: LoopController, goal: str, max_rounds: int, send) -> None:
    try:
        state = await ctrl.run(goal=goal, max_rounds=max_rounds)
        if state.status == "done":
            await send("✅ Run completed.")
        elif state.status == "max_rounds_reached":
            await send(f"⚠️ Max rounds ({max_rounds}) reached.")
        else:
            await send(f"Run ended: {state.status}")
    except asyncio.CancelledError:
        await send("🛑 Cancelled.")
    except Exception as exc:
        logger.exception("Loop error")
        await send(f"❌ {type(exc).__name__}: {exc}")


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cdir = Path(__file__).parent.parent / "workspace" / "companies"
    if not cdir.exists():
        await update.message.reply_text("No companies.")
        return
    dirs = sorted(d for d in cdir.iterdir() if d.is_dir())
    if not dirs:
        await update.message.reply_text("No companies.")
        return

    lines = ["🏢 *Companies:*\n"]
    for d in dirs:
        rd = d / "rounds"
        n_r = len(list(rd.glob("round_*.json"))) if rd.exists() else 0
        ad = rd / "agents"
        n_a = len([a for a in ad.iterdir() if a.is_dir()]) if ad.exists() else 0
        info = ""
        pp = rd / "company_profile.json"
        if pp.exists():
            try:
                data = json.loads(pp.read_text())
                info = f" — {data.get('name', '') or data.get('mission', '')[:40]}"
            except Exception:
                pass
        lines.append(f"  `{d.name}`{info}\n    📊 {n_r} rounds, 👥 {n_a} agents")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cmd_company(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cid = update.effective_chat.id
    s = _state(cid)
    company = " ".join(context.args) if context.args else ""

    if not company:
        cur = s["company_id"]
        await update.message.reply_text(
            f"Current: `{cur}`" if cur else "No company. /list to browse.",
            parse_mode="Markdown",
        )
        return

    path = Path(__file__).parent.parent / "workspace" / "companies" / company
    if not path.exists():
        await update.message.reply_text(f"`{company}` not found.", parse_mode="Markdown")
        return

    s["company_id"] = company
    await update.message.reply_text(f"🏷 Switched to `{company}`", parse_mode="Markdown")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cid = update.effective_chat.id
    s = _state(cid)

    if not s["company_id"]:
        await update.message.reply_text("No company. /new or /company.")
        return

    cfg = Config(goal=s.get("goal", ""), company_id=s["company_id"])
    store = RoundStore(cfg.ROUNDS_DIR)
    n = store.get_latest_round_number()
    pipeline = store.load_latest_pipeline()
    profile = store.load_company_profile()

    lines = [f"📊 *`{s['company_id']}`*\n"]
    if profile and profile.name != "AutoCEO Corp":
        lines.append(f"🏢 {profile.name}")
    if profile and profile.mission:
        lines.append(f"🎯 {profile.mission}")
    lines.append(f"📈 Rounds: {n}")
    if pipeline:
        lines.append(f"🔗 Pipeline v{pipeline.version} — {len(pipeline.roles)} agents")
    running = s["task"] and not s["task"].done()
    lines.append(f"\n{'🟢 Running' if running else '⚪ Idle'}")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = _state(update.effective_chat.id)
    if s["task"] and not s["task"].done():
        s["task"].cancel()
        await update.message.reply_text("🛑 Stopping...")
    else:
        await update.message.reply_text("No active run.")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cid = update.effective_chat.id
    s = _state(cid)
    text = (update.message.text or "").strip()
    if not text:
        return

    ctrl = s.get("controller")
    if ctrl and s["task"] and not s["task"].done():
        ctrl.inject_user_feedback(text)
        await update.message.reply_text(f"💬 Sent to CEO: _{text}_", parse_mode="Markdown")
    else:
        await update.message.reply_text("No active run. /new to start.")


# -- Main --------------------------------------------------------------

def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("Error: TELEGRAM_BOT_TOKEN required.", file=sys.stderr)
        sys.exit(1)

    setup_logging(os.environ.get("LOG_LEVEL", "WARNING"))
    print("Starting AutoCEO Telegram bot...")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("new", cmd_new))
    app.add_handler(CommandHandler("list", cmd_list))
    app.add_handler(CommandHandler("company", cmd_company))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
