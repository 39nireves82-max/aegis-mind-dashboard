import asyncio
import os
import sys
import signal
import argparse
import logging
import json
import csv
import uuid
import html
import re
from collections import deque
import yfinance as yf
from dotenv import load_dotenv
from pathlib import Path
from datetime import datetime, timezone

import time
from contextlib import contextmanager

class JournalLock:
    """Prozesssicheres File-Locking für parallele Dateizugriffe (Auflage 10)."""
    def __init__(self, journal_path: Path, timeout: float = 3.0):
        self.lock_file = journal_path.with_suffix(".lock")
        self.timeout = timeout

    def __enter__(self):
        start_time = time.time()
        while True:
            try:
                with open(self.lock_file, "x"):
                    break
            except FileExistsError:
                if time.time() - start_time >= self.timeout:
                    logging.warning(f"File-Lock Timeout ({self.timeout}s) für {self.lock_file.name}! Übernehme Lock.")
                    break
                time.sleep(0.05)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.lock_file.exists():
            try:
                self.lock_file.unlink()
            except OSError:
                pass

# Dual-Track .env-Suchkaskade (EXECUTOR_ENV_FILE vs. Lokal vs. RSI Bot Nachbarordner)
script_dir = Path(__file__).resolve().parent
local_env = script_dir / ".env"
rsi_env = script_dir.parent / "RSI Bot" / ".env"
executor_env_file_raw = os.getenv("EXECUTOR_ENV_FILE", "").strip(" \r\n\"'")

if executor_env_file_raw:
    custom_env_path = Path(executor_env_file_raw)
    if not custom_env_path.is_absolute():
        custom_env_path = script_dir / custom_env_path
    if custom_env_path.exists():
        load_dotenv(dotenv_path=custom_env_path, override=True)
else:
    if local_env.exists():
        load_dotenv(dotenv_path=local_env, override=False)
    elif rsi_env.exists():
        load_dotenv(dotenv_path=rsi_env, override=False)
    else:
        load_dotenv(override=False)

from abc import ABC, abstractmethod
import aiohttp

try:
    import MetaTrader5 as mt5
    MT5_AVAILABLE = True
except ImportError:
    mt5 = None
    MT5_AVAILABLE = False

# Dynamische Einbindung der bestehenden RESONO-Schnittstellen
try:
    from resono import evaluate_fleet, evaluate_ftmo_risk, evaluate_account_risk
    try:
        from resono import evaluate_darwinex_risk
    except ImportError:
        evaluate_darwinex_risk = evaluate_ftmo_risk
except ImportError:
    # Fallback-Mock für den isolierten Testlauf, falls resono.py nicht im exakten Pfad liegt
    def evaluate_fleet(*args, **kwargs):
        return {
            "status": "ALLOWED",
            "allocations": [{"max_contracts": 1, "status_code": "ALLOWED", "ui_reason": "Mocked Fleet Freigabe"}]
        }

    def evaluate_ftmo_risk(*args, **kwargs):
        return {
            "status": "ALLOWED",
            "allowed": True,
            "max_lots": 1.0,
            "status_code": "ALLOWED",
            "ui_reason": "Mocked FTMO Freigabe"
        }

    def evaluate_darwinex_risk(*args, **kwargs):
        return {
            "status": "ALLOWED",
            "allowed": True,
            "zone": "GREEN",
            "max_lots": 1.0,
            "status_code": "GREEN_FULL",
            "daily_buffer_usd": 1000.0,
            "effective_buffer": 1000.0,
            "effective_threshold_usd": 9000.0,
            "allocated_risk_usd": 50.0,
            "ui_badge": "🟢 Freigegeben (1.00 Lots)",
            "ui_reason": "Mocked Darwinex Freigabe"
        }

    def evaluate_account_risk(*args, **kwargs):
        return {
            "status": "ALLOWED",
            "allowed": True,
            "max_contracts": 1,
            "status_code": "ALLOWED",
            "ui_reason": "Mocked Account Freigabe"
        }


_DARWINEX_CANONICAL_MAP = {
    "GC": "XAUUSD", "GC=F": "XAUUSD", "MGC": "XAUUSD", "MGC=F": "XAUUSD",
    "XAUUSD": "XAUUSD", "GOLD": "XAUUSD",
    "CL": "XTIUSD", "CL=F": "XTIUSD", "MCL": "XTIUSD", "MCL=F": "XTIUSD",
    "XTIUSD": "XTIUSD", "USOUSD": "XTIUSD", "WTI": "XTIUSD", "USOIL": "XTIUSD",
    "NQ": "NDX", "NQ=F": "NDX", "MNQ": "NDX", "MNQ=F": "NDX",
    "NDX": "NDX", "US100": "NDX", "NAS100": "NDX", "USTEC": "NDX",
}


def _normalize_darwinex_symbol(symbol: str) -> str:
    """Übersetzt Scanner-, Journal- oder Broker-Symbole in den kanonischen Darwinex-Basisnamen."""
    raw = "".join(str(symbol or "").split()).upper()
    if not raw:
        return ""
    if raw in _DARWINEX_CANONICAL_MAP:
        return _DARWINEX_CANONICAL_MAP[raw]

    cleaned = raw
    changed = True
    while changed:
        changed = False
        if cleaned in _DARWINEX_CANONICAL_MAP:
            return _DARWINEX_CANONICAL_MAP[cleaned]
        for suffix in ("=X", "=F", ".PRO", ".RAW", ".CASH", ".P", "+"):
            if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
                cleaned = cleaned[:-len(suffix)]
                changed = True
                break

    if cleaned in _DARWINEX_CANONICAL_MAP:
        return _DARWINEX_CANONICAL_MAP[cleaned]

    for suffix in ("M", "C"):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
            candidate = cleaned[:-len(suffix)]
            if candidate in _DARWINEX_CANONICAL_MAP:
                return _DARWINEX_CANONICAL_MAP[candidate]
            if len(candidate) == 6 and candidate.isalpha():
                return candidate

    return cleaned
def _parse_float_safe(val, fallback: float = 0.0) -> float:
    if val is None:
        return fallback
    try:
        parsed = float(str(val).strip())
        return parsed if parsed > 0.0 else fallback
    except (ValueError, TypeError):
        return fallback
def get_point_value(symbol: str, contract: str = "") -> float:
    sym_upper = str(symbol).strip().upper()
    if "=X" in sym_upper or "DX-Y" in sym_upper or str(contract).strip().title() == "Lot":
        return 100000.0
        
    clean_sym = sym_upper.split()[0].replace("=F", "")
    
    POINT_VALUES = {
        "MNQ": 2.0, "NQ": 2.0,
        "MES": 5.0, "ES": 5.0,
        "MYM": 0.5, "YM": 0.5,
        "M2K": 5.0, "RTY": 5.0,
        "MGC": 10.0, "GC": 10.0,
        "SIL": 10.0, "SI": 10.0,
        "MCL": 100.0, "CL": 100.0,
        "QG": 2500.0, "NG": 2500.0,
        "MHG": 250.0, "HG": 250.0,
        "M6E": 12500.0, "6E": 12500.0
        
    }
    return POINT_VALUES.get(clean_sym, 1.0)

def get_effective_forex_risk_pts(symbol: str, raw_pts: float, current_price: float, fx_usd_eur: float = 1.0) -> float:
    sym_upper = str(symbol).strip().upper().replace(" ", "").replace("=X", "")
    c_price = float(current_price) if current_price and float(current_price) > 0.0 else 1.0
    fx = float(fx_usd_eur) if fx_usd_eur and float(fx_usd_eur) > 0.0 else 1.0
    
    if sym_upper in ["USDJPY", "USDCAD", "USDCHF"]:
        return raw_pts / c_price
    elif sym_upper == "EURJPY":
        return (raw_pts / c_price) / fx
    else:
        return raw_pts

# Konfiguration laden
NODE_ORIGIN = os.getenv("NODE_ORIGIN", "NETCUP-EXEC").strip()
EXECUTOR_USER = os.getenv("EXECUTOR_USER", "admin").strip() or "admin"
EXECUTOR_MODE = os.getenv("EXECUTOR_MODE", "DRY_RUN")
TELEMETRY_ENDPOINT_URL = os.getenv("TELEMETRY_ENDPOINT_URL", "").strip(" \r\n\"'")
TELEMETRY_SECRET_TOKEN = os.getenv("TELEMETRY_SECRET_TOKEN", "").strip(" \r\n\"'")
EXECUTOR_POLLING_INTERVAL = int(os.getenv("EXECUTOR_POLLING_INTERVAL", "10"))
EXECUTOR_KILL_SWITCH = os.getenv("EXECUTOR_KILL_SWITCH", "KILL_SWITCH")
KILL_SWITCH_PATH = Path(EXECUTOR_KILL_SWITCH)
if not KILL_SWITCH_PATH.is_absolute():
    KILL_SWITCH_PATH = script_dir / KILL_SWITCH_PATH
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "dummy_token")
OPS_TELEGRAM_BOT_TOKEN = os.getenv("OPS_TELEGRAM_BOT_TOKEN", "").strip()
if not OPS_TELEGRAM_BOT_TOKEN:
    OPS_TELEGRAM_BOT_TOKEN = TELEGRAM_BOT_TOKEN
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "dummy_chat_id")
NT8_HOST = os.getenv("NT8_HOST", "127.0.0.1")
NT8_PORT = int(os.getenv("NT8_PORT", "50005"))
NT8_ACCOUNT = os.getenv("NT8_ACCOUNT", "").strip()
NT8_EXECUTION_TIMEOUT = float(os.getenv("NT8_EXECUTION_TIMEOUT", "5.0"))

# MT5 Konfiguration
MT5_LOGIN_STR = os.getenv("MT5_LOGIN", "")
MT5_LOGIN = int(MT5_LOGIN_STR) if MT5_LOGIN_STR.isdigit() else 0
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")
MT5_SERVER = os.getenv("MT5_SERVER", "")
MT5_PATH = os.getenv("MT5_PATH", "")


def _parse_env_bool(var_name: str, default: bool) -> bool:
    raw = os.getenv(var_name)
    if raw is None:
        return default
    norm = str(raw).strip().lower()
    if norm in ("true", "1", "yes", "on"):
        return True
    if norm in ("false", "0", "no", "off"):
        return False
    return default


# Dual-Track Steuer-Flags
NT8_ENABLED = _parse_env_bool("NT8_ENABLED", default=(EXECUTOR_USER == "admin" or bool(NT8_ACCOUNT)))
MT5_ENABLED = _parse_env_bool("MT5_ENABLED", default=True)
OPS_LISTENER_ENABLED = _parse_env_bool("OPS_LISTENER_ENABLED", default=(EXECUTOR_USER == "admin"))
EXECUTOR_SIGNALS_DIR = os.getenv("EXECUTOR_SIGNALS_DIR", "").strip(" \r\n\"'")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] EXECUTOR: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)

_TELEGRAM_BOT_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


def _mask_sensitive_text(text: str) -> str:
    if not text:
        return "" if text is None else str(text)
    masked = str(text)
    masked = _TELEGRAM_BOT_TOKEN_RE.sub("bot***REDACTED***", masked)
    for secret_val in (
        TELEGRAM_BOT_TOKEN,
        OPS_TELEGRAM_BOT_TOKEN,
        TELEMETRY_SECRET_TOKEN,
        MT5_PASSWORD,
        os.getenv("DARWINEX_MT5_PASSWORD", ""),
    ):
        if secret_val:
            secret_str = str(secret_val)
            if len(secret_str) > 4 and secret_str not in ("dummy_token", "dummy_chat_id"):
                masked = masked.replace(secret_str, "***REDACTED***")
    return masked


class SecretMaskingFilter(logging.Filter):
    """Globaler Log-Filter zur Maskierung von Telegram-Bot-Tokens und Klartext-Secrets."""
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted_msg = record.getMessage()
            record.msg = _mask_sensitive_text(formatted_msg)
            record.args = ()
        except Exception:
            record.msg = _mask_sensitive_text(str(record.msg))
            record.args = ()
        return True


_secret_masking_filter = SecretMaskingFilter()
_root_logger = logging.getLogger()
_root_logger.addFilter(_secret_masking_filter)
for _handler in _root_logger.handlers:
    _handler.addFilter(_secret_masking_filter)


class TelegramReporter:
    """Asynchrones 4-Stufen-Telegram-Meldenetz (HTML)."""
    DAEMON_PREFIX = "⚙️ <b>Dämon (INVARIX)</b>\n"

    @staticmethod
    def resolve_provider_tag(*hints: str) -> str:
        blob = " ".join(str(h or "").strip().lower() for h in hints if h is not None)
        if "darwinex" in blob:
            return "[DARWINEX]"
        if "ftmo" in blob:
            return "[FTMO]"
        if any(kw in blob for kw in ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")):
            return "[MFFU EOD]"
        if "apex" in blob:
            return "[APEX]"
        if EXECUTOR_USER == "admin_darwinex":
            return "[DARWINEX]"
        return "[INVARIX]"

    @classmethod
    def resolve_provider_name(cls, *hints: str) -> str:
        tag = cls.resolve_provider_tag(*hints)
        if tag == "[DARWINEX]":
            return "Darwinex"
        if tag == "[FTMO]":
            return "FTMO"
        if tag == "[MFFU EOD]":
            return "MFFU EOD"
        if tag == "[APEX]":
            return "Apex"
        return "INVARIX"

    @classmethod
    def build_daemon_prefix(cls, *hints: str, exec_mode: str = "") -> str:
        provider_name = cls.resolve_provider_name(*hints)
        norm_mode = str(exec_mode or "").strip().upper()
        if norm_mode in ("LIVE_AUTO", "VOLLAUTO"):
            return f"⚙️ <b>Dämon ({provider_name}) · Vollauto</b>\n"
        if norm_mode in ("SEMI_AUTO", "SEMI-AUTO", "SEMIAUTO"):
            return f"🟡 <b>Dämon ({provider_name}) · Semi-Auto</b>\n"
        if norm_mode in ("CO_PILOT", "CO-PILOT", "COPILOT"):
            return f"🔵 <b>Dämon ({provider_name}) · Co-Pilot</b>\n"
        return f"⚙️ <b>Dämon ({provider_name})</b>\n"

    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id
        self.base_url = f"https://api.telegram.org/bot{self.token}/sendMessage"

    async def send_message(self, message: str):
        if self.token == "dummy_token":
            logging.info(f"TELEGRAM MOCK: \n{message}")
            return

        payload = {
            "chat_id": self.chat_id,
            "text": message,
            "parse_mode": "HTML"
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(self.base_url, json=payload) as response:
                    if response.status != 200:
                        logging.error(f"Telegram API Error: {await response.text()}")
        except Exception as e:
            logging.error(f"Fehler beim Senden der Telegram-Nachricht: {e}")

    async def send_message_with_keyboard(self, message: str, inline_keyboard: list) -> dict | None:
        if self.token == "dummy_token":
            logging.info(f"TELEGRAM MOCK (KEYBOARD):\n{message}\nKeyboard: {inline_keyboard}")
            return {"ok": True, "result": {"message_id": 0}}

        payload = {
            "chat_id": self.chat_id,
            "text": message,
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": inline_keyboard}
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(self.base_url, json=payload) as response:
                    if response.status == 200:
                        return await response.json()
                    logging.error(f"Telegram API Error (send_message_with_keyboard): {await response.text()}")
                    return None
        except Exception as e:
            logging.error(f"Fehler beim Senden der Telegram-Nachricht mit Keyboard: {e}")
            return None

    async def edit_message_after_action(self, chat_id: str, message_id: int, new_text: str) -> bool:
        if self.token == "dummy_token" or not message_id:
            logging.info(f"TELEGRAM MOCK (EDIT msg_id={message_id}):\n{new_text}")
            return True

        edit_url = f"https://api.telegram.org/bot{self.token}/editMessageText"
        payload = {
            "chat_id": str(chat_id),
            "message_id": int(message_id),
            "text": new_text,
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": []}
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(edit_url, json=payload) as response:
                    if response.status == 200:
                        return True
                    logging.error(f"Telegram API Error (editMessageText): {await response.text()}")
                    return False
        except Exception as e:
            logging.error(f"Fehler beim Bearbeiten der Telegram-Nachricht: {e}")
            return False

    async def answer_callback_query(self, callback_query_id: str, text: str = "", show_alert: bool = False) -> bool:
        if self.token == "dummy_token" or not callback_query_id:
            return True

        answer_url = f"https://api.telegram.org/bot{self.token}/answerCallbackQuery"
        payload = {
            "callback_query_id": str(callback_query_id),
            "text": str(text)[:200],
            "show_alert": bool(show_alert)
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(answer_url, json=payload) as response:
                    if response.status == 200:
                        return True
                    logging.warning(f"Telegram API Warning (answerCallbackQuery): {await response.text()}")
                    return False
        except Exception as e:
            logging.warning(f"Fehler bei answerCallbackQuery: {e}")
            return False

    async def report_step_1_signal(
        self,
        symbol: str,
        direction: str,
        resono_status: str,
        account_type: str,
        account_display: str = "",
        exec_mode: str = "",
    ):
        prefix = self.build_daemon_prefix(account_type, account_display, exec_mode=exec_mode)
        clean_display = str(account_display or "").strip()
        konto_str = f"<code>{html.escape(clean_display)}</code>" if clean_display else html.escape(str(account_type))
        msg = f"{prefix}🔍 <b>Stufe 1: Signal & Risiko-Check</b>\nTicker: {symbol} | {direction}\nKonto: {konto_str}\nRESONO: <code>{resono_status}</code>"
        await self.send_message(msg)

    async def report_step_2_order(self, account_id: str, symbol: str, qty: float, entry: float, sl: float, tp: float, exec_mode: str = ""):
        prefix = self.build_daemon_prefix(account_id, exec_mode=exec_mode)
        msg = f"{prefix}⚡ <b>Stufe 2: Order Platziert</b>\nKonto: {account_id}\nAsset: {symbol} | Qty: {qty}\nEntry: {entry} | SL: {sl} | TP: {tp}"
        await self.send_message(msg)

    async def report_step_3_ghost(self, account_id: str, order_id: str):
        prefix = self.build_daemon_prefix(account_id)
        msg = f"{prefix}🧹 <b>Stufe 3: Ghost-Order Säuberung</b>\nKonto: {account_id}\nVerwaiste OCO-Order storniert: <code>{order_id}</code>"
        await self.send_message(msg)

    async def report_step_4_alert(self, alert_msg: str):
        prefix = self.build_daemon_prefix(alert_msg)
        msg = f"{prefix}🚨 <b>Stufe 4: SYSTEM-ALARM / KILL SWITCH</b>\n{alert_msg}"
        await self.send_message(msg)

    async def report_step_2b_trailing(
        self,
        account_id: str,
        symbol: str,
        old_sl: float,
        new_sl: float,
        current_risk_eur: float,
        currency_symbol: str = "€",
        position_scope: str = "",
        current_price: float = 0.0,
        current_r: float | None = None,
        symbol_hint: str = "",
        exec_mode: str = "",
        unrealized_pnl: float | None = None,
    ):
        prefix = self.build_daemon_prefix(account_id, exec_mode=exec_mode)
        curr = str(currency_symbol or "€").strip() or "€"
        if float(current_risk_eur) <= 0.0:
            risk_str = f"0.00 {curr} (Risk-Free)"
        else:
            risk_str = f"{float(current_risk_eur):.2f} {curr}"

        scope_clean = str(position_scope or "").strip()
        scope_line = f"\nPosition: <b>{html.escape(scope_clean)}</b>" if scope_clean else ""

        kurs_line = ""
        px_val = _parse_float_safe(current_price, fallback=0.0)
        if px_val > 0.0:
            sym_ref = str(symbol_hint or symbol or "").strip()
            norm_ref = _normalize_darwinex_symbol(sym_ref) or sym_ref.upper().split()[0].replace("=X", "").replace("=F", "")
            if "JPY" in norm_ref:
                px_str = f"{px_val:.3f}"
            elif (
                len(norm_ref) == 6
                and norm_ref.isalpha()
                and not norm_ref.startswith(("XAU", "XTI", "XAG", "XBR", "XPT", "XPD"))
            ):
                px_str = f"{px_val:.5f}"
            else:
                px_str = f"{px_val:.2f}"

            parsed_r = None
            if current_r is not None and not isinstance(current_r, bool):
                try:
                    cand_r = float(current_r)
                    if cand_r == cand_r and cand_r not in (float("inf"), float("-inf")):
                        parsed_r = cand_r
                except (ValueError, TypeError):
                    parsed_r = None

            parsed_pnl = None
            if unrealized_pnl is not None and not isinstance(unrealized_pnl, bool):
                try:
                    cand_pnl = float(unrealized_pnl)
                    if cand_pnl == cand_pnl and cand_pnl not in (float("inf"), float("-inf")):
                        parsed_pnl = round(cand_pnl, 2)
                        if parsed_pnl == 0.0:
                            parsed_pnl = 0.0
                except (ValueError, TypeError):
                    parsed_pnl = None

            pnl_part = f"{parsed_pnl:+.2f} {curr}" if parsed_pnl is not None else ""
            if parsed_r is not None and parsed_pnl is not None:
                kurs_line = f"\nKurs: <b>{px_str} ({parsed_r:+.2f} R | {pnl_part})</b>"
            elif parsed_r is not None:
                kurs_line = f"\nKurs: <b>{px_str} ({parsed_r:+.2f} R)</b>"
            elif parsed_pnl is not None:
                kurs_line = f"\nKurs: <b>{px_str} ({pnl_part})</b>"
            else:
                kurs_line = f"\nKurs: <b>{px_str}</b>"

        msg = f"{prefix}🎯 <b>Stufe 2b: Trailing-Stop Modifiziert</b>\nKonto: <code>{account_id}</code>\nAsset: <code>{symbol}</code>{scope_line}{kurs_line}\nStop: <code>{old_sl}</code> ➔ <b>{new_sl}</b>\nRestrisiko: <b>{risk_str}</b>"
        await self.send_message(msg)

    async def report_step_2c_scale_out(
        self,
        account_id: str,
        symbol: str,
        sold_qty: float,
        exit_price: float,
        pnl_str: str,
        runner_qty: float,
        new_sl: float,
        runner_risk_eur: float,
        currency_symbol: str = "€",
        exec_mode: str = ""
    ):
        prefix = self.build_daemon_prefix(account_id, exec_mode=exec_mode)
        curr = str(currency_symbol or "€").strip() or "€"
        if float(runner_risk_eur) <= 0.0:
            risk_str = f"0.00 {curr} (Risk-Free)"
        else:
            risk_str = f"{float(runner_risk_eur):.2f} {curr}"

        def _fmt_qty(q) -> str:
            val = _parse_float_safe(q, fallback=0.0)
            if val <= 0.0:
                raw = str(q or "").strip()
                return raw if raw else "0"
            if abs(val - round(val)) < 1e-9:
                return str(int(round(val)))
            formatted = f"{val:.2f}".rstrip("0").rstrip(".")
            return formatted if formatted else "0"

        sold_str = _fmt_qty(sold_qty)
        runner_str = _fmt_qty(runner_qty)
        msg = (
            f"{prefix}⚖️ <b>Stufe 2c: Teilverkauf (Scale-Out) &amp; Net-BE</b>\n"
            f"• Konto: <code>{html.escape(str(account_id))}</code>\n"
            f"• Asset: <code>{html.escape(str(symbol))}</code>\n"
            f"• Teilverkauf: <b>{html.escape(sold_str)}</b> @ <b>{exit_price}</b>\n"
            f"• Realisierter Teil-PnL: <b>{html.escape(str(pnl_str))}</b>\n"
            f"• Verbleibender Runner: <b>{html.escape(runner_str)}</b>\n"
            f"• Neuer Stop-Loss: <b>{new_sl}</b>\n"
            f"• Restrisiko (Runner): <b>{html.escape(risk_str)}</b>"
        )
        await self.send_message(msg)

    async def report_step_flatten(self, account_id: str, symbol: str, exit_price: float, exit_reason: str, pnl_str: str, position_scope: str = "", exec_mode: str = ""):
        prefix = self.build_daemon_prefix(account_id, exec_mode=exec_mode)
        scope_clean = str(position_scope or "").strip()
        scope_line = f"\n• Position: <b>{html.escape(scope_clean)}</b>" if scope_clean else ""
        msg = f"{prefix}🛑 <b>HARD-FLATTEN VOLLZOGEN</b>\n• Konto: <code>{account_id}</code>\n• Asset: <code>{symbol}</code>{scope_line}\n• Exit-Kurs: <b>{exit_price}</b>\n• Grund: <i>{exit_reason}</i>\n• Realisierter PnL: <b>{pnl_str}</b>"
        await self.send_message(msg)

    async def report_step_3_broker_exit(self, account_id: str, symbol: str, exit_price: float, exit_reason: str, pnl_str: str, currency_symbol: str = "€", position_scope: str = "", exec_mode: str = ""):
        prefix = self.build_daemon_prefix(account_id, exec_mode=exec_mode)
        curr = str(currency_symbol or "€").strip() or "€"
        scope_clean = str(position_scope or "").strip()
        scope_line = f"\n• Position: <b>{html.escape(scope_clean)}</b>" if scope_clean else ""
        msg = f"{prefix}🎯 <b>Stufe 3: Broker-Sync (SL/TP Ausstieg)</b>\n• Konto: <code>{account_id}</code>\n• Asset: <code>{symbol}</code>{scope_line}\n• Exit-Kurs: <b>{exit_price}</b>\n• Grund: <i>{exit_reason}</i>\n• Realisierter PnL: <b>{pnl_str}</b>\n• Restrisiko: <b>0.00 {curr} (Geschlossen)</b>"
        await self.send_message(msg)

    async def report_signal_rejected(self, account_id: str, symbol: str, reason: str, detail: str = "", exec_mode: str = ""):
        prefix = self.build_daemon_prefix(account_id, reason, detail, exec_mode=exec_mode)
        msg = f"{prefix}⚠️ <b>Signal abgewiesen (04_rejected)</b>\n• Konto: <code>{account_id}</code>\n• Asset: <code>{symbol}</code>\n• Grund: <b>{reason}</b>\n• Detail: <i>{detail}</i>"
        await self.send_message(msg)


class BaseBrokerAdapter(ABC):
    """Abstrakte asynchrone Basisklasse für alle Broker-Adapter."""

    @abstractmethod
    async def connect(self) -> bool: pass

    @abstractmethod
    async def place_bracket_order(self, account_id: str, symbol: str, direction: str, qty: float, entry_price: float, sl_price: float, tp_price: float) -> dict: pass

    @abstractmethod
    async def partial_close(self, account_id: str, symbol: str, qty: float, is_long: bool, current_price: float = 0.0, order_id: str = "") -> dict: pass

    @abstractmethod
    async def cancel_order(self, order_id: str) -> bool: pass

    @abstractmethod
    async def modify_stop_loss(self, account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict: pass

    @abstractmethod
    async def flatten_account(self, account_id: str) -> bool: pass

    @abstractmethod
    async def flatten_position(self, account_id: str, symbol: str, **kwargs) -> dict: pass

    @abstractmethod
    async def get_open_positions(self, account_id: str) -> list: pass

    @abstractmethod
    async def get_working_orders(self, account_id: str) -> list: pass

    async def get_account_info(self, account_id: str = "") -> dict | None:
        """
        Asynchroner Standard-Abruf für Live-Kontostände. 
        Gibt None zurück, wenn nicht implementiert oder nicht verbunden.
        """
        return None

    async def get_quote(self, symbol: str, account_id: str = "") -> dict | None:
        """
        Optionale Standardmethode für direkte Live-Kursabfragen.
        Gibt standardmäßig None zurück, wenn nicht implementiert.
        """
        return None


class TradovateAdapter(BaseBrokerAdapter):
    """Adapter für CME Futures (Apex). DRY_RUN Simulation."""
    async def connect(self) -> bool:
        logging.info("TradovateAdapter (DRY_RUN): Verbunden mit REST/WebSocket Mock.")
        return True

    async def place_bracket_order(self, account_id, symbol, direction, qty, entry_price, sl_price, tp_price) -> dict:
        logging.info(f"TradovateAdapter: Simuliere Bracket Order für {symbol} auf {account_id}.")
        await asyncio.sleep(0.1)  # Simuliere Netzwerklatenz
        return {"status": "FILLED", "order_id": f"TRD-{int(asyncio.get_event_loop().time() * 1000)}"}

    async def partial_close(self, account_id: str, symbol: str, qty: float, is_long: bool, current_price: float = 0.0, order_id: str = "") -> dict:
        logging.info(f"TradovateAdapter: Simuliere Partial Close ({qty}x {symbol}) auf {account_id}.")
        return {"status": "FILLED", "order_id": f"TRD-PC-{int(asyncio.get_event_loop().time() * 1000)}", "qty": float(qty)}

    async def cancel_order(self, order_id: str) -> bool:
        logging.info(f"TradovateAdapter: Order {order_id} storniert.")
        return True

    async def modify_stop_loss(self, account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
        logging.info(f"TradovateAdapter: Simuliere SL-Modifikation für {symbol} auf {new_sl} (new_qty={new_qty}).")
        return {"status": "MODIFIED", "new_sl": float(new_sl)}

    async def flatten_account(self, account_id: str) -> bool: return True
    async def flatten_position(self, account_id: str, symbol: str, **kwargs) -> dict:
        logging.info(f"TradovateAdapter: Simuliere Flatten für {symbol} auf {account_id}.")
        return {"status": "FILLED", "price": float(kwargs.get("current_price", 0.0)), "qty": 1.0}
    async def get_open_positions(self, account_id: str) -> list: return []
    async def get_working_orders(self, account_id: str) -> list: return []


class NinjaTraderAdapter(BaseBrokerAdapter):
    """Adapter für CME Futures (Apex) via NinjaTrader 8 lokaler TCP-Bridge (Voll-Duplex Multiplexing)."""

    # Asset-spezifische Distanz-Tabelle für Sicherheits-Fallback-Stops: (Stop-Distanz, Target-Distanz)
    ASSET_STOP_DISTANCES = {
        "NQ": (30.0, 60.0),
        "MNQ": (30.0, 60.0),
        "ES": (10.0, 20.0),
        "MES": (10.0, 20.0),
        "CL": (0.50, 1.00),
        "MCL": (0.50, 1.00),
        "GC": (5.0, 10.0),
        "MGC": (5.0, 10.0),
        "6E": (0.0050, 0.0100),
        "M6E": (0.0050, 0.0100),
    }

    YFINANCE_MAPPING = {
        "NQ": "NQ=F",
        "MNQ": "NQ=F",
        "ES": "ES=F",
        "MES": "ES=F",
        "CL": "CL=F",
        "MCL": "CL=F",
        "GC": "GC=F",
        "MGC": "GC=F",
        "6E": "6E=F",
        "M6E": "6E=F",
        "YM": "YM=F",
        "MYM": "YM=F",
        "RTY": "RTY=F",
        "M2K": "RTY=F",
    }

    def _resolve_micro_symbol(self, symbol: str) -> str:
        """Übersetzt Yahoo-Ticker deterministisch in NT8 Micro-Symbole."""
        clean_sym = symbol.strip().upper().split()[0]
        clean_sym = clean_sym.replace("=F", "").replace("=X", "")
        if clean_sym in ("NQ", "MNQ"):
            return "MNQ"
        if clean_sym in ("CL", "MCL"):
            return "MCL"
        if clean_sym in ("GC", "MGC"):
            return "MGC"
        if clean_sym in ("6E", "M6E"):
            return "M6E"
        return clean_sym

    def _round_nt8_tick(self, symbol: str, price: float) -> float:
        """Rundet Preise deterministisch auf die gültige CME-Tickgröße des jeweiligen Micro-Kontrakts."""
        val = float(price)
        clean_sym = self._resolve_micro_symbol(str(symbol or ""))
        tick_specs = {
            "M6E": (0.00005, 5),
            "6E": (0.00005, 5),
            "MNQ": (0.25, 2),
            "NQ": (0.25, 2),
            "MES": (0.25, 2),
            "ES": (0.25, 2),
            "MGC": (0.10, 2),
            "GC": (0.10, 2),
            "MCL": (0.01, 2),
            "CL": (0.01, 2),
            "MYM": (1.0, 0),
            "YM": (1.0, 0),
            "M2K": (0.10, 2),
            "RTY": (0.10, 2),
        }
        spec = tick_specs.get(clean_sym)
        if spec is None:
            return round(val, 2)
        tick_size, decimals = spec
        rounded = round(round(val / tick_size) * tick_size, decimals)
        return 0.0 if rounded == 0.0 else rounded

    def _resolve_nt8_contract(self, symbol: str, ref_date=None) -> str:
        """Berechnet deterministisch den aktiven CME-Kontrakt im NinjaTrader-Format '<SYMBOL> MM-YY'."""
        from datetime import date, timedelta

        raw_sym = str(symbol or "").strip().upper()
        if not raw_sym:
            return ""

        explicit_match = re.match(r"^([A-Z0-9=]+)\s+(\d{2}-\d{2})$", raw_sym)
        if explicit_match:
            mm_part, yy_part = explicit_match.group(2).split("-")
            if 1 <= int(mm_part) <= 12:
                root_sym = self._resolve_micro_symbol(explicit_match.group(1))
                return f"{root_sym} {mm_part}-{yy_part}"

        clean_sym = self._resolve_micro_symbol(raw_sym)
        if not clean_sym:
            return ""

        if ref_date is None:
            ref_d = datetime.now(timezone.utc).date()
        elif isinstance(ref_date, datetime):
            ref_d = ref_date.date()
        elif isinstance(ref_date, date):
            ref_d = ref_date
        else:
            ref_d = datetime.fromisoformat(str(ref_date).strip().replace("Z", "+00:00")).date()

        def _nth_weekday(y: int, m: int, weekday: int, n: int) -> date:
            first_day = date(y, m, 1)
            offset = (weekday - first_day.weekday()) % 7
            return date(y, m, 1 + offset + 7 * (n - 1))

        if clean_sym in ("M6E", "MNQ", "MES", "MYM", "M2K"):
            q_months = (3, 6, 9, 12)
            cand_year = ref_d.year
            cand_idx = 0
            for idx, qm in enumerate(q_months):
                if qm >= ref_d.month:
                    cand_idx = idx
                    break
            else:
                cand_year += 1
                cand_idx = 0

            while True:
                cand_month = q_months[cand_idx]
                if clean_sym == "M6E":
                    third_wed = _nth_weekday(cand_year, cand_month, 2, 3)
                    expiry = third_wed - timedelta(days=2)
                else:
                    expiry = _nth_weekday(cand_year, cand_month, 4, 3)

                if (expiry - ref_d).days >= 10:
                    return f"{clean_sym} {cand_month:02d}-{cand_year % 100:02d}"

                cand_idx += 1
                if cand_idx >= len(q_months):
                    cand_idx = 0
                    cand_year += 1

        if clean_sym == "MCL":
            cand_year = ref_d.year
            cand_month = ref_d.month
            while True:
                if cand_month == 1:
                    prev_year, prev_month = cand_year - 1, 12
                else:
                    prev_year, prev_month = cand_year, cand_month - 1

                anchor = date(prev_year, prev_month, 25)
                if anchor.weekday() == 5:
                    anchor -= timedelta(days=1)
                elif anchor.weekday() == 6:
                    anchor -= timedelta(days=2)

                expiry = anchor
                bus_days = 0
                while bus_days < 3:
                    expiry -= timedelta(days=1)
                    if expiry.weekday() < 5:
                        bus_days += 1

                if (expiry - ref_d).days >= 7:
                    return f"{clean_sym} {cand_month:02d}-{cand_year % 100:02d}"

                cand_month += 1
                if cand_month > 12:
                    cand_month = 1
                    cand_year += 1

        if clean_sym == "MGC":
            mgc_months = (2, 4, 6, 8, 10, 12)
            cand_year = ref_d.year
            cand_idx = 0
            for idx, gm in enumerate(mgc_months):
                if gm >= ref_d.month:
                    cand_idx = idx
                    break
            else:
                cand_year += 1
                cand_idx = 0

            while True:
                cand_month = mgc_months[cand_idx]
                first_of_delivery = date(cand_year, cand_month, 1)
                if (first_of_delivery - ref_d).days >= 5:
                    return f"{clean_sym} {cand_month:02d}-{cand_year % 100:02d}"

                cand_idx += 1
                if cand_idx >= len(mgc_months):
                    cand_idx = 0
                    cand_year += 1

        return clean_sym

    def __init__(self, execution_timeout: float = NT8_EXECUTION_TIMEOUT):
        self.host = NT8_HOST
        self.port = NT8_PORT
        self.execution_timeout = execution_timeout
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.connected = False
        self._closing = False

        # Locks für Schreibzugriffe und Reconnect-Koordination
        self._write_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()

        # Hintergrund-Tasks für Multiplex-Reader und 3s-Heartbeat
        self._reader_task: asyncio.Task | None = None
        self._heartbeat_task: asyncio.Task | None = None

        # Korrelations-Registry für synchrone Befehlsantworten (correlation_id -> Future)
        self._pending_requests: dict[str, asyncio.Future] = {}

        # Event-Puffer und Order-Waiter für asynchrone Push-Events (oco_id -> Future / Liste)
        self._event_buffer: deque = deque(maxlen=1000)
        self._execution_waiters: dict[str, asyncio.Future] = {}
        self._early_events_by_oco: dict[str, list[dict]] = {}

    async def connect(self) -> bool:
        async with self._connect_lock:
            self._closing = False
            await self._cleanup_connection(cancel_heartbeat=True)

            try:
                logging.info(f"NinjaTraderAdapter: Verbinde mit NT8 Gateway auf {self.host}:{self.port}...")
                self.reader, self.writer = await asyncio.open_connection(self.host, self.port)
                self.connected = True

                # 1. Hintergrund-Reader-Loop starten, damit alle eingehenden Zeilen gemultiplext werden
                self._reader_task = asyncio.create_task(self._reader_loop())

                # 2. Handshake-PING mit eindeutiger correlation_id senden
                ping_res = await self._send_command(
                    {"command": "PING", "correlation_id": str(uuid.uuid4())},
                    timeout=5.0,
                    allow_reconnect=False
                )

                if ping_res.get("status") == "PONG":
                    logging.info("NinjaTraderAdapter: Erfolgreich mit NT8 verbunden (PONG erhalten).")
                    # 3. 3-Sekunden-Heartbeat-Task starten
                    self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
                    return True

                logging.warning(f"NinjaTraderAdapter: Unerwartete Handshake-Antwort vom NT8 Gateway: {ping_res}")
                await self._cleanup_connection(cancel_heartbeat=True)
                return False

            except Exception as e:
                logging.warning(f"NinjaTraderAdapter: NT8 Verbindung fehlgeschlagen (Ist NinjaTrader gestartet?). Modus: Fallback. Fehler: {e}")
                await self._cleanup_connection(cancel_heartbeat=True)
                return False

    async def _cleanup_connection(self, cancel_heartbeat: bool = True):
        """Bereinigt Socket, Reader-Task und offene Request-Futures deterministisch."""
        self.connected = False
        current_task = asyncio.current_task()

        if cancel_heartbeat and self._heartbeat_task and self._heartbeat_task is not current_task:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except (asyncio.CancelledError, Exception):
                pass
            self._heartbeat_task = None

        if self._reader_task and self._reader_task is not current_task:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except (asyncio.CancelledError, Exception):
                pass
            self._reader_task = None

        if self.writer:
            try:
                self.writer.close()
                await self.writer.wait_closed()
            except Exception:
                pass
            self.writer = None
        self.reader = None

        # Alle noch wartenden synchronen Befehls-Futures sofort auflösen
        for corr_id, fut in list(self._pending_requests.items()):
            if not fut.done():
                fut.set_result({"status": "FAILED", "correlation_id": corr_id, "reason": "Connection closed"})
        self._pending_requests.clear()

    async def disconnect(self):
        self._closing = True
        async with self._connect_lock:
            await self._cleanup_connection(cancel_heartbeat=True)
            for oco_id, fut in list(self._execution_waiters.items()):
                if not fut.done():
                    fut.set_result({"event": "ORDER_UPDATE", "oco_id": oco_id, "state": "Cancelled", "reason": "Adapter disconnected"})
            self._execution_waiters.clear()
        logging.info("NinjaTraderAdapter: NT8 Verbindung getrennt.")

    async def _reader_loop(self):
        """Permanenter Hintergrund-Task: Liest und demultiplext Antworten (correlation_id) sowie Push-Events."""
        try:
            while not self._closing and self.connected and self.reader:
                line = await self.reader.readline()
                if not line:
                    logging.warning("NinjaTraderAdapter: EOF vom NT8 Gateway empfangen (Verbindung getrennt).")
                    break

                raw_str = line.decode("utf-8-sig", errors="replace").strip()
                if not raw_str:
                    continue

                try:
                    data = json.loads(raw_str)
                except json.JSONDecodeError as e:
                    logging.error(f"NinjaTraderAdapter: Ungültiges JSON vom Gateway empfangen: {raw_str} ({e})")
                    continue

                # Fall 1: Synchrone Befehlsantwort (identifiziert durch correlation_id)
                corr_id = data.get("correlation_id")
                if corr_id and corr_id in self._pending_requests:
                    fut = self._pending_requests.pop(corr_id, None)
                    if fut and not fut.done():
                        fut.set_result(data)
                    continue

                # Fallback für Legacy-PONG ohne correlation_id
                if data.get("status") == "PONG" and not corr_id:
                    for cid, fut in list(self._pending_requests.items()):
                        if not fut.done():
                            self._pending_requests.pop(cid, None)
                            fut.set_result(data)
                            break
                    continue

                # Fall 2: Unaufgefordertes Push-Event (ORDER_UPDATE oder EXECUTION_UPDATE)
                event_type = data.get("event")
                if event_type in ("ORDER_UPDATE", "EXECUTION_UPDATE"):
                    self._handle_push_event(data)
                else:
                    logging.debug(f"NinjaTraderAdapter: Unzugeordnete Gateway-Nachricht: {data}")

        except asyncio.CancelledError:
            pass
        except Exception as e:
            if not self._closing:
                logging.error(f"NinjaTraderAdapter: Fehler im Reader-Loop: {e}")
        finally:
            self.connected = False
            for corr_id, fut in list(self._pending_requests.items()):
                if not fut.done():
                    fut.set_result({"status": "FAILED", "correlation_id": corr_id, "reason": "Reader loop terminated"})
            self._pending_requests.clear()

    def _handle_push_event(self, event_data: dict):
        """Verarbeitet eingehende ORDER_UPDATE- und EXECUTION_UPDATE-Events und löst wartende Order-Waiter auf."""
        self._event_buffer.append(event_data)
        event_type = event_data.get("event")
        oco_id = event_data.get("oco_id")
        if not oco_id:
            return

        order_name = event_data.get("name", "")
        state = event_data.get("state", "")

        # Prüfen, ob dieses Event die Phase-2-Wartebedingung (Fill oder Reject/Cancel des Entry) erfüllt
        is_relevant_resolution = False
        if event_type == "EXECUTION_UPDATE":
            if not order_name or order_name == "Entry":
                is_relevant_resolution = True
        elif event_type == "ORDER_UPDATE":
            if state in ("Rejected", "Cancelled") and (not order_name or order_name == "Entry"):
                is_relevant_resolution = True

        if is_relevant_resolution:
            waiter = self._execution_waiters.get(oco_id)
            if waiter and not waiter.done():
                waiter.set_result(event_data)
            else:
                self._early_events_by_oco.setdefault(oco_id, []).append(event_data)
                if len(self._early_events_by_oco) > 500:
                    oldest_key = next(iter(self._early_events_by_oco))
                    self._early_events_by_oco.pop(oldest_key, None)

    async def _heartbeat_loop(self):
        """Sendet alle 3 Sekunden ein PING mit correlation_id zur Bedienung des 10s-Gateway-Watchdogs."""
        try:
            while not self._closing:
                await asyncio.sleep(3.0)
                if self._closing:
                    break

                if not self.connected or not self.writer:
                    logging.info("NinjaTraderAdapter: Heartbeat erkennt getrennte Verbindung. Versuche Reconnect...")
                    await self.connect()
                    continue

                ping_cmd = {
                    "command": "PING",
                    "correlation_id": str(uuid.uuid4())
                }
                res = await self._send_command(ping_cmd, timeout=4.0, allow_reconnect=False)
                if res.get("status") != "PONG":
                    logging.warning(f"NinjaTraderAdapter: Heartbeat-PING fehlgeschlagen ({res}). Initiiere Reconnect...")
                    self.connected = False
                    await self.connect()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            if not self._closing:
                logging.error(f"NinjaTraderAdapter: Unerwarteter Fehler im Heartbeat-Task: {e}")

    async def _send_command(self, cmd_dict: dict, timeout: float = 10.0, allow_reconnect: bool = True) -> dict:
        """Sendet einen Befehl mit correlation_id ohne direktes Stream-Readline und wartet auf das aufgelöste Future."""
        corr_id = cmd_dict.get("correlation_id") or str(uuid.uuid4())
        cmd_dict["correlation_id"] = corr_id

        if (not self.connected or not self.writer) and allow_reconnect and not self._closing:
            logging.info("NinjaTraderAdapter: Socket nicht verbunden. Versuche automatischen Reconnect vor Befehlsübertragung...")
            reconnected = await self.connect()
            if not reconnected:
                return {"status": "FAILED", "correlation_id": corr_id, "reason": "Not connected to NT8 (Reconnect failed)"}

        if not self.connected or not self.writer:
            return {"status": "FAILED", "correlation_id": corr_id, "reason": "Not connected to NT8"}

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._pending_requests[corr_id] = fut

        try:
            payload = (json.dumps(cmd_dict) + "\n").encode("utf-8")
            async with self._write_lock:
                if not self.writer or not self.connected:
                    raise ConnectionError("Writer unavailable")
                self.writer.write(payload)
                await self.writer.drain()

            response = await asyncio.wait_for(fut, timeout=timeout)

            # Falls die Verbindung während des Wartens abbrach, einmalig transparent reconnecten & wiederholen
            if response.get("status") == "FAILED" and response.get("reason") in ("Connection closed", "Reader loop terminated"):
                if allow_reconnect and not self._closing and cmd_dict.get("command") != "PING":
                    logging.warning("NinjaTraderAdapter: Verbindungsabbruch während Befehlsausführung. Starte Auto-Reconnect & Retry...")
                    if await self.connect():
                        return await self._send_command(cmd_dict, timeout=timeout, allow_reconnect=False)

            return response

        except asyncio.TimeoutError:
            self._pending_requests.pop(corr_id, None)
            logging.error(f"NinjaTraderAdapter: Timeout ({timeout}s) für Befehl {cmd_dict.get('command')} (correlation_id={corr_id}).")
            return {"status": "FAILED", "correlation_id": corr_id, "reason": "Command response timeout"}
        except Exception as e:
            self._pending_requests.pop(corr_id, None)
            logging.error(f"NinjaTraderAdapter: Fehler bei Befehlsübertragung: {e}")
            self.connected = False
            if allow_reconnect and not self._closing and cmd_dict.get("command") != "PING":
                logging.info("NinjaTraderAdapter: Versuche transparenten Reconnect nach Übertragungsfehler...")
                if await self.connect():
                    return await self._send_command(cmd_dict, timeout=timeout, allow_reconnect=False)
            return {"status": "FAILED", "correlation_id": corr_id, "reason": str(e)}

    async def _wait_for_execution_phase2(self, oco_id: str, fallback_qty: float) -> dict:
        """Phase 2 der Order-Resolution: Wartet auf EXECUTION_UPDATE oder Reject/Cancel für die oco_id."""
        # 1. Prüfen, ob das Event bereits vor Registrierung des Waiters eingetroffen ist (Fast-Fill Schutz)
        early_list = self._early_events_by_oco.pop(oco_id, [])
        for ev in early_list:
            if ev.get("event") == "EXECUTION_UPDATE":
                return {
                    "status": "FILLED",
                    "order_id": ev.get("order_id", ""),
                    "execution_id": ev.get("execution_id", ""),
                    "oco_id": oco_id,
                    "price": float(ev.get("price", 0.0)),
                    "qty": int(ev.get("qty", fallback_qty))
                }
            if ev.get("event") == "ORDER_UPDATE" and ev.get("state") in ("Rejected", "Cancelled"):
                return {
                    "status": "FAILED",
                    "reason": f"Order {ev.get('state')} by Gateway/Exchange",
                    "order_id": ev.get("order_id", ""),
                    "oco_id": oco_id
                }

        # 2. Asynchrones Warten auf das Push-Event aus dem Reader-Loop (mit konfigurierbarem 5s Timeout)
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        self._execution_waiters[oco_id] = waiter

        try:
            ev = await asyncio.wait_for(waiter, timeout=self.execution_timeout)
            if ev.get("event") == "EXECUTION_UPDATE":
                return {
                    "status": "FILLED",
                    "order_id": ev.get("order_id", ""),
                    "execution_id": ev.get("execution_id", ""),
                    "oco_id": oco_id,
                    "price": float(ev.get("price", 0.0)),
                    "qty": int(ev.get("qty", fallback_qty))
                }
            state = ev.get("state", "Rejected")
            return {
                "status": "FAILED",
                "reason": f"Order {state} by Gateway/Exchange",
                "order_id": ev.get("order_id", ""),
                "oco_id": oco_id
            }
        except asyncio.TimeoutError:
            logging.error(f"NinjaTraderAdapter: Phase-2 Timeout ({self.execution_timeout}s) beim Warten auf EXECUTION_UPDATE für OCO {oco_id}.")
            return {
                "status": "FAILED",
                "reason": f"EXECUTION_TIMEOUT ({self.execution_timeout}s)",
                "oco_id": oco_id
            }
        finally:
            self._execution_waiters.pop(oco_id, None)
            self._early_events_by_oco.pop(oco_id, None)

    async def place_bracket_order(self, account_id: str, symbol: str, direction: str, qty: float, entry_price: float, sl_price: float, tp_price: float) -> dict:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            resolved_account = NT8_ACCOUNT
            logging.info(f"NinjaTraderAdapter: Platzhalter-Konto '{account_id}' dynamisch aufgelöst auf reales Zielkonto '{resolved_account}'.")
            account_id = resolved_account

        # Root-Ticker isolieren und auf Micro-Kontrakt mappen
        clean_sym = self._resolve_micro_symbol(symbol)
        mapped_sym = self.YFINANCE_MAPPING.get(clean_sym, clean_sym)

        ref_price = 0.0
        # Notfall-Anker nur bei fehlendem Einstiegskurs (Kaltstart-Schutz ohne yfinance-Abhängigkeit)
        if float(entry_price or 0.0) <= 0.0 and mapped_sym == "NQ=F":
            ref_price = 31230.0
            logging.warning(f"NinjaTraderAdapter: Greife auf Sicherheits-Referenzkurs {ref_price} zurück (Kaltstart-Schutz).")

        # Harter Stop-Loss-Riegel (kein stilles Verschieben des Stop-Loss erlaubt):
        check_price = float(entry_price) if float(entry_price) > 0.0 else ref_price
        anchor_price = ref_price if ref_price > 0.0 else float(entry_price)

        sl_price = float(sl_price)
        tp_price = float(tp_price)
        dir_upper = direction.upper()

        sl_wrong_side = False
        if check_price > 0.0:
            if dir_upper == "LONG" and sl_price >= check_price:
                sl_wrong_side = True
            elif dir_upper == "SHORT" and sl_price <= check_price:
                sl_wrong_side = True

        if sl_price <= 0.0 or sl_wrong_side:
            reason_msg = (
                f"INVALID_STOP_LOSS: SL ({sl_price}) ungültig oder auf falscher Marktseite "
                f"(Dir={dir_upper}, Referenz-/Einstiegskurs={check_price}) – kein stilles Verschieben des Stop-Loss erlaubt"
            )
            logging.error(f"NinjaTraderAdapter: Order für {clean_sym} abgewiesen. {reason_msg}")
            return {
                "status": "FAILED",
                "reason": reason_msg
            }

        tp_wrong_side = False
        if check_price > 0.0 and tp_price > 0.0:
            if dir_upper == "LONG" and tp_price <= check_price:
                tp_wrong_side = True
            elif dir_upper == "SHORT" and tp_price >= check_price:
                tp_wrong_side = True

        if tp_price <= 0.0 or tp_wrong_side:
            tp_anchor = check_price if check_price > 0.0 else anchor_price
            if tp_anchor > 0.0:
                if clean_sym in self.ASSET_STOP_DISTANCES:
                    _, target_dist = self.ASSET_STOP_DISTANCES[clean_sym]
                else:
                    # Standard-Fallback für sonstige Ticker: Target 2.0 % des Referenzkurses
                    target_dist = round(tp_anchor * 0.02, 2)

                tp_decimals = 4 if clean_sym in ("6E", "M6E") else 2
                if dir_upper == "LONG":
                    tp_price = round(tp_anchor + target_dist, tp_decimals)
                else:
                    tp_price = round(tp_anchor - target_dist, tp_decimals)

                logging.info(
                    f"NinjaTraderAdapter: Take-Profit-Guard ausgelöst für {clean_sym} (Ankerkurs: {tp_anchor:.4f}). "
                    f"Asset-Zielabstand gesetzt -> TP: {tp_price} (SL unverändert: {sl_price})"
                )

        contract_sym = self._resolve_nt8_contract(symbol)

        if sl_price > 0.0 and self.connected:
            live_quote = await self.get_quote(clean_sym, account_id)
            if isinstance(live_quote, dict):
                q_bid = _parse_float_safe(live_quote.get("bid"), fallback=0.0)
                q_ask = _parse_float_safe(live_quote.get("ask"), fallback=0.0)
                q_last = _parse_float_safe(live_quote.get("last"), fallback=0.0)
                if dir_upper == "LONG":
                    guard_price = q_bid if q_bid > 0.0 else (q_last if q_last > 0.0 else q_ask)
                else:
                    guard_price = q_ask if q_ask > 0.0 else (q_last if q_last > 0.0 else q_bid)

                if guard_price > 0.0:
                    live_sl_invalid = (
                        (dir_upper == "LONG" and sl_price >= guard_price)
                        or (dir_upper == "SHORT" and sl_price <= guard_price)
                    )
                    if live_sl_invalid:
                        reason_msg = (
                            f"INVALID_STOP_LOSS_LIVE_TICK: SL ({sl_price}) verletzt aktuellen NT8 Live-Kurs "
                            f"(Dir={dir_upper}, Guard-Kurs={guard_price}, Instrument={contract_sym}) – Order nicht gesendet"
                        )
                        logging.error(f"NinjaTraderAdapter: Order für {contract_sym} abgewiesen. {reason_msg}")
                        return {
                            "status": "FAILED",
                            "reason": reason_msg
                        }

        correlation_id = str(uuid.uuid4())
        cmd = {
            "command": "PLACE_ORDER",
            "correlation_id": correlation_id,
            "account": account_id,
            "instrument": contract_sym,
            "direction": dir_upper,
            "qty": int(qty),
            "sl_price": float(sl_price),
            "tp_price": float(tp_price)
        }
        # PHASE 1: Sende PLACE_ORDER und warte auf synchrone SUBMITTED-Quittung inkl. oco_id
        logging.info(f"NinjaTraderAdapter: [Phase 1] Sende Bracket Order für {symbol} ({contract_sym}) auf {account_id} an NT8 (correlation_id={correlation_id})...")
        res = await self._send_command(cmd)

        status = res.get("status", "UNKNOWN")
        if status != "SUBMITTED":
            logging.warning(f"NinjaTraderAdapter: [Phase 1] NT8 hat Order-Annahme abgelehnt: {status} | Grund: {res.get('reason', 'Unbekannt')}")
            return {
                "status": "FAILED",
                "reason": res.get("reason", f"Gateway status: {status}"),
                "correlation_id": correlation_id
            }

        oco_id = res.get("oco_id", "")
        if not oco_id:
            logging.error("NinjaTraderAdapter: [Phase 1] SUBMITTED empfangen, aber oco_id fehlt im Gateway-Payload!")
            return {
                "status": "FAILED",
                "reason": "Missing oco_id in SUBMITTED response",
                "correlation_id": correlation_id
            }

        logging.info(f"NinjaTraderAdapter: [Phase 1] SUBMITTED bestätigt (oco_id={oco_id}). Warte in [Phase 2] auf EXECUTION_UPDATE (max. {self.execution_timeout}s)...")

        # PHASE 2: Warte asynchron auf das reale EXECUTION_UPDATE-Event aus dem Reader-Loop
        exec_res = await self._wait_for_execution_phase2(oco_id, qty)
        if exec_res.get("status") == "FILLED":
            exec_res["sl_price"] = float(sl_price)
            exec_res["tp_price"] = float(tp_price)
            logging.info(
                f"NinjaTraderAdapter: [Phase 2] FILLED bestätigt! Order-ID: {exec_res.get('order_id')} | "
                f"Preis: {exec_res.get('price')} | Qty: {exec_res.get('qty')} | OCO: {oco_id}"
            )
        else:
            logging.warning(f"NinjaTraderAdapter: [Phase 2] Ausführung fehlgeschlagen: {exec_res.get('reason')} (OCO: {oco_id})")

        return exec_res

    async def cancel_order(self, order_id: str) -> bool:
        logging.info(f"NinjaTraderAdapter: Storniere Order {order_id} (Simuliert).")
        return True

    async def flatten_account(self, account_id: str) -> bool:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            account_id = NT8_ACCOUNT

        cmd = {
            "command": "FLATTEN",
            "account": account_id,
            "correlation_id": str(uuid.uuid4())
        }
        res = await self._send_command(cmd)
        status = str(res.get("status", "")).upper()
        if status in ("SUBMITTED", "FILLED", "OK", "ALREADY_FLAT", "NO_ACTIVE_POSITION", "FLAT"):
            logging.info(f"NinjaTraderAdapter: FLATTEN für Konto '{account_id}' synchron mit {status} quittiert.")
            return True

        logging.warning(f"NinjaTraderAdapter: FLATTEN für Konto '{account_id}' fehlgeschlagen: {res}")
        return False
    async def flatten_position(self, account_id: str, symbol: str, **kwargs) -> dict:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            account_id = NT8_ACCOUNT

        contract_sym = self._resolve_nt8_contract(symbol)
        correlation_id = str(uuid.uuid4())
        cmd = {
            "command": "FLATTEN_POSITION",
            "account": account_id,
            "instrument": contract_sym,
            "correlation_id": correlation_id
        }
        res = await self._send_command(cmd)
        status = res.get("status")

        if status == "FILLED":
            return {"status": "FILLED", "price": float(res.get("price", 0.0)), "qty": float(res.get("qty", 0.0))}
        elif status in ("ALREADY_FLAT", "NO_ACTIVE_POSITION"):
            return {"status": "ALREADY_FLAT"}
            
        return {"status": "FAILED", "reason": res.get("reason", "NT8_REJECT")}

    async def get_open_positions(self, account_id: str) -> list | None:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            account_id = NT8_ACCOUNT
        res = await self._send_command({"command": "GET_POSITIONS", "account": account_id}, timeout=5.0)
        if res.get("status") == "OK":
            return res.get("positions", [])
        return None

    async def get_recent_executions(self, account_id: str) -> list:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            account_id = NT8_ACCOUNT
        res = await self._send_command({"command": "GET_POSITIONS", "account": account_id}, timeout=5.0)
        if res.get("status") == "OK":
            return res.get("executions", [])
        return []

    async def get_working_orders(self, account_id: str) -> list: return []

    async def get_account_info(self, account_id: str = "") -> dict | None:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            account_id = NT8_ACCOUNT

        cmd = {
            "command": "GET_ACCOUNT_INFO",
            "account": account_id,
            "correlation_id": str(uuid.uuid4())
        }
        res = await self._send_command(cmd, timeout=5.0)

        if res.get("status") == "OK":
            c_val = _parse_float_safe(res.get("cash_value"), fallback=0.0)
            u_pnl = _parse_float_safe(res.get("unrealized_pnl"), fallback=0.0)
            nl_val = _parse_float_safe(res.get("net_liquidation"), fallback=0.0)
            
            if nl_val <= 0.0 and c_val > 0.0:
                nl_val = c_val + u_pnl
                
            return {
                "account": str(res.get("account", account_id)).strip(),
                "currency": str(res.get("currency", "USD")).strip(),
                "balance": c_val,
                "equity": nl_val,
                "realized_pnl": _parse_float_safe(res.get("realized_pnl"), fallback=0.0),
                "unrealized_pnl": u_pnl,
                "daily_pnl": _parse_float_safe(res.get("daily_pnl"), fallback=0.0)
            }
            
        if res.get("reason") != "BROKER_CONNECTION_LOST":
            logging.warning(f"NinjaTraderAdapter: get_account_info für '{account_id}' fehlgeschlagen: {res.get('reason')}")
        return None

    async def get_quote(self, symbol: str, account_id: str = "") -> dict | None:
        if not account_id or str(account_id).strip() in ("AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"):
            account_id = NT8_ACCOUNT
        account_id = str(account_id or "").strip()
        if not account_id:
            return None

        clean_sym = self._resolve_micro_symbol(str(symbol or ""))
        if not clean_sym:
            return None

        contract_sym = self._resolve_nt8_contract(str(symbol or ""))
        cmd = {
            "command": "GET_QUOTE",
            "account": account_id,
            "instrument": contract_sym,
            "correlation_id": str(uuid.uuid4()),
        }
        res = await self._send_command(cmd, timeout=3.0)

        if isinstance(res, dict) and res.get("status") == "OK":
            last = _parse_float_safe(res.get("last"), fallback=0.0)
            bid = _parse_float_safe(res.get("bid"), fallback=0.0)
            ask = _parse_float_safe(res.get("ask"), fallback=0.0)
            if last > 0.0 or bid > 0.0 or ask > 0.0:
                return {
                    "symbol": clean_sym,
                    "last": last,
                    "bid": bid,
                    "ask": ask,
                }
        return None

    async def partial_close(self, account_id: str, symbol: str, qty: float, is_long: bool, current_price: float = 0.0, order_id: str = "") -> dict:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            account_id = NT8_ACCOUNT

        close_dir = "SELL" if is_long else "BUY"
        close_qty = int(round(float(qty)))
        if close_qty <= 0:
            return {"status": "FAILED", "reason": "INVALID_PARTIAL_QTY"}

        contract_sym = self._resolve_nt8_contract(symbol)
        correlation_id = str(uuid.uuid4())
        cmd = {
            "command": "PLACE_ORDER",
            "correlation_id": correlation_id,
            "account": account_id,
            "instrument": contract_sym,
            "direction": close_dir,
            "qty": close_qty,
            "sl_price": 0.0,
            "tp_price": 0.0
        }

        logging.info(f"NinjaTraderAdapter: [Partial Close Phase 1] Sende nackte Market-Gegenorder ({close_dir} {close_qty}x {symbol}) auf {account_id}...")
        res = await self._send_command(cmd)
        status = res.get("status", "UNKNOWN")
        if status != "SUBMITTED":
            logging.warning(f"NinjaTraderAdapter: [Partial Close Phase 1] Abgelehnt: {res}")
            return {
                "status": "FAILED",
                "reason": res.get("reason", f"Gateway status: {status}"),
                "correlation_id": correlation_id
            }

        oco_id = res.get("oco_id", "")
        if not oco_id:
            return {"status": "FILLED", "order_id": correlation_id, "qty": close_qty, "price": float(current_price or 0.0)}

        logging.info(f"NinjaTraderAdapter: [Partial Close Phase 2] Warte auf Fill-Bestätigung (oco_id={oco_id})...")
        exec_res = await self._wait_for_execution_phase2(oco_id, close_qty)
        return exec_res

    async def modify_stop_loss(self, account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
        if not account_id or account_id in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
            account_id = NT8_ACCOUNT

        contract_sym = self._resolve_nt8_contract(symbol)
        cmd = {
            "command": "MODIFY_ORDER",
            "account": account_id,
            "instrument": contract_sym,
            "stop_price": float(new_sl),
            "new_sl": float(new_sl)
        }
        if new_qty is not None and float(new_qty) > 0.0:
            cmd["new_qty"] = int(round(float(new_qty)))
        if oco_id:
            cmd["oco_id"] = str(oco_id).strip()
        if order_id:
            cmd["order_id"] = str(order_id).strip()

        res = await self._send_command(cmd, timeout=5.0)
        status = res.get("status")

        if status in ("MODIFIED", "SUBMITTED", "ALREADY_AT_PRICE", "CHANGE_SUBMITTED"):
            confirmed_price = _parse_float_safe(res.get("stop_price"), fallback=None)
            if confirmed_price is not None and confirmed_price > 0.0:
                final_sl = confirmed_price
            else:
                final_sl = _parse_float_safe(new_sl)
            return {"status": "MODIFIED", "reason": status, "new_sl": final_sl}
        else:
            logging.warning(f"NinjaTraderAdapter: MODIFY_ORDER abgelehnt: {res}")
            return {"status": "FAILED", "reason": res.get("reason", "NT8_REJECT")}


class FTMOBrokerAdapter(BaseBrokerAdapter):
    """Adapter für Forex Majors (FTMO) via MT5. Vollgehärtet mit Auto-Reconnect, Lot-Normalisierung und realer Order-Kontrolle."""
    MAGIC_NUMBER = 20261010

    def __init__(self):
        self.connected = False
        self._connect_lock = asyncio.Lock()
        self._mt5_lock = asyncio.Lock()

    async def connect(self) -> bool:
        if not MT5_AVAILABLE:
            logging.error("FTMOBrokerAdapter: MetaTrader5 Modul nicht installiert (Dry-Run Fallback).")
            self.connected = False
            return False

        async with self._connect_lock:
            logging.info("FTMOBrokerAdapter: Initiiere MT5 Verbindung...")

            init_kwargs = {}
            if MT5_PATH:
                init_kwargs["path"] = MT5_PATH

            init_success = await asyncio.to_thread(mt5.initialize, **init_kwargs)
            if not init_success:
                err = await asyncio.to_thread(mt5.last_error)
                logging.error(f"FTMOBrokerAdapter: mt5.initialize() fehlgeschlagen. Error: {err}")
                self.connected = False
                return False

            if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER:
                login_success = await asyncio.to_thread(mt5.login, MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER)
                if not login_success:
                    err = await asyncio.to_thread(mt5.last_error)
                    logging.error(f"FTMOBrokerAdapter: MT5 Login fehlgeschlagen. Error: {err}")
                    self.connected = False
                    return False
            else:
                logging.warning("FTMOBrokerAdapter: Unvollständige MT5 Credentials. Versuche Standard-Login des Terminals.")

            term_info = await asyncio.to_thread(mt5.terminal_info)
            if term_info is None or not getattr(term_info, "connected", False):
                err = await asyncio.to_thread(mt5.last_error)
                logging.error(f"FTMOBrokerAdapter: MT5 Terminal ist nicht mit dem Broker-Server verbunden. Error: {err}")
                self.connected = False
                return False

            acc_info = await asyncio.to_thread(mt5.account_info)
            if acc_info is None:
                err = await asyncio.to_thread(mt5.last_error)
                logging.error(f"FTMOBrokerAdapter: Konnte Account-Info nicht abrufen. Error: {err}")
                self.connected = False
                return False

            self.connected = True
            logging.info(
                f"FTMOBrokerAdapter: Erfolgreich verbunden! Konto: {acc_info.login} | "
                f"Server: {acc_info.server} | Währung: {acc_info.currency} | Balance: {acc_info.balance}"
            )
            return True

    async def _ensure_connected(self) -> bool:
        """Prüft vor kritischen Aktionen terminal_info().connected und führt bei Bedarf einen Auto-Reconnect durch."""
        if not MT5_AVAILABLE:
            return False

        term_info = await asyncio.to_thread(mt5.terminal_info)
        if term_info is not None and getattr(term_info, "connected", False):
            self.connected = True
            return True

        logging.warning("FTMOBrokerAdapter: MT5 Terminal nicht verbunden oder Session verloren. Starte Auto-Reconnect...")
        self.connected = False
        return await self.connect()

    async def disconnect(self):
        if MT5_AVAILABLE and self.connected:
            await asyncio.to_thread(mt5.shutdown)
            self.connected = False
            logging.info("FTMOBrokerAdapter: MT5 Verbindung sauber getrennt.")
    # --- ÖFFENTLICHE API (TWO-TIER LOCKING) ---
    async def place_bracket_order(self, account_id, symbol, direction, qty, entry_price, sl_price, tp_price) -> dict:
        async with self._mt5_lock:
            return await self.place_bracket_order_unlocked(account_id, symbol, direction, qty, entry_price, sl_price, tp_price)

    async def cancel_order(self, order_id: str) -> bool:
        async with self._mt5_lock:
            return await self.cancel_order_unlocked(order_id)

    async def flatten_account(self, account_id: str) -> bool:
        async with self._mt5_lock:
            return await self.flatten_account_unlocked(account_id)

    async def flatten_position(self, account_id: str, symbol: str, order_id: str = "", **kwargs) -> dict:
        async with self._mt5_lock:
            return await self.flatten_position_unlocked(account_id, symbol, order_id, **kwargs)

    async def get_open_positions(self, account_id: str) -> list | None:
        async with self._mt5_lock:
            return await self.get_open_positions_unlocked(account_id)

    async def get_closed_deal_info(self, symbol: str, ticket: int = 0) -> dict | None:
        async with self._mt5_lock:
            return await self.get_closed_deal_info_unlocked(symbol, ticket)

    async def get_working_orders(self, account_id: str) -> list:
        async with self._mt5_lock:
            return await self.get_working_orders_unlocked(account_id)

    async def get_account_info(self, account_id: str = "") -> dict | None:
        async with self._mt5_lock:
            return await self.get_account_info_unlocked(account_id)

    async def get_symbol_specs(self, symbol: str) -> dict | None:
        async with self._mt5_lock:
            return await self.get_symbol_specs_unlocked(symbol)

    async def partial_close(self, account_id: str, symbol: str, qty: float, is_long: bool, current_price: float = 0.0, order_id: str = "") -> dict:
        async with self._mt5_lock:
            return await self.partial_close_unlocked(account_id, symbol, qty, is_long, current_price, order_id)

    async def modify_stop_loss(self, account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
        async with self._mt5_lock:
            return await self.modify_stop_loss_unlocked(account_id, symbol, new_sl, order_id, oco_id, new_qty)

    @staticmethod
    def _resolve_filling_mode(sym_info) -> tuple[int, str]:
        """Ermittelt dynamisch den vom Broker unterstützten Filling-Mode (IOC / FOK / RETURN)."""
        raw_filling_mode = getattr(sym_info, "filling_mode", 0)
        if not isinstance(raw_filling_mode, int):
            raw_filling_mode = 0

        if raw_filling_mode & 2:
            return mt5.ORDER_FILLING_IOC, "IOC"
        elif raw_filling_mode & 1:
            return mt5.ORDER_FILLING_FOK, "FOK"
        else:
            return mt5.ORDER_FILLING_RETURN, "RETURN"

    @staticmethod
    def _normalize_volume(qty: float, sym_info) -> tuple[float, bool]:
        """
        Normalisiert das durch RESONO berechnete Lot-Volumen gegen volume_min, volume_max und volume_step.
        Gibt (normalized_qty, is_valid) zurück. Falls das auf volume_step gerundete Volumen < volume_min ist,
        wird is_valid=False signalisiert (Abbruch mit VOLUME_TOO_SMALL).
        """
        vol_min = float(getattr(sym_info, "volume_min", 0.01) or 0.01)
        vol_max = float(getattr(sym_info, "volume_max", 100.0) or 100.0)
        vol_step = float(getattr(sym_info, "volume_step", 0.01) or 0.01)

        raw_qty = float(qty)
        if raw_qty <= 0.0:
            return 0.0, False

        if vol_step > 0.0:
            step_str = f"{vol_step:.8f}".rstrip("0")
            step_decimals = len(step_str.split(".")[1]) if "." in step_str else 0
            steps_count = round(raw_qty / vol_step)
            normalized_qty = round(steps_count * vol_step, step_decimals)
        else:
            normalized_qty = round(raw_qty, 2)

        if normalized_qty < vol_min:
            return normalized_qty, False

        clamped_qty = max(vol_min, min(vol_max, normalized_qty))
        if vol_step > 0.0:
            step_str = f"{vol_step:.8f}".rstrip("0")
            step_decimals = len(step_str.split(".")[1]) if "." in step_str else 0
            clamped_qty = round(clamped_qty, step_decimals)

        return clamped_qty, True

    @staticmethod
    def _normalize_darwinex_symbol(symbol: str) -> str:
        return _normalize_darwinex_symbol(symbol)

    async def _resolve_broker_symbol(self, symbol: str) -> str:
        """Sucht das korrekte Broker-Symbol inkl. kanonischer Darwinex-Übersetzung, Suffixen und Aliasen."""
        clean_sym = _normalize_darwinex_symbol(symbol) or str(symbol or "").strip().replace("=X", "")

        def check_and_select(s):
            if mt5.symbol_info(s) is not None:
                mt5.symbol_select(s, True)
                return s
            return None

        # 1. Direkter Versuch auf kanonischem Basisnamen
        res = await asyncio.to_thread(check_and_select, clean_sym)
        if res:
            return res

        # 2. Übliche Broker-/Prop-Firm-Suffixe
        broker_suffixes = (".p", "+", "m", "c", ".pro", ".raw")
        for sfx in broker_suffixes:
            res = await asyncio.to_thread(check_and_select, f"{clean_sym}{sfx}")
            if res:
                return res

        # 2b. Defensive Alias-Auflösung für gängige Index-/Rohstoff-CFDs
        cfd_alias_groups = (
            ("XAUUSD", "GOLD"),
            ("XTIUSD", "USOUSD", "WTI", "USOIL", "USOIL.cash"),
            ("NDX", "US100", "NAS100", "USTEC", "US100.cash"),
            ("XAGUSD", "SILVER"),
            ("SPX", "US500", "SPX500", "US500.cash"),
            ("WS30", "US30", "DJ30"),
            ("GDAXI", "DE40", "GER40", "DAX"),
            ("XBRUSD", "UKOUSD", "BRENT", "UKOIL"),
        )
        norm_alias_key = clean_sym.strip().upper()
        alias_candidates = []
        for grp in cfd_alias_groups:
            if norm_alias_key in (g.upper() for g in grp):
                for cand in grp:
                    if cand.upper() != norm_alias_key:
                        alias_candidates.append(cand)
                break

        if alias_candidates:
            def check_aliases():
                for alias in alias_candidates:
                    found = check_and_select(alias)
                    if found:
                        return found
                    for sfx in broker_suffixes:
                        found = check_and_select(f"{alias}{sfx}")
                        if found:
                            return found
                return None

            res = await asyncio.to_thread(check_aliases)
            if res:
                return res

        # 3. Teurer Fallback: Über alle Symbole iterieren
        def find_fallback():
            symbols = mt5.symbols_get()
            if symbols:
                target_names = [clean_sym.upper()] + [a.upper() for a in alias_candidates]
                for s in symbols:
                    s_up = str(s.name).upper()
                    if any(t_name in s_up for t_name in target_names):
                        mt5.symbol_select(s.name, True)
                        return s.name
            return None

        res = await asyncio.to_thread(find_fallback)
        return res if res else clean_sym

    async def get_symbol_specs_unlocked(self, symbol: str) -> dict | None:
        """Liest dynamische Broker-Kontraktspezifikationen (Digits, Tick-Wert, Point-Value, Lot-Grenzen) aus MT5."""
        if not await self._ensure_connected():
            return None

        try:
            resolved_sym = await self._resolve_broker_symbol(symbol)
            sym_info = await asyncio.to_thread(mt5.symbol_info, resolved_sym)
            if sym_info is None:
                return None

            raw_digits = getattr(sym_info, "digits", None)
            try:
                digits = int(raw_digits) if raw_digits is not None else 5
            except (ValueError, TypeError):
                digits = 5

            point = _parse_float_safe(getattr(sym_info, "point", None), fallback=0.00001)
            trade_contract_size = _parse_float_safe(getattr(sym_info, "trade_contract_size", None), fallback=0.0)
            trade_tick_value = _parse_float_safe(getattr(sym_info, "trade_tick_value", None), fallback=0.0)
            if trade_tick_value <= 0.0:
                trade_tick_value = _parse_float_safe(getattr(sym_info, "trade_tick_value_loss", None), fallback=0.0)
            trade_tick_size = _parse_float_safe(getattr(sym_info, "trade_tick_size", None), fallback=0.0)

            if trade_tick_value > 0.0 and trade_tick_size > 0.0:
                point_value_account_ccy = trade_tick_value / trade_tick_size
            elif trade_contract_size > 0.0:
                point_value_account_ccy = trade_contract_size
            else:
                clean_base = str(symbol or resolved_sym).strip().upper().split()[0].replace("=X", "")
                for sfx in (".PRO", ".RAW", ".P", "+"):
                    if clean_base.endswith(sfx):
                        clean_base = clean_base[:-len(sfx)]
                        break
                is_fx_pair = (
                    len(clean_base) == 6
                    and clean_base.isalpha()
                    and not clean_base.startswith(("XTI", "XBR", "XAU", "XAG", "XPT", "XPD"))
                )
                point_value_account_ccy = 100000.0 if is_fx_pair else 1.0

            volume_min = _parse_float_safe(getattr(sym_info, "volume_min", None), fallback=0.01)
            volume_max = _parse_float_safe(getattr(sym_info, "volume_max", None), fallback=100.0)
            volume_step = _parse_float_safe(getattr(sym_info, "volume_step", None), fallback=0.01)

            return {
                "symbol": str(resolved_sym),
                "digits": digits,
                "point": float(point),
                "trade_contract_size": float(trade_contract_size),
                "trade_tick_value": float(trade_tick_value),
                "trade_tick_size": float(trade_tick_size),
                "point_value_account_ccy": float(point_value_account_ccy),
                "volume_min": float(volume_min),
                "volume_max": float(volume_max),
                "volume_step": float(volume_step),
            }
        except Exception as e:
            logging.warning(f"FTMOBrokerAdapter: get_symbol_specs_unlocked({symbol}) fehlgeschlagen: {e}")
            return None

    async def place_bracket_order_unlocked(self, account_id, symbol, direction, qty, entry_price, sl_price, tp_price) -> dict:
        if not await self._ensure_connected():
            logging.warning(f"FTMOBrokerAdapter: Nicht verbunden (Auto-Reconnect fehlgeschlagen). Order für {symbol} abgewiesen.")
            return {"status": "FAILED", "reason": "MT5_NOT_CONNECTED"}

        resolved_sym = await self._resolve_broker_symbol(symbol)
        logging.info(f"FTMOBrokerAdapter: Ticker '{symbol}' aufgelöst zu -> '{resolved_sym}'")

        sym_info = await asyncio.to_thread(mt5.symbol_info, resolved_sym)
        if sym_info is None:
            logging.error(f"FTMOBrokerAdapter: Keine Symbol-Infos für {resolved_sym} verfügbar.")
            return {"status": "FAILED", "reason": "NO_SYMBOL_INFO"}

        # 1. Echtes dynamisches Lot-Sizing & Broker-Normalisierung
        normalized_qty, is_vol_valid = self._normalize_volume(qty, sym_info)
        if not is_vol_valid:
            logging.error(
                f"FTMOBrokerAdapter: Berechnetes Volumen {normalized_qty} (übergeben: {qty}) "
                f"unterschreitet volume_min ({sym_info.volume_min}) für {resolved_sym}. Abbruch mit VOLUME_TOO_SMALL."
            )
            return {
                "status": "VOLUME_TOO_SMALL",
                "reason": f"Normalized volume {normalized_qty} < volume_min {sym_info.volume_min}",
                "normalized_qty": normalized_qty,
                "volume_min": float(sym_info.volume_min)
            }

        tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
        if tick is None:
            logging.error(f"FTMOBrokerAdapter: Keine Tick-Daten für {resolved_sym} verfügbar (Terminal Offline?).")
            return {"status": "FAILED", "reason": "NO_TICK_DATA"}

        dir_upper = direction.upper()
        order_type = mt5.ORDER_TYPE_BUY if dir_upper == "LONG" else mt5.ORDER_TYPE_SELL

        # Marktkurs ermitteln & Wochenend-Sicherung (0.0) abfangen
        exec_price = tick.ask if dir_upper == "LONG" else tick.bid
        if exec_price <= 0.0:
            exec_price = tick.last

        if exec_price <= 0.0:
            logging.warning(f"FTMOBrokerAdapter: Marktkurs für {resolved_sym} ist 0.0 (Wochenende/Geschlossen). Order abgebrochen.")
            return {"status": "MARKET_CLOSED", "retcode": 10018}

        # Harte Stop-Validierung ohne stille SL-Ausweitung (Schutz vor '10016 Invalid stops' & Risiko-Drift)
        point = float(getattr(sym_info, "point", 0.00001) or 0.00001)
        stops_level = int(getattr(sym_info, "trade_stops_level", 0) or 0)
        min_broker_dist = (stops_level + 10) * point

        sl_price = float(sl_price)
        tp_price = float(tp_price)

        invalid_sl = False
        if sl_price <= 0.0:
            invalid_sl = True
        elif dir_upper == "LONG":
            if sl_price >= (exec_price - min_broker_dist):
                invalid_sl = True
        else:
            if sl_price <= (exec_price + min_broker_dist):
                invalid_sl = True

        if invalid_sl:
            reason_msg = (
                f"INVALID_STOP_LOSS: SL ({sl_price:.5f}) ungültig, bereits durchbrochen oder verletzt "
                f"Broker-Mindestabstand (Exec={exec_price:.5f}, MinDist={min_broker_dist:.5f}) – "
                f"kein stilles Verschieben des Stop-Loss erlaubt"
            )
            logging.error(f"FTMOBrokerAdapter: Order für {resolved_sym} abgewiesen. {reason_msg}")
            return {"status": "REJECTED", "reason": reason_msg}

        # TP == 0.0 bleibt für offene Trend-Runner erlaubt; nur gesetzte TPs > 0 (oder negative Werte) prüfen
        invalid_tp = False
        if tp_price < 0.0:
            invalid_tp = True
        elif tp_price > 0.0:
            if dir_upper == "LONG":
                if tp_price <= (exec_price + min_broker_dist):
                    invalid_tp = True
            else:
                if tp_price >= (exec_price - min_broker_dist):
                    invalid_tp = True

        if invalid_tp:
            reason_msg = (
                f"INVALID_TAKE_PROFIT: TP ({tp_price:.5f}) liegt auf falscher Marktseite oder verletzt "
                f"Broker-Mindestabstand (Exec={exec_price:.5f}, MinDist={min_broker_dist:.5f})"
            )
            logging.error(f"FTMOBrokerAdapter: Order für {resolved_sym} abgewiesen. {reason_msg}")
            return {"status": "REJECTED", "reason": reason_msg}

        # Striktes Runden auf Broker-Vorgaben
        exec_price = round(exec_price, sym_info.digits)
        sl_price = round(sl_price, sym_info.digits)
        tp_price = round(tp_price, sym_info.digits)

        # Dynamischer Filling-Mode Guard
        filling_type, filling_str = self._resolve_filling_mode(sym_info)

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": resolved_sym,
            "volume": float(normalized_qty),
            "type": order_type,
            "price": exec_price,
            "sl": float(sl_price),
            "tp": float(tp_price),
            "deviation": 20,
            "magic": self.MAGIC_NUMBER,
            "comment": "INVARIX EXECUTOR",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_type,
        }

        logging.info(
            f"FTMOBrokerAdapter: Sende Order für {resolved_sym} | Vol: {normalized_qty} (raw: {qty}) | "
            f"Filling Mode: '{filling_str}' | SL: {sl_price} | TP: {tp_price}"
        )
        result = await asyncio.to_thread(mt5.order_send, request)
        if result is None:
            err = await asyncio.to_thread(mt5.last_error)
            logging.error(f"FTMOBrokerAdapter: order_send() API Call fehlgeschlagen. Error: {err}")
            return {"status": "FAILED", "reason": str(err)}

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            logging.info(f"FTMOBrokerAdapter: Order {result.order} (Magic: {self.MAGIC_NUMBER}, Lots: {normalized_qty}) erfolgreich ausgeführt.")
            return {
                "status": "FILLED",
                "order_id": str(result.order),
                "price": float(getattr(result, "price", 0.0) or exec_price),
                "qty": float(normalized_qty),
                "sl_price": float(sl_price),
                "tp_price": float(tp_price)
            }
        elif result.retcode == 10018:
            logging.warning(f"FTMOBrokerAdapter: Order technisch valide, aber Markt geschlossen (Wochenende). Retcode: 10018")
            return {"status": "MARKET_CLOSED", "retcode": 10018}
        else:
            logging.error(f"FTMOBrokerAdapter: Order abgelehnt. Retcode: {result.retcode}, Comment: {result.comment}")
            return {"status": "REJECTED", "reason": result.comment, "retcode": result.retcode}

    async def cancel_order_unlocked(self, order_id: str) -> bool:
        """Storniert eine schwebende MT5 Pending Order real über TRADE_ACTION_REMOVE."""
        if not await self._ensure_connected():
            logging.error(f"FTMOBrokerAdapter: cancel_order({order_id}) abgebrochen – keine MT5-Verbindung.")
            return False

        try:
            ticket_id = int(str(order_id).strip())
        except ValueError:
            logging.error(f"FTMOBrokerAdapter: Ungültige numerische MT5 Order-ID für Stornierung: '{order_id}'")
            return False

        request = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": ticket_id,
            "magic": self.MAGIC_NUMBER,
            "comment": "INVARIX CANCEL"
        }

        result = await asyncio.to_thread(mt5.order_send, request)
        if result is None:
            err = await asyncio.to_thread(mt5.last_error)
            logging.error(f"FTMOBrokerAdapter: TRADE_ACTION_REMOVE für Order {ticket_id} fehlgeschlagen. Error: {err}")
            return False

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            logging.info(f"FTMOBrokerAdapter: Pending Order {ticket_id} erfolgreich via TRADE_ACTION_REMOVE gelöscht.")
            return True

        logging.error(f"FTMOBrokerAdapter: Stornierung von Order {ticket_id} abgelehnt. Retcode: {result.retcode}, Comment: {result.comment}")
        return False

    async def flatten_account_unlocked(self, account_id: str) -> bool:
        """
        Schließt alle offenen Positionen des MT5-Kontos über Gegen-Orders (TRADE_ACTION_DEAL)
        und löscht parallel alle verwaisten schwebenden Orders (TRADE_ACTION_REMOVE).
        """
        if not await self._ensure_connected():
            logging.error(f"FTMOBrokerAdapter: flatten_account({account_id}) fehlgeschlagen – keine MT5-Verbindung.")
            return False

        overall_success = True

        # 1. Alle offenen Positionen abrufen und glattstellen
        positions = await asyncio.to_thread(mt5.positions_get)
        if positions is None:
            err = await asyncio.to_thread(mt5.last_error)
            logging.error(f"FTMOBrokerAdapter: Konnte offene Positionen für Flatten nicht abrufen. Error: {err}")
            overall_success = False
        else:
            logging.info(f"FTMOBrokerAdapter: Starte flatten_account für '{account_id}' – {len(positions)} offene Position(en) gefunden.")
            for pos in positions:
                sym = pos.symbol
                ticket = pos.ticket
                volume = float(pos.volume)
                pos_type = pos.type

                sym_info = await asyncio.to_thread(mt5.symbol_info, sym)
                if sym_info is None:
                    logging.error(f"FTMOBrokerAdapter: Keine Symbol-Daten zum Schließen von Position {ticket} ({sym}).")
                    overall_success = False
                    continue

                filling_type, filling_str = self._resolve_filling_mode(sym_info)
                pos_closed = False

                for attempt in range(5):
                    tick = await asyncio.to_thread(mt5.symbol_info_tick, sym)
                    if tick is None:
                        logging.error(f"FTMOBrokerAdapter: Keine Tick-Daten für Position {ticket} ({sym}). Versuch {attempt+1}/5.")
                        await asyncio.sleep(0.25)
                        continue

                    # Gegen-Order bestimmen: Long -> Verkauf zum Bid | Short -> Rückkauf zum Ask
                    if pos_type == mt5.POSITION_TYPE_BUY:
                        close_type = mt5.ORDER_TYPE_SELL
                        close_price = tick.bid if tick.bid > 0.0 else tick.last
                    else:
                        close_type = mt5.ORDER_TYPE_BUY
                        close_price = tick.ask if tick.ask > 0.0 else tick.last

                    if close_price <= 0.0:
                        logging.error(f"FTMOBrokerAdapter: Ungültiger Schließkurs (0.0) für Position {ticket} ({sym}). Markt geschlossen?")
                        break

                    close_price = round(close_price, sym_info.digits)

                    close_req = {
                        "action": mt5.TRADE_ACTION_DEAL,
                        "position": ticket,
                        "symbol": sym,
                        "volume": volume,
                        "type": close_type,
                        "price": close_price,
                        "deviation": 100,
                        "magic": self.MAGIC_NUMBER,
                        "comment": "INVARIX FLATTEN",
                        "type_time": mt5.ORDER_TIME_GTC,
                        "type_filling": filling_type,
                    }

                    res = await asyncio.to_thread(mt5.order_send, close_req)
                    if res is not None and res.retcode in (mt5.TRADE_RETCODE_DONE, 10036):
                        logging.info(
                            f"FTMOBrokerAdapter: Position {ticket} ({sym}, {volume} Lots) erfolgreich geschlossen "
                            f"zum Kurs {close_price} (Filling: {filling_str})."
                        )
                        pos_closed = True
                        break
                    elif res is not None and res.retcode in (10004, 10015, 10020, 10021):
                        logging.warning(f"FTMOBrokerAdapter: Requote/Preis-Fehler beim Flatten ({res.retcode}). Retry {attempt+1}/5...")
                        await asyncio.sleep(0.25)
                    else:
                        ret = getattr(res, "retcode", "None") if res else "None"
                        comment = getattr(res, "comment", "No response") if res else "No response"
                        logging.error(f"FTMOBrokerAdapter: Fehler beim Schließen von Position {ticket} ({sym}). Retcode: {ret}, Comment: {comment}")
                        break
                
                if not pos_closed:
                    overall_success = False

        # 2. Alle verwaisten schwebenden Orders (Pending Orders) stornieren
        pending_orders = await asyncio.to_thread(mt5.orders_get)
        if pending_orders is None:
            err = await asyncio.to_thread(mt5.last_error)
            logging.error(f"FTMOBrokerAdapter: Konnte Pending Orders für Flatten nicht abrufen. Error: {err}")
            overall_success = False
        else:
            if pending_orders:
                logging.info(f"FTMOBrokerAdapter: Lösche {len(pending_orders)} schwebende Pending Order(s)...")
            for ord_obj in pending_orders:
                ord_ticket = ord_obj.ticket
                cancelled = await self.cancel_order_unlocked(str(ord_ticket))
                if not cancelled:
                    overall_success = False

        return overall_success
    async def flatten_position_unlocked(self, account_id: str, symbol: str, order_id: str = "", **kwargs) -> dict:
        if not await self._ensure_connected():
            return {"status": "FAILED", "reason": "MT5_NOT_CONNECTED"}

        resolved_sym = await self._resolve_broker_symbol(symbol)
        target_pos = None
        clean_order_id = str(order_id).strip() if order_id else ""

        positions = await asyncio.to_thread(mt5.positions_get, symbol=resolved_sym) or []
        
        # 1. Prio: Suche über exakte Order ID (Ticket)
        if clean_order_id and clean_order_id.isdigit():
            for pos in positions:
                if str(pos.ticket) == clean_order_id:
                    target_pos = pos
                    break
        
        # 2. Prio: Suche über Magic Number
        if target_pos is None:
            for pos in positions:
                if getattr(pos, "magic", 0) == self.MAGIC_NUMBER:
                    target_pos = pos
                    break
                    
        # 3. Prio: Erste offene Position für dieses Symbol
        if target_pos is None and positions:
            target_pos = positions[0]

        if target_pos is None:
            # Idempotenz & Säuberung eventuell noch schwebender Orders für dieses Instrument
            orders = await asyncio.to_thread(mt5.orders_get, symbol=resolved_sym) or []
            for ord_obj in orders:
                if getattr(ord_obj, "magic", 0) == self.MAGIC_NUMBER:
                    await self.cancel_order_unlocked(str(ord_obj.ticket))
            return {"status": "ALREADY_FLAT"}

        sym_info = await asyncio.to_thread(mt5.symbol_info, resolved_sym)
        if sym_info is None:
            return {"status": "FAILED", "reason": "NO_SYMBOL_INFO"}

        close_type = mt5.ORDER_TYPE_SELL if target_pos.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY
        filling_type, filling_str = self._resolve_filling_mode(sym_info)

        # Retry-Loop für Re-Quotes & Latenzen
        for attempt in range(5):
            tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
            if tick is None:
                return {"status": "FAILED", "reason": "NO_TICK_DATA"}

            close_price = tick.bid if target_pos.type == mt5.POSITION_TYPE_BUY else tick.ask
            if close_price <= 0.0:
                close_price = tick.last
            close_price = round(close_price, sym_info.digits)

            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "position": int(target_pos.ticket),
                "symbol": resolved_sym,
                "volume": float(target_pos.volume),
                "type": close_type,
                "price": close_price,
                "deviation": 100, # 10 Pips Notfall-Toleranz
                "magic": self.MAGIC_NUMBER,
                "comment": "INVARIX HARD FLATTEN",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling_type,
            }

            res = await asyncio.to_thread(mt5.order_send, request)
            if res is None:
                err = await asyncio.to_thread(mt5.last_error)
                return {"status": "FAILED", "reason": str(err)}

            if res.retcode == mt5.TRADE_RETCODE_DONE:
                from datetime import timedelta

                target_ticket = int(target_pos.ticket)
                res_deal_ticket = int(getattr(res, "deal", 0) or 0)
                fallback_price = float(getattr(res, "price", 0.0) or close_price)

                final_price = fallback_price
                net_pnl = 0.0
                has_net_pnl = False

                for _ in range(6):
                    await asyncio.sleep(0.15)
                    now_utc = datetime.now(timezone.utc)
                    date_from = now_utc - timedelta(hours=2)
                    date_to = now_utc + timedelta(hours=6)
                    try:
                        deals = await asyncio.to_thread(mt5.history_deals_get, date_from, date_to)
                    except Exception as hist_err:
                        logging.warning(f"FTMOBrokerAdapter: history_deals_get Fehler nach Flatten ({target_ticket}): {hist_err}")
                        deals = None

                    if not deals:
                        continue

                    matched_deals = []
                    for d in deals:
                        if getattr(d, "entry", None) in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_INOUT):
                            if target_ticket > 0:
                                if int(getattr(d, "position_id", 0) or 0) == target_ticket:
                                    matched_deals.append(d)
                            elif res_deal_ticket > 0:
                                if int(getattr(d, "ticket", 0) or 0) == res_deal_ticket:
                                    matched_deals.append(d)

                    if matched_deals:
                        net_pnl = sum(
                            float(getattr(d, "profit", 0.0) or 0.0)
                            + float(getattr(d, "swap", 0.0) or 0.0)
                            + float(getattr(d, "commission", 0.0) or 0.0)
                            for d in matched_deals
                        )
                        latest_deal = max(
                            matched_deals,
                            key=lambda x: (
                                getattr(x, "time_msc", 0),
                                getattr(x, "time", 0),
                                getattr(x, "ticket", 0),
                            ),
                        )
                        deal_price = float(getattr(latest_deal, "price", 0.0) or 0.0)
                        if deal_price > 0.0:
                            final_price = deal_price
                        has_net_pnl = True
                        break

                res_payload = {
                    "status": "FILLED",
                    "price": final_price,
                    "qty": float(target_pos.volume),
                    "ticket": target_ticket,
                    "has_net_pnl": has_net_pnl,
                }
                if has_net_pnl:
                    res_payload["net_pnl"] = round(net_pnl, 2)
                return res_payload
            elif res.retcode in (10004, 10015, 10021):
                logging.warning(f"FTMOBrokerAdapter: Requote/Preis-Fehler beim Flatten ({res.retcode}). Retry {attempt+1}/5...")
                await asyncio.sleep(0.25)
            else:
                return {"status": "FAILED", "retcode": res.retcode, "reason": res.comment}
        
        return {"status": "FAILED", "reason": "MAX_RETRIES_REACHED"}

    async def get_open_positions_unlocked(self, account_id: str) -> list | None:
        if not await self._ensure_connected():
            return None
        positions = await asyncio.to_thread(mt5.positions_get)
        if positions is None:
            return None
        return [pos._asdict() for pos in positions]

    async def get_closed_deal_info_unlocked(self, symbol: str, ticket: int = 0) -> dict | None:
        if not await self._ensure_connected():
            return None
            
        from datetime import timedelta
        date_from = datetime.now(timezone.utc) - timedelta(hours=48)
        date_to = datetime.now(timezone.utc) + timedelta(hours=6)
        deals = await asyncio.to_thread(mt5.history_deals_get, date_from, date_to)
        
        if deals is None or len(deals) == 0:
            return None
            
        clean_sym = _normalize_darwinex_symbol(symbol) or symbol.replace("=X", "")
        
        valid_deals = []
        for d in deals:
            if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_INOUT):
                if ticket > 0:
                    if d.position_id == ticket:
                        valid_deals.append(d)
                else:
                    deal_sym_raw = str(getattr(d, "symbol", "") or "")
                    deal_sym_norm = _normalize_darwinex_symbol(deal_sym_raw)
                    if (clean_sym and deal_sym_norm == clean_sym) or (clean_sym in deal_sym_raw.upper()):
                        valid_deals.append(d)
                    
        if not valid_deals:
            return None
            
        latest_deal = max(valid_deals, key=lambda x: (getattr(x, "time_msc", 0), x.time, getattr(x, "ticket", 0)))
        if ticket > 0:
            pos_deals = valid_deals
        else:
            latest_pos_id = int(getattr(latest_deal, "position_id", 0) or 0)
            if latest_pos_id > 0:
                pos_deals = [d for d in valid_deals if int(getattr(d, "position_id", 0) or 0) == latest_pos_id]
            else:
                pos_deals = [latest_deal]

        net_pnl = round(
            sum(
                float(getattr(d, "profit", 0.0) or 0.0)
                + float(getattr(d, "swap", 0.0) or 0.0)
                + float(getattr(d, "commission", 0.0) or 0.0)
                for d in pos_deals
            ),
            2,
        )
        if net_pnl == 0.0:
            net_pnl = 0.0

        return {
            "price": float(latest_deal.price),
            "profit": float(latest_deal.profit),
            "time": latest_deal.time,
            "comment": str(latest_deal.comment),
            "has_net_pnl": True,
            "net_pnl": net_pnl,
            "deal_count": len(pos_deals),
            "position_id": int(getattr(latest_deal, "position_id", 0) or 0)
        }

    async def get_working_orders_unlocked(self, account_id: str) -> list:
        if not await self._ensure_connected():
            return []
        orders = await asyncio.to_thread(mt5.orders_get)
        if orders is None:
            return []
        return [ord_item._asdict() for ord_item in orders]

    async def get_account_info_unlocked(self, account_id: str = "") -> dict | None:
        if not await self._ensure_connected():
            return None

        acc_info = await asyncio.to_thread(mt5.account_info)
        if acc_info is None:
            return None

        # Täglichen realisierten PnL aus Deals ermitteln (MT5 Serverzeit EET/EEST als Pseudo-UTC)
        from datetime import time as dt_time, timedelta
        now_utc = datetime.now(timezone.utc)
        try:
            from zoneinfo import ZoneInfo
            server_date = now_utc.astimezone(ZoneInfo("Europe/Athens")).date()
        except Exception:
            server_date = (now_utc + timedelta(hours=2)).date()

        today_midnight = datetime.combine(server_date, dt_time(0, 0, 0), tzinfo=timezone.utc)
        date_to = now_utc + timedelta(hours=6)

        realized_pnl = 0.0
        deals = await asyncio.to_thread(mt5.history_deals_get, today_midnight, date_to)
        if deals:
            for d in deals:
                if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_INOUT):
                    realized_pnl += float(d.profit) + float(d.swap) + float(d.commission)

        floating_pnl = float(acc_info.profit)
        daily_pnl = realized_pnl + floating_pnl

        return {
            "account": str(acc_info.login),
            "server": str(acc_info.server),
            "currency": str(acc_info.currency) or "EUR",
            "balance": float(acc_info.balance),
            "equity": float(acc_info.equity),
            "realized_pnl": realized_pnl,
            "unrealized_pnl": floating_pnl,
            "daily_pnl": daily_pnl
        }

    async def partial_close_unlocked(self, account_id: str, symbol: str, qty: float, is_long: bool, current_price: float = 0.0, order_id: str = "") -> dict:
        if not await self._ensure_connected():
            return {"status": "FAILED", "reason": "MT5_NOT_CONNECTED"}

        resolved_sym = await self._resolve_broker_symbol(symbol)
        sym_info = await asyncio.to_thread(mt5.symbol_info, resolved_sym)
        if sym_info is None:
            return {"status": "FAILED", "reason": "NO_SYMBOL_INFO"}

        normalized_qty, is_vol_valid = self._normalize_volume(qty, sym_info)
        if not is_vol_valid:
            return {
                "status": "VOLUME_TOO_SMALL",
                "reason": f"Normalized volume {normalized_qty} < volume_min {sym_info.volume_min}"
            }

        target_pos = None
        expected_type = mt5.POSITION_TYPE_BUY if is_long else mt5.POSITION_TYPE_SELL
        clean_target_id = str(order_id).strip() if order_id else ""

        # Verifikationsschleife für MT5-Cache-Lag
        for attempt in range(10):
            positions = await asyncio.to_thread(mt5.positions_get, symbol=resolved_sym) or []
            
            if clean_target_id:
                for pos in positions:
                    if str(pos.ticket).strip() == clean_target_id or str(getattr(pos, "identifier", "")).strip() == clean_target_id:
                        target_pos = pos
                        break
            
            if target_pos is None:
                for pos in positions:
                    if pos.type == expected_type and getattr(pos, "magic", 0) == self.MAGIC_NUMBER:
                        target_pos = pos
                        break
                if target_pos is None:
                    for pos in positions:
                        if pos.type == expected_type:
                            target_pos = pos
                            break
            
            if target_pos is not None:
                break
            await asyncio.sleep(0.03)

        if target_pos is None:
            return {"status": "NO_POSITION_FOUND", "reason": f"Ticket {clean_target_id or 'ANY'} not found for direction"}

        if normalized_qty >= float(target_pos.volume):
            return {
                "status": "INVALID_PARTIAL_VOLUME",
                "reason": f"Partial volume {normalized_qty} >= position volume {target_pos.volume}"
            }

        tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
        if tick is None:
            return {"status": "FAILED", "reason": "NO_TICK_DATA"}

        close_type = mt5.ORDER_TYPE_SELL if is_long else mt5.ORDER_TYPE_BUY
        close_price = tick.bid if is_long else tick.ask
        if close_price <= 0.0:
            close_price = tick.last
        if close_price <= 0.0 and current_price and float(current_price) > 0.0:
            close_price = float(current_price)
        if close_price <= 0.0:
            return {"status": "MARKET_CLOSED", "retcode": 10018}

        close_price = round(close_price, sym_info.digits)
        filling_type, filling_str = self._resolve_filling_mode(sym_info)

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": int(target_pos.ticket),
            "symbol": resolved_sym,
            "volume": float(normalized_qty),
            "type": close_type,
            "price": close_price,
            "deviation": 20,
            "magic": self.MAGIC_NUMBER,
            "comment": "INVARIX PARTIAL CLOSE",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_type,
        }

        logging.info(
            f"FTMOBrokerAdapter: Sende PARTIAL_CLOSE für Ticket {target_pos.ticket} ({resolved_sym}) | "
            f"Vol: {normalized_qty} | Kurs: {close_price} | Filling: {filling_str}"
        )
        res = await asyncio.to_thread(mt5.order_send, request)
        if res is None:
            err = await asyncio.to_thread(mt5.last_error)
            return {"status": "FAILED", "reason": str(err)}

        if res.retcode == mt5.TRADE_RETCODE_DONE:
            return {
                "status": "FILLED",
                "order_id": str(res.order),
                "ticket": int(target_pos.ticket),
                "price": float(getattr(res, "price", 0.0) or close_price),
                "qty": float(normalized_qty)
            }
        elif res.retcode == 10018:
            return {"status": "MARKET_CLOSED", "retcode": 10018}
        else:
            return {"status": "REJECTED", "retcode": res.retcode, "reason": res.comment}

    async def modify_stop_loss_unlocked(self, account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
        if not await self._ensure_connected():
            return {"status": "FAILED", "reason": "MT5_NOT_CONNECTED"}

        resolved_sym = await self._resolve_broker_symbol(symbol)
        sym_info = await asyncio.to_thread(mt5.symbol_info, resolved_sym)
        if sym_info is None:
            return {"status": "FAILED", "reason": "NO_SYMBOL_INFO"}

        target_pos = None
        clean_target_id = str(order_id).strip() if order_id else ""
        expected_max_vol = float(new_qty) if new_qty is not None and float(new_qty) > 0.0 else None

        # Verifikationsschleife für MT5-Cache-Lag (inkl. Volumenprüfung für Tranchierung)
        for attempt in range(10):
            positions = await asyncio.to_thread(mt5.positions_get, symbol=resolved_sym) or []
            current_target = None
            
            if clean_target_id:
                for pos in positions:
                    if str(pos.ticket).strip() == clean_target_id or str(getattr(pos, "identifier", "")).strip() == clean_target_id:
                        current_target = pos
                        break
            
            if current_target is None and positions:
                magic_positions = [pos for pos in positions if getattr(pos, "magic", 0) == self.MAGIC_NUMBER]
                candidate_positions = magic_positions if magic_positions else list(positions)
                if expected_max_vol is not None:
                    for pos in candidate_positions:
                        if float(pos.volume) <= expected_max_vol + 1e-8:
                            current_target = pos
                            break
                    if current_target is None and candidate_positions:
                        current_target = candidate_positions[0]
                elif candidate_positions:
                    current_target = candidate_positions[0]

            if current_target is not None:
                if expected_max_vol is not None:
                    # Warte auf Volume-Update nach Partial Close
                    if float(current_target.volume) <= expected_max_vol + 1e-8:
                        target_pos = current_target
                        break
                else:
                    target_pos = current_target
                    break
                    
            await asyncio.sleep(0.03)

        if target_pos is None:
            if clean_target_id and not clean_target_id.startswith("AUTO_"):
                logging.warning(f"FTMOBrokerAdapter: Keine Position mit Ticket {clean_target_id} (oder Volumen nicht aktuell) gefunden.")
                return {"status": "NO_POSITION_FOUND", "reason": f"Ticket {clean_target_id} not found or vol wait failed"}
            return {"status": "NO_POSITION_FOUND", "reason": "No positions for symbol"}

        if clean_target_id and not clean_target_id.startswith("AUTO_") and str(target_pos.ticket).strip() != clean_target_id:
            logging.info(
                f"FTMOBrokerAdapter: Ticket-Wechsel erkannt für {resolved_sym} "
                f"(alt: {clean_target_id} -> neu: {target_pos.ticket}, Vol: {target_pos.volume})."
            )

        current_tp = float(getattr(target_pos, "tp", 0.0) or 0.0)
        
        rounded_sl = round(float(new_sl), sym_info.digits)
        pos_sl = float(getattr(target_pos, "sl", 0.0) or 0.0)
        
        if abs(pos_sl - rounded_sl) < (10 ** -sym_info.digits):
            return {"status": "MODIFIED", "reason": "ALREADY_AT_PRICE", "new_sl": pos_sl, "ticket": int(target_pos.ticket)}

        tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
        if tick is None or (tick.bid <= 0.0 and tick.ask <= 0.0):
            return {"status": "MARKET_CLOSED", "reason": "NO_TICK_DATA"}

        point = float(getattr(sym_info, "point", 0.00001) or 0.00001)
        stops_level = int(getattr(sym_info, "trade_stops_level", 0) or 0)
        min_dist = stops_level * point

        if target_pos.type == mt5.POSITION_TYPE_BUY:
            check_price = tick.bid if tick.bid > 0.0 else tick.last
            if rounded_sl >= (check_price - min_dist):
                return {"status": "REJECTED", "reason": "INVALID_STOPS_DISTANCE", "detail": f"SL {rounded_sl} >= {check_price - min_dist}"}
        elif target_pos.type == mt5.POSITION_TYPE_SELL:
            check_price = tick.ask if tick.ask > 0.0 else tick.last
            if rounded_sl <= (check_price + min_dist):
                return {"status": "REJECTED", "reason": "INVALID_STOPS_DISTANCE", "detail": f"SL {rounded_sl} <= {check_price + min_dist}"}

        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": int(target_pos.ticket),
            "symbol": resolved_sym,
            "sl": float(rounded_sl),
            "tp": float(current_tp),
            "magic": self.MAGIC_NUMBER,
            "comment": "INVARIX TRAILING"
        }
        
        res = await asyncio.to_thread(mt5.order_send, request)
        if res is None:
            err = await asyncio.to_thread(mt5.last_error)
            return {"status": "FAILED", "reason": str(err)}

        if res.retcode in (mt5.TRADE_RETCODE_DONE, 10025):
            return {"status": "MODIFIED", "new_sl": rounded_sl, "ticket": int(target_pos.ticket)}
        else:
            return {"status": "REJECTED", "retcode": res.retcode, "reason": res.comment}


class ExecutorDaemon:
    def __init__(self):
        self.reporter = TelegramReporter(TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)
        self.ops_token = OPS_TELEGRAM_BOT_TOKEN
        self.ops_reporter = TelegramReporter(self.ops_token, TELEGRAM_CHAT_ID)
        self.kill_in_progress = False
        self.kill_confirm_deadline = 0.0
        self.unlock_confirm_deadline = 0.0
        self.lockdown_notified = False
        self.nt8 = NinjaTraderAdapter()
        self.ftmo = FTMOBrokerAdapter()
        self.kill_event = asyncio.Event()
        self.active_adapters = {"apex": self.nt8, "eod_futures": self.nt8, "ftmo": self.ftmo, "darwinex": self.ftmo}
        self._telemetry_session = None
        self._telemetry_flight_active = False
        self._telemetry_last_log_time = 0.0
        self._telemetry_error_state = False
        self._telemetry_enabled = True
        self._journal_telemetry_flight_active = False
        self._journal_telemetry_dirty = False
        self._journal_telemetry_last_log_time = 0.0
        self._journal_telemetry_error_state = False
        self._dwx_journal_telemetry_flight_active = False
        self._dwx_journal_telemetry_dirty = False
        self._dwx_journal_telemetry_last_log_time = 0.0
        self._dwx_journal_telemetry_error_state = False
        self._last_darwinex_journal_sig = None
        # Spooler Queue Verzeichnisse anlegen
        if EXECUTOR_SIGNALS_DIR:
            _sig_dir_path = Path(EXECUTOR_SIGNALS_DIR)
            self.signals_dir = _sig_dir_path if _sig_dir_path.is_absolute() else (script_dir / _sig_dir_path)
        else:
            self.signals_dir = script_dir / "signals"
        self.dir_pending = self.signals_dir / "01_pending"
        self.dir_processing = self.signals_dir / "02_processing"
        self.dir_executed = self.signals_dir / "03_executed"
        self.dir_rejected = self.signals_dir / "04_rejected"

        self.dir_awaiting_approval = self.signals_dir / "05_awaiting_approval"
        self._approval_lock = asyncio.Lock()
        self._processed_approvals: set[str] = set()

        for d in [self.dir_pending, self.dir_processing, self.dir_executed, self.dir_rejected, self.dir_awaiting_approval]:
            d.mkdir(parents=True, exist_ok=True)

    def _get_user_dir(self, username: str | None = None) -> Path:
        clean_user = str(username).strip() if username is not None else ""
        resolved_user = clean_user or EXECUTOR_USER
        return script_dir / "users" / resolved_user

    async def _get_telemetry_session(self) -> aiohttp.ClientSession:
        if self._telemetry_session is None or self._telemetry_session.closed:
            timeout = aiohttp.ClientTimeout(total=4.0, connect=2.0)
            headers = {"User-Agent": f"INVARIX-Daemon/{NODE_ORIGIN}"}
            self._telemetry_session = aiohttp.ClientSession(timeout=timeout, headers=headers)
        return self._telemetry_session

    async def _close_telemetry_session(self):
        if self._telemetry_session and not self._telemetry_session.closed:
            await self._telemetry_session.close()

    async def _push_telemetry_background(self, payload: dict):
        try:
            session = await self._get_telemetry_session()
            headers = {
                "Authorization": f"Bearer {TELEMETRY_SECRET_TOKEN}",
                "Content-Type": "application/json"
            }
            async with session.post(TELEMETRY_ENDPOINT_URL, json=payload, headers=headers) as resp:
                if resp.status == 200:
                    if self._telemetry_error_state:
                        logging.info("Telemetrie-Verbindung zu Hetzner erfolgreich wiederhergestellt.")
                        self._telemetry_error_state = False
                        self._telemetry_last_log_time = 0.0
                else:
                    raise Exception(f"HTTP {resp.status} - {await resp.text()}")
        except Exception as e:
            self._telemetry_error_state = True
            now = time.monotonic()
            if now - self._telemetry_last_log_time >= 300.0:
                logging.warning(f"Telemetrie-Push fehlgeschlagen: {e} (nächste Warnung in 5 Min.)")
                self._telemetry_last_log_time = now
        finally:
            self._telemetry_flight_active = False

    def _resolve_journal_telemetry_url(self) -> str:
        env_url = os.getenv("TELEMETRY_JOURNAL_ENDPOINT_URL", "").strip(" \r\n\"'")
        if env_url:
            return env_url

        base_url = str(TELEMETRY_ENDPOINT_URL or "").strip(" \r\n\"'")
        if not base_url:
            return ""
        if base_url.endswith("/fleet"):
            return base_url[:-len("/fleet")] + "/journal"
        return base_url.rstrip("/") + "/journal"

    def _trigger_journal_telemetry_push(self):
        if not self._telemetry_enabled or not TELEMETRY_SECRET_TOKEN or self.kill_event.is_set():
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return

        if self._journal_telemetry_flight_active:
            self._journal_telemetry_dirty = True
            return

        self._journal_telemetry_flight_active = True
        self._journal_telemetry_dirty = False
        asyncio.create_task(self._push_journal_telemetry_background())

    async def _push_journal_telemetry_background(self):
        try:
            journal_path = self._get_user_dir() / "trade_journal.csv"
            if not journal_path.exists():
                return

            with JournalLock(journal_path):
                with open(journal_path, 'r', encoding='utf-8-sig') as f:
                    csv_content = f.read()

            if not csv_content.strip():
                return

            if len(csv_content.encode("utf-8")) > 2000000:
                logging.warning("Journal-Telemetrie übersprungen: trade_journal.csv überschreitet 2 MB Limit.")
                return

            row_count = max(0, len([ln for ln in csv_content.splitlines() if ln.strip()]) - 1)
            payload = {
                "schema_version": 1,
                "node_origin": NODE_ORIGIN,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "row_count": row_count,
                "csv_content": csv_content
            }

            target_url = self._resolve_journal_telemetry_url()
            if not target_url:
                return

            session = await self._get_telemetry_session()
            headers = {
                "Authorization": f"Bearer {TELEMETRY_SECRET_TOKEN}",
                "Content-Type": "application/json"
            }
            async with session.post(target_url, json=payload, headers=headers) as resp:
                if resp.status == 200:
                    if self._journal_telemetry_error_state:
                        logging.info("Journal-Telemetrie zu Hetzner wiederhergestellt.")
                        self._journal_telemetry_error_state = False
                        self._journal_telemetry_last_log_time = 0.0
                else:
                    raise Exception(f"HTTP {resp.status} - {await resp.text()}")
        except Exception as e:
            self._journal_telemetry_error_state = True
            now = time.monotonic()
            if now - self._journal_telemetry_last_log_time >= 300.0:
                logging.warning(f"Journal-Telemetrie-Push fehlgeschlagen: {e} (nächste Warnung in 5 Min.)")
                self._journal_telemetry_last_log_time = now
        finally:
            self._journal_telemetry_flight_active = False
            if self._journal_telemetry_dirty and self._telemetry_enabled and not self.kill_event.is_set():
                self._journal_telemetry_dirty = False
                self._journal_telemetry_flight_active = True
                asyncio.create_task(self._push_journal_telemetry_background())

    def _trigger_darwinex_journal_telemetry_push(self):
        if (
            EXECUTOR_USER != "admin"
            or not self._telemetry_enabled
            or not TELEMETRY_SECRET_TOKEN
            or self.kill_event.is_set()
        ):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return

        dwx_journal_path = script_dir / "users" / "admin_darwinex" / "trade_journal.csv"
        if not dwx_journal_path.exists():
            return

        try:
            st = dwx_journal_path.stat()
            current_sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return

        if current_sig == self._last_darwinex_journal_sig:
            return

        if self._dwx_journal_telemetry_flight_active:
            self._dwx_journal_telemetry_dirty = True
            return

        self._dwx_journal_telemetry_flight_active = True
        self._dwx_journal_telemetry_dirty = False
        asyncio.create_task(self._push_darwinex_journal_telemetry_background())

    async def _push_darwinex_journal_telemetry_background(self):
        try:
            if (
                EXECUTOR_USER != "admin"
                or not self._telemetry_enabled
                or not TELEMETRY_SECRET_TOKEN
                or self.kill_event.is_set()
            ):
                return

            dwx_journal_path = script_dir / "users" / "admin_darwinex" / "trade_journal.csv"
            if not dwx_journal_path.exists():
                return

            with JournalLock(dwx_journal_path):
                if not dwx_journal_path.exists():
                    return
                st = dwx_journal_path.stat()
                current_sig = (st.st_mtime_ns, st.st_size)
                with open(dwx_journal_path, 'r', encoding='utf-8-sig') as f:
                    csv_content = f.read()

            if not csv_content.strip():
                return

            if len(csv_content.encode("utf-8")) > 2000000:
                logging.warning("Darwinex-Journal-Telemetrie übersprungen: users/admin_darwinex/trade_journal.csv überschreitet 2 MB Limit.")
                return

            row_count = max(0, len([ln for ln in csv_content.splitlines() if ln.strip()]) - 1)
            payload = {
                "schema_version": 1,
                "node_origin": NODE_ORIGIN,
                "source": "darwinex",
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "row_count": row_count,
                "csv_content": csv_content
            }

            target_url = self._resolve_journal_telemetry_url()
            if not target_url:
                return

            session = await self._get_telemetry_session()
            headers = {
                "Authorization": f"Bearer {TELEMETRY_SECRET_TOKEN}",
                "Content-Type": "application/json"
            }
            async with session.post(target_url, json=payload, headers=headers) as resp:
                if resp.status == 200:
                    self._last_darwinex_journal_sig = current_sig
                    if self._dwx_journal_telemetry_error_state:
                        logging.info("Darwinex-Journal-Telemetrie zu Hetzner wiederhergestellt.")
                        self._dwx_journal_telemetry_error_state = False
                        self._dwx_journal_telemetry_last_log_time = 0.0
                else:
                    raise Exception(f"HTTP {resp.status} - {await resp.text()}")
        except Exception as e:
            self._dwx_journal_telemetry_error_state = True
            now = time.monotonic()
            if now - self._dwx_journal_telemetry_last_log_time >= 300.0:
                logging.warning(f"Darwinex-Journal-Telemetrie-Push fehlgeschlagen: {e} (nächste Warnung in 5 Min.)")
                self._dwx_journal_telemetry_last_log_time = now
        finally:
            self._dwx_journal_telemetry_flight_active = False
            if (
                self._dwx_journal_telemetry_dirty
                and EXECUTOR_USER == "admin"
                and self._telemetry_enabled
                and TELEMETRY_SECRET_TOKEN
                and not self.kill_event.is_set()
            ):
                self._dwx_journal_telemetry_dirty = False
                self._dwx_journal_telemetry_flight_active = True
                asyncio.create_task(self._push_darwinex_journal_telemetry_background())

    def _cleanup_fleet_snapshot(self):
        user_dir = self._get_user_dir()
        snap_json = user_dir / "fleet_snapshot.json"
        snap_tmp = user_dir / "fleet_snapshot.tmp"
        for p in (snap_json, snap_tmp):
            try:
                if p.exists():
                    p.unlink()
            except OSError as e:
                logging.warning(f"Konnte {p.name} nicht löschen: {e}")

    async def _collect_live_prices_for_snapshot(self, apex_positions=None, ftmo_positions=None) -> dict:
        live_prices = {}
        now_iso = datetime.now(timezone.utc).isoformat()

        try:
            if MT5_ENABLED and self.ftmo.connected and MT5_AVAILABLE:
                _, ftmo_cfg = self._load_lab_accounts_config()
                darwinex_cfg = self._load_darwinex_account_config()
                raw_tickers = list(ftmo_cfg.get("tickers", [])) + ["EURUSD", "GBPUSD", "USDJPY"]
                if darwinex_cfg or EXECUTOR_USER == "admin_darwinex":
                    raw_tickers += list(darwinex_cfg.get("tickers", [])) + [
                        "USDJPY", "GBPUSD", "EURUSD", "XAUUSD", "XTIUSD", "NDX"
                    ]
                if ftmo_positions:
                    for pos in ftmo_positions:
                        if isinstance(pos, dict) and pos.get("symbol"):
                            raw_tickers.append(str(pos.get("symbol")))

                alias_mirror_map = {
                    "XAUUSD": ("GC=F", "MGC"),
                    "XTIUSD": ("CL=F", "MCL"),
                    "NDX": ("NQ=F", "MNQ"),
                }

                seen_clean = set()
                for t in raw_tickers:
                    clean_sym = _normalize_darwinex_symbol(str(t))
                    if not clean_sym or clean_sym in seen_clean:
                        continue
                    seen_clean.add(clean_sym)

                    try:
                        async with self.ftmo._mt5_lock:
                            resolved_sym = await self.ftmo._resolve_broker_symbol(clean_sym)
                            tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
                        if tick is not None:
                            bid = float(getattr(tick, "bid", 0.0) or 0.0)
                            ask = float(getattr(tick, "ask", 0.0) or 0.0)
                            last = float(getattr(tick, "last", 0.0) or 0.0)
                            if bid > 0.0 or ask > 0.0 or last > 0.0:
                                tick_entry = {
                                    "bid": bid,
                                    "ask": ask,
                                    "last": last,
                                    "timestamp": now_iso
                                }
                                live_prices[clean_sym] = tick_entry
                                for mirror_key in alias_mirror_map.get(clean_sym, ()):
                                    live_prices[mirror_key] = dict(tick_entry)
                    except Exception as tick_err:
                        logging.debug(f"Live-Tick Abruf für {clean_sym} übersprungen: {tick_err}")
        except Exception as e:
            logging.warning(f"Fehler beim Sammeln der MT5 Live-Ticks für Snapshot: {e}")

        try:
            if NT8_ENABLED and apex_positions:
                for pos in apex_positions:
                    if not isinstance(pos, dict):
                        continue
                    raw_sym = str(pos.get("instrument") or pos.get("symbol") or "").strip()
                    if not raw_sym:
                        continue
                    norm_sym = self.nt8._resolve_micro_symbol(raw_sym)
                    px = 0.0
                    for field in ("price", "market_price", "last_price"):
                        val = _parse_float_safe(pos.get(field), fallback=0.0)
                        if val > 0.0:
                            px = val
                            break
                    if px > 0.0:
                        nt8_tick_entry = {
                            "bid": px,
                            "ask": px,
                            "last": px,
                            "timestamp": now_iso
                        }
                        live_prices[norm_sym] = nt8_tick_entry
                        yf_alias = self.nt8.YFINANCE_MAPPING.get(norm_sym)
                        if yf_alias and yf_alias != norm_sym:
                            live_prices[yf_alias] = dict(nt8_tick_entry)
        except Exception as e:
            logging.warning(f"Fehler beim Sammeln der NT8 Positionskurse für Snapshot: {e}")

        try:
            if NT8_ENABLED and NT8_ACCOUNT and self.nt8.connected:
                apex_cfg, _ = self._load_lab_accounts_config()
                raw_nt8_tickers = list((apex_cfg or {}).get("tickers", [])) + ["MNQ", "MCL", "MGC", "M6E"]
                seen_nt8 = set()
                for t in raw_nt8_tickers:
                    norm_sym = self.nt8._resolve_micro_symbol(str(t))
                    if not norm_sym or norm_sym in seen_nt8:
                        continue
                    seen_nt8.add(norm_sym)
                    if norm_sym in live_prices:
                        continue
                    try:
                        quote = await self.nt8.get_quote(norm_sym, NT8_ACCOUNT)
                        if isinstance(quote, dict):
                            q_bid = _parse_float_safe(quote.get("bid"), fallback=0.0)
                            q_ask = _parse_float_safe(quote.get("ask"), fallback=0.0)
                            q_last = _parse_float_safe(quote.get("last"), fallback=0.0)
                            if q_bid > 0.0 or q_ask > 0.0 or q_last > 0.0:
                                eff_bid = q_bid if q_bid > 0.0 else q_last
                                eff_ask = q_ask if q_ask > 0.0 else q_last
                                if q_last > 0.0:
                                    eff_last = q_last
                                elif q_bid > 0.0 and q_ask > 0.0:
                                    eff_last = (q_bid + q_ask) / 2.0
                                else:
                                    eff_last = q_bid if q_bid > 0.0 else q_ask
                                nt8_tick_entry = {
                                    "bid": eff_bid,
                                    "ask": eff_ask,
                                    "last": eff_last,
                                    "timestamp": now_iso,
                                }
                                live_prices[norm_sym] = nt8_tick_entry
                                yf_alias = self.nt8.YFINANCE_MAPPING.get(norm_sym)
                                if yf_alias and yf_alias != norm_sym:
                                    live_prices[yf_alias] = dict(nt8_tick_entry)
                    except Exception as quote_err:
                        logging.debug(f"NT8 GET_QUOTE Abruf für {norm_sym} übersprungen: {quote_err}")
        except Exception as e:
            logging.warning(f"Fehler beim Sammeln der NT8 Live-Quotes für Snapshot: {e}")

        return live_prices

    async def write_fleet_snapshot(self, ftmo_positions=None, apex_positions=None):
        if self.kill_event.is_set():
            return
            
        try:
            ftmo_acc = str(MT5_LOGIN) if MT5_LOGIN > 0 else "FTMO"
            apex_cfg, ftmo_cfg = self._load_lab_accounts_config()
            nt8_check_str = f"{apex_cfg.get('_key', '')} {apex_cfg.get('name', '')} {apex_cfg.get('broker', '')} {apex_cfg.get('account_type', '')}".lower()
            nt8_account_type = "eod_futures" if any(kw in nt8_check_str for kw in ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")) else "apex"

            apex_live = await self._resolve_live_risk_state(nt8_account_type, NT8_ACCOUNT) if NT8_ENABLED else {"live_connected": False}
            ftmo_live = await self._resolve_live_risk_state("ftmo", ftmo_acc) if MT5_ENABLED else {"live_connected": False}
            darwinex_cfg = self._load_darwinex_account_config()
            include_darwinex = bool(darwinex_cfg) or (EXECUTOR_USER == "admin_darwinex")
            dwx_acc = str(MT5_LOGIN) if MT5_LOGIN > 0 else str(darwinex_cfg.get("broker_account_id") or darwinex_cfg.get("account_id") or "DARWINEX")
            darwinex_live = await self._resolve_live_risk_state("darwinex", dwx_acc) if include_darwinex else None

            if not NT8_ENABLED:
                apex_positions = None
            elif apex_positions is None and self.nt8.connected:
                apex_positions = await self.nt8.get_open_positions(NT8_ACCOUNT)

            if not MT5_ENABLED:
                ftmo_positions = None
            elif ftmo_positions is None and self.ftmo.connected:
                ftmo_positions = await self.ftmo.get_open_positions(ftmo_acc)

            live_prices = await self._collect_live_prices_for_snapshot(apex_positions, ftmo_positions)

            nt8_default_size = 100000.0 if nt8_account_type == "eod_futures" else 50000.0
            nt8_acc_size = apex_live.get("account_size", nt8_default_size)
            nt8_default_daily = 0.0 if nt8_account_type == "eod_futures" else (nt8_acc_size * 0.025)
            nt8_default_dd = (nt8_acc_size * 0.03) if nt8_account_type == "eod_futures" else (nt8_acc_size * 0.05)

            nt8_raw_exec = str(apex_cfg.get("execution_mode", "SEMI_AUTO" if nt8_account_type == "eod_futures" else "LIVE_AUTO")).strip().upper()
            if not nt8_raw_exec:
                nt8_raw_exec = "SEMI_AUTO" if nt8_account_type == "eod_futures" else "LIVE_AUTO"
            nt8_exec_mode = "SEMI_AUTO" if (nt8_account_type == "eod_futures" and nt8_raw_exec == "LIVE_AUTO") else nt8_raw_exec
            nt8_risk_gear = str(apex_cfg.get("risk_gear", "EVAL_TURBO")).strip().upper() if nt8_account_type == "eod_futures" else ""
            nt8_tickers = [str(t).strip() for t in apex_cfg.get("tickers", []) if t]

            ftmo_exec_mode = str(ftmo_cfg.get("execution_mode", "LIVE_AUTO")).strip().upper() or "LIVE_AUTO"
            ftmo_tickers = [str(t).strip() for t in ftmo_cfg.get("tickers", []) if t]

            now_iso = datetime.now(timezone.utc).isoformat()
            snap = {
                "schema_version": 1,
                "node_origin": NODE_ORIGIN,
                "executor_mode": EXECUTOR_MODE,
                "timestamp": now_iso,
                "updated_at": now_iso,
                "kill_switch_active": KILL_SWITCH_PATH.exists(),
                "live_prices": live_prices,
                "accounts": {
                    "apex": {
                        "account_id": NT8_ACCOUNT,
                        "account_name": apex_cfg.get("name", "Apex Account"),
                        "account_type": nt8_account_type,
                        "execution_mode": nt8_exec_mode,
                        "risk_gear": nt8_risk_gear,
                        "tickers": nt8_tickers,
                        "currency": "USD",
                        "live_connected": apex_live.get("live_connected", False),
                        "account_size": nt8_acc_size,
                        "balance": apex_live.get("current_balance", 0.0),
                        "equity": apex_live.get("current_balance", 0.0),
                        "high_watermark": apex_live.get("high_watermark", 0.0),
                        "daily_loss_limit": float(apex_live.get("daily_loss_limit", nt8_default_daily)),
                        "max_dd_limit": float(apex_live.get("max_trailing_dd", nt8_default_dd)),
                        "daily_buffer": apex_live.get("daily_buffer", 0.0),
                        "max_dd_buffer": apex_live.get("max_dd_buffer", 0.0),
                        "daily_pnl": apex_live.get("live_daily_pnl", 0.0),
                        "realized_daily_pnl": float((apex_live.get("raw_info") or {}).get("realized_pnl", 0.0) or 0.0),
                        "unrealized_pnl": float((apex_live.get("raw_info") or {}).get("unrealized_pnl", 0.0) or 0.0),
                        "open_positions_count": len(apex_positions) if apex_positions is not None else None
                    },
                    "ftmo": {
                        "account_id": ftmo_acc,
                        "account_name": ftmo_cfg.get("name", "FTMO Account"),
                        "account_type": "ftmo",
                        "execution_mode": ftmo_exec_mode,
                        "tickers": ftmo_tickers,
                        "currency": ftmo_live.get("raw_info", {}).get("currency", "EUR"),
                        "live_connected": ftmo_live.get("live_connected", False),
                        "account_size": ftmo_live.get("account_size", 80000.0),
                        "balance": ftmo_live.get("raw_info", {}).get("balance", ftmo_live.get("current_balance", 0.0)),
                        "equity": ftmo_live.get("current_balance", 0.0),
                        "daily_loss_limit": float(ftmo_cfg.get("daily_loss_limit", ftmo_cfg.get("daily_loss", float(ftmo_cfg.get("daily_loss_limit_pct", 0.05)) * ftmo_live.get("account_size", 80000.0)))),
                        "max_dd_limit": float(ftmo_cfg.get("max_trailing_dd", ftmo_cfg.get("trail_dd", float(ftmo_cfg.get("max_drawdown_pct", 0.10)) * ftmo_live.get("account_size", 80000.0)))),
                        "daily_buffer": ftmo_live.get("daily_buffer", 0.0),
                        "max_dd_buffer": ftmo_live.get("max_dd_buffer", 0.0),
                        "daily_pnl": ftmo_live.get("live_daily_pnl", 0.0),
                        "realized_daily_pnl": float((ftmo_live.get("raw_info") or {}).get("realized_pnl", 0.0) or 0.0),
                        "unrealized_pnl": float((ftmo_live.get("raw_info") or {}).get("unrealized_pnl", 0.0) or 0.0),
                        "open_positions_count": len(ftmo_positions) if ftmo_positions is not None else None
                    }
                }
            }

            if include_darwinex and darwinex_live is not None:
                dwx_raw_info = darwinex_live.get("raw_info") or {}
                dwx_exec_mode = str(darwinex_cfg.get("execution_mode", "LIVE_AUTO")).strip().upper() or "LIVE_AUTO"
                dwx_tickers = [str(t).strip() for t in darwinex_cfg.get("tickers", []) if t]
                dwx_currency = str(dwx_raw_info.get("currency") or darwinex_cfg.get("currency") or "EUR").strip() or "EUR"
                dwx_acc_size = darwinex_live.get("account_size", 10000.0)
                snap["accounts"]["darwinex"] = {
                    "account_id": dwx_acc,
                    "account_name": darwinex_cfg.get("name", "Darwinex Account"),
                    "account_type": "darwinex",
                    "execution_mode": dwx_exec_mode,
                    "tickers": dwx_tickers,
                    "currency": dwx_currency,
                    "live_connected": darwinex_live.get("live_connected", False),
                    "account_size": dwx_acc_size,
                    "balance": dwx_raw_info.get("balance", darwinex_live.get("current_balance", 0.0)),
                    "equity": darwinex_live.get("current_balance", 0.0),
                    "daily_loss_limit": float(darwinex_live.get("daily_loss_limit", 0.0)),
                    "max_dd_limit": float(darwinex_live.get("max_trailing_dd", dwx_acc_size * 0.10)),
                    "daily_buffer": darwinex_live.get("daily_buffer", 0.0),
                    "max_dd_buffer": darwinex_live.get("max_dd_buffer", 0.0),
                    "daily_pnl": darwinex_live.get("live_daily_pnl", 0.0),
                    "realized_daily_pnl": float(dwx_raw_info.get("realized_pnl", 0.0) or 0.0),
                    "unrealized_pnl": float(dwx_raw_info.get("unrealized_pnl", 0.0) or 0.0),
                    "open_positions_count": len(ftmo_positions) if ftmo_positions is not None else None
                }

            user_dir = self._get_user_dir()
            snap_json = user_dir / "fleet_snapshot.json"
            snap_tmp = user_dir / "fleet_snapshot.tmp"
            
            snap_tmp.parent.mkdir(parents=True, exist_ok=True)
            with open(snap_tmp, "w", encoding="utf-8") as f:
                json.dump(snap, f, indent=4)
            for replace_attempt in range(5):
                try:
                    snap_tmp.replace(snap_json)
                    break
                except (PermissionError, OSError):
                    if replace_attempt == 4:
                        raise
                    await asyncio.sleep(0.03)
            if self._telemetry_enabled and TELEMETRY_ENDPOINT_URL and TELEMETRY_SECRET_TOKEN and not self.kill_event.is_set():
                if not self._telemetry_flight_active:
                    self._telemetry_flight_active = True
                    telemetry_payload = {
                        k: v for k, v in snap.items()
                        if k in ("schema_version", "node_origin", "executor_mode", "updated_at", "kill_switch_active", "accounts")
                    }
                    telemetry_accounts = dict(snap.get("accounts") or {})
                    if EXECUTOR_USER == "admin" and "darwinex" not in telemetry_accounts:
                        dwx_autark = self._read_darwinex_autark_snapshot(max_age_seconds=180.0)
                        if isinstance(dwx_autark, dict) and dwx_autark:
                            telemetry_accounts["darwinex"] = dwx_autark
                    telemetry_payload["accounts"] = telemetry_accounts
                    asyncio.create_task(self._push_telemetry_background(telemetry_payload))
                if EXECUTOR_USER == "admin":
                    self._trigger_darwinex_journal_telemetry_push()
        except Exception as e:
            logging.error(f"Fehler beim Schreiben des Fleet-Snapshots: {e}")
            snap_tmp = self._get_user_dir() / "fleet_snapshot.tmp"
            if snap_tmp.exists():
                try:
                    snap_tmp.unlink()
                except OSError:
                    pass

    def _load_lab_accounts_config(self) -> tuple[dict, dict]:
        cfg_path = self._get_user_dir() / "ticker_config.json"
        apex_cfg = {}
        ftmo_cfg = {}
        
        if cfg_path.exists():
            try:
                with open(cfg_path, 'r', encoding='utf-8-sig') as f:
                    cfg = json.load(f)
                lab_accs = cfg.get("lab_accounts", {})
                
                acc_list = lab_accs if isinstance(lab_accs, list) else []
                if isinstance(lab_accs, dict):
                    for k, v in lab_accs.items():
                        if isinstance(v, dict):
                            v_copy = v.copy()
                            v_copy["_key"] = k
                            acc_list.append(v_copy)
                            
                for acc in acc_list:
                    check_str = f"{acc.get('_key','')} {acc.get('name','')} {acc.get('broker','')} {acc.get('account_type','')}".lower()
                    if any(kw in check_str for kw in ("apex", "eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")):
                        apex_cfg = acc
                    if "ftmo" in check_str:
                        ftmo_cfg = acc
            except Exception as e:
                logging.error(f"Fehler beim Lesen der ticker_config.json: {e}")
                
        return apex_cfg, ftmo_cfg

    def _load_darwinex_account_config(self) -> dict:
        cfg_path = self._get_user_dir() / "ticker_config.json"
        if not cfg_path.exists():
            return {}
        try:
            with open(cfg_path, 'r', encoding='utf-8-sig') as f:
                cfg = json.load(f)
            lab_accs = cfg.get("lab_accounts", {})
            acc_list = lab_accs if isinstance(lab_accs, list) else []
            if isinstance(lab_accs, dict):
                for k, v in lab_accs.items():
                    if isinstance(v, dict):
                        v_copy = v.copy()
                        v_copy["_key"] = k
                        acc_list.append(v_copy)
            for acc in acc_list:
                if not isinstance(acc, dict):
                    continue
                check_str = f"{acc.get('_key', '')} {acc.get('name', '')} {acc.get('broker', '')} {acc.get('account_type', '')}".lower()
                if "darwinex" in check_str:
                    return acc
        except Exception as e:
            logging.error(f"Fehler beim Lesen der Darwinex-Konfiguration aus ticker_config.json: {e}")
        return {}

    def _read_darwinex_autark_snapshot(self, max_age_seconds: float = 180.0) -> dict | None:
        if EXECUTOR_USER != "admin":
            return None
        dwx_snap_path = script_dir / "users" / "admin_darwinex" / "fleet_snapshot.json"
        if not dwx_snap_path.exists():
            return None
        try:
            with open(dwx_snap_path, 'r', encoding='utf-8') as f:
                snap_data = json.load(f)
            if not isinstance(snap_data, dict):
                return None
            ts_raw = snap_data.get("updated_at") or snap_data.get("timestamp")
            if not isinstance(ts_raw, str) or not ts_raw.strip():
                return None
            ts_str = ts_raw.strip()
            if ts_str.endswith(("Z", "z")):
                ts_str = ts_str[:-1] + "+00:00"
            snap_dt = datetime.fromisoformat(ts_str)
            if snap_dt.tzinfo is None:
                snap_dt = snap_dt.replace(tzinfo=timezone.utc)
            age_sec = (datetime.now(timezone.utc) - snap_dt).total_seconds()
            if age_sec > float(max_age_seconds):
                return None
            accounts = snap_data.get("accounts")
            if not isinstance(accounts, dict):
                return None
            dwx_acc = accounts.get("darwinex")
            if isinstance(dwx_acc, dict) and dwx_acc:
                return dict(dwx_acc)
        except (PermissionError, OSError, json.JSONDecodeError, ValueError, TypeError):
            return None
        except Exception:
            return None
        return None

    def _resolve_account_display_name(
        self,
        account_type: str = "",
        account_id: str = "",
        account_name: str = ""
    ) -> str:
        # Löst Kontotyp, Broker-ID und optionalen Anzeigenamen in eine eindeutige Klartext-Bezeichnung auf.
        placeholders = {"", "AUTO_ROUTED", "DEMO_SPOOLER", "AUTO", "UNKNOWN", "NONE", "NULL"}
        generic_labels = {"FTMO", "APEX", "DARWINEX", "EOD_FUTURES", "MFFU"}

        raw_type = str(account_type or "").strip().lower()
        raw_id = str(account_id or "").strip()
        raw_name = str(account_name or "").strip()

        id_is_ph = raw_id.upper() in placeholders
        name_is_ph = raw_name.upper() in placeholders

        apex_cfg, ftmo_cfg = self._load_lab_accounts_config()
        darwinex_cfg = self._load_darwinex_account_config()

        eff_type = raw_type
        if not eff_type:
            hint_blob = f"{raw_name} {raw_id}".lower()
            if "darwinex" in hint_blob or (EXECUTOR_USER == "admin_darwinex" and "ftmo" not in hint_blob):
                eff_type = "darwinex"
            elif "ftmo" in hint_blob:
                eff_type = "ftmo"
            elif any(kw in hint_blob for kw in ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")):
                eff_type = "eod_futures"
            elif "apex" in hint_blob or (NT8_ACCOUNT and raw_id == NT8_ACCOUNT):
                eff_type = "apex"
            elif MT5_LOGIN > 0 and raw_id == str(MT5_LOGIN):
                eff_type = "darwinex" if (bool(darwinex_cfg) and not ftmo_cfg) else "ftmo"

        cfg_name = ""
        cfg_broker_id = ""
        env_broker_id = ""

        if eff_type == "darwinex":
            cfg_name = str(darwinex_cfg.get("name") or darwinex_cfg.get("account_name") or "").strip()
            cfg_broker_id = str(darwinex_cfg.get("broker_account_id") or darwinex_cfg.get("account_id") or "").strip()
            env_broker_id = str(MT5_LOGIN) if MT5_LOGIN > 0 else cfg_broker_id
        elif eff_type == "ftmo":
            cfg_name = str(ftmo_cfg.get("name") or ftmo_cfg.get("account_name") or "").strip()
            cfg_broker_id = str(ftmo_cfg.get("broker_account_id") or ftmo_cfg.get("account_id") or "").strip()
            env_broker_id = str(MT5_LOGIN) if MT5_LOGIN > 0 else cfg_broker_id
        elif eff_type in ("apex", "eod_futures"):
            cfg_name = str(apex_cfg.get("name") or apex_cfg.get("account_name") or "").strip()
            cfg_broker_id = str(apex_cfg.get("broker_account_id") or apex_cfg.get("account_id") or "").strip()
            env_broker_id = str(NT8_ACCOUNT).strip() or cfg_broker_id

        if env_broker_id.upper() in placeholders:
            env_broker_id = ""

        eff_broker_id = ""
        if not id_is_ph and raw_id.upper() not in generic_labels:
            if name_is_ph or raw_id.lower() != raw_name.lower():
                eff_broker_id = raw_id
            elif env_broker_id:
                eff_broker_id = env_broker_id
            else:
                eff_broker_id = raw_id
        elif env_broker_id:
            eff_broker_id = env_broker_id

        name_is_only_id = (
            not name_is_ph
            and (
                (eff_broker_id and raw_name.lower() == eff_broker_id.lower())
                or (env_broker_id and raw_name.lower() == env_broker_id.lower())
            )
        )
        name_is_generic = (not name_is_ph and raw_name.upper() in generic_labels)

        if not name_is_ph and not name_is_only_id and not name_is_generic:
            display_name = raw_name
        elif cfg_name and cfg_name.upper() not in placeholders:
            display_name = cfg_name
        elif not name_is_ph and not name_is_only_id:
            display_name = raw_name
        else:
            display_name = ""

        if display_name and eff_broker_id:
            if eff_broker_id.lower() in display_name.lower():
                return display_name
            return f"{display_name} ({eff_broker_id})"
        if display_name:
            return display_name
        if eff_broker_id:
            return eff_broker_id
        if eff_type:
            return eff_type.upper()
        return "N/A"

    def _resolve_account_exec_mode(
        self,
        account_type: str,
        account_id: str = "",
        account_name: str = ""
    ) -> str:
        eff_type = str(account_type or "").strip().lower()
        if not eff_type:
            hint_blob = f"{account_name} {account_id}".lower()
            if "darwinex" in hint_blob or (EXECUTOR_USER == "admin_darwinex" and "ftmo" not in hint_blob):
                eff_type = "darwinex"
            elif "ftmo" in hint_blob:
                eff_type = "ftmo"
            elif any(kw in hint_blob for kw in ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")):
                eff_type = "eod_futures"
            elif "apex" in hint_blob:
                eff_type = "apex"

        cfg = {}
        if eff_type == "darwinex":
            cfg = self._load_darwinex_account_config()
        elif eff_type == "ftmo":
            _, cfg = self._load_lab_accounts_config()
        elif eff_type in ("apex", "eod_futures"):
            cfg, _ = self._load_lab_accounts_config()

        if not isinstance(cfg, dict) or not cfg:
            return ""

        raw_mode = str(cfg.get("execution_mode", "") or "").strip().upper()
        if eff_type == "eod_futures" and (not raw_mode or raw_mode == "LIVE_AUTO"):
            return "SEMI_AUTO"
        return raw_mode

    @staticmethod
    def _format_qty_clean(qty) -> str:
        val = _parse_float_safe(qty, fallback=0.0)
        if val <= 0.0:
            raw = str(qty or "").strip()
            return raw if raw else "0"
        if abs(val - round(val)) < 1e-9:
            return str(int(round(val)))
        formatted = f"{val:.2f}".rstrip("0").rstrip(".")
        return formatted if formatted else "0"

    @staticmethod
    def _extract_orig_trade_id(notes: str) -> str:
        match = re.search(r"OrigID:([^\s;|,]+)", str(notes or ""))
        return match.group(1).strip() if match else ""

    def _format_position_scope(self, trade_row: dict, all_rows: list) -> str:
        # Erkennt anhand der Journal-Zeilen, ob eine Position ein Runner nach Scale-Out oder eine Gesamtposition ist.
        if not isinstance(trade_row, dict):
            return ""
        trade_id = str(trade_row.get("id", "")).strip()
        orig_id = self._extract_orig_trade_id(trade_row.get("notes", ""))
        qty_str = self._format_qty_clean(trade_row.get("position_size", 0.0))

        cand_ids = [cid for cid in (trade_id, orig_id) if cid]
        is_runner = False
        if trade_id and re.search(r"_SO\d+(?:$|_)", trade_id):
            is_runner = True
        elif cand_ids and all_rows:
            prefixes = tuple(f"{cid}_SO" for cid in cand_ids)
            for row in all_rows:
                if isinstance(row, dict) and str(row.get("id", "")).strip().startswith(prefixes):
                    is_runner = True
                    break

        if is_runner:
            return f"Runner (Restposition nach Scale-Out, {qty_str})"
        return f"Gesamtposition (100 %, {qty_str})"

    @staticmethod
    def _classify_broker_exit(
        direction: str,
        entry_price: float,
        sl_price: float,
        current_sl: float,
        tp_price: float,
        exit_price: float,
        net_pnl: float,
        broker_comment: str = ""
    ) -> tuple[str, str]:
        # Klassifiziert Broker-Ausstiege im Stufe-3-Sync deterministisch in TP, Break-Even, Trailing-Stop oder SL.
        dir_upper = str(direction or "").strip().upper()
        is_long = dir_upper in ("LONG", "BUY")
        is_short = dir_upper in ("SHORT", "SELL")

        ep = float(entry_price or 0.0)
        init_sl = float(sl_price or 0.0)
        cur_sl = float(current_sl or 0.0)
        eff_sl = cur_sl if cur_sl > 0.0 else init_sl
        tp = float(tp_price or 0.0)
        ex = float(exit_price or 0.0)
        pnl = float(net_pnl or 0.0)

        initial_risk = abs(ep - init_sl) if (ep > 0.0 and init_sl > 0.0) else 0.0
        price_ref = ep if ep > 0.0 else ex
        tp_tol = max(initial_risk * 0.05, price_ref * 0.00015, 1e-6)
        be_price_tol = max(initial_risk * 0.12, price_ref * 0.00025, 1e-6)
        sl_tol = max(initial_risk * 0.05, price_ref * 0.00015, 1e-6)

        comment_raw = str(broker_comment or "").strip().lower()
        comment_is_tp = (
            comment_raw in ("tp", "take profit", "take_profit", "profit target", "target")
            or "[tp" in comment_raw
            or bool(re.search(r"\b(tp|take[\s_-]?profit|profit[\s_-]?target)\b", comment_raw))
        )
        comment_is_sl = (
            comment_raw in ("sl", "stop loss", "stop_loss", "stop")
            or "[sl" in comment_raw
            or bool(re.search(r"\b(sl|stop[\s_-]?loss)\b", comment_raw))
        )

        # a) Take-Profit erreicht
        tp_hit_by_price = (
            tp > 0.0
            and ex > 0.0
            and pnl > 0.0
            and ((is_long and ex >= tp - tp_tol) or (is_short and ex <= tp + tp_tol))
        )
        tp_hit_by_comment = comment_is_tp and not comment_is_sl and (pnl > 0.0 or tp_hit_by_price)
        if tp_hit_by_price or tp_hit_by_comment:
            return ("BROKER_TP_HIT", "🎯 Take-Profit erreicht (BROKER_TP_HIT)")

        # b) Break-Even-Stop ausgelöst
        sl_at_or_beyond_entry = (
            ep > 0.0
            and eff_sl > 0.0
            and ((is_long and eff_sl >= ep - 1e-9) or (is_short and eff_sl <= ep + 1e-9))
        )
        if sl_at_or_beyond_entry:
            exit_near_entry = ex > 0.0 and abs(ex - ep) <= be_price_tol
            sl_near_entry = abs(eff_sl - ep) <= be_price_tol
            if exit_near_entry or (sl_near_entry and abs(pnl) <= 2.50 and (ex <= 0.0 or abs(ex - ep) <= be_price_tol * 2.5)):
                return ("BROKER_BREAKEVEN_STOP", "⚖️ Break-Even-Stop ausgelöst (BROKER_BREAKEVEN_STOP)")

        # c) Trailing-Stop im Gewinn ausgelöst
        sl_trailed_in_profit_dir = (
            init_sl > 0.0
            and cur_sl > 0.0
            and ((is_long and cur_sl > init_sl + 1e-9) or (is_short and cur_sl < init_sl - 1e-9))
        )
        if sl_trailed_in_profit_dir and pnl > 0.0:
            return ("BROKER_TRAILING_STOP", "🛡️ Trailing-Stop im Gewinn (BROKER_TRAILING_STOP)")

        # d) Stop-Loss ausgelöst
        hit_sl_price = (
            eff_sl > 0.0
            and ex > 0.0
            and ((is_long and ex <= eff_sl + sl_tol) or (is_short and ex >= eff_sl - sl_tol))
        )
        if pnl < 0.0 or hit_sl_price or comment_is_sl:
            return ("BROKER_SL_HIT", "🛑 Stop-Loss ausgelöst (BROKER_SL_HIT)")

        # e) Fallback
        return ("BROKER_SL_TP_HIT", "BROKER_SL_TP_HIT")

    def _is_signal_owned_by_this_daemon(self, payload: dict) -> bool:
        if not isinstance(payload, dict):
            return True
        local_user = str(EXECUTOR_USER or "admin").strip().lower()
        sig_acc_type = str(payload.get("account_type", "")).strip().lower()
        sig_username = str(payload.get("username", "")).strip().lower()
        sig_acc_blob = f"{payload.get('account_id', '')} {payload.get('account', '')} {payload.get('account_name', '')}".strip().lower()

        has_local_darwinex_cfg = bool(self._load_darwinex_account_config())
        is_darwinex_instance = (local_user == "admin_darwinex") or (has_local_darwinex_cfg and local_user != "admin")

        if is_darwinex_instance:
            return (
                sig_acc_type == "darwinex"
                or sig_username == local_user
                or "darwinex" in sig_acc_blob
            )

        is_darwinex_signal = (
            sig_acc_type == "darwinex"
            or sig_username == "admin_darwinex"
            or "darwinex" in sig_acc_blob
        )
        if local_user == "admin":
            if is_darwinex_signal and not has_local_darwinex_cfg:
                return False
            return True

        if is_darwinex_signal and not has_local_darwinex_cfg:
            return False
        return True

    def _resolve_entry_execution_mode(self, signal_payload: dict, account_type: str) -> str:
        norm_acc_type = str(account_type or "").strip().lower()
        raw_mode = str(signal_payload.get("execution_mode", "")).strip().upper()

        if not raw_mode:
            sig_lab_id = str(signal_payload.get("lab_account_id", "")).strip().lower()
            sig_acc_id = str(signal_payload.get("account_id") or signal_payload.get("account") or "").strip().lower()
            sig_acc_name = str(signal_payload.get("account_name", "")).strip().lower()

            candidates = []
            apex_cfg, ftmo_cfg = self._load_lab_accounts_config()
            if isinstance(apex_cfg, dict) and apex_cfg:
                candidates.append(apex_cfg)
            if isinstance(ftmo_cfg, dict) and ftmo_cfg:
                candidates.append(ftmo_cfg)

            cfg_path = self._get_user_dir() / "ticker_config.json"
            if cfg_path.exists():
                try:
                    with open(cfg_path, 'r', encoding='utf-8-sig') as f:
                        cfg = json.load(f)
                    lab_accs = cfg.get("lab_accounts", {})
                    if isinstance(lab_accs, list):
                        for item in lab_accs:
                            if isinstance(item, dict):
                                candidates.append(item)
                    elif isinstance(lab_accs, dict):
                        for k, v in lab_accs.items():
                            if isinstance(v, dict):
                                v_copy = v.copy()
                                v_copy["_key"] = k
                                candidates.append(v_copy)
                except Exception as e:
                    logging.error(f"Fehler beim Ermitteln des Konto-Modus aus ticker_config.json: {e}")

            for acc in candidates:
                acc_keys = {
                    str(acc.get(k, "")).strip().lower()
                    for k in ("_key", "id", "lab_account_id")
                    if acc.get(k)
                }
                acc_broker_ids = {
                    str(acc.get(k, "")).strip().lower()
                    for k in ("broker_account_id", "broker_account", "account_id")
                    if acc.get(k)
                }
                acc_names = {
                    str(acc.get(k, "")).strip().lower()
                    for k in ("name", "account_name")
                    if acc.get(k)
                }

                matched = (
                    (sig_lab_id and sig_lab_id in acc_keys)
                    or (sig_acc_id and (sig_acc_id in acc_broker_ids or sig_acc_id in acc_keys))
                    or (sig_acc_name and sig_acc_name in acc_names)
                )
                if matched:
                    cfg_mode = str(acc.get("execution_mode", "")).strip().upper()
                    if cfg_mode:
                        raw_mode = cfg_mode
                        break

            if not raw_mode:
                raw_mode = "LIVE_AUTO"

        if norm_acc_type == "eod_futures" and raw_mode == "LIVE_AUTO":
            logging.warning("SEMI_AUTO Zwangsriegel aktiv für eod_futures — parke Signal zur 1-Tap-Freigabe.")
            raw_mode = "SEMI_AUTO"

        return raw_mode

    async def _send_semi_auto_approval_prompt(self, signal_payload: dict, approval_id: str, expires_at_ts: float) -> dict | None:
        account_type = str(signal_payload.get("account_type") or "").strip()
        account_id = str(signal_payload.get("account_id") or signal_payload.get("account") or "UNKNOWN").strip()
        account_name = str(signal_payload.get("account_name") or account_id).strip()
        symbol = str(signal_payload.get("symbol") or signal_payload.get("instrument") or "UNKNOWN").strip()
        direction = str(signal_payload.get("direction", "LONG")).strip().upper()
        setup_type = str(signal_payload.get("setup_type", "SETUP_B")).strip()
        score = signal_payload.get("score", 0)

        entry = _parse_float_safe(
            signal_payload.get("entry") or signal_payload.get("current_price") or signal_payload.get("price"),
            fallback=0.0
        )
        max_limit_price = _parse_float_safe(signal_payload.get("max_limit_price"), fallback=0.0)
        sl_raw = signal_payload.get("sl_price") if signal_payload.get("sl_price") is not None else signal_payload.get("sl")
        tp_raw = signal_payload.get("tp_price") if signal_payload.get("tp_price") is not None else signal_payload.get("tp")
        sl_price = _parse_float_safe(sl_raw, fallback=0.0)
        tp_price = _parse_float_safe(tp_raw, fallback=0.0)

        limit_part = f" | Max. Limit (CRV &gt;= 1.25): <b>{max_limit_price}</b>" if max_limit_price > 0.0 else ""
        tp_str = str(tp_price) if tp_price > 0.0 else "Offener Runner"

        exp_dt_utc = datetime.fromtimestamp(float(expires_at_ts), tz=timezone.utc)
        exp_dt_local = exp_dt_utc.astimezone()
        exp_str = f"{exp_dt_local.strftime('%H:%M:%S')} Lokal ({exp_dt_utc.strftime('%H:%M:%S')} UTC)"

        msg = (
            f"{TelegramReporter.build_daemon_prefix(account_type, account_name, account_id, exec_mode='SEMI_AUTO')}🔔 <b>Freigabe erforderlich</b>\n"
            f"• Konto: <b>{html.escape(account_name)}</b> (<code>{html.escape(account_id)}</code>)\n"
            f"• Asset: <code>{html.escape(symbol)}</code> | <b>{html.escape(direction)}</b> ({html.escape(setup_type)}, Score: {html.escape(str(score))}/100)\n"
            f"• Trigger-Kurs: <b>{entry}</b>{limit_part}\n"
            f"• Stop-Loss: <code>{sl_price}</code> | Take-Profit: <code>{html.escape(tp_str)}</code>\n"
            f"• Gültig bis: <code>{html.escape(exp_str)}</code> (15 Min. Prop-TTL)"
        )

        inline_keyboard = [
            [
                {"text": "✅ Einstieg ausführen", "callback_data": f"semi_exec:{approval_id}"},
                {"text": "❌ Verwerfen", "callback_data": f"semi_rej:{approval_id}"}
            ]
        ]

        return await self.ops_reporter.send_message_with_keyboard(msg, inline_keyboard)

    def _resolve_exit_mode(self, account_type: str, setup_type: str, payload_exit_mode: str = "") -> str:
        raw_mode = str(payload_exit_mode).strip().upper()
        if raw_mode in ["TARGET_LOCKED", "FTMO_SWING", "PROP_DEFENSIVE", "HOME_RUN_TREND", "ALPHA_CASHFLOW"]:
            return raw_mode

        norm_acc_type = str(account_type or "").strip().lower()
        if norm_acc_type == "darwinex":
            dwx_cfg = self._load_darwinex_account_config()
            prof = str(dwx_cfg.get("exit_profile", "ftmo_swing") or "ftmo_swing").strip().lower()
        else:
            apex_cfg, ftmo_cfg = self._load_lab_accounts_config()
            prof = str(apex_cfg.get("exit_profile", "apex_lock")).lower() if norm_acc_type in ("apex", "eod_futures") else str(ftmo_cfg.get("exit_profile", "ftmo_swing")).lower()
            
        if prof in ["apex_lock", "apex_commodity"]: return "TARGET_LOCKED"
        if prof == "ftmo_swing": return "FTMO_SWING"
        if prof in ["prop_guard", "defensive_swing", "apex_commodity_scale", "commodity_scale"]: return "PROP_DEFENSIVE"
        
        su_up = str(setup_type).upper()
        if prof == "private_alpha":
            return "HOME_RUN_TREND" if ("SETUP_B" in su_up or "TREND" in su_up) else "ALPHA_CASHFLOW"
        
        return "PROP_DEFENSIVE"

    def _update_apex_high_watermark(self, account_id: str, account_size: float, live_equity: float) -> float:
        """Persistiert den High Watermark atomar. Schützt den Floor gegen synthethische Abstürze."""
        state_path = self._get_user_dir() / "nt8_account_state.json"
        state_data = {}
        
        if state_path.exists():
            try:
                with open(state_path, 'r', encoding='utf-8') as f:
                    state_data = json.load(f)
            except Exception:
                pass
                
            if not isinstance(state_data, dict):
                state_data = {}
                
        if account_id not in state_data or not isinstance(state_data[account_id], dict):
            state_data[account_id] = {}
            
        stored_hw = _parse_float_safe(state_data[account_id].get("high_watermark"), fallback=account_size)
        
        new_hw = max(stored_hw, account_size, live_equity)
        
        if new_hw > stored_hw:
            state_data[account_id]["high_watermark"] = new_hw
            state_data[account_id]["last_update"] = datetime.now(timezone.utc).isoformat()
            try:
                state_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = state_path.with_suffix(".tmp")
                with open(tmp_path, 'w', encoding='utf-8') as f:
                    json.dump(state_data, f, indent=4)
                tmp_path.replace(state_path)
            except Exception as e:
                logging.error(f"Fehler beim Speichern von nt8_account_state.json: {e}")
                
        return new_hw

    async def _resolve_live_risk_state(self, account_type: str, account_id: str, fb_balance: float = 0.0, fb_trailing_threshold: float = 0.0) -> dict:
        apex_cfg, ftmo_cfg = self._load_lab_accounts_config()
        
        if account_type in ("apex", "eod_futures"):
            is_eod = (account_type == "eod_futures")
            default_size = 100000.0 if is_eod else 50000.0
            raw_size = apex_cfg.get("account_size") if apex_cfg.get("account_size") is not None else apex_cfg.get("capital")
            cfg_size = float(raw_size) if raw_size is not None and float(raw_size) > 0.0 else default_size

            default_daily_lim = 0.0 if is_eod else (cfg_size * 0.025)
            raw_daily_lim = apex_cfg.get("daily_loss_limit") if apex_cfg.get("daily_loss_limit") is not None else apex_cfg.get("daily_loss")
            cfg_daily_lim = float(raw_daily_lim) if raw_daily_lim is not None else default_daily_lim

            default_trail_dd = (cfg_size * 0.03) if is_eod else (cfg_size * 0.05)
            raw_trail_dd = apex_cfg.get("max_trailing_dd") if apex_cfg.get("max_trailing_dd") is not None else apex_cfg.get("trail_dd")
            cfg_trail_dd = float(raw_trail_dd) if raw_trail_dd is not None and float(raw_trail_dd) > 0.0 else default_trail_dd
            
            nt8_info = await self.nt8.get_account_info(account_id) if NT8_ENABLED else None
            if nt8_info:
                live_eq = nt8_info.get("equity", cfg_size)
                daily_pnl = nt8_info.get("daily_pnl", 0.0)
                
                hw = self._update_apex_high_watermark(account_id, cfg_size, live_eq)
                
                ko_floor = hw - cfg_trail_dd
                einrast_niveau = cfg_size + (cfg_size * 0.001)
                if ko_floor >= einrast_niveau:
                    ko_floor = einrast_niveau
                    
                max_dd_buf = max(0.0, live_eq - ko_floor)
                if cfg_daily_lim <= 0.0:
                    daily_buf = 0.0
                else:
                    daily_buf = max(0.0, min(cfg_daily_lim, cfg_daily_lim + min(0.0, daily_pnl)))
                
                return {
                    "live_connected": True,
                    "account_size": cfg_size,
                    "current_balance": live_eq,
                    "high_watermark": hw,
                    "daily_loss_limit": cfg_daily_lim,
                    "max_trailing_dd": cfg_trail_dd,
                    "max_dd_buffer": max_dd_buf,
                    "daily_buffer": daily_buf,
                    "live_daily_pnl": daily_pnl,
                    "raw_info": nt8_info
                }
            else:
                return {
                    "live_connected": False,
                    "account_size": cfg_size,
                    "current_balance": fb_balance if fb_balance > 0 else cfg_size,
                    "high_watermark": fb_trailing_threshold + cfg_trail_dd if fb_trailing_threshold > 0 else cfg_size,
                    "daily_loss_limit": cfg_daily_lim,
                    "max_trailing_dd": cfg_trail_dd,
                    "max_dd_buffer": 0.0,
                    "daily_buffer": 0.0 if cfg_daily_lim <= 0.0 else cfg_daily_lim,
                    "live_daily_pnl": 0.0
                }
                
        elif account_type == "ftmo":
            cfg_size = float(ftmo_cfg.get("account_size", ftmo_cfg.get("capital", 80000.0)))
            cfg_daily_lim = float(ftmo_cfg.get("daily_loss_limit", ftmo_cfg.get("daily_loss", float(ftmo_cfg.get("daily_loss_limit_pct", 0.05)) * cfg_size)))
            cfg_max_dd_lim = float(ftmo_cfg.get("max_trailing_dd", ftmo_cfg.get("trail_dd", float(ftmo_cfg.get("max_drawdown_pct", 0.10)) * cfg_size)))
            
            mt5_info = await self.ftmo.get_account_info(account_id) if MT5_ENABLED else None
            if mt5_info:
                live_eq = mt5_info.get("equity", cfg_size)
                daily_pnl = mt5_info.get("daily_pnl", 0.0)
                
                max_dd_floor = cfg_size - cfg_max_dd_lim
                max_dd_buf = max(0.0, live_eq - max_dd_floor)
                daily_buf = max(0.0, min(cfg_daily_lim, cfg_daily_lim + min(0.0, daily_pnl)))
                
                return {
                    "live_connected": True,
                    "account_size": cfg_size,
                    "current_balance": live_eq,
                    "max_dd_buffer": max_dd_buf,
                    "daily_buffer": daily_buf,
                    "live_daily_pnl": daily_pnl,
                    "raw_info": mt5_info
                }
            else:
                return {
                    "live_connected": False,
                    "account_size": cfg_size,
                    "current_balance": fb_balance if fb_balance > 0 else cfg_size,
                    "max_dd_buffer": cfg_max_dd_lim,
                    "daily_buffer": cfg_daily_lim,
                    "live_daily_pnl": 0.0
                }

        elif account_type == "darwinex":
            darwinex_cfg = self._load_darwinex_account_config()
            raw_size = darwinex_cfg.get("account_size") if darwinex_cfg.get("account_size") is not None else darwinex_cfg.get("capital")
            cfg_size = float(raw_size) if raw_size is not None and float(raw_size) > 0.0 else 10000.0

            raw_daily_lim = darwinex_cfg.get("daily_loss_limit") if darwinex_cfg.get("daily_loss_limit") is not None else darwinex_cfg.get("daily_loss")
            cfg_daily_lim = float(raw_daily_lim) if raw_daily_lim is not None else 0.0

            raw_dd_pct = darwinex_cfg.get("max_drawdown_pct")
            if raw_dd_pct is not None:
                dd_pct = float(raw_dd_pct)
                if dd_pct > 1.0:
                    dd_pct = dd_pct / 100.0
            else:
                dd_pct = 0.10
            raw_max_dd = darwinex_cfg.get("max_trailing_dd") if darwinex_cfg.get("max_trailing_dd") is not None else darwinex_cfg.get("trail_dd")
            cfg_max_dd_lim = float(raw_max_dd) if raw_max_dd is not None and float(raw_max_dd) > 0.0 else (dd_pct * cfg_size)

            mt5_info = await self.ftmo.get_account_info(account_id) if MT5_ENABLED else None
            if mt5_info:
                live_eq = mt5_info.get("equity", cfg_size)
                daily_pnl = mt5_info.get("daily_pnl", 0.0)

                max_dd_floor = cfg_size - cfg_max_dd_lim
                max_dd_buf = max(0.0, live_eq - max_dd_floor)
                daily_buf = 0.0 if cfg_daily_lim <= 0.0 else max(0.0, min(cfg_daily_lim, cfg_daily_lim + min(0.0, daily_pnl)))

                return {
                    "live_connected": True,
                    "account_size": cfg_size,
                    "current_balance": live_eq,
                    "daily_loss_limit": cfg_daily_lim,
                    "max_trailing_dd": cfg_max_dd_lim,
                    "max_dd_buffer": max_dd_buf,
                    "daily_buffer": daily_buf,
                    "live_daily_pnl": daily_pnl,
                    "raw_info": mt5_info,
                    "account_cfg": darwinex_cfg
                }
            else:
                fb_eq = fb_balance if fb_balance > 0 else cfg_size
                max_dd_floor = cfg_size - cfg_max_dd_lim
                return {
                    "live_connected": False,
                    "account_size": cfg_size,
                    "current_balance": fb_eq,
                    "daily_loss_limit": cfg_daily_lim,
                    "max_trailing_dd": cfg_max_dd_lim,
                    "max_dd_buffer": max(0.0, fb_eq - max_dd_floor),
                    "daily_buffer": 0.0 if cfg_daily_lim <= 0.0 else cfg_daily_lim,
                    "live_daily_pnl": 0.0,
                    "account_cfg": darwinex_cfg
                }
                
        return {"live_connected": False}

    async def kill_switch_watcher(self):
        """Überwacht die Trigger-Datei asynchron. Intervall < 1s."""
        logging.info("Kill-Switch-Watcher aktiv.")
        while not self.kill_event.is_set():
            if KILL_SWITCH_PATH.exists():
                if not self.lockdown_notified and not self.kill_in_progress:
                    if not OPS_LISTENER_ENABLED or EXECUTOR_USER == "admin_darwinex":
                        self.kill_in_progress = True
                        self.lockdown_notified = True
                        try:
                            dwx_acc = str(MT5_LOGIN) if MT5_LOGIN > 0 else "DARWINEX"
                            if MT5_ENABLED:
                                try:
                                    mt5_res = await self.ftmo.flatten_account(dwx_acc)
                                    mt5_res_str = str(mt5_res)
                                except Exception as flat_err:
                                    logging.error(f"Kill-Switch-Watcher [{EXECUTOR_USER}]: MT5 Flatten-Fehler: {flat_err}")
                                    mt5_res_str = f"Fehler: {flat_err}"
                            else:
                                mt5_res_str = "DEAKTIVIERT"

                            journal_path = self._get_user_dir() / "trade_journal.csv"
                            closed_count = 0
                            if journal_path.exists():
                                try:
                                    with JournalLock(journal_path):
                                        with open(journal_path, 'r', encoding='utf-8-sig') as f:
                                            reader = csv.reader(f)
                                            raw_rows = list(reader)
                                        if raw_rows:
                                            header = raw_rows[0]
                                            rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                                            for r in rows:
                                                if str(r.get("status", "")).strip().upper() == "OPEN":
                                                    r["status"] = "CLOSED"
                                                    r["exit_date"] = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")
                                                    r["exit_reason"] = "KILL_SWITCH_EMERGENCY"
                                                    r["current_risk_eur"] = "0.00"
                                                    ep = str(r.get("exit_price", "")).strip()
                                                    if not ep:
                                                        csl = str(r.get("current_sl", "")).strip()
                                                        r["exit_price"] = csl if csl else str(r.get("entry_price", "")).strip()
                                                    closed_count += 1

                                            tmp_path = journal_path.with_suffix(".tmp")
                                            with open(tmp_path, 'w', newline='', encoding='utf-8') as f:
                                                writer = csv.DictWriter(f, fieldnames=header)
                                                writer.writeheader()
                                                writer.writerows(rows)
                                            tmp_path.replace(journal_path)
                                            self._trigger_journal_telemetry_push()
                                except Exception as j_err:
                                    logging.error(f"Kill-Switch-Watcher [{EXECUTOR_USER}]: Fehler beim Schließen offener Journal-Trades: {j_err}")

                            report = (
                                f"🚨 <b>Dämon (Darwinex) · Notaus</b>\n"
                                f"Sperrdatei: <code>{html.escape(str(KILL_SWITCH_PATH.name))}</code> AKTIV\n"
                                f"MT5 Darwinex Flatten: {html.escape(mt5_res_str)}\n"
                                f"Journal: {closed_count} offene Trades als CLOSED markiert.\n\n"
                                f"Daemon bleibt im Standby bis <code>/unlock</code>."
                            )
                            await self.ops_reporter.send_message(report)
                            if self.ops_token != TELEGRAM_BOT_TOKEN:
                                await self.reporter.report_step_4_alert(
                                    f"<b>NOTAUS VOLLZOGEN ({html.escape(str(EXECUTOR_USER))})</b>\n"
                                    f"MT5 Darwinex Flatten: {html.escape(mt5_res_str)}\n"
                                    f"Journal: {closed_count} offene Trades geschlossen. Standby bis /unlock."
                                )
                        finally:
                            self.kill_in_progress = False
                    else:
                        self.lockdown_notified = True
                        await self.ops_reporter.send_message("🛑 <b>NOTAUS AKTIV (KILL_SWITCH erkannt)</b>\nExecutor-Queue & Broker-Ausführung sind eingefroren. Aufhebung per <code>/unlock</code>.")
                        if self.ops_token != TELEGRAM_BOT_TOKEN:
                            await self.reporter.report_step_4_alert("Manueller Kill-Switch ausgelöst. Alle Adapter eingefroren.")
            else:
                if self.lockdown_notified:
                    self.lockdown_notified = False
                    self.kill_in_progress = False

            try:
                await asyncio.wait_for(self.kill_event.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass

    async def ghost_order_guard(self):
        """Gleicht Working Orders mit Positionen ab."""
        logging.info("Ghost-Order Guard aktiv.")
        while not self.kill_event.is_set():
            try:
                await asyncio.wait_for(self.kill_event.wait(), timeout=EXECUTOR_POLLING_INTERVAL)
            except asyncio.TimeoutError:
                pass

    async def sync_broker_exits(self, ftmo_positions=None, apex_positions=None) -> int:
        """Führt exakt einen synchronen Durchlauf aus und gibt die Anzahl modifizierter Trades zurück."""
        journal_path = self._get_user_dir() / "trade_journal.csv"
        if not journal_path.exists():
            return 0
            
        modified_count = 0
        try:
            with JournalLock(journal_path):
                with open(journal_path, 'r', encoding='utf-8-sig') as f:
                    reader = csv.reader(f)
                    raw_rows = list(reader)
                    
                if not raw_rows:
                    return 0
                    
                header = raw_rows[0]
                rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                
                open_trades = [r for r in rows if str(r.get("status", "")).strip().upper() == "OPEN"]
                if not open_trades:
                    return 0
                    
                # Broker-Abfrage (Schutzschild)
                ftmo_positions = await self.ftmo.get_open_positions("FTMO") if MT5_ENABLED else None
                apex_positions = await self.nt8.get_open_positions(NT8_ACCOUNT) if NT8_ENABLED else None
                
                modified = False
                
                # Einzelabgleich für jeden offenen Journal-Trade
                for trade in open_trades:
                    trade_id = str(trade.get("id", "")).strip()
                    symbol = str(trade.get("symbol", "")).strip().upper()
                    # Basis-Bereinigung
                    clean_sym = symbol.split()[0].replace("=X", "").replace("=F", "")
                    # Deterministische Micro-Zuordnung für NT8 Abgleich
                    if clean_sym in ("NQ", "MNQ"):
                        clean_sym = "MNQ"
                    elif clean_sym in ("CL", "MCL"):
                        clean_sym = "MCL"
                    elif clean_sym in ("GC", "MGC"):
                        clean_sym = "MGC"
                    elif clean_sym in ("6E", "M6E"):
                        clean_sym = "M6E"

                    account = str(trade.get("account_name", "")).strip()
                    acc_upper = account.upper()
                    is_darwinex_trade = ("DARWINEX" in acc_upper) or (EXECUTOR_USER == "admin_darwinex")
                    is_ftmo = ("=X" in symbol) or ("FTMO" in acc_upper) or is_darwinex_trade
                    mt5_norm_sym = _normalize_darwinex_symbol(symbol) or clean_sym
                    
                    exit_detected = False
                    real_exit_price = 0.0
                    broker_comment = ""
                    deal_info = None
                    
                    if is_ftmo:
                        if ftmo_positions is None:
                            continue  # Verbindung unsicher, überspringen
                        
                        still_open = False
                        for pos in ftmo_positions:
                            if trade_id.isdigit():
                                if str(pos.get("ticket")) == trade_id or str(pos.get("identifier", "")) == trade_id:
                                    still_open = True
                                    break
                            else:
                                pos_sym_raw = str(pos.get("symbol", "") or "").upper()
                                pos_sym_norm = _normalize_darwinex_symbol(pos_sym_raw)
                                if (
                                    str(pos.get("ticket")) == trade_id
                                    or (mt5_norm_sym and pos_sym_norm == mt5_norm_sym)
                                    or clean_sym in pos_sym_raw
                                    or (mt5_norm_sym and mt5_norm_sym in pos_sym_raw)
                                ):
                                    still_open = True
                                    break
                                
                        if not still_open:
                            exit_detected = True
                            deal_lookup_sym = mt5_norm_sym if is_darwinex_trade else clean_sym
                            deal_info = await self.ftmo.get_closed_deal_info(deal_lookup_sym, int(trade_id) if trade_id.isdigit() else 0)
                            if deal_info:
                                real_exit_price = deal_info.get("price", 0.0)
                                broker_comment = str(deal_info.get("comment", "") or "").strip()
                    else:
                        if apex_positions is None:
                            continue  # Verbindung unsicher, überspringen
                            
                        still_open = False
                        for pos in apex_positions:
                            pos_instr = str(pos.get("instrument", "")).upper()
                            pos_sym = str(pos.get("symbol", "")).upper()
                            if clean_sym in pos_instr or clean_sym in pos_sym:
                                still_open = True
                                break
                                
                        if not still_open:
                            exit_detected = True
                            recent_execs = await self.nt8.get_recent_executions(NT8_ACCOUNT)
                            for ex in recent_execs:
                                ex_instr = str(ex.get("instrument", "")).upper()
                                ex_sym = str(ex.get("symbol", "")).upper()
                                ex_name = str(ex.get("order_name", "")).upper()
                                
                                if clean_sym in ex_instr or clean_sym in ex_sym:
                                    if ex_name in ("SL", "TP", "EXIT", "CLOSE"):
                                        real_exit_price = float(ex.get("price", 0.0))
                                        broker_comment = ex_name
                                        break
                    
                    # Schließungs-Verbuchung & PnL
                    if exit_detected:
                        if real_exit_price <= 0.0:
                            real_exit_price = _parse_float_safe(trade.get("current_sl"))
                            if real_exit_price <= 0.0:
                                real_exit_price = _parse_float_safe(trade.get("entry_price"))
                        
                        trade["status"] = "CLOSED"
                        trade["exit_date"] = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")
                        trade["exit_reason"] = "BROKER_SL_TP_HIT"
                        trade["exit_price"] = str(real_exit_price)
                        trade["current_risk_eur"] = "0.00"
                        
                        raw_sync_curr = str(trade.get("currency", "")).strip()
                        if raw_sync_curr in ("$", "USD"):
                            curr_sym = "$"
                        elif raw_sync_curr in ("€", "EUR"):
                            curr_sym = "€"
                        else:
                            curr_sym = "€" if is_ftmo else "$"

                        if is_ftmo and deal_info and deal_info.get("has_net_pnl") and deal_info.get("net_pnl") is not None:
                            net_pnl_val = round(float(deal_info["net_pnl"]), 2)
                            orig_id_sync = self._extract_orig_trade_id(trade.get("notes", ""))
                            cand_ids_sync = [cid for cid in (trade_id, orig_id_sync) if cid]
                            so_tranches = []
                            already_booked_so_pnl = 0.0
                            if cand_ids_sync:
                                so_prefixes = tuple(f"{cid}_SO" for cid in cand_ids_sync)
                                for r_so in rows:
                                    if r_so is trade:
                                        continue
                                    if str(r_so.get("status", "")).strip().upper() != "CLOSED":
                                        continue
                                    r_so_id = str(r_so.get("id", "")).strip()
                                    if r_so_id.startswith(so_prefixes):
                                        so_tranches.append(r_so)
                                        try:
                                            so_pnl_item = float(str(r_so.get("pnl_eur", "0.0") or "0.0").strip().replace(",", "."))
                                            if so_pnl_item == so_pnl_item and so_pnl_item not in (float("inf"), float("-inf")):
                                                already_booked_so_pnl += so_pnl_item
                                        except (ValueError, TypeError):
                                            pass

                            deal_count = int(deal_info.get("deal_count") or 0)
                            if so_tranches and (deal_count > len(so_tranches) or deal_count == 0):
                                net_pnl_val = round(net_pnl_val - already_booked_so_pnl, 2)
                            if net_pnl_val == 0.0:
                                net_pnl_val = 0.0
                            trade["pnl_eur"] = str(net_pnl_val)
                        else:
                            entry_price = _parse_float_safe(trade.get("entry_price"), fallback=0.0)
                            pos_size = _parse_float_safe(trade.get("position_size"), fallback=1.0)
                            pt_val = _parse_float_safe(trade.get("point_value"), fallback=1.0)
                            fx = _parse_float_safe(trade.get("fx_rate"), fallback=1.0)
                            is_long = str(trade.get("direction", "")).strip().upper() == "LONG"

                            eff_diff = abs(entry_price - real_exit_price)
                            if is_ftmo and not is_darwinex_trade:
                                eff_diff = get_effective_forex_risk_pts(clean_sym, eff_diff, real_exit_price, fx)

                            pnl_raw = eff_diff * pos_size * pt_val * fx
                            is_profit = (is_long and real_exit_price > entry_price) or (not is_long and real_exit_price < entry_price)
                            signed_gross_pnl = pnl_raw if is_profit else -pnl_raw

                            if not is_ftmo:
                                fees_val = _parse_float_safe(trade.get("est_fees_eur"), fallback=0.0)
                                if fees_val <= 0.0:
                                    fees_val = round(1.10 * pos_size, 2)
                                net_pnl_val = round(signed_gross_pnl - fees_val, 2)
                            else:
                                net_pnl_val = round(signed_gross_pnl, 2)

                            if net_pnl_val == 0.0:
                                net_pnl_val = 0.0
                            trade["pnl_eur"] = str(net_pnl_val)

                        exit_code, tg_exit_label = self._classify_broker_exit(
                            direction=str(trade.get("direction", "")),
                            entry_price=_parse_float_safe(trade.get("entry_price"), fallback=0.0),
                            sl_price=_parse_float_safe(trade.get("sl_price"), fallback=0.0),
                            current_sl=_parse_float_safe(trade.get("current_sl"), fallback=0.0),
                            tp_price=_parse_float_safe(trade.get("tp_price"), fallback=0.0),
                            exit_price=real_exit_price,
                            net_pnl=net_pnl_val,
                            broker_comment=broker_comment
                        )
                        trade["exit_reason"] = exit_code

                        if is_darwinex_trade:
                            sync_acc_type = "darwinex"
                        elif is_ftmo:
                            sync_acc_type = "ftmo"
                        else:
                            sync_acc_type = (
                                "eod_futures"
                                if any(kw in acc_upper for kw in ("EOD_FUTURES", "EOD FUTURES", "EOD-FUTURES", "MFFU", "TRADEIFY"))
                                else "apex"
                            )
                        display_sync_account = self._resolve_account_display_name(
                            account_type=sync_acc_type,
                            account_id="",
                            account_name=account
                        )
                        display_sync_symbol = (
                            (_normalize_darwinex_symbol(symbol) or symbol)
                            if is_darwinex_trade
                            else symbol
                        )
                        sync_pos_scope = self._format_position_scope(trade, rows)
                        sync_exec_mode = self._resolve_account_exec_mode(
                            account_type=sync_acc_type,
                            account_id="",
                            account_name=account
                        )

                        realized_pnl = f"{trade['pnl_eur']} {curr_sym}"
                        modified = True
                        modified_count += 1

                        try:
                            await self.reporter.report_step_3_broker_exit(
                                display_sync_account,
                                display_sync_symbol,
                                real_exit_price,
                                tg_exit_label,
                                realized_pnl,
                                currency_symbol=curr_sym,
                                position_scope=sync_pos_scope,
                                exec_mode=sync_exec_mode
                            )
                        except TypeError as te:
                            if not any(k in str(te) for k in ("position_scope", "exec_mode")):
                                raise
                            await self.reporter.report_step_3_broker_exit(
                                display_sync_account,
                                display_sync_symbol,
                                real_exit_price,
                                tg_exit_label,
                                realized_pnl,
                                currency_symbol=curr_sym
                            )
                        
                if modified:
                    tmp_path = journal_path.with_suffix(".tmp")
                    with open(tmp_path, 'w', newline='', encoding='utf-8') as f:
                        writer = csv.DictWriter(f, fieldnames=header)
                        writer.writeheader()
                        writer.writerows(rows)
                    tmp_path.replace(journal_path)
                    self._trigger_journal_telemetry_push()
        except Exception as e:
            logging.error(f"Fehler im sync_broker_exits: {e}")
            
        return modified_count

    async def position_exit_sync_guard(self):
        """Zyklischer Abgleich von Broker-Ausstiegen (SL/TP) mit dem Journal."""
        logging.info("Position Exit Sync Guard aktiv (Intervall: 15s).")
        while not self.kill_event.is_set():
            try:
                ftmo_pos = await self.ftmo.get_open_positions("FTMO") if MT5_ENABLED else None
                apex_pos = await self.nt8.get_open_positions(NT8_ACCOUNT) if NT8_ENABLED else None
                
                await self.write_fleet_snapshot(ftmo_pos, apex_pos)
                
                if not self.kill_in_progress and not KILL_SWITCH_PATH.exists():
                    await self.sync_broker_exits(ftmo_pos, apex_pos)
            except Exception as e:
                logging.error(f"Fehler im position_exit_sync_guard: {e}")
                
            try:
                await asyncio.wait_for(self.kill_event.wait(), timeout=15.0)
            except asyncio.TimeoutError:
                pass

    async def _fetch_nt8_live_quote_levels(
        self,
        symbol: str,
        account_id: str,
        direction: str
    ) -> tuple[float, float, bool]:
        """Ermittelt Entry- und Stop-Guard-Marktkurs für NT8 (GET_QUOTE -> NT8-Positionen -> <=30s Snapshot)."""
        dir_upper = str(direction or "LONG").strip().upper()
        sym_str = str(symbol or "").strip()
        clean_sym = self.nt8._resolve_micro_symbol(sym_str)
        orig_upper = sym_str.upper()
        mapped_sym = self.nt8.YFINANCE_MAPPING.get(clean_sym, clean_sym)

        def _extract_levels(q_bid: float, q_ask: float, q_last: float) -> tuple[float, float, bool]:
            if q_bid <= 0.0 and q_ask <= 0.0 and q_last <= 0.0:
                return 0.0, 0.0, False
            if dir_upper == "LONG":
                entry_px = q_ask if q_ask > 0.0 else (q_last if q_last > 0.0 else q_bid)
                guard_px = q_bid if q_bid > 0.0 else (q_last if q_last > 0.0 else q_ask)
            else:
                entry_px = q_bid if q_bid > 0.0 else (q_last if q_last > 0.0 else q_ask)
                guard_px = q_ask if q_ask > 0.0 else (q_last if q_last > 0.0 else q_bid)
            return float(entry_px), float(guard_px), (entry_px > 0.0)

        if NT8_ENABLED and self.nt8.connected:
            try:
                quote = await self.nt8.get_quote(sym_str, account_id)
                if isinstance(quote, dict):
                    q_bid = _parse_float_safe(quote.get("bid"), fallback=0.0)
                    q_ask = _parse_float_safe(quote.get("ask"), fallback=0.0)
                    q_last = _parse_float_safe(quote.get("last"), fallback=0.0)
                    entry_px, guard_px, ok = _extract_levels(q_bid, q_ask, q_last)
                    if ok:
                        return entry_px, guard_px, True
            except Exception as quote_err:
                logging.warning(f"NT8 Live-Quote Abruf für {sym_str} fehlgeschlagen: {quote_err}")

            try:
                nt8_pos_list = await self.nt8.get_open_positions(account_id)
                if nt8_pos_list:
                    for pos in nt8_pos_list:
                        if not isinstance(pos, dict):
                            continue
                        raw_pos_sym = str(pos.get("instrument") or pos.get("symbol") or "").strip()
                        if not raw_pos_sym:
                            continue
                        if self.nt8._resolve_micro_symbol(raw_pos_sym) == clean_sym:
                            for field in ("price", "market_price", "last_price"):
                                cand_px = _parse_float_safe(pos.get(field), fallback=0.0)
                                if cand_px > 0.0:
                                    return float(cand_px), float(cand_px), True
            except Exception as pos_err:
                logging.warning(f"NT8 Positionskurs-Fallback für {sym_str} fehlgeschlagen: {pos_err}")

        if NT8_ENABLED:
            snap_path = self._get_user_dir() / "fleet_snapshot.json"
            if snap_path.exists():
                try:
                    with open(snap_path, "r", encoding="utf-8") as f:
                        snap_data = json.load(f)
                    snap_ts_str = snap_data.get("timestamp") or snap_data.get("updated_at")
                    if snap_ts_str:
                        snap_dt = datetime.fromisoformat(str(snap_ts_str).replace("Z", "+00:00"))
                        if snap_dt.tzinfo is None:
                            snap_dt = snap_dt.replace(tzinfo=timezone.utc)
                        snap_age = (datetime.now(timezone.utc) - snap_dt).total_seconds()
                        if snap_age <= 30.0:
                            lp_map = snap_data.get("live_prices", {})
                            if isinstance(lp_map, dict):
                                px_entry = (
                                    lp_map.get(clean_sym)
                                    or lp_map.get(orig_upper)
                                    or lp_map.get(mapped_sym)
                                )
                                if isinstance(px_entry, dict):
                                    q_bid = _parse_float_safe(px_entry.get("bid"), fallback=0.0)
                                    q_ask = _parse_float_safe(px_entry.get("ask"), fallback=0.0)
                                    q_last = _parse_float_safe(px_entry.get("last"), fallback=0.0)
                                    entry_px, guard_px, ok = _extract_levels(q_bid, q_ask, q_last)
                                    if ok:
                                        return entry_px, guard_px, True
                except Exception as snap_err:
                    logging.warning(f"NT8 Snapshot-Livekurs-Fallback für {sym_str} fehlgeschlagen: {snap_err}")

        return 0.0, 0.0, False

    def _project_nt8_basis_levels(
        self,
        symbol: str,
        direction: str,
        orig_entry: float,
        orig_sl: float,
        orig_tp: float,
        live_entry_px: float
    ) -> tuple[float, float]:
        """Projiziert SL/TP-Abstände bei Basisversatz zwischen Signal-Feed und NT8-Kontrakt auf live_entry_px."""
        dir_upper = str(direction or "LONG").strip().upper()
        o_entry = float(orig_entry or 0.0)
        o_sl = float(orig_sl or 0.0)
        o_tp = float(orig_tp or 0.0)
        l_entry = float(live_entry_px or 0.0)

        new_sl = o_sl
        new_tp = o_tp

        if l_entry > 0.0 and o_entry > 0.0 and abs(l_entry - o_entry) > 1e-9:
            sl_dist = ((o_entry - o_sl) if dir_upper == "LONG" else (o_sl - o_entry)) if o_sl > 0.0 else 0.0
            tp_dist = ((o_tp - o_entry) if dir_upper == "LONG" else (o_entry - o_tp)) if o_tp > 0.0 else 0.0

            if dir_upper == "LONG":
                if o_sl > 0.0:
                    new_sl = self.nt8._round_nt8_tick(symbol, l_entry - sl_dist)
                if o_tp > 0.0:
                    new_tp = self.nt8._round_nt8_tick(symbol, l_entry + tp_dist)
            elif dir_upper == "SHORT":
                if o_sl > 0.0:
                    new_sl = self.nt8._round_nt8_tick(symbol, l_entry + sl_dist)
                if o_tp > 0.0:
                    new_tp = self.nt8._round_nt8_tick(symbol, l_entry - tp_dist)

            clean_sym = self.nt8._resolve_micro_symbol(str(symbol or ""))
            basis_diff = l_entry - o_entry
            logging.info(
                f"NT8 Basisversatz-Projektion [{symbol} -> {clean_sym or symbol} | {dir_upper}]: "
                f"Signal(Entry={o_entry}, SL={o_sl}, TP={o_tp}) -> "
                f"NT8(Entry={l_entry}, SL={new_sl}, TP={new_tp}, Basis={basis_diff:+.5f})"
            )

        return float(new_sl), float(new_tp)

    async def process_signal(
        self,
        account_type: str,
        account_id: str,
        symbol: str,
        direction: str,
        qty: float,
        entry: float,
        sl: float,
        tp: float,
        current_price: float = None,
        score: int = 60,
        setup_type: str = "SETUP_B",
        is_fleet: bool = False,
        balance: float = 50000.0,
        account_size: float = None,
        trailing_threshold: float = 47500.0,
        daily_buffer: float = None,
        max_dd_buffer: float = None
    ):
        """Routet ein Signal durch RESONO und führt es bei Freigabe aus."""
        if self.kill_event.is_set() or self.kill_in_progress or KILL_SWITCH_PATH.exists():
            logging.warning("Signal ignoriert: Notaus aktiv (KILL_SWITCH).")
            return {"status": "DENIED", "resono_status": "KILL_SWITCH_ACTIVE", "reason": "Notaus aktiv (KILL_SWITCH)"}

        step1_account_display = self._resolve_account_display_name(
            account_type=account_type,
            account_id=str(account_id or "")
        )
        step1_exec_mode = self._resolve_account_exec_mode(
            account_type=account_type,
            account_id=str(account_id or "")
        )

        # 1. Gatekeeper: RESONO Prüfung
        c_price = current_price if current_price is not None else entry
        raw_pts = abs(entry - sl)
        
        if account_type == "ftmo" or ("=X" in symbol and account_type != "darwinex"):
            stop_distance = get_effective_forex_risk_pts(symbol, raw_pts, c_price, 1.0)
        else:
            stop_distance = raw_pts

        pt_val = get_point_value(symbol)

        signal_data = {
            "symbol": symbol,
            "direction": direction,
            "current_price": c_price,
            "entry_price": entry,
            "sl_price": sl,
            "tp_price": tp,
            "score": score,
            "setup_type": setup_type,
            "stop_distance_points": stop_distance,
            "stop_loss_distance": stop_distance,
            "point_value": pt_val
        }

        is_allowed = False
        allocated_qty = 0
        resono_status = "DENIED"
        reason = "Unbekannter Fehler"
        approved_risk_budget = 0.0
        
        # Symbol Normalisierung
        clean_target_sym = symbol.strip().upper().split()[0].replace("=X", "").replace("=F", "")
        if clean_target_sym in ("NQ", "MNQ"):
            clean_target_sym = "MNQ"
        elif clean_target_sym in ("CL", "MCL"):
            clean_target_sym = "MCL"
        elif clean_target_sym in ("GC", "MGC"):
            clean_target_sym = "MGC"
        elif clean_target_sym in ("6E", "M6E"):
            clean_target_sym = "M6E"

        apex_cfg, ftmo_cfg = self._load_lab_accounts_config()
        darwinex_cfg = self._load_darwinex_account_config() if account_type == "darwinex" else {}
        clean_darwinex_sym = _normalize_darwinex_symbol(symbol) if account_type == "darwinex" else ""
        
        has_open_pos = False
        duplicate_symbol_open = False
        eod_open_symbols = set()
        eod_journal_open_count = 0
        darwinex_open_symbols = set()
        darwinex_open_positions = []
        darwinex_journal_open_count = 0
        dwx_has_live_tick_specs = False
        open_positions_count = 0
        open_symbols = []
        journal_path = self._get_user_dir() / "trade_journal.csv"
        
        if journal_path.exists():
            try:
                with JournalLock(journal_path):
                    with open(journal_path, 'r', encoding='utf-8-sig') as f:
                        reader = csv.DictReader(f)
                        for row in reader:
                            if str(row.get("status", "")).strip().upper() == "OPEN":
                                r_acc = str(row.get("account_name", "")).strip().lower()
                                r_sym = str(row.get("symbol", "")).strip().upper().split()[0].replace("=X", "").replace("=F", "")
                                if r_sym in ("NQ", "MNQ"):
                                    r_sym = "MNQ"
                                elif r_sym in ("CL", "MCL"):
                                    r_sym = "MCL"
                                elif r_sym in ("GC", "MGC"):
                                    r_sym = "MGC"
                                elif r_sym in ("6E", "M6E"):
                                    r_sym = "M6E"
                                    
                                if account_type == "apex":
                                    cfg_name = str(apex_cfg.get("name", "")).lower()
                                    if "apex" in r_acc or account_id.lower() in r_acc or (cfg_name and cfg_name in r_acc) or r_acc in account_id.lower() or r_acc in ["auto_routed", "demo_spooler", "auto"]:
                                        has_open_pos = True
                                elif account_type == "eod_futures":
                                    cfg_name = str(apex_cfg.get("name", "")).lower()
                                    is_eod_row = (
                                        any(kw in r_acc for kw in ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify"))
                                        or (account_id and account_id.lower() in r_acc)
                                        or (cfg_name and cfg_name in r_acc)
                                        or (r_acc and r_acc in account_id.lower())
                                        or r_acc in ["auto_routed", "demo_spooler", "auto"]
                                    )
                                    if is_eod_row:
                                        eod_journal_open_count += 1
                                        if r_sym:
                                            eod_open_symbols.add(r_sym)
                                            if r_sym == clean_target_sym:
                                                duplicate_symbol_open = True
                                elif account_type == "ftmo":
                                    cfg_name = str(ftmo_cfg.get("name", "")).lower()
                                    if "ftmo" in r_acc or account_id.lower() in r_acc or (cfg_name and cfg_name in r_acc) or r_acc in account_id.lower() or r_acc in ["auto_routed", "demo_spooler", "auto"]:
                                        has_open_pos = True
                                        if r_sym == clean_target_sym:
                                            duplicate_symbol_open = True
                                elif account_type == "darwinex":
                                    cfg_name = str(darwinex_cfg.get("name", "")).lower()
                                    is_dwx_row = (
                                        "darwinex" in r_acc
                                        or (account_id and account_id.lower() in r_acc)
                                        or (cfg_name and cfg_name in r_acc)
                                        or (r_acc and r_acc in account_id.lower())
                                        or r_acc in ["auto_routed", "demo_spooler", "auto"]
                                        or EXECUTOR_USER == "admin_darwinex"
                                    )
                                    if is_dwx_row:
                                        darwinex_journal_open_count += 1
                                        r_dwx_sym = _normalize_darwinex_symbol(row.get("symbol", ""))
                                        r_dwx_dir_raw = str(row.get("direction", "")).strip().upper()
                                        r_dwx_dir = "LONG" if r_dwx_dir_raw in ("LONG", "BUY") else ("SHORT" if r_dwx_dir_raw in ("SHORT", "SELL") else "")
                                        if r_dwx_sym:
                                            darwinex_open_symbols.add(r_dwx_sym)
                                            darwinex_open_positions.append({"symbol": r_dwx_sym, "direction": r_dwx_dir})
                                            if r_dwx_sym == clean_darwinex_sym:
                                                duplicate_symbol_open = True
            except Exception as e:
                logging.error(f"Fehler beim Lesen des Journals in process_signal: {e}")

        # Live-Positionen prüfen
        if account_type == "apex":
            nt8_positions = await self.nt8.get_open_positions(account_id)
            if nt8_positions:
                has_open_pos = True
            
            if has_open_pos:
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_OCCUPIED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_OCCUPIED", "reason": "Konto belegt: Maximal 1 offener Trade auf Apex erlaubt"}
                
        elif account_type == "eod_futures":
            nt8_positions = await self.nt8.get_open_positions(account_id)
            broker_open_count = 0
            if nt8_positions:
                broker_open_count = len(nt8_positions)
                for pos in nt8_positions:
                    raw_pos_sym = str(pos.get("instrument") or pos.get("symbol") or "").strip()
                    if raw_pos_sym:
                        norm_pos_sym = self.nt8._resolve_micro_symbol(raw_pos_sym)
                        eod_open_symbols.add(norm_pos_sym)
                        if norm_pos_sym == clean_target_sym:
                            duplicate_symbol_open = True

            open_symbols = sorted(eod_open_symbols)
            open_positions_count = max(len(eod_open_symbols), eod_journal_open_count, broker_open_count)
            has_open_pos = (open_positions_count >= 2)

            if duplicate_symbol_open:
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_DUPLICATE_SYMBOL", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_DUPLICATE_SYMBOL", "reason": f"Bereits offene Position in {clean_target_sym} vorhanden"}

            if open_positions_count >= 2:
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_OCCUPIED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_OCCUPIED", "reason": "Konto belegt: Maximal 2 offene Futures-Positionen gleichzeitig erlaubt"}
                
        elif account_type == "ftmo":
            ftmo_positions = await self.ftmo.get_open_positions(account_id)
            if ftmo_positions:
                has_open_pos = True
                for pos in ftmo_positions:
                    pos_sym = str(pos.get("symbol", "")).upper().replace("=X", "")
                    if pos_sym == clean_target_sym:
                        duplicate_symbol_open = True
                        break
                        
            if duplicate_symbol_open:
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_DUPLICATE_SYMBOL", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_DUPLICATE_SYMBOL", "reason": f"Bereits offene Position in {clean_target_sym} vorhanden"}
            
            # Für FTMO geben wir an RESONO explizit has_open_position=False weiter,
            # wenn das Symbol frei ist, damit Trades parallel laufen können.
            has_open_pos = False

        elif account_type == "darwinex":
            dwx_positions = await self.ftmo.get_open_positions(account_id) if MT5_ENABLED else None
            broker_open_count = 0
            live_open_positions = []
            live_open_syms = set()
            if dwx_positions:
                broker_open_count = len(dwx_positions)
                for pos in dwx_positions:
                    raw_pos_sym = str(pos.get("symbol", "") or "").strip()
                    norm_pos_sym = _normalize_darwinex_symbol(raw_pos_sym)
                    if not norm_pos_sym:
                        continue
                    live_open_syms.add(norm_pos_sym)
                    darwinex_open_symbols.add(norm_pos_sym)
                    pos_dir_raw = str(pos.get("direction", "") or "").strip().upper()
                    if pos_dir_raw in ("LONG", "BUY"):
                        norm_dir = "LONG"
                    elif pos_dir_raw in ("SHORT", "SELL"):
                        norm_dir = "SHORT"
                    else:
                        raw_mt5_type = pos.get("type")
                        if raw_mt5_type is not None and not isinstance(raw_mt5_type, bool):
                            try:
                                norm_dir = "LONG" if int(raw_mt5_type) == 0 else ("SHORT" if int(raw_mt5_type) == 1 else "")
                            except (ValueError, TypeError):
                                norm_dir = ""
                        else:
                            norm_dir = ""
                    live_open_positions.append({"symbol": norm_pos_sym, "direction": norm_dir})
                    if norm_pos_sym == clean_darwinex_sym:
                        duplicate_symbol_open = True

            merged_dwx_positions = list(live_open_positions)
            for j_pos in darwinex_open_positions:
                if j_pos.get("symbol") and j_pos["symbol"] not in live_open_syms:
                    merged_dwx_positions.append(j_pos)
            darwinex_open_positions = merged_dwx_positions

            open_symbols = sorted(darwinex_open_symbols)
            open_positions_count = max(
                len(darwinex_open_positions),
                len(darwinex_open_symbols),
                darwinex_journal_open_count,
                broker_open_count
            )
            max_dwx_open = max(1, int(darwinex_cfg.get("max_open_positions", 3) or 3))
            has_open_pos = (open_positions_count >= max_dwx_open)

            if duplicate_symbol_open:
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_DUPLICATE_SYMBOL", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_DUPLICATE_SYMBOL", "reason": f"Bereits offene Position in {clean_darwinex_sym} vorhanden"}

            if open_positions_count >= max_dwx_open:
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_OCCUPIED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_OCCUPIED", "reason": f"Konto belegt: Maximal {max_dwx_open} offene Darwinex-Positionen gleichzeitig erlaubt"}

        # --- ZENTRALER LIVE-PUFFER SYNC ---
        live_state = await self._resolve_live_risk_state(account_type, account_id, balance, trailing_threshold)
        dyn_acc_size = live_state.get("account_size") or (account_size if account_size and account_size > 0 else balance)
        dyn_balance = live_state.get("current_balance") or (balance if balance > 0 else dyn_acc_size)
        
        logging.info(
            f"RESONO PRE-CHECK | {account_type.upper()}: "
            f"Live-Connected={live_state.get('live_connected')} | "
            f"Eq={dyn_balance:,.2f} | "
            f"DailyBuf={live_state.get('daily_buffer', 0.0):,.2f} | "
            f"MaxDdBuf={live_state.get('max_dd_buffer', 0.0):,.2f}"
        )

        if account_type in ("eod_futures", "apex"):
            dir_upper = str(direction).strip().upper()
            orig_sig_entry = float(entry or 0.0)
            orig_sig_sl = float(sl or 0.0)
            orig_sig_tp = float(tp or 0.0)
            c_price = float(c_price or 0.0)
            sl = orig_sig_sl
            tp = orig_sig_tp

            live_entry_px, stop_guard_px, has_live_quote = await self._fetch_nt8_live_quote_levels(
                symbol, account_id, dir_upper
            )
            if has_live_quote and live_entry_px > 0.0:
                sl, tp = self._project_nt8_basis_levels(
                    symbol, dir_upper, orig_sig_entry, orig_sig_sl, orig_sig_tp, live_entry_px
                )
                c_price = live_entry_px
                entry = live_entry_px

            if c_price <= 0.0 or sl <= 0.0:
                breach_reason = f"Ungültiger Kurs oder Stop-Loss vor RESONO (Kurs={c_price}, SL={sl})"
                logging.warning(f"{account_type.upper()} Pre-RESONO Veto [{symbol}]: {breach_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_SL_BREACHED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_SL_BREACHED", "reason": breach_reason}

            sl_breached_long = (
                dir_upper == "LONG"
                and (c_price <= sl or (has_live_quote and stop_guard_px > 0.0 and stop_guard_px <= sl))
            )
            sl_breached_short = (
                dir_upper == "SHORT"
                and (c_price >= sl or (has_live_quote and stop_guard_px > 0.0 and stop_guard_px >= sl))
            )
            if sl_breached_long or sl_breached_short:
                breach_reason = (
                    f"Stop-Loss bereits durchbrochen (Kurs={c_price:.5f}, "
                    f"Guard={stop_guard_px:.5f}, SL={sl:.5f}, Dir={dir_upper})"
                )
                logging.warning(f"{account_type.upper()} Pre-RESONO Veto [{symbol}]: {breach_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_SL_BREACHED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_SL_BREACHED", "reason": breach_reason}

            raw_pts = abs(c_price - sl)
            if clean_target_sym == "M6E" and raw_pts + 1e-9 < 0.00050:
                actual_pips = raw_pts / 0.0001
                min_sl_reason = (
                    f"Physischer Mindest-Stop-Abstand von 5.0 Pips unterschritten "
                    f"(Aktuell={actual_pips:.2f} Pips, Kurs={c_price:.5f}, SL={sl:.5f})"
                )
                logging.warning(f"{account_type.upper()} Pre-RESONO Veto [{symbol}]: {min_sl_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_MIN_SL_DISTANCE", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_MIN_SL_DISTANCE", "reason": min_sl_reason}

            stop_distance = raw_pts
            signal_data["current_price"] = c_price
            signal_data["entry_price"] = entry
            signal_data["sl_price"] = sl
            signal_data["tp_price"] = tp
            signal_data["stop_distance_points"] = stop_distance
            signal_data["stop_loss_distance"] = stop_distance

        if account_type == "apex":
            resolved_phase = "funded_pa" if "PA" in str(account_id).upper() else "evaluation"
            acc_data = {
                "account_id": account_id,
                "account_size": dyn_acc_size,
                "current_balance": dyn_balance,
                "high_watermark": live_state.get("high_watermark") or (trailing_threshold + 2500.0),
                "daily_buffer": live_state.get("daily_buffer"),
                "account_type": resolved_phase,
                "has_open_position": has_open_pos
            }
            if is_fleet:
                res_eval = evaluate_fleet([acc_data], [signal_data])
                alloc = res_eval.get("allocations", [{}])[0]
                is_allowed = alloc.get("max_contracts", 0) > 0
                allocated_qty = alloc.get("max_contracts", 0)
                resono_status = alloc.get("status_code", "DENIED")
                reason = alloc.get("ui_reason", "Flotten-Veto")
                single_risk = _parse_float_safe(
                    alloc.get("single_trade_risk") if alloc.get("single_trade_risk") is not None else alloc.get("risk_per_contract"),
                    fallback=0.0
                )
                approved_risk_budget = (
                    (single_risk * float(allocated_qty))
                    if single_risk > 0.0
                    else _parse_float_safe(alloc.get("allocated_risk_usd"), fallback=0.0)
                )
            else:
                res_eval = evaluate_account_risk(acc_data, signal_data)
                is_allowed = res_eval.get("allowed", False)
                allocated_qty = res_eval.get("max_contracts", 0)
                resono_status = res_eval.get("status_code", "DENIED")
                reason = res_eval.get("ui_reason", "Blockiert")
                single_risk = _parse_float_safe(
                    res_eval.get("single_trade_risk") if res_eval.get("single_trade_risk") is not None else res_eval.get("risk_per_contract"),
                    fallback=0.0
                )
                approved_risk_budget = (
                    (single_risk * float(allocated_qty))
                    if single_risk > 0.0
                    else _parse_float_safe(res_eval.get("allocated_risk_usd"), fallback=0.0)
                )

        elif account_type == "eod_futures":
            if not live_state.get("live_connected") and account_size and account_size > 0:
                dyn_acc_size = float(account_size)

            eod_daily_limit = float(live_state.get("daily_loss_limit", 0.0))
            eod_trail_dd = float(live_state.get("max_trailing_dd", dyn_acc_size * 0.03))
            if not live_state.get("live_connected") and account_size and account_size > 0:
                raw_cfg_dd = apex_cfg.get("max_trailing_dd") if apex_cfg.get("max_trailing_dd") is not None else apex_cfg.get("trail_dd")
                eod_trail_dd = float(raw_cfg_dd) if raw_cfg_dd is not None and float(raw_cfg_dd) > 0.0 else (dyn_acc_size * 0.03)

            eod_hw = live_state.get("high_watermark")
            if not live_state.get("live_connected") or not eod_hw:
                eod_hw = max(dyn_acc_size, dyn_balance, (trailing_threshold + eod_trail_dd) if trailing_threshold > 0 else dyn_acc_size)

            eod_ko_floor = eod_hw - eod_trail_dd
            eod_freeze_floor = dyn_acc_size + (dyn_acc_size * 0.001)
            if eod_ko_floor >= eod_freeze_floor:
                eod_ko_floor = eod_freeze_floor
            calc_eod_max_dd_buf = max(0.0, dyn_balance - eod_ko_floor)

            if live_state.get("live_connected"):
                resolved_eod_max_dd_buf = float(live_state.get("max_dd_buffer", calc_eod_max_dd_buf))
                if max_dd_buffer is not None:
                    resolved_eod_max_dd_buf = min(resolved_eod_max_dd_buf, float(max_dd_buffer))
            else:
                resolved_eod_max_dd_buf = float(max_dd_buffer) if max_dd_buffer is not None else calc_eod_max_dd_buf

            if eod_daily_limit <= 0.0:
                resolved_eod_daily_buf = 0.0
            else:
                resolved_eod_daily_buf = float(live_state.get("daily_buffer", eod_daily_limit))
                if daily_buffer is not None:
                    resolved_eod_daily_buf = min(resolved_eod_daily_buf, float(daily_buffer))

            funded_check_str = f"{account_id} {apex_cfg.get('_key', '')} {apex_cfg.get('name', '')} {apex_cfg.get('account_type', '')}".upper()
            resolved_eod_phase = "funded_eod" if ("PA" in funded_check_str or "FUNDED" in funded_check_str or bool(apex_cfg.get("is_funded", False))) else "eod_futures"

            acc_data = {
                "account_id": account_id,
                "account_type": resolved_eod_phase,
                "broker_profile": "eod_futures",
                "account_size": dyn_acc_size,
                "current_balance": dyn_balance,
                "high_watermark": eod_hw,
                "daily_loss_limit": eod_daily_limit,
                "max_trailing_dd": eod_trail_dd,
                "max_dd_buffer": resolved_eod_max_dd_buf,
                "daily_buffer": resolved_eod_daily_buf,
                "open_positions_count": open_positions_count,
                "open_symbols": open_symbols,
                "has_open_position": (open_positions_count >= 2)
            }
            if is_fleet:
                res_eval = evaluate_fleet([acc_data], [signal_data])
                alloc = res_eval.get("allocations", [{}])[0]
                is_allowed = alloc.get("max_contracts", 0) > 0
                allocated_qty = alloc.get("max_contracts", 0)
                resono_status = alloc.get("status_code", "DENIED")
                reason = alloc.get("ui_reason", "Flotten-Veto")
                single_risk = _parse_float_safe(
                    alloc.get("single_trade_risk") if alloc.get("single_trade_risk") is not None else alloc.get("risk_per_contract"),
                    fallback=0.0
                )
                approved_risk_budget = (
                    (single_risk * float(allocated_qty))
                    if single_risk > 0.0
                    else _parse_float_safe(alloc.get("allocated_risk_usd"), fallback=0.0)
                )
            else:
                res_eval = evaluate_account_risk(acc_data, signal_data)
                is_allowed = res_eval.get("allowed", False)
                allocated_qty = res_eval.get("max_contracts", 0)
                resono_status = res_eval.get("status_code", "DENIED")
                reason = res_eval.get("ui_reason", "Blockiert")
                single_risk = _parse_float_safe(
                    res_eval.get("single_trade_risk") if res_eval.get("single_trade_risk") is not None else res_eval.get("risk_per_contract"),
                    fallback=0.0
                )
                approved_risk_budget = (
                    (single_risk * float(allocated_qty))
                    if single_risk > 0.0
                    else _parse_float_safe(res_eval.get("allocated_risk_usd"), fallback=0.0)
                )

        elif account_type == "ftmo":
            resolved_daily_buf = live_state.get("daily_buffer")
            if resolved_daily_buf is None:
                resolved_daily_buf = daily_buffer if daily_buffer is not None else (dyn_acc_size * 0.05)
            elif daily_buffer is not None:
                resolved_daily_buf = min(resolved_daily_buf, daily_buffer)
                
            resolved_max_dd_buf = live_state.get("max_dd_buffer")
            if resolved_max_dd_buf is None:
                resolved_max_dd_buf = max_dd_buffer if max_dd_buffer is not None else (dyn_acc_size * 0.10)
            elif max_dd_buffer is not None:
                resolved_max_dd_buf = min(resolved_max_dd_buf, max_dd_buffer)

            ftmo_acc_data = {
                "account_id": account_id,
                "account_size": dyn_acc_size,
                "current_balance": dyn_balance,
                "daily_buffer": resolved_daily_buf,
                "max_dd_buffer": resolved_max_dd_buf,
                "has_open_position": has_open_pos
            }

            # Live-Broker-Kurs- & 5-Pip-Mindest-SL-Prüfung vor RESONO
            dir_upper = str(direction).strip().upper()
            c_price = float(c_price)
            sl = float(sl)
            if self.ftmo.connected and MT5_AVAILABLE:
                try:
                    async with self.ftmo._mt5_lock:
                        resolved_sym = await self.ftmo._resolve_broker_symbol(symbol)
                        live_tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
                    if live_tick is not None:
                        live_px = (
                            float(getattr(live_tick, "ask", 0.0) or 0.0)
                            if dir_upper == "LONG"
                            else float(getattr(live_tick, "bid", 0.0) or 0.0)
                        )
                        if live_px <= 0.0:
                            live_px = float(getattr(live_tick, "last", 0.0) or 0.0)
                        if live_px > 0.0:
                            c_price = live_px
                            entry = live_px
                except Exception as tick_err:
                    logging.warning(f"FTMO Pre-RESONO Live-Tick Abruf für {symbol} fehlgeschlagen: {tick_err}")

            if c_price <= 0.0 or sl <= 0.0:
                breach_reason = f"Ungültiger Kurs oder Stop-Loss vor RESONO (Kurs={c_price}, SL={sl})"
                logging.warning(f"FTMO Pre-RESONO Veto [{symbol}]: {breach_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_SL_BREACHED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_SL_BREACHED", "reason": breach_reason}

            if (dir_upper == "LONG" and c_price <= sl) or (dir_upper == "SHORT" and c_price >= sl):
                breach_reason = f"Stop-Loss bereits durchbrochen (Kurs={c_price:.5f}, SL={sl:.5f}, Dir={dir_upper})"
                logging.warning(f"FTMO Pre-RESONO Veto [{symbol}]: {breach_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_SL_BREACHED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_SL_BREACHED", "reason": breach_reason}

            raw_pts = abs(c_price - sl)
            is_jpy_pair = "JPY" in str(symbol).strip().upper()
            min_sl_pts = 0.050 if is_jpy_pair else 0.00050
            pip_size = 0.01 if is_jpy_pair else 0.0001
            if raw_pts + 1e-9 < min_sl_pts:
                actual_pips = raw_pts / pip_size
                min_sl_reason = (
                    f"Physischer Mindest-Stop-Abstand von 5.0 Pips unterschritten "
                    f"(Aktuell={actual_pips:.2f} Pips, Kurs={c_price:.5f}, SL={sl:.5f})"
                )
                logging.warning(f"FTMO Pre-RESONO Veto [{symbol}]: {min_sl_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_MIN_SL_DISTANCE", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_MIN_SL_DISTANCE", "reason": min_sl_reason}

            stop_distance = get_effective_forex_risk_pts(symbol, raw_pts, c_price, 1.0)
            signal_data["current_price"] = c_price
            signal_data["entry_price"] = entry
            signal_data["stop_distance_points"] = stop_distance
            signal_data["stop_loss_distance"] = stop_distance

            res_eval = evaluate_ftmo_risk(ftmo_acc_data, signal_data)
            is_allowed = res_eval.get("allowed", False)
            allocated_qty = res_eval.get("max_lots", 0.0)
            resono_status = res_eval.get("status_code", "DENIED")
            reason = res_eval.get("ui_reason", "Blockiert")
            approved_risk_budget = _parse_float_safe(res_eval.get("allocated_risk_usd"), fallback=0.0)

        elif account_type == "darwinex":
            dwx_cfg = live_state.get("account_cfg") or darwinex_cfg or {}
            dir_upper = str(direction).strip().upper()
            orig_sig_entry = float(entry or 0.0)
            orig_sig_sl = float(sl or 0.0)
            orig_sig_tp = float(tp or 0.0)
            c_price = float(c_price)
            sl = float(sl)
            tp = float(tp)
            sym_specs = None
            dwx_live_tick_fetched = False

            if self.ftmo.connected and MT5_AVAILABLE:
                try:
                    async with self.ftmo._mt5_lock:
                        resolved_sym = await self.ftmo._resolve_broker_symbol(symbol)
                        live_tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
                    if live_tick is not None:
                        live_px = (
                            float(getattr(live_tick, "ask", 0.0) or 0.0)
                            if dir_upper == "LONG"
                            else float(getattr(live_tick, "bid", 0.0) or 0.0)
                        )
                        if live_px <= 0.0:
                            live_px = float(getattr(live_tick, "last", 0.0) or 0.0)
                        if live_px > 0.0:
                            c_price = live_px
                            entry = live_px
                            dwx_live_tick_fetched = True
                except Exception as tick_err:
                    logging.warning(f"Darwinex Pre-RESONO Live-Tick Abruf für {symbol} fehlgeschlagen: {tick_err}")

                try:
                    sym_specs = await self.ftmo.get_symbol_specs(symbol)
                except Exception as spec_err:
                    logging.warning(f"Darwinex get_symbol_specs({symbol}) fehlgeschlagen: {spec_err}")
                    sym_specs = None

            orig_sym_upper = str(symbol or "").strip().upper()
            futures_to_cfd_tickers = {"NQ=F", "MNQ", "MNQ=F", "NQ", "GC=F", "MGC", "MGC=F", "GC", "CL=F", "MCL", "MCL=F", "CL"}
            is_futures_to_cfd = (
                clean_darwinex_sym in ("NDX", "XAUUSD", "XTIUSD")
                or orig_sym_upper in futures_to_cfd_tickers
            )
            if (
                dwx_live_tick_fetched
                and is_futures_to_cfd
                and c_price > 0.0
                and orig_sig_entry > 0.0
                and abs(c_price - orig_sig_entry) > 1e-9
            ):
                sl_dist = abs(orig_sig_entry - orig_sig_sl) if orig_sig_sl > 0.0 else 0.0
                tp_dist = abs(orig_sig_tp - orig_sig_entry) if orig_sig_tp > 0.0 else 0.0
                proj_digits = 2
                if isinstance(sym_specs, dict) and sym_specs.get("digits") is not None:
                    try:
                        proj_digits = int(sym_specs.get("digits"))
                    except (ValueError, TypeError):
                        proj_digits = 2

                if dir_upper == "LONG":
                    if sl_dist > 0.0:
                        sl = round(c_price - sl_dist, proj_digits)
                    if tp_dist > 0.0:
                        tp = round(c_price + tp_dist, proj_digits)
                elif dir_upper == "SHORT":
                    if sl_dist > 0.0:
                        sl = round(c_price + sl_dist, proj_digits)
                    if tp_dist > 0.0:
                        tp = round(c_price - tp_dist, proj_digits)

                logging.info(
                    f"Darwinex Futures-zu-CFD Basis-Projektion [{symbol} -> {clean_darwinex_sym or symbol} | {dir_upper}]: "
                    f"Signal(Entry={orig_sig_entry}, SL={orig_sig_sl}, TP={orig_sig_tp}) -> "
                    f"CFD(Entry={c_price}, SL={sl}, TP={tp}, Basis={c_price - orig_sig_entry:+.{proj_digits}f})"
                )

            if c_price <= 0.0 or sl <= 0.0:
                breach_reason = f"Ungültiger Kurs oder Stop-Loss vor RESONO (Kurs={c_price}, SL={sl})"
                logging.warning(f"Darwinex Pre-RESONO Veto [{symbol}]: {breach_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_SL_BREACHED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_SL_BREACHED", "reason": breach_reason}

            if (dir_upper == "LONG" and c_price <= sl) or (dir_upper == "SHORT" and c_price >= sl):
                breach_reason = f"Stop-Loss bereits durchbrochen (Kurs={c_price:.5f}, SL={sl:.5f}, Dir={dir_upper})"
                logging.warning(f"Darwinex Pre-RESONO Veto [{symbol}]: {breach_reason}")
                await self.reporter.report_step_1_signal(symbol, direction, "VETO_SL_BREACHED", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                return {"status": "DENIED", "resono_status": "VETO_SL_BREACHED", "reason": breach_reason}

            raw_pts = abs(c_price - sl)
            is_dwx_fx = (
                clean_darwinex_sym in ("EURUSD", "GBPUSD", "USDJPY")
                or (
                    len(clean_darwinex_sym) == 6
                    and clean_darwinex_sym.isalpha()
                    and not clean_darwinex_sym.startswith(("XAU", "XTI", "XAG", "XBR", "XPT", "XPD"))
                )
            )
            if is_dwx_fx:
                is_jpy_pair = "JPY" in clean_darwinex_sym
                min_sl_pts = 0.050 if is_jpy_pair else 0.00050
                pip_size = 0.01 if is_jpy_pair else 0.0001
                if raw_pts + 1e-9 < min_sl_pts:
                    actual_pips = raw_pts / pip_size
                    min_sl_reason = (
                        f"Physischer Mindest-Stop-Abstand von 5.0 Pips unterschritten "
                        f"(Aktuell={actual_pips:.2f} Pips, Kurs={c_price:.5f}, SL={sl:.5f})"
                    )
                    logging.warning(f"Darwinex Pre-RESONO Veto [{symbol}]: {min_sl_reason}")
                    await self.reporter.report_step_1_signal(symbol, direction, "VETO_MIN_SL_DISTANCE", account_type, account_display=step1_account_display, exec_mode=step1_exec_mode)
                    return {"status": "DENIED", "resono_status": "VETO_MIN_SL_DISTANCE", "reason": min_sl_reason}

            dwx_fallback_pv = {"XAUUSD": 100.0, "XTIUSD": 100.0, "NDX": 1.0}
            spec_tick_val = _parse_float_safe(sym_specs.get("trade_tick_value"), fallback=0.0) if isinstance(sym_specs, dict) else 0.0
            spec_tick_size = _parse_float_safe(sym_specs.get("trade_tick_size"), fallback=0.0) if isinstance(sym_specs, dict) else 0.0
            spec_contract_size = _parse_float_safe(sym_specs.get("trade_contract_size"), fallback=0.0) if isinstance(sym_specs, dict) else 0.0
            spec_pv = _parse_float_safe(sym_specs.get("point_value_account_ccy"), fallback=0.0) if isinstance(sym_specs, dict) else 0.0
            spec_vol_min = _parse_float_safe(sym_specs.get("volume_min"), fallback=0.0) if isinstance(sym_specs, dict) else 0.0
            spec_vol_step = _parse_float_safe(sym_specs.get("volume_step"), fallback=0.0) if isinstance(sym_specs, dict) else 0.0

            if spec_tick_val > 0.0 and spec_tick_size > 0.0:
                pt_val = spec_pv if spec_pv > 0.0 else (spec_tick_val / spec_tick_size)
                stop_distance = raw_pts
                dwx_has_live_tick_specs = True
                signal_data["trade_tick_value"] = spec_tick_val
                signal_data["trade_tick_size"] = spec_tick_size
            elif spec_pv > 0.0:
                pt_val = spec_pv
                stop_distance = (
                    get_effective_forex_risk_pts(clean_darwinex_sym, raw_pts, c_price, 1.0)
                    if (is_dwx_fx and clean_darwinex_sym in ("USDJPY", "USDCAD", "USDCHF", "EURJPY"))
                    else raw_pts
                )
            elif clean_darwinex_sym in dwx_fallback_pv:
                pt_val = dwx_fallback_pv[clean_darwinex_sym]
                stop_distance = raw_pts
            elif is_dwx_fx:
                pt_val = 100000.0
                stop_distance = get_effective_forex_risk_pts(clean_darwinex_sym, raw_pts, c_price, 1.0)
            else:
                pt_val = get_point_value(symbol)
                stop_distance = raw_pts

            if spec_contract_size > 0.0:
                signal_data["trade_contract_size"] = spec_contract_size
            if spec_vol_min > 0.0:
                signal_data["volume_min"] = spec_vol_min
            if spec_vol_step > 0.0:
                signal_data["volume_step"] = spec_vol_step

            signal_data["symbol"] = clean_darwinex_sym or symbol
            signal_data["ticker"] = clean_darwinex_sym or symbol
            signal_data["direction"] = dir_upper
            signal_data["current_price"] = c_price
            signal_data["entry_price"] = entry
            signal_data["sl_price"] = sl
            signal_data["tp_price"] = tp
            signal_data["stop_distance_points"] = stop_distance
            signal_data["stop_loss_distance"] = stop_distance
            signal_data["point_value"] = pt_val
            signal_data["fx_rate"] = 1.0

            max_dwx_open = max(1, int(dwx_cfg.get("max_open_positions", 3) or 3))
            darwinex_acc_data = {
                "account_id": account_id,
                "account_type": "darwinex",
                "broker_profile": "darwinex",
                "name": dwx_cfg.get("name", "Darwinex"),
                "account_size": dyn_acc_size,
                "current_balance": dyn_balance,
                "has_open_position": has_open_pos,
                "open_positions_count": open_positions_count,
                "open_symbols": open_symbols,
                "open_positions": darwinex_open_positions,
                "max_open_positions": max_dwx_open,
            }
            for cfg_key in ("fixed_risk_pct", "max_drawdown_pct", "max_lots_cap", "max_usd_cluster", "exit_profile"):
                if dwx_cfg.get(cfg_key) is not None:
                    darwinex_acc_data[cfg_key] = dwx_cfg.get(cfg_key)

            res_eval = evaluate_darwinex_risk(darwinex_acc_data, signal_data)
            is_allowed = res_eval.get("allowed", False)
            allocated_qty = res_eval.get("max_lots", 0.0)
            resono_status = res_eval.get("status_code", "DENIED")
            reason = res_eval.get("ui_reason", "Blockiert")
            approved_risk_budget = _parse_float_safe(res_eval.get("allocated_risk_usd"), fallback=0.0)

        # Status für Telegram anpassen
        display_status = f"{resono_status} ({allocated_qty} Einheiten)" if is_allowed else resono_status
        await self.reporter.report_step_1_signal(
            symbol,
            direction,
            display_status,
            account_type,
            account_display=step1_account_display,
            exec_mode=step1_exec_mode,
        )

        if not is_allowed:
            logging.warning(f"Ausführung durch RESONO blockiert: {resono_status} | Grund: {reason}")
            return {"status": "DENIED", "resono_status": resono_status, "reason": reason}

        # 1b. Post-Sizing-Risikowächter (harter 15%-Risikodeckel direkt vor Broker-Aufruf)
        actual_risk = float(allocated_qty) * float(stop_distance) * float(pt_val)
        if approved_risk_budget > 0.0 and actual_risk > (approved_risk_budget * 1.15):
            cap_reason = (
                f"Post-Sizing-Risikodeckel verletzt: Tatsächliches Risiko ({actual_risk:.2f}) "
                f"übersteigt genehmigtes Budget ({approved_risk_budget:.2f}) um mehr als 15% "
                f"(Qty={allocated_qty}, StopDist={stop_distance:.5f}, PtVal={pt_val})"
            )
            logging.error(f"POST-SIZING GUARD VETO [{account_type.upper()} | {symbol}]: {cap_reason}")
            return {"status": "DENIED", "resono_status": "VETO_POST_SIZING_RISK_CAP", "reason": cap_reason}

        # 2. Broker-Routing
        adapter = self.active_adapters.get(account_type)
        order_res = {"status": "FAILED", "reason": "No adapter configured"}
        if adapter:
            if account_type in ("eod_futures", "apex") and adapter is self.nt8 and NT8_ENABLED and self.nt8.connected:
                try:
                    pre_quote = await self.nt8.get_quote(symbol, account_id)
                except Exception as pre_q_err:
                    logging.warning(f"Pre-Order NT8 Live-Tick-Check für {symbol} fehlgeschlagen: {pre_q_err}")
                    pre_quote = None
                if isinstance(pre_quote, dict):
                    pre_bid = _parse_float_safe(pre_quote.get("bid"), fallback=0.0)
                    pre_ask = _parse_float_safe(pre_quote.get("ask"), fallback=0.0)
                    pre_last = _parse_float_safe(pre_quote.get("last"), fallback=0.0)
                    pre_dir = str(direction).strip().upper()
                    if pre_dir == "LONG":
                        guard_px = pre_bid if pre_bid > 0.0 else (pre_last if pre_last > 0.0 else pre_ask)
                    else:
                        guard_px = pre_ask if pre_ask > 0.0 else (pre_last if pre_last > 0.0 else pre_bid)
                    if guard_px > 0.0 and (
                        (pre_dir == "LONG" and guard_px <= float(sl))
                        or (pre_dir == "SHORT" and guard_px >= float(sl))
                    ):
                        pre_breach_reason = (
                            f"Pre-Order Live-Tick Stop-Guard ausgelöst: SL ({sl}) verletzt "
                            f"frischen NT8-Kurs ({guard_px}, Dir={pre_dir})"
                        )
                        logging.warning(f"PRE-ORDER GUARD VETO [{account_type.upper()} | {symbol}]: {pre_breach_reason}")
                        return {"status": "DENIED", "resono_status": "VETO_SL_BREACHED", "reason": pre_breach_reason}

            order_res = await adapter.place_bracket_order(account_id, symbol, direction, allocated_qty, entry, sl, tp)
            if account_type == "darwinex" and isinstance(order_res, dict):
                order_res["point_value_account_ccy"] = float(pt_val)
                order_res["darwinex_has_live_specs"] = bool(dwx_has_live_tick_specs)
                dwx_live_curr = str(
                    (live_state.get("raw_info") or {}).get("currency")
                    or (live_state.get("account_cfg") or {}).get("currency")
                    or ""
                ).strip()
                if dwx_live_curr:
                    order_res["account_currency"] = dwx_live_curr
            status = order_res.get("status")
            if status == "FILLED":
                exec_entry = float(order_res.get("price") or entry)
                exec_qty = float(order_res.get("qty") or allocated_qty)
                exec_sl = float(order_res.get("sl_price") or sl)
                exec_tp = float(order_res.get("tp_price") or tp)
                display_order_account = self._resolve_account_display_name(
                    account_type=account_type,
                    account_id=str(account_id or "")
                )
                display_order_symbol = (
                    (_normalize_darwinex_symbol(symbol) or symbol)
                    if account_type == "darwinex"
                    else symbol
                )
                await self.reporter.report_step_2_order(
                    display_order_account,
                    display_order_symbol,
                    exec_qty,
                    exec_entry,
                    exec_sl,
                    exec_tp,
                    exec_mode=step1_exec_mode,
                )
            elif status == "MARKET_CLOSED":
                logging.info(f"[{account_type.upper()}] MARKET CLOSED erkannt. Die Order-Struktur für {symbol} ist valide. Pipeline erfolgreich getestet.")
            elif status == "VOLUME_TOO_SMALL":
                logging.warning(f"[{account_type.upper()}] Order für {symbol} abgebrochen: VOLUME_TOO_SMALL ({order_res.get('reason')}).")

        return {"status": "APPROVED", "broker_res": order_res}

    async def watch_signal_queue(self):
        """Asynchroner Spooler-Watcher für eingehende Signale."""
        logging.info("Signal-Spooler Queue Watcher aktiv.")
        # Kaltstart-Recovery: Verwaiste Processing-Dateien aufräumen
        for orphaned in self.dir_processing.glob("*.json"):
            try:
                with open(orphaned, 'r', encoding='utf-8') as f:
                    payload = json.load(f)
            except (FileNotFoundError, PermissionError, OSError, json.JSONDecodeError):
                continue

            if not self._is_signal_owned_by_this_daemon(payload):
                continue

            logging.warning(f"Isoliere verwaiste Datei aus Vorlauf: {orphaned.name}")
            try:
                if str(payload.get("action", "")).strip().upper() == "FLATTEN_POSITION":
                    logging.info(f"Kaltstart-Recovery: Notfall-Schließung {orphaned.name} wird nach 01_pending zurückgeführt.")
                    orphaned.replace(self.dir_pending / orphaned.name)
                    continue

                payload["rejection_reason"] = "ORPHANED_ON_STARTUP"
                self._archive_signal(payload, orphaned, self.dir_rejected)
            except Exception as e:
                logging.error(f"Fehler bei Orphan-Bereinigung: {e}")
                orphaned.replace(self.dir_rejected / orphaned.name)

        while not self.kill_event.is_set():
            if self.kill_in_progress or KILL_SWITCH_PATH.exists():
                try:
                    await asyncio.wait_for(self.kill_event.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
                continue

            for filepath in sorted(self.dir_pending.glob("*.json")):
                if self.kill_event.is_set() or self.kill_in_progress or KILL_SWITCH_PATH.exists():
                    break

                # Defensive Queue-Trennung vor dem Verschieben nach 02_processing
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        peek_payload = json.load(f)
                except (FileNotFoundError, PermissionError, OSError, json.JSONDecodeError):
                    continue

                if not self._is_signal_owned_by_this_daemon(peek_payload):
                    continue

                # Atomares Verschieben nach 02_processing
                processing_path = self.dir_processing / filepath.name
                try:
                    filepath.replace(processing_path)
                except (FileNotFoundError, PermissionError, OSError):
                    continue  # Von anderem Prozess gegriffen

                try:
                    with open(processing_path, 'r', encoding='utf-8') as f:
                        signal_payload = json.load(f)

                    action = str(signal_payload.get("action", "ENTRY")).strip().upper()

                    # a) TTL-Schutzschild (Bypass für FLATTEN_POSITION)
                    sig_time_str = signal_payload.get("timestamp")
                    resolved_entry_exec_mode = None
                    if sig_time_str and action != "FLATTEN_POSITION":
                        sig_time = datetime.fromisoformat(sig_time_str.replace('Z', '+00:00'))
                        age = (datetime.now(timezone.utc) - sig_time).total_seconds()
                        max_ttl_sec = 180.0
                        if action == "ENTRY":
                            pre_acc_type = str(signal_payload.get("account_type", "apex")).strip().lower() or "apex"
                            resolved_entry_exec_mode = self._resolve_entry_execution_mode(signal_payload, pre_acc_type)
                            if resolved_entry_exec_mode == "SEMI_AUTO":
                                max_ttl_sec = 900.0
                        if age > max_ttl_sec:
                            signal_payload["rejection_reason"] = "EXPIRED_TTL"
                            logging.warning(f"Signal {filepath.name} abgewiesen: TTL überschritten ({age:.1f}s > {max_ttl_sec:.0f}s)")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            ttl_display_acc = self._resolve_account_display_name(
                                account_type=str(signal_payload.get("account_type", "")),
                                account_id=str(signal_payload.get("account_id") or signal_payload.get("account") or ""),
                                account_name=str(signal_payload.get("account_name") or "")
                            )
                            ttl_exec_mode = self._resolve_account_exec_mode(
                                account_type=str(signal_payload.get("account_type", "")),
                                account_id=str(signal_payload.get("account_id") or signal_payload.get("account") or ""),
                                account_name=str(signal_payload.get("account_name") or "")
                            )
                            await self.reporter.report_signal_rejected(
                                ttl_display_acc,
                                signal_payload.get("symbol", "UNKNOWN"),
                                "EXPIRED_TTL",
                                f"Alter: {age:.1f}s",
                                exec_mode=ttl_exec_mode,
                            )
                            continue

                    if action == "PARTIAL_CLOSE":
                        raw_qty = _parse_float_safe(signal_payload.get("qty"), fallback=0.0)
                        if raw_qty <= 0.0:
                            signal_payload["rejection_reason"] = "INVALID_PARTIAL_QTY"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        username = str(signal_payload.get("username") or "").strip() or EXECUTOR_USER
                        req_trade_id = str(signal_payload.get("trade_id", "")).strip()
                        target_symbol = (signal_payload.get("instrument") or signal_payload.get("symbol") or "").strip().upper()
                        clean_target_sym = target_symbol.split()[0].replace("=X", "")
                        target_account = signal_payload.get("account") or signal_payload.get("account_id") or ""

                        journal_path = self._get_user_dir(username) / "trade_journal.csv"
                        if not journal_path.exists():
                            signal_payload["rejection_reason"] = "JOURNAL_NOT_FOUND"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        with open(journal_path, 'r', encoding='utf-8') as f:
                            reader = csv.reader(f)
                            raw_rows = list(reader)

                        if not raw_rows:
                            signal_payload["rejection_reason"] = "EMPTY_JOURNAL"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        header = raw_rows[0]
                        rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]

                        matched_row = None
                        if req_trade_id:
                            for r in reversed(rows):
                                if str(r.get("id", "")).strip() == req_trade_id and str(r.get("status", "")).strip().upper() == "OPEN":
                                    matched_row = r
                                    break

                        if not matched_row and clean_target_sym:
                            norm_target_dwx = _normalize_darwinex_symbol(target_symbol)
                            for r in reversed(rows):
                                if str(r.get("status", "")).strip().upper() == "OPEN":
                                    row_sym = str(r.get("symbol", "")).strip().upper().split()[0].replace("=X", "")
                                    row_dwx_sym = _normalize_darwinex_symbol(r.get("symbol", ""))
                                    if row_sym == clean_target_sym or (norm_target_dwx and row_dwx_sym == norm_target_dwx):
                                        matched_row = r
                                        break

                        if not matched_row:
                            signal_payload["rejection_reason"] = "TRADE_NOT_FOUND_IN_JOURNAL"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        if not target_account:
                            target_account = matched_row.get("account_name", "")

                        direction = str(signal_payload.get("direction") or matched_row.get("direction") or "LONG").strip().upper()
                        is_long = (direction == "LONG")
                        cur_price = _parse_float_safe(signal_payload.get("current_price"), fallback=0.0)

                        raw_type = str(signal_payload.get("account_type", "")).strip().lower()
                        if raw_type in self.active_adapters:
                            target_account_type = raw_type
                        else:
                            row_sym = str(matched_row.get("symbol", "")).upper()
                            row_acc = str(matched_row.get("account_name", "")).upper()
                            acc_hint = f"{target_account} {row_acc}".upper()
                            if "DARWINEX" in acc_hint or EXECUTOR_USER == "admin_darwinex":
                                target_account_type = "darwinex"
                            elif "=X" in row_sym or "FTMO" in row_acc:
                                target_account_type = "ftmo"
                            else:
                                target_account_type = "apex"
                        if target_account_type == "apex" and not raw_qty.is_integer():
                            signal_payload["rejection_reason"] = "FRACTIONAL_CONTRACTS_NOT_ALLOWED"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        adapter = self.active_adapters.get(target_account_type)
                        if not adapter:
                            signal_payload["rejection_reason"] = f"NO_ADAPTER_FOR_{target_account_type.upper()}"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        trade_id = str(matched_row.get("id", "")).strip()
                        pc_res = await adapter.partial_close(
                            account_id=target_account,
                            symbol=target_symbol or matched_row.get("symbol", ""),
                            qty=raw_qty,
                            is_long=is_long,
                            current_price=cur_price,
                            order_id=trade_id
                        )

                        if pc_res.get("status") in ("FILLED", "SUBMITTED"):
                            signal_payload["status"] = "PARTIAL_CLOSED"
                            signal_payload["broker_res"] = pc_res
                            self._archive_signal(signal_payload, processing_path, self.dir_executed)
                            continue
                        else:
                            signal_payload["rejection_reason"] = pc_res.get("reason", "BROKER_PARTIAL_CLOSE_REJECTED")
                            signal_payload["broker_res"] = pc_res
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                    elif action == "SCALE_OUT_AND_PROTECT":
                        req_trade_id = str(signal_payload.get("trade_id", "")).strip()
                        target_symbol = (signal_payload.get("instrument") or signal_payload.get("symbol") or "").strip().upper()
                        clean_target_sym = target_symbol.split()[0].replace("=X", "")
                        raw_close_qty = _parse_float_safe(signal_payload.get("close_qty"), fallback=0.0)
                        raw_runner_qty = _parse_float_safe(signal_payload.get("runner_qty"), fallback=0.0)
                        raw_exit_price = _parse_float_safe(signal_payload.get("exit_price"), fallback=0.0)
                        raw_new_sl = _parse_float_safe(signal_payload.get("new_sl"), fallback=0.0)
                        username = str(signal_payload.get("username") or "").strip() or EXECUTOR_USER

                        if not req_trade_id or raw_close_qty <= 0.0 or raw_runner_qty <= 0.0 or raw_new_sl <= 0.0:
                            signal_payload["rejection_reason"] = "INVALID_PAYLOAD_DATA"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        journal_path = self._get_user_dir(username) / "trade_journal.csv"
                        if not journal_path.exists():
                            signal_payload["rejection_reason"] = "JOURNAL_NOT_FOUND"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        with open(journal_path, 'r', encoding='utf-8') as f:
                            reader = csv.reader(f)
                            raw_rows = list(reader)
                        if not raw_rows:
                            signal_payload["rejection_reason"] = "EMPTY_JOURNAL"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        header = raw_rows[0]
                        rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                        
                        needs_header_migration = False
                        if "current_sl" not in header:
                            header.append("current_sl")
                            needs_header_migration = True
                        if "current_risk_eur" not in header:
                            header.append("current_risk_eur")
                            needs_header_migration = True

                        if needs_header_migration:
                            for r in rows:
                                if "current_sl" not in r:
                                    r["current_sl"] = r.get("sl_price", "")
                                if "current_risk_eur" not in r:
                                    r["current_risk_eur"] = r.get("planned_risk_eur", "")

                        matched_row = None
                        for r in reversed(rows):
                            if str(r.get("id", "")).strip() == req_trade_id and str(r.get("status", "")).strip().upper() == "OPEN":
                                matched_row = r
                                break

                        if not matched_row:
                            signal_payload["rejection_reason"] = "TRADE_NOT_FOUND_IN_JOURNAL"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        target_account = matched_row.get("account_name", "")
                        direction = str(matched_row.get("direction", "")).strip().upper()
                        is_long = (direction == "LONG")
                        
                        old_sl_raw = matched_row.get("current_sl")
                        old_sl = _parse_float_safe(old_sl_raw, fallback=0.0)
                        if old_sl <= 0.0:
                            old_sl = _parse_float_safe(matched_row.get("sl_price"), fallback=0.0)

                        orig_qty = _parse_float_safe(matched_row.get("position_size"), fallback=0.0)
                        orig_risk = _parse_float_safe(matched_row.get("planned_risk_eur"), fallback=0.0)
                        orig_fees = _parse_float_safe(matched_row.get("est_fees_eur"), fallback=0.0)
                        orig_invest = _parse_float_safe(matched_row.get("invest_eur"), fallback=0.0)
                        entry_price = _parse_float_safe(matched_row.get("entry_price"), fallback=0.0)
                        pt_val = _parse_float_safe(matched_row.get("point_value"), fallback=1.0)
                        fx = _parse_float_safe(matched_row.get("fx_rate"), fallback=1.0)

                        raw_type = str(signal_payload.get("account_type", "")).strip().lower()
                        if raw_type in self.active_adapters:
                            target_account_type = raw_type
                        else:
                            row_sym = str(matched_row.get("symbol", "")).upper()
                            row_acc = target_account.upper()
                            if "DARWINEX" in row_acc or EXECUTOR_USER == "admin_darwinex":
                                target_account_type = "darwinex"
                            elif "=X" in row_sym or "FTMO" in row_acc:
                                target_account_type = "ftmo"
                            else:
                                target_account_type = "apex"
                        if target_account_type in ("apex", "eod_futures") and (not raw_close_qty.is_integer() or not raw_runner_qty.is_integer()):
                            signal_payload["rejection_reason"] = "FRACTIONAL_CONTRACTS_NOT_ALLOWED"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        adapter = self.active_adapters.get(target_account_type)
                        if not adapter:
                            signal_payload["rejection_reason"] = f"NO_ADAPTER_FOR_{target_account_type.upper()}"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        # Schritt 1: Partial Close
                        pc_res = await adapter.partial_close(
                            account_id=target_account,
                            symbol=target_symbol or matched_row.get("symbol", ""),
                            qty=raw_close_qty,
                            is_long=is_long,
                            current_price=raw_exit_price,
                            order_id=req_trade_id
                        )

                        if pc_res.get("status") not in ("FILLED", "SUBMITTED"):
                            signal_payload["rejection_reason"] = pc_res.get("reason", "BROKER_PARTIAL_CLOSE_REJECTED")
                            signal_payload["broker_res"] = pc_res
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue
                            
                        real_exit_price = float(pc_res.get("price", raw_exit_price))
                        confirmed_sold_qty = float(pc_res.get("qty", raw_close_qty))

                        # MT5 Cache-Lag: Kurzer Delay vor Stop-Modifikation
                        if target_account_type in ("ftmo", "darwinex"):
                            await asyncio.sleep(0.5)
                            
                        # Schritt 2: Kaskadierte Stop-Modifikation
                        double_fault = False
                        executed_new_sl = old_sl
                        active_order_id = req_trade_id if target_account_type not in ("apex", "eod_futures") else str(signal_payload.get("stop_order_id", "")).strip()

                        mod_res = await adapter.modify_stop_loss(
                            account_id=target_account,
                            symbol=target_symbol or matched_row.get("symbol", ""),
                            new_sl=raw_new_sl,
                            order_id=active_order_id,
                            new_qty=raw_runner_qty
                        )

                        raw_mod_ticket = None
                        if mod_res.get("status") in ("MODIFIED", "SUBMITTED"):
                            executed_new_sl = float(mod_res.get("new_sl", raw_new_sl))
                            raw_mod_ticket = mod_res.get("ticket")
                        else:
                            logging.warning(
                                f"Scale-Out: Primärer Stop-Mod fehlgeschlagen "
                                f"(reason={mod_res.get('reason')}, retcode={mod_res.get('retcode')}, detail={mod_res.get('detail')}). "
                                f"Versuche Notfall-Mengenreduktion (Schritt 2b)."
                            )
                            fallback_res = await adapter.modify_stop_loss(
                                account_id=target_account,
                                symbol=target_symbol or matched_row.get("symbol", ""),
                                new_sl=old_sl,
                                order_id=active_order_id,
                                new_qty=raw_runner_qty
                            )
                            if fallback_res.get("status") in ("MODIFIED", "SUBMITTED"):
                                executed_new_sl = float(fallback_res.get("new_sl", old_sl))
                                raw_mod_ticket = fallback_res.get("ticket")
                            else:
                                double_fault = True
                                logging.critical(
                                    f"SCALE-OUT DOUBLE FAULT: Partial Close (FILLED), aber Stop-Reduktion abgelehnt "
                                    f"(Rest: {raw_runner_qty}, reason={fallback_res.get('reason')}, "
                                    f"retcode={fallback_res.get('retcode')}, detail={fallback_res.get('detail')})!"
                                )
                                await self.reporter.report_step_4_alert(f"<b>CRITICAL: SCALE-OUT DOUBLE FAULT</b>\nTrade: <code>{req_trade_id}</code>\nDer Broker hat den Stop-Modify (auch Fallback) abgelehnt. Position ist nun OVERHEDGED / UNGESCHÜTZT!")

                        # Schritt 3: Transaktionaler Journal-Commit
                        import re
                        max_so = 0
                        for r in rows:
                            rid = str(r.get("id", ""))
                            if rid.startswith(f"{req_trade_id}_SO"):
                                match = re.search(r'_SO(\d+)$', rid)
                                if match:
                                    max_so = max(max_so, int(match.group(1)))
                        next_so = max_so + 1

                        split_pct = (confirmed_sold_qty / orig_qty) if orig_qty > 0.0 else 0.5
                        
                        tranche1 = matched_row.copy()
                        tranche1["id"] = f"{req_trade_id}_SO{next_so}"
                        tranche1["status"] = "CLOSED"
                        tranche1["position_size"] = str(confirmed_sold_qty)
                        tranche1["exit_price"] = str(real_exit_price)
                        tranche1["exit_date"] = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")
                        tranche1["exit_reason"] = f"Scale-Out ({int(split_pct*100)}%)"
                        tranche1["planned_risk_eur"] = str(round(orig_risk * split_pct, 2))
                        tranche1["current_risk_eur"] = "0.00"
                        tranche1["est_fees_eur"] = str(round(orig_fees * split_pct, 2))
                        tranche1["invest_eur"] = str(round(orig_invest * split_pct, 2))
                        
                        eff_diff_tranche1 = abs(entry_price - real_exit_price)
                        if "=X" in target_symbol and target_account_type != "darwinex":
                            eff_diff_tranche1 = get_effective_forex_risk_pts(clean_target_sym, eff_diff_tranche1, real_exit_price, fx)
                        pnl_raw = eff_diff_tranche1 * confirmed_sold_qty * pt_val * fx
                        
                        is_profit = False
                        if is_long and real_exit_price > entry_price: is_profit = True
                        if not is_long and real_exit_price < entry_price: is_profit = True
                        
                        tranche1["pnl_eur"] = str(round(pnl_raw, 2)) if is_profit else str(round(-pnl_raw, 2))
                        rows.append(tranche1)

                        new_ticket_str = ""
                        if raw_mod_ticket is not None and not isinstance(raw_mod_ticket, bool):
                            try:
                                parsed_mod_ticket = int(str(raw_mod_ticket).strip())
                                if parsed_mod_ticket > 0:
                                    new_ticket_str = str(parsed_mod_ticket)
                            except (ValueError, TypeError):
                                new_ticket_str = ""

                        if new_ticket_str and new_ticket_str != req_trade_id:
                            existing_ids = {str(r.get("id", "")).strip() for r in rows if r is not matched_row}
                            if new_ticket_str not in existing_ids:
                                matched_row["id"] = new_ticket_str
                                if "notes" not in header:
                                    header.append("notes")
                                    for r in rows:
                                        if "notes" not in r:
                                            r["notes"] = ""
                                orig_tag = f"OrigID:{req_trade_id}"
                                existing_notes = str(matched_row.get("notes", "") or "").strip()
                                if orig_tag not in existing_notes:
                                    matched_row["notes"] = f"{existing_notes} | {orig_tag}" if existing_notes else orig_tag

                        matched_row["status"] = "OPEN"
                        if double_fault:
                            if "notes" not in header:
                                header.append("notes")
                                for r in rows:
                                    if "notes" not in r:
                                        r["notes"] = ""
                            df_warn = "WARNUNG: SCALE_OUT_DOUBLE_FAULT (Stop-Nachzug fehlgeschlagen, Retry aktiv)"
                            existing_notes = str(matched_row.get("notes", "") or "").strip()
                            if df_warn not in existing_notes:
                                matched_row["notes"] = f"{existing_notes} | {df_warn}" if existing_notes else df_warn
                        matched_row["position_size"] = str(raw_runner_qty)
                        matched_row["planned_risk_eur"] = str(round(orig_risk - (orig_risk * split_pct), 2))
                        matched_row["est_fees_eur"] = str(round(orig_fees - (orig_fees * split_pct), 2))
                        matched_row["invest_eur"] = str(round(orig_invest - (orig_invest * split_pct), 2))
                        
                        matched_row["current_sl"] = str(executed_new_sl)
                        
                        eff_diff_runner = abs(entry_price - executed_new_sl)
                        if "=X" in target_symbol and target_account_type != "darwinex":
                            eff_diff_runner = get_effective_forex_risk_pts(clean_target_sym, eff_diff_runner, executed_new_sl, fx)
                            
                        new_raw_risk = eff_diff_runner * raw_runner_qty * pt_val * fx
                        is_risk_free = False
                        if is_long and executed_new_sl >= entry_price and entry_price > 0.0: is_risk_free = True
                        if not is_long and executed_new_sl <= entry_price and entry_price > 0.0: is_risk_free = True
                        
                        runner_risk_val = 0.0 if is_risk_free else round(new_raw_risk, 2)
                        matched_row["current_risk_eur"] = "0.00" if is_risk_free else str(runner_risk_val)

                        tmp_path = journal_path.with_suffix(".tmp")
                        for attempt in range(10):
                            try:
                                with open(tmp_path, 'w', newline='', encoding='utf-8') as f:
                                    writer = csv.DictWriter(f, fieldnames=header)
                                    writer.writeheader()
                                    writer.writerows(rows)
                                tmp_path.replace(journal_path)
                                if str(username).strip() == EXECUTOR_USER:
                                    self._trigger_journal_telemetry_push()
                                break
                            except OSError:
                                if attempt == 9: raise
                                await asyncio.sleep(0.05)

                        raw_so_curr = str(matched_row.get("currency", "")).strip()
                        if raw_so_curr in ("$", "USD"):
                            so_curr_sym = "$"
                        elif raw_so_curr in ("€", "EUR"):
                            so_curr_sym = "€"
                        else:
                            so_curr_sym = "€" if target_account_type in ("ftmo", "darwinex") else "$"

                        so_pnl_val = float(tranche1["pnl_eur"])
                        if so_pnl_val == 0.0:
                            so_pnl_val = 0.0
                        so_pnl_str = f"{so_pnl_val:+.2f} {so_curr_sym}" if so_pnl_val > 0.0 else f"{so_pnl_val:.2f} {so_curr_sym}"
                        display_so_account = self._resolve_account_display_name(
                            account_type=target_account_type,
                            account_id=str(signal_payload.get("account_id") or signal_payload.get("account") or ""),
                            account_name=str(matched_row.get("account_name") or target_account or "")
                        )
                        so_exec_mode = self._resolve_account_exec_mode(
                            account_type=target_account_type,
                            account_id=str(signal_payload.get("account_id") or signal_payload.get("account") or ""),
                            account_name=str(matched_row.get("account_name") or target_account or "")
                        )
                        display_so_symbol = (
                            (_normalize_darwinex_symbol(target_symbol or str(matched_row.get("symbol", ""))) or clean_target_sym or str(matched_row.get("symbol", "")))
                            if target_account_type == "darwinex"
                            else (clean_target_sym or str(matched_row.get("symbol", "")))
                        )
                        try:
                            await self.reporter.report_step_2c_scale_out(
                                account_id=display_so_account,
                                symbol=display_so_symbol,
                                sold_qty=confirmed_sold_qty,
                                exit_price=real_exit_price,
                                pnl_str=so_pnl_str,
                                runner_qty=raw_runner_qty,
                                new_sl=executed_new_sl,
                                runner_risk_eur=runner_risk_val,
                                currency_symbol=so_curr_sym,
                                exec_mode=so_exec_mode
                            )
                        except TypeError as te:
                            if "exec_mode" not in str(te):
                                raise
                            await self.reporter.report_step_2c_scale_out(
                                account_id=display_so_account,
                                symbol=display_so_symbol,
                                sold_qty=confirmed_sold_qty,
                                exit_price=real_exit_price,
                                pnl_str=so_pnl_str,
                                runner_qty=raw_runner_qty,
                                new_sl=executed_new_sl,
                                runner_risk_eur=runner_risk_val,
                                currency_symbol=so_curr_sym
                            )

                        signal_payload["status"] = "SCALE_OUT_EXECUTED"
                        if double_fault:
                            signal_payload["warning"] = "DOUBLE_FAULT_STOP_NOT_REDUCED"
                        self._archive_signal(signal_payload, processing_path, self.dir_executed)
                        continue

                    elif action == "MODIFY_STOP":
                        raw_new_sl = signal_payload.get("new_sl") or signal_payload.get("sl_price") or signal_payload.get("sl")
                        raw_new_qty = _parse_float_safe(signal_payload.get("new_qty"), fallback=0.0)
                        try:
                            new_sl = float(raw_new_sl)
                            if new_sl <= 0.0:
                                raise ValueError("SL <= 0")
                        except (ValueError, TypeError):
                            signal_payload["rejection_reason"] = "INVALID_NEW_SL"
                            logging.warning(f"MODIFY_STOP Signal {filepath.name} abgewiesen: Ungültiger neuer Stop ({raw_new_sl}).")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        username = str(signal_payload.get("username") or "").strip() or EXECUTOR_USER
                        req_trade_id = str(signal_payload.get("trade_id", "")).strip()
                        target_symbol = (signal_payload.get("instrument") or signal_payload.get("symbol") or "").strip().upper()
                        clean_target_sym = target_symbol.split()[0].replace("=X", "")
                        target_account = signal_payload.get("account") or signal_payload.get("account_id") or ""
                        target_account_type = signal_payload.get("account_type", "apex")

                        journal_path = self._get_user_dir(username) / "trade_journal.csv"
                        if not journal_path.exists():
                            signal_payload["rejection_reason"] = "JOURNAL_NOT_FOUND"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        with open(journal_path, 'r', encoding='utf-8') as f:
                            reader = csv.reader(f)
                            raw_rows = list(reader)

                        if not raw_rows:
                            signal_payload["rejection_reason"] = "EMPTY_JOURNAL"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        header = raw_rows[0]
                        rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]

                        needs_header_migration = False
                        if "current_sl" not in header:
                            header.append("current_sl")
                            needs_header_migration = True
                        if "current_risk_eur" not in header:
                            header.append("current_risk_eur")
                            needs_header_migration = True

                        if needs_header_migration:
                            for r in rows:
                                if "current_sl" not in r:
                                    r["current_sl"] = r.get("sl_price", "")
                                if "current_risk_eur" not in r:
                                    r["current_risk_eur"] = r.get("planned_risk_eur", "")

                        matched_row = None
                        if req_trade_id:
                            for r in reversed(rows):
                                if str(r.get("id", "")).strip() == req_trade_id and str(r.get("status", "")).strip().upper() == "OPEN":
                                    matched_row = r
                                    break

                        if not matched_row:
                            norm_target_dwx = _normalize_darwinex_symbol(target_symbol)
                            for r in reversed(rows):
                                if str(r.get("status", "")).strip().upper() == "OPEN":
                                    row_sym = str(r.get("symbol", "")).strip().upper().split()[0].replace("=X", "")
                                    row_dwx_sym = _normalize_darwinex_symbol(r.get("symbol", ""))
                                    if row_sym == clean_target_sym or (norm_target_dwx and row_dwx_sym == norm_target_dwx):
                                        row_acc = str(r.get("account_name", "")).strip()
                                        if target_account:
                                            if target_account in row_acc or row_acc in target_account or row_acc in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
                                                matched_row = r
                                                break
                                        else:
                                            matched_row = r
                                            break

                        if not matched_row:
                            signal_payload["rejection_reason"] = "TRADE_NOT_FOUND_IN_JOURNAL"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        if not target_account:
                            target_account = matched_row.get("account_name", "")

                        direction = str(matched_row.get("direction", "")).strip().upper()
                        c_sl_raw = matched_row.get("current_sl")
                        c_sl = _parse_float_safe(c_sl_raw, fallback=0.0)
                        if c_sl <= 0.0:
                            c_sl = _parse_float_safe(matched_row.get("sl_price"), fallback=0.0)
                        current_sl = c_sl

                        monotony_ok = False
                        if direction == "LONG":
                            if current_sl <= 0.0 or new_sl >= current_sl or raw_new_qty > 0.0:
                                monotony_ok = True
                        elif direction == "SHORT":
                            if current_sl <= 0.0 or new_sl <= current_sl or raw_new_qty > 0.0:
                                monotony_ok = True

                        if not monotony_ok:
                            signal_payload["rejection_reason"] = "MONOTONY_VIOLATION"
                            signal_payload["detail"] = f"Dir: {direction}, Current: {current_sl}, New: {new_sl}"
                            logging.warning(f"MODIFY_STOP abgewiesen: Monotonie verletzt ({signal_payload['detail']}).")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue
                        raw_type = str(signal_payload.get("account_type", "")).strip().lower()
                        if raw_type in self.active_adapters:
                            target_account_type = raw_type
                        else:
                            row_sym = str(matched_row.get("symbol", "")).upper()
                            row_acc = str(matched_row.get("account_name", "")).upper()
                            acc_hint = f"{target_account} {row_acc}".upper()
                            if "DARWINEX" in acc_hint or EXECUTOR_USER == "admin_darwinex":
                                target_account_type = "darwinex"
                            elif "=X" in row_sym or "FTMO" in row_acc:
                                target_account_type = "ftmo"
                            else:
                                target_account_type = "apex"

                        adapter = self.active_adapters.get(target_account_type)

                        if not adapter:
                            signal_payload["rejection_reason"] = f"NO_ADAPTER_FOR_{target_account_type.upper()}"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        trade_id = str(matched_row.get("id", "")).strip()
                        oco_id = str(signal_payload.get("oco_id", "")).strip()
                        if target_account_type in ("apex", "eod_futures"):
                            stop_order_id = str(signal_payload.get("stop_order_id", "")).strip()
                            active_order_id = stop_order_id if stop_order_id else ""
                        else:
                            active_order_id = trade_id

                        mod_res = await adapter.modify_stop_loss(
                            account_id=target_account,
                            symbol=target_symbol or matched_row.get("symbol", ""),
                            new_sl=new_sl,
                            order_id=active_order_id,
                            oco_id=oco_id,
                            new_qty=raw_new_qty
                        )

                        if mod_res.get("status") == "MODIFIED":
                            executed_new_sl = float(mod_res.get("new_sl", new_sl))
                            entry_price = _parse_float_safe(matched_row.get("entry_price"), fallback=0.0)
                            pos_size = _parse_float_safe(matched_row.get("position_size"), fallback=1.0)
                            pt_val = _parse_float_safe(matched_row.get("point_value"), fallback=1.0)
                            fx = _parse_float_safe(matched_row.get("fx_rate"), fallback=1.0)

                            if "=X" in target_symbol and target_account_type != "darwinex":
                                eff_diff = get_effective_forex_risk_pts(clean_target_sym, abs(entry_price - executed_new_sl), executed_new_sl, fx)
                            else:
                                eff_diff = abs(entry_price - executed_new_sl)
                                
                            raw_risk = eff_diff * pos_size * pt_val * fx
                            is_risk_free = False
                            
                            if direction == "LONG" and executed_new_sl >= entry_price and entry_price > 0.0:
                                is_risk_free = True
                            elif direction == "SHORT" and executed_new_sl <= entry_price and entry_price > 0.0:
                                is_risk_free = True
                                
                            updated_risk_eur = 0.0 if is_risk_free else round(raw_risk, 2)

                            matched_row["current_sl"] = str(executed_new_sl)
                            matched_row["current_risk_eur"] = str(updated_risk_eur)

                            tmp_path = journal_path.with_suffix(".tmp")
                            with open(tmp_path, 'w', newline='', encoding='utf-8') as f:
                                writer = csv.DictWriter(f, fieldnames=header)
                                writer.writeheader()
                                writer.writerows(rows)
                            tmp_path.replace(journal_path)
                            if str(username).strip() == EXECUTOR_USER:
                                self._trigger_journal_telemetry_push()

                            raw_mod_curr = str(matched_row.get("currency", "")).strip()
                            if raw_mod_curr in ("$", "USD"):
                                mod_curr_sym = "$"
                            elif raw_mod_curr in ("€", "EUR"):
                                mod_curr_sym = "€"
                            else:
                                mod_curr_sym = "€" if target_account_type in ("ftmo", "darwinex") else "$"

                            display_mod_account = self._resolve_account_display_name(
                                account_type=target_account_type,
                                account_id=str(signal_payload.get("account_id") or signal_payload.get("account") or ""),
                                account_name=str(matched_row.get("account_name") or target_account or "")
                            )
                            mod_exec_mode = self._resolve_account_exec_mode(
                                account_type=target_account_type,
                                account_id=str(signal_payload.get("account_id") or signal_payload.get("account") or ""),
                                account_name=str(matched_row.get("account_name") or target_account or "")
                            )
                            mod_pos_scope = self._format_position_scope(matched_row, rows)

                            display_mod_symbol = (
                                (_normalize_darwinex_symbol(target_symbol) or clean_target_sym)
                                if target_account_type == "darwinex"
                                else clean_target_sym
                            )
                            mod_current_price = _parse_float_safe(signal_payload.get("current_price"), fallback=0.0)
                            mod_current_r = None
                            raw_mod_r = signal_payload.get("current_r")
                            if raw_mod_r is not None and not isinstance(raw_mod_r, bool) and str(raw_mod_r).strip() != "":
                                try:
                                    cand_mod_r = float(str(raw_mod_r).strip())
                                    if cand_mod_r == cand_mod_r and cand_mod_r not in (float("inf"), float("-inf")):
                                        mod_current_r = cand_mod_r
                                except (ValueError, TypeError):
                                    mod_current_r = None

                            resolved_mod_sym = ""
                            if mod_current_price <= 0.0:
                                if target_account_type in ("ftmo", "darwinex") and self.ftmo.connected and MT5_AVAILABLE:
                                    try:
                                        async with self.ftmo._mt5_lock:
                                            resolved_mod_sym = await self.ftmo._resolve_broker_symbol(target_symbol or matched_row.get("symbol", ""))
                                            mod_tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_mod_sym)
                                        if mod_tick is not None:
                                            live_mod_px = (
                                                float(getattr(mod_tick, "bid", 0.0) or 0.0)
                                                if direction == "LONG"
                                                else float(getattr(mod_tick, "ask", 0.0) or 0.0)
                                            )
                                            if live_mod_px <= 0.0:
                                                live_mod_px = float(getattr(mod_tick, "last", 0.0) or 0.0)
                                            if live_mod_px > 0.0:
                                                mod_current_price = live_mod_px
                                    except Exception as mod_tick_err:
                                        logging.warning(f"MODIFY_STOP Live-Kurs Abruf (MT5) für {target_symbol} fehlgeschlagen: {mod_tick_err}")
                                elif target_account_type in ("apex", "eod_futures") and NT8_ENABLED and self.nt8.connected:
                                    try:
                                        mod_quote = await self.nt8.get_quote(target_symbol or matched_row.get("symbol", ""), target_account)
                                        if isinstance(mod_quote, dict):
                                            live_mod_px = (
                                                _parse_float_safe(mod_quote.get("bid"), fallback=0.0)
                                                if direction == "LONG"
                                                else _parse_float_safe(mod_quote.get("ask"), fallback=0.0)
                                            )
                                            if live_mod_px <= 0.0:
                                                live_mod_px = _parse_float_safe(mod_quote.get("last"), fallback=0.0)
                                            if live_mod_px > 0.0:
                                                mod_current_price = live_mod_px
                                    except Exception as mod_quote_err:
                                        logging.warning(f"MODIFY_STOP Live-Kurs Abruf (NT8) für {target_symbol} fehlgeschlagen: {mod_quote_err}")

                            mod_unrealized_pnl: float | None = None
                            if target_account_type in ("ftmo", "darwinex") and self.ftmo.connected and MT5_AVAILABLE and hasattr(mt5, "positions_get"):
                                try:
                                    async with self.ftmo._mt5_lock:
                                        if not resolved_mod_sym:
                                            resolved_mod_sym = await self.ftmo._resolve_broker_symbol(target_symbol or matched_row.get("symbol", ""))
                                        mod_positions = await asyncio.to_thread(mt5.positions_get, symbol=resolved_mod_sym)
                                        if not mod_positions:
                                            mod_positions = await asyncio.to_thread(mt5.positions_get)
                                    if mod_positions:
                                        matched_pos = None
                                        if trade_id:
                                            for pos in mod_positions:
                                                pos_tkt = str(getattr(pos, "ticket", "") or "").strip()
                                                pos_ident = str(getattr(pos, "identifier", "") or "").strip()
                                                if pos_tkt == trade_id or pos_ident == trade_id:
                                                    matched_pos = pos
                                                    break
                                        if matched_pos is None and resolved_mod_sym:
                                            norm_mod_sym = _normalize_darwinex_symbol(resolved_mod_sym) or resolved_mod_sym.upper()
                                            for pos in mod_positions:
                                                pos_sym_raw = str(getattr(pos, "symbol", "") or "").strip()
                                                if pos_sym_raw == resolved_mod_sym or (norm_mod_sym and _normalize_darwinex_symbol(pos_sym_raw) == norm_mod_sym):
                                                    matched_pos = pos
                                                    break
                                        if matched_pos is not None:
                                            raw_pos_profit = getattr(matched_pos, "profit", None)
                                            if raw_pos_profit is not None and not isinstance(raw_pos_profit, bool):
                                                pos_profit = float(raw_pos_profit)
                                                pos_swap = float(getattr(matched_pos, "swap", 0.0) or 0.0)
                                                pos_comm = float(getattr(matched_pos, "commission", 0.0) or 0.0)
                                                eff_comm = (
                                                    -_parse_float_safe(matched_row.get("est_fees_eur"), fallback=0.0)
                                                    if pos_comm == 0.0
                                                    else pos_comm
                                                )
                                                mod_unrealized_pnl = round(pos_profit + pos_swap + eff_comm, 2)
                                                if mod_unrealized_pnl == 0.0:
                                                    mod_unrealized_pnl = 0.0
                                            if mod_current_price <= 0.0:
                                                pos_px_curr = float(getattr(matched_pos, "price_current", 0.0) or 0.0)
                                                if pos_px_curr > 0.0:
                                                    mod_current_price = pos_px_curr
                                except Exception as mod_pnl_err:
                                    logging.warning(f"MODIFY_STOP Netto-Buchgewinn Abruf (MT5) für {target_symbol} fehlgeschlagen: {mod_pnl_err}")

                            if mod_current_r is None and mod_current_price > 0.0 and entry_price > 0.0:
                                init_sl_for_r = _parse_float_safe(matched_row.get("sl_price"), fallback=0.0)
                                if init_sl_for_r > 0.0:
                                    risk_unit_for_r = abs(entry_price - init_sl_for_r)
                                    if risk_unit_for_r > 0.0:
                                        if direction == "LONG":
                                            mod_current_r = round((mod_current_price - entry_price) / risk_unit_for_r, 2)
                                        elif direction == "SHORT":
                                            mod_current_r = round((entry_price - mod_current_price) / risk_unit_for_r, 2)

                            if mod_unrealized_pnl is None and mod_current_price > 0.0 and entry_price > 0.0 and pos_size > 0.0:
                                raw_pnl_diff = abs(mod_current_price - entry_price)
                                if "=X" in target_symbol and target_account_type != "darwinex":
                                    eff_pnl_diff = get_effective_forex_risk_pts(clean_target_sym, raw_pnl_diff, mod_current_price, fx)
                                else:
                                    eff_pnl_diff = raw_pnl_diff
                                gross_pnl_val = eff_pnl_diff * pos_size * pt_val * fx
                                is_pnl_profit = (
                                    (direction == "LONG" and mod_current_price > entry_price)
                                    or (direction == "SHORT" and mod_current_price < entry_price)
                                )
                                signed_gross_pnl = gross_pnl_val if is_pnl_profit else -gross_pnl_val
                                tranche_fees = _parse_float_safe(matched_row.get("est_fees_eur"), fallback=0.0)
                                mod_unrealized_pnl = round(signed_gross_pnl - tranche_fees, 2)
                                if mod_unrealized_pnl == 0.0:
                                    mod_unrealized_pnl = 0.0

                            try:
                                await self.reporter.report_step_2b_trailing(
                                    account_id=display_mod_account,
                                    symbol=display_mod_symbol,
                                    old_sl=current_sl,
                                    new_sl=executed_new_sl,
                                    current_risk_eur=updated_risk_eur,
                                    currency_symbol=mod_curr_sym,
                                    position_scope=mod_pos_scope,
                                    current_price=mod_current_price,
                                    current_r=mod_current_r,
                                    symbol_hint=target_symbol or display_mod_symbol,
                                    exec_mode=mod_exec_mode,
                                    unrealized_pnl=mod_unrealized_pnl
                                )
                            except TypeError as te:
                                if not any(k in str(te) for k in ("current_price", "current_r", "symbol_hint", "exec_mode", "unrealized_pnl")):
                                    raise
                                await self.reporter.report_step_2b_trailing(
                                    account_id=display_mod_account,
                                    symbol=display_mod_symbol,
                                    old_sl=current_sl,
                                    new_sl=executed_new_sl,
                                    current_risk_eur=updated_risk_eur,
                                    currency_symbol=mod_curr_sym,
                                    position_scope=mod_pos_scope
                                )

                            signal_payload["status"] = "MODIFIED"
                            signal_payload["executed_sl"] = executed_new_sl
                            signal_payload["current_risk_eur"] = updated_risk_eur
                            self._archive_signal(signal_payload, processing_path, self.dir_executed)
                            continue
                        else:
                            signal_payload["rejection_reason"] = mod_res.get("reason", "BROKER_MODIFY_REJECTED")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                    elif action == "FLATTEN_POSITION":
                        username = str(signal_payload.get("username") or "").strip() or EXECUTOR_USER
                        target_symbol = (signal_payload.get("instrument") or signal_payload.get("symbol") or "").strip().upper()
                        clean_target_sym = target_symbol.split()[0].replace("=X", "")
                        target_account = signal_payload.get("account") or signal_payload.get("account_id") or ""
                        req_trade_id = str(signal_payload.get("trade_id", "")).strip()
                        exit_reason = signal_payload.get("exit_reason", "HARD_FLATTEN")

                        raw_type = str(signal_payload.get("account_type", "")).strip().lower()
                        if raw_type in self.active_adapters:
                            target_account_type = raw_type
                        else:
                            acc_hint = f"{target_account} {signal_payload.get('account_name', '')}".upper()
                            if "DARWINEX" in acc_hint or EXECUTOR_USER == "admin_darwinex":
                                target_account_type = "darwinex"
                            elif "=X" in target_symbol or "FTMO" in acc_hint:
                                target_account_type = "ftmo"
                            else:
                                target_account_type = "apex"

                        adapter = self.active_adapters.get(target_account_type)
                        if not adapter:
                            signal_payload["rejection_reason"] = f"NO_ADAPTER_FOR_{target_account_type.upper()}"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            rej_flat_acc = self._resolve_account_display_name(
                                account_type=target_account_type,
                                account_id=str(target_account or ""),
                                account_name=str(signal_payload.get("account_name") or "")
                            )
                            rej_flat_exec_mode = self._resolve_account_exec_mode(
                                account_type=target_account_type,
                                account_id=str(target_account or ""),
                                account_name=str(signal_payload.get("account_name") or "")
                            )
                            await self.reporter.report_signal_rejected(
                                rej_flat_acc,
                                target_symbol,
                                signal_payload["rejection_reason"],
                                exec_mode=rej_flat_exec_mode,
                            )
                            continue

                        flat_res = await adapter.flatten_position(target_account, target_symbol, order_id=req_trade_id)
                        
                        if flat_res.get("status") in ("FILLED", "ALREADY_FLAT"):
                            flat_curr_sym = "€" if target_account_type in ("ftmo", "darwinex") else "$"
                            if flat_res.get("has_net_pnl") and flat_res.get("net_pnl") is not None:
                                init_net_pnl = round(float(flat_res["net_pnl"]), 2)
                                if init_net_pnl == 0.0:
                                    init_net_pnl = 0.0
                                realized_pnl = f"{init_net_pnl:.2f} {flat_curr_sym}"
                            else:
                                realized_pnl = f"0.00 {flat_curr_sym}"
                            exec_price = float(flat_res.get("price", 0.0) or 0.0)
                            flatten_pos_scope = ""
                            matched_flat_account_name = str(signal_payload.get("account_name") or "")
                            journal_path = self._get_user_dir(username) / "trade_journal.csv"
                            with JournalLock(journal_path):
                                if journal_path.exists():
                                    with open(journal_path, 'r', encoding='utf-8-sig') as f:
                                        reader = csv.reader(f)
                                        raw_rows = list(reader)
                                    
                                    if raw_rows:
                                        header = raw_rows[0]
                                        rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                                        
                                        matched_row = None
                                        norm_flat_dwx = _normalize_darwinex_symbol(target_symbol)
                                        for r in reversed(rows):
                                            if str(r.get("status", "")).strip().upper() == "OPEN":
                                                if req_trade_id and str(r.get("id", "")) == req_trade_id:
                                                    matched_row = r
                                                    break
                                                else:
                                                    r_sym_clean = str(r.get("symbol", "")).strip().upper().split()[0].replace("=X", "")
                                                    r_sym_dwx = _normalize_darwinex_symbol(r.get("symbol", ""))
                                                    if (clean_target_sym and r_sym_clean == clean_target_sym) or (norm_flat_dwx and r_sym_dwx == norm_flat_dwx):
                                                        if not target_account or target_account in str(r.get("account_name", "")):
                                                            matched_row = r
                                                            break
                                        
                                        if matched_row:
                                            matched_flat_account_name = str(matched_row.get("account_name") or matched_flat_account_name)
                                            flatten_pos_scope = self._format_position_scope(matched_row, rows)
                                            if exec_price <= 0.0:
                                                exec_price = float(signal_payload.get("current_price") or matched_row.get("entry_price", 0.0))
                                            
                                            matched_row["status"] = "CLOSED"
                                            matched_row["exit_date"] = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")
                                            matched_row["exit_reason"] = exit_reason
                                            matched_row["exit_price"] = str(exec_price)
                                            matched_row["current_risk_eur"] = "0.00"
                                            
                                            raw_flat_curr = str(matched_row.get("currency", "")).strip()
                                            if raw_flat_curr in ("$", "USD"):
                                                flat_curr_sym = "$"
                                            elif raw_flat_curr in ("€", "EUR"):
                                                flat_curr_sym = "€"
                                            if flat_res.get("has_net_pnl") and flat_res.get("net_pnl") is not None:
                                                net_pnl_val = round(float(flat_res["net_pnl"]), 2)
                                                if net_pnl_val == 0.0:
                                                    net_pnl_val = 0.0
                                                matched_row["pnl_eur"] = str(net_pnl_val)
                                                realized_pnl = f"{net_pnl_val:.2f} {flat_curr_sym}"
                                            else:
                                                entry_price = _parse_float_safe(matched_row.get("entry_price"), fallback=0.0)
                                                pos_size = _parse_float_safe(matched_row.get("position_size"), fallback=1.0)
                                                pt_val = _parse_float_safe(matched_row.get("point_value"), fallback=1.0)
                                                fx = _parse_float_safe(matched_row.get("fx_rate"), fallback=1.0)
                                                is_long = str(matched_row.get("direction", "")).strip().upper() == "LONG"

                                                if "=X" in target_symbol and clean_target_sym.endswith("USD") and fx == 1.0 and MT5_AVAILABLE:
                                                    try:
                                                        async with self.ftmo._mt5_lock:
                                                            eurusd_sym = await self.ftmo._resolve_broker_symbol("EURUSD")
                                                            eurusd_tick = await asyncio.to_thread(mt5.symbol_info_tick, eurusd_sym)
                                                            if eurusd_tick is None:
                                                                eurusd_tick = await asyncio.to_thread(mt5.symbol_info_tick, "EURUSD")
                                                            if eurusd_tick is None:
                                                                eurusd_tick = await asyncio.to_thread(mt5.symbol_info_tick, "EURUSD=X")
                                                        if eurusd_tick is not None:
                                                            eurusd_px = float(getattr(eurusd_tick, "bid", 0.0) or 0.0)
                                                            if eurusd_px <= 0.0:
                                                                eurusd_px = float(getattr(eurusd_tick, "last", 0.0) or 0.0)
                                                            if eurusd_px > 0.0:
                                                                fx = 1.0 / eurusd_px
                                                    except Exception as fx_err:
                                                        logging.warning(f"FLATTEN_POSITION Fallback: Konnte EURUSD-Kurs nicht auslesen: {fx_err}")

                                                eff_diff = abs(entry_price - exec_price)
                                                if "=X" in target_symbol and target_account_type != "darwinex":
                                                    eff_diff = get_effective_forex_risk_pts(clean_target_sym, eff_diff, exec_price, fx)

                                                pnl_raw = eff_diff * pos_size * pt_val * fx
                                                is_profit = (is_long and exec_price > entry_price) or (not is_long and exec_price < entry_price)
                                                matched_row["pnl_eur"] = str(round(pnl_raw, 2)) if is_profit else str(round(-pnl_raw, 2))
                                                realized_pnl = f"{matched_row['pnl_eur']} {flat_curr_sym}"
                                            
                                            tmp_path = journal_path.with_suffix(".tmp")
                                            with open(tmp_path, 'w', newline='', encoding='utf-8') as f:
                                                writer = csv.DictWriter(f, fieldnames=header)
                                                writer.writeheader()
                                                writer.writerows(rows)
                                            tmp_path.replace(journal_path)
                                            if str(username).strip() == EXECUTOR_USER:
                                                self._trigger_journal_telemetry_push()

                            display_flat_account = self._resolve_account_display_name(
                                account_type=target_account_type,
                                account_id=str(target_account or ""),
                                account_name=matched_flat_account_name
                            )
                            flat_exec_mode = self._resolve_account_exec_mode(
                                account_type=target_account_type,
                                account_id=str(target_account or ""),
                                account_name=matched_flat_account_name
                            )
                            display_flat_symbol = (
                                (_normalize_darwinex_symbol(target_symbol) or target_symbol)
                                if target_account_type == "darwinex"
                                else target_symbol
                            )
                            try:
                                await self.reporter.report_step_flatten(
                                    display_flat_account,
                                    display_flat_symbol,
                                    exec_price,
                                    exit_reason,
                                    realized_pnl,
                                    position_scope=flatten_pos_scope,
                                    exec_mode=flat_exec_mode
                                )
                            except TypeError as te:
                                if not any(k in str(te) for k in ("position_scope", "exec_mode")):
                                    raise
                                await self.reporter.report_step_flatten(
                                    display_flat_account,
                                    display_flat_symbol,
                                    exec_price,
                                    exit_reason,
                                    realized_pnl
                                )
                            signal_payload["status"] = flat_res.get("status")
                            signal_payload["broker_res"] = flat_res
                            self._archive_signal(signal_payload, processing_path, self.dir_executed)
                        else:
                            signal_payload["rejection_reason"] = flat_res.get("reason", "BROKER_FLATTEN_REJECTED")
                            signal_payload["broker_res"] = flat_res
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            rej_flat_acc = self._resolve_account_display_name(
                                account_type=target_account_type,
                                account_id=str(target_account or ""),
                                account_name=str(signal_payload.get("account_name") or "")
                            )
                            rej_flat_exec_mode = self._resolve_account_exec_mode(
                                account_type=target_account_type,
                                account_id=str(target_account or ""),
                                account_name=str(signal_payload.get("account_name") or "")
                            )
                            await self.reporter.report_signal_rejected(
                                rej_flat_acc,
                                target_symbol,
                                signal_payload["rejection_reason"],
                                exec_mode=rej_flat_exec_mode,
                            )
                        continue

                    else:
                        # Defensive Schlüssel-Abfrage (Key Fallbacks)
                        safe_symbol = signal_payload.get('instrument') or signal_payload.get('symbol') or ""
                        safe_account = signal_payload.get('account') or signal_payload.get('account_id') or ""
                        safe_direction = signal_payload.get('direction', 'LONG')
                        safe_qty = signal_payload.get('qty') or signal_payload.get('shares_contracts', 1)
                        safe_sl = signal_payload.get('sl_price') if signal_payload.get('sl_price') is not None else signal_payload.get('sl', 0.0)
                        safe_tp = signal_payload.get('tp_price') if signal_payload.get('tp_price') is not None else signal_payload.get('tp', 0.0)

                        if not safe_symbol or not safe_account:
                            signal_payload["rejection_reason"] = "INVALID_PAYLOAD"
                            logging.warning(f"Signal {filepath.name} abgewiesen: Instrument oder Account leer.")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        # b) & c) RESONO Risikofilter & Broker Routing
                        raw_acc_type = str(signal_payload.get("account_type", "apex")).strip().lower()
                        if not raw_acc_type:
                            raw_acc_type = "apex"

                        entry_val = float(signal_payload.get("entry") or signal_payload.get("current_price") or signal_payload.get("price") or 0.0)
                        signal_payload["entry"] = entry_val

                        exec_mode = (
                            resolved_entry_exec_mode
                            if resolved_entry_exec_mode is not None
                            else self._resolve_entry_execution_mode(signal_payload, raw_acc_type)
                        )

                        if exec_mode in ("CO_PILOT", "EXPERIMENT"):
                            signal_payload["rejection_reason"] = f"MODE_{exec_mode}_NOT_EXECUTABLE"
                            logging.info(f"Signal {filepath.name} abgewiesen: Modus {exec_mode} ist nicht ausführbar.")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        if exec_mode == "SEMI_AUTO":
                            approval_id = uuid.uuid4().hex[:12]
                            try:
                                if sig_time_str:
                                    parsed_sig_dt = datetime.fromisoformat(str(sig_time_str).replace('Z', '+00:00'))
                                    if parsed_sig_dt.tzinfo is None:
                                        parsed_sig_dt = parsed_sig_dt.replace(tzinfo=timezone.utc)
                                    expires_at_ts = parsed_sig_dt.timestamp() + 900.0
                                else:
                                    expires_at_ts = datetime.now(timezone.utc).timestamp() + 900.0
                            except Exception:
                                expires_at_ts = datetime.now(timezone.utc).timestamp() + 900.0

                            signal_payload["execution_mode"] = "SEMI_AUTO"
                            signal_payload["approval_id"] = approval_id
                            signal_payload["expires_at"] = expires_at_ts
                            signal_payload["status"] = "AWAITING_APPROVAL"

                            if raw_acc_type in ("eod_futures", "apex") and entry_val > 0.0:
                                live_entry_t0, _, has_quote_t0 = await self._fetch_nt8_live_quote_levels(
                                    safe_symbol, safe_account, safe_direction
                                )
                                if has_quote_t0 and live_entry_t0 > 0.0:
                                    basis_offset_t0 = round(live_entry_t0 - entry_val, 6)
                                    signal_payload["nt8_basis_offset"] = basis_offset_t0
                                    logging.info(
                                        f"SEMI_AUTO T0-Basisversatz fixiert [{safe_symbol} | {safe_direction}]: "
                                        f"NT8={live_entry_t0}, Signal={entry_val}, nt8_basis_offset={basis_offset_t0:+.6f}"
                                    )

                            tg_res = await self._send_semi_auto_approval_prompt(signal_payload, approval_id, expires_at_ts)
                            if isinstance(tg_res, dict):
                                tg_result = tg_res.get("result")
                                if isinstance(tg_result, dict):
                                    if tg_result.get("message_id") is not None:
                                        signal_payload["telegram_message_id"] = tg_result.get("message_id")
                                    tg_chat = tg_result.get("chat")
                                    if isinstance(tg_chat, dict) and tg_chat.get("id") is not None:
                                        signal_payload["telegram_chat_id"] = tg_chat.get("id")

                            logging.info(f"Signal {filepath.name} im SEMI_AUTO-Modus geparkt (approval_id={approval_id}).")
                            self._archive_signal(signal_payload, processing_path, self.dir_awaiting_approval)
                            continue

                        if exec_mode != "LIVE_AUTO":
                            signal_payload["rejection_reason"] = f"MODE_{exec_mode}_NOT_EXECUTABLE"
                            logging.warning(f"Signal {filepath.name} abgewiesen: Unbekannter Modus {exec_mode}.")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            continue

                        raw_acc_size = signal_payload.get("account_size") if signal_payload.get("account_size") is not None else signal_payload.get("balance")
                        parsed_acc_size = _parse_float_safe(raw_acc_size, fallback=0.0)
                        acc_size_arg = parsed_acc_size if parsed_acc_size > 0 else None

                        raw_daily_buf = signal_payload.get("daily_buffer")
                        daily_buf_arg = _parse_float_safe(raw_daily_buf, fallback=None) if raw_daily_buf is not None else None

                        raw_max_dd_buf = signal_payload.get("max_dd_buffer")
                        max_dd_buf_arg = _parse_float_safe(raw_max_dd_buf, fallback=None) if raw_max_dd_buf is not None else None

                        result = await self.process_signal(
                            account_type=raw_acc_type,
                            account_id=safe_account,
                            symbol=safe_symbol,
                            direction=safe_direction,
                            qty=float(safe_qty),
                            entry=entry_val,
                            sl=float(safe_sl),
                            tp=float(safe_tp),
                            current_price=signal_payload.get("current_price"),
                            score=signal_payload.get("score", 60),
                            setup_type=signal_payload.get("setup_type", "SETUP_B"),
                            is_fleet=signal_payload.get("is_fleet", False),
                            balance=float(signal_payload.get("balance", 50000.0)),
                            account_size=acc_size_arg,
                            trailing_threshold=float(signal_payload.get("trailing_threshold", 47500.0)),
                            daily_buffer=daily_buf_arg,
                            max_dd_buffer=max_dd_buf_arg
                        )

                        entry_display_acc = self._resolve_account_display_name(
                            account_type=raw_acc_type,
                            account_id=str(safe_account or ""),
                            account_name=str(signal_payload.get("account_name") or "")
                        )
                        entry_exec_mode = self._resolve_account_exec_mode(
                            account_type=raw_acc_type,
                            account_id=str(safe_account or ""),
                            account_name=str(signal_payload.get("account_name") or "")
                        )

                        if result and result.get("status") == "DENIED":
                            signal_payload["rejection_reason"] = result.get("reason", "RESONO_DENIED")
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                            await self.reporter.report_signal_rejected(entry_display_acc, safe_symbol, "RESONO_DENIED", signal_payload["rejection_reason"], exec_mode=entry_exec_mode)
                        elif result and result.get("status") == "APPROVED":
                            broker_res = result.get("broker_res", {})
                            b_status = broker_res.get("status")
                            if b_status == "FILLED":
                                signal_payload["broker_order_id"] = broker_res.get("order_id", "")
                                if broker_res.get("price") and float(broker_res["price"]) > 0.0:
                                    signal_payload["execution_price"] = float(broker_res["price"])
                                    signal_payload["entry"] = float(broker_res["price"])
                                if broker_res.get("qty") and float(broker_res["qty"]) > 0.0:
                                    signal_payload["qty"] = float(broker_res["qty"])
                                if broker_res.get("sl_price") and float(broker_res["sl_price"]) > 0.0:
                                    signal_payload["sl_price"] = float(broker_res["sl_price"])
                                    signal_payload["sl"] = float(broker_res["sl_price"])
                                if broker_res.get("tp_price") is not None and float(broker_res["tp_price"]) >= 0.0:
                                    signal_payload["tp_price"] = float(broker_res["tp_price"])
                                    signal_payload["tp"] = float(broker_res["tp_price"])
                                if broker_res.get("point_value_account_ccy"):
                                    signal_payload["point_value_account_ccy"] = float(broker_res["point_value_account_ccy"])
                                if "darwinex_has_live_specs" in broker_res:
                                    signal_payload["darwinex_has_live_specs"] = bool(broker_res["darwinex_has_live_specs"])
                                if broker_res.get("account_currency"):
                                    signal_payload["account_currency"] = str(broker_res["account_currency"])
                                signal_payload["execution_timestamp"] = datetime.now(timezone.utc).isoformat()
                                signal_payload["status"] = "FILLED"
                                self._archive_signal(signal_payload, processing_path, self.dir_executed)
                                self._write_to_journal(signal_payload)
                            elif b_status == "MARKET_CLOSED":
                                signal_payload["rejection_reason"] = "MARKET_CLOSED"
                                self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                                await self.reporter.report_signal_rejected(entry_display_acc, safe_symbol, "MARKET_CLOSED", exec_mode=entry_exec_mode)
                            elif b_status == "VOLUME_TOO_SMALL":
                                signal_payload["rejection_reason"] = "VOLUME_TOO_SMALL"
                                signal_payload["rejection_detail"] = broker_res.get("reason", "")
                                self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                                await self.reporter.report_signal_rejected(entry_display_acc, safe_symbol, "VOLUME_TOO_SMALL", signal_payload["rejection_detail"], exec_mode=entry_exec_mode)
                            else:
                                signal_payload["rejection_reason"] = broker_res.get("reason", "BROKER_REJECTED")
                                self._archive_signal(signal_payload, processing_path, self.dir_rejected)
                                await self.reporter.report_signal_rejected(entry_display_acc, safe_symbol, "BROKER_REJECTED", signal_payload["rejection_reason"], exec_mode=entry_exec_mode)
                        else:
                            signal_payload["rejection_reason"] = "UNKNOWN_ERROR"
                            self._archive_signal(signal_payload, processing_path, self.dir_rejected)

                except json.JSONDecodeError:
                    logging.error(f"Signal {filepath.name} ist defekt (JSONDecodeError).")
                    bad_payload = {"rejection_reason": "CORRUPT_JSON"}
                    self._archive_signal(bad_payload, processing_path, self.dir_rejected)
                except Exception as e:
                    logging.error(f"Fehler bei Signalverarbeitung {filepath.name}: {e}")
                    err_payload = {"rejection_reason": f"EXCEPTION: {str(e)}"}
                    self._archive_signal(err_payload, processing_path, self.dir_rejected)

            now_ts = datetime.now(timezone.utc).timestamp()
            for awaiting_file in sorted(self.dir_awaiting_approval.glob("*.json")):
                if self.kill_event.is_set():
                    break
                try:
                    with open(awaiting_file, 'r', encoding='utf-8') as f:
                        aw_payload = json.load(f)
                except (FileNotFoundError, PermissionError, OSError, json.JSONDecodeError):
                    continue

                if not self._is_signal_owned_by_this_daemon(aw_payload):
                    continue

                try:

                    exp_ts = _parse_float_safe(aw_payload.get("expires_at"), fallback=0.0)
                    if exp_ts <= 0.0:
                        aw_ts_str = aw_payload.get("timestamp")
                        if aw_ts_str:
                            parsed_aw_dt = datetime.fromisoformat(str(aw_ts_str).replace("Z", "+00:00"))
                            if parsed_aw_dt.tzinfo is None:
                                parsed_aw_dt = parsed_aw_dt.replace(tzinfo=timezone.utc)
                            exp_ts = parsed_aw_dt.timestamp() + 900.0

                    if exp_ts > 0.0 and now_ts > exp_ts:
                        tg_edit_info = None
                        async with self._approval_lock:
                            if not awaiting_file.exists():
                                continue
                            with open(awaiting_file, 'r', encoding='utf-8') as f:
                                locked_payload = json.load(f)
                            aw_approval_id = str(locked_payload.get("approval_id", "")).strip()
                            if aw_approval_id and aw_approval_id in self._processed_approvals:
                                continue
                            if aw_approval_id:
                                self._processed_approvals.add(aw_approval_id)
                            locked_payload["status"] = "EXPIRED"
                            locked_payload["rejection_reason"] = "EXPIRED_TTL"
                            self._archive_signal(locked_payload, awaiting_file, self.dir_rejected)
                            logging.info(f"TTL-Sweeper: SEMI_AUTO Signal {awaiting_file.name} abgelaufen -> 04_rejected.")

                            tg_msg_id = int(locked_payload.get("telegram_message_id", 0) or 0)
                            tg_chat_id = str(locked_payload.get("telegram_chat_id", TELEGRAM_CHAT_ID)).strip()
                            aw_sym = str(locked_payload.get("symbol") or locked_payload.get("instrument") or "UNKNOWN").strip()
                            if tg_msg_id > 0:
                                tg_edit_info = (tg_chat_id, tg_msg_id, aw_sym)

                        if tg_edit_info:
                            await self.ops_reporter.edit_message_after_action(
                                tg_edit_info[0],
                                tg_edit_info[1],
                                f"⏳ <b>ABGELAUFEN (15 Min. TTL)</b>\nSignal <code>{html.escape(tg_edit_info[2])}</code> wurde automatisch verworfen."
                            )
                except FileNotFoundError:
                    continue
                except Exception as sweep_err:
                    logging.error(f"Fehler im SEMI_AUTO TTL-Sweeper für {awaiting_file.name}: {sweep_err}")

            try:
                await asyncio.wait_for(self.kill_event.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                pass

    def _archive_signal(self, payload: dict, source_path: Path, target_dir: Path):
        """Aktualisiert das JSON und verschiebt die Datei ins Zielverzeichnis."""
        target_path = target_dir / source_path.name
        try:
            with open(source_path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=4)
            source_path.replace(target_path)
        except Exception as e:
            logging.error(f"Fehler beim Archivieren von {source_path.name}: {e}")

    def _write_to_journal(self, payload: dict):
        """Hängt einen erfolgreichen Trade atomar an das Journal an."""
        username = str(payload.get("username") or "").strip() or EXECUTOR_USER
        journal_path = self._get_user_dir(username) / "trade_journal.csv"

        with JournalLock(journal_path):
            # Sicherstellen, dass die Nutzerstruktur existiert
            journal_path.parent.mkdir(parents=True, exist_ok=True)
            master_header = [
                'id', 'account_name', 'entry_date', 'exit_date', 'symbol', 'name', 'direction',
                'signal_price', 'entry_price', 'currency', 'fx_rate', 'position_size', 'contract_type',
                'point_value', 'base_currency', 'invest_eur', 'sl_price', 'current_sl', 'tp_price', 'planned_risk_eur',
                'current_risk_eur', 'est_fees_eur', 'master_score', 'setup_type', 'mc_robustness', 'atr_days', 'exit_mode',
                'status', 'exit_price', 'pnl_eur', 'pnl_pct', 'r_multiple', 'exit_reason', 'notes',
                'strategy_version', 'execution_type'
            ]

            valid_rows = []
            current_header = master_header

            # 1. Dynamische Header-Erkennung & Bereinigung defekter Zeilen
            if journal_path.exists():
                try:
                    with open(journal_path, 'r', encoding='utf-8') as f:
                        reader = csv.reader(f)
                        rows = list(reader)
                        if rows:
                            file_header = rows[0]
                            # Wenn die Datei noch das alte Schema hat, auf 36 Spalten migrieren
                            current_header = master_header
                            for r in rows[1:]:
                                if len(r) == len(file_header):
                                    row_dict = dict(zip(file_header, r))
                                    status_val = str(row_dict.get('status', '')).strip().upper()
                                    if status_val in ['OPEN', 'CLOSED']:
                                        if 'current_sl' not in row_dict:
                                            row_dict['current_sl'] = row_dict.get('sl_price', '')
                                        if 'current_risk_eur' not in row_dict:
                                            row_dict['current_risk_eur'] = row_dict.get('planned_risk_eur', '')
                                        valid_rows.append(row_dict)
                except Exception as e:
                    logging.error(f"Fehler beim Lesen des Journals zur Bereinigung: {e}")

            # 2. Relevante Payload-Daten entpacken & Metadaten generieren
            trade_id = payload.get("broker_order_id") or payload.get("signal_id", f"AUTO_{int(datetime.now(timezone.utc).timestamp())}")
            entry_date = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")

            symbol = (payload.get("symbol") or payload.get("instrument") or "").upper()
            clean_sym = symbol.split()[0] if symbol else ""
            direction = str(payload.get("direction", "")).title()
            entry_price = float(payload.get("execution_price") or payload.get("entry", 0.0))
            sl_price = float(payload.get("sl_price") or payload.get("sl", 0.0))
            tp_price = float(payload.get("tp_price") or payload.get("tp", 0.0))
            position_size = float(payload.get("qty") or payload.get("shares_contracts", 1))

            acc_type = str(payload.get("account_type", "")).strip().lower()
            acc_name_raw = str(payload.get("account_name", payload.get("account_id", payload.get("account", "")))).strip()
            is_darwinex_trade = (
                acc_type == "darwinex"
                or "darwinex" in acc_name_raw.lower()
                or (not acc_type and EXECUTOR_USER == "admin_darwinex")
            )

            if is_darwinex_trade:
                dwx_cfg = self._load_darwinex_account_config()
                raw_dwx_curr = str(
                    dwx_cfg.get("currency")
                    or payload.get("account_currency")
                    or payload.get("currency")
                    or ""
                ).strip().upper()
                if not raw_dwx_curr and MT5_AVAILABLE and self.ftmo.connected:
                    try:
                        acc_mt5_info = mt5.account_info()
                        if acc_mt5_info is not None:
                            raw_dwx_curr = str(getattr(acc_mt5_info, "currency", "") or "").strip().upper()
                    except Exception:
                        raw_dwx_curr = ""

                if raw_dwx_curr in ("USD", "$"):
                    currency, base_currency = "$", "USD"
                elif raw_dwx_curr in ("GBP", "£"):
                    currency, base_currency = "£", "GBP"
                elif raw_dwx_curr == "CHF":
                    currency, base_currency = "CHF", "CHF"
                else:
                    currency, base_currency = "€", "EUR"

                contract_type = "Lot"
                fx_rate = 1.0
                norm_dwx_sym = _normalize_darwinex_symbol(symbol)
                is_dwx_fx_pair = (
                    len(norm_dwx_sym) == 6
                    and norm_dwx_sym.isalpha()
                    and not norm_dwx_sym.startswith(("XAU", "XTI", "XAG", "XBR", "XPT", "XPD"))
                )
                raw_dwx_comm = dwx_cfg.get("commission_per_lot") if isinstance(dwx_cfg, dict) else None
                if raw_dwx_comm is not None and str(raw_dwx_comm).strip() != "":
                    try:
                        dwx_comm_per_lot = max(0.0, float(str(raw_dwx_comm).strip()))
                    except (ValueError, TypeError):
                        dwx_comm_per_lot = 5.00 if is_dwx_fx_pair else 0.0
                else:
                    dwx_comm_per_lot = 5.00 if is_dwx_fx_pair else 0.0
                est_fees_eur = round(dwx_comm_per_lot * position_size, 2)
                point_value = _parse_float_safe(payload.get("point_value_account_ccy"), fallback=0.0)
                has_live_pv = bool(payload.get("darwinex_has_live_specs", False)) and point_value > 0.0

                if point_value <= 0.0 and MT5_AVAILABLE and self.ftmo.connected:
                    try:
                        mt5_sym_candidates = [norm_dwx_sym] if norm_dwx_sym else []
                        if norm_dwx_sym == "XAUUSD":
                            mt5_sym_candidates.append("GOLD")
                        elif norm_dwx_sym == "XTIUSD":
                            mt5_sym_candidates.extend(["USOUSD", "WTI", "USOIL"])
                        elif norm_dwx_sym == "NDX":
                            mt5_sym_candidates.extend(["US100", "NAS100", "USTEC"])
                        s_info = None
                        for cand in mt5_sym_candidates:
                            s_info = mt5.symbol_info(cand)
                            if s_info is not None:
                                break
                            for sfx in (".p", "+", "m", "c", ".pro", ".raw"):
                                s_info = mt5.symbol_info(f"{cand}{sfx}")
                                if s_info is not None:
                                    break
                            if s_info is not None:
                                break
                        if s_info is not None:
                            t_val = _parse_float_safe(getattr(s_info, "trade_tick_value", None), fallback=0.0)
                            if t_val <= 0.0:
                                t_val = _parse_float_safe(getattr(s_info, "trade_tick_value_loss", None), fallback=0.0)
                            t_size = _parse_float_safe(getattr(s_info, "trade_tick_size", None), fallback=0.0)
                            c_size = _parse_float_safe(getattr(s_info, "trade_contract_size", None), fallback=0.0)
                            if t_val > 0.0 and t_size > 0.0:
                                point_value = t_val / t_size
                                has_live_pv = True
                            elif c_size > 0.0:
                                point_value = c_size
                    except Exception as dwx_pv_err:
                        logging.warning(f"Darwinex Journal Point-Value Abruf für {symbol} fehlgeschlagen: {dwx_pv_err}")

                if point_value <= 0.0:
                    dwx_fallback_pv = {"XAUUSD": 100.0, "XTIUSD": 100.0, "NDX": 1.0}
                    if norm_dwx_sym in dwx_fallback_pv:
                        point_value = dwx_fallback_pv[norm_dwx_sym]
                    elif len(norm_dwx_sym) == 6 and norm_dwx_sym.isalpha() and not norm_dwx_sym.startswith(("XAU", "XTI", "XAG", "XBR")):
                        point_value = 100000.0
                    else:
                        point_value = get_point_value(clean_sym, contract_type)

                raw_sl_diff = abs(entry_price - sl_price)
                if has_live_pv:
                    eff_diff = raw_sl_diff
                elif norm_dwx_sym in ("USDJPY", "USDCAD", "USDCHF", "EURJPY"):
                    eff_diff = get_effective_forex_risk_pts(norm_dwx_sym, raw_sl_diff, entry_price, fx_rate)
                else:
                    eff_diff = raw_sl_diff
                planned_risk_eur = eff_diff * position_size * point_value * fx_rate
            else:
                usd_symbols = ["NQ", "MNQ", "ES", "MES", "CL", "MCL", "GC", "MGC", "6E", "M6E", "YM", "MYM", "RTY", "M2K"]
                currency = "$" if any(x in clean_sym for x in usd_symbols) else "€"
                base_currency = "USD" if currency == "$" else "EUR"
                clean_fut_sym = clean_sym.replace("=F", "")
                contract_type = "Micro" if clean_fut_sym in ["MNQ", "MES", "MCL", "MGC", "M6E", "6E", "MYM", "M2K"] else ("Lot" if "=X" in symbol else "")

                point_value = get_point_value(clean_sym, contract_type)

                fx_rate = 1.0
                if "=X" in symbol and clean_sym.endswith("USD"):
                    if clean_sym == "EURUSD":
                        if entry_price > 0.0:
                            fx_rate = 1.0 / entry_price
                    else:
                        if MT5_AVAILABLE:
                            try:
                                tick = mt5.symbol_info_tick("EURUSD")
                                if tick is None:
                                    tick = mt5.symbol_info_tick("EURUSD=X")
                                if tick and tick.bid > 0.0:
                                    fx_rate = 1.0 / tick.bid
                                elif tick and tick.last > 0.0:
                                    fx_rate = 1.0 / tick.last
                            except Exception as e:
                                logging.error(f"Fehler bei FX-Rate Abruf für {clean_sym}: {e}")

                is_ftmo_fx_pair = (
                    "=X" in symbol
                    or (
                        acc_type == "ftmo"
                        and len(clean_sym) == 6
                        and clean_sym.isalpha()
                        and not clean_sym.startswith(("XAU", "XTI", "XAG", "XBR", "XPT", "XPD"))
                    )
                )
                if is_ftmo_fx_pair:
                    _, ftmo_cfg_fees = self._load_lab_accounts_config()
                    raw_ftmo_comm = ftmo_cfg_fees.get("commission_per_lot") if isinstance(ftmo_cfg_fees, dict) else None
                    if raw_ftmo_comm is not None and str(raw_ftmo_comm).strip() != "":
                        try:
                            ftmo_comm_per_lot = max(0.0, float(str(raw_ftmo_comm).strip()))
                        except (ValueError, TypeError):
                            ftmo_comm_per_lot = 5.50
                    else:
                        ftmo_comm_per_lot = 5.50
                    est_fees_eur = round(ftmo_comm_per_lot * position_size, 2)
                else:
                    est_fees_eur = round(1.10 * position_size, 2)
                
                eff_diff = get_effective_forex_risk_pts(clean_sym, abs(entry_price - sl_price), entry_price, fx_rate)
                planned_risk_eur = eff_diff * position_size * point_value * fx_rate

            exit_mode_val = self._resolve_exit_mode(
                "darwinex" if is_darwinex_trade else acc_type,
                payload.get("setup_type", ""),
                payload.get("exit_mode", "")
            )

            journal_placeholders = {"", "AUTO_ROUTED", "DEMO_SPOOLER", "AUTO", "UNKNOWN", "NONE", "NULL"}
            if acc_name_raw.upper() in journal_placeholders:
                if is_darwinex_trade:
                    journal_acc_type = "darwinex"
                elif acc_type:
                    journal_acc_type = acc_type
                elif "=X" in symbol:
                    journal_acc_type = "ftmo"
                else:
                    journal_acc_type = "apex"
                resolved_journal_acc_name = self._resolve_account_display_name(
                    account_type=journal_acc_type,
                    account_id=str(payload.get("account_id") or payload.get("account") or ""),
                    account_name=acc_name_raw
                )
            else:
                resolved_journal_acc_name = acc_name_raw

            # 3. Leeres Schema-Template erzeugen und befüllen
            new_row = {col: "" for col in current_header}
            updates = {
                "id": trade_id,
                "account_name": resolved_journal_acc_name,
                "entry_date": entry_date,
                "symbol": symbol,
                "name": symbol,
                "direction": direction,
                "signal_price": float(payload.get("current_price") or payload.get("entry", 0.0)),
                "entry_price": entry_price,
                "currency": currency,
                "fx_rate": fx_rate,
                "position_size": position_size,
                "contract_type": contract_type,
                "point_value": point_value,
                "base_currency": base_currency,
                "sl_price": sl_price,
                "current_sl": sl_price,
                "tp_price": tp_price,
                "planned_risk_eur": planned_risk_eur,
                "current_risk_eur": planned_risk_eur,
                "est_fees_eur": est_fees_eur,
                "exit_mode": exit_mode_val,
                "status": "OPEN",
                "strategy_version": "v1.0.0",
                "execution_type": "DAEMON_AUTO"
            }

            for k, v in updates.items():
                if k in new_row:
                    new_row[k] = v

            valid_rows.append(new_row)

            # 4. Sicheres, atomares Zurückschreiben inkl. Header
            try:
                tmp_journal = journal_path.with_suffix(".tmp")
                with open(tmp_journal, 'w', newline='', encoding='utf-8') as f:
                    writer = csv.DictWriter(f, fieldnames=current_header)
                    writer.writeheader()
                    writer.writerows(valid_rows)
                tmp_journal.replace(journal_path)
                if str(username).strip() == EXECUTOR_USER:
                    self._trigger_journal_telemetry_push()
                logging.info(f"Trade {trade_id} atomar ins Journal von '{username}' (DAEMON_AUTO) geschrieben.")
            except Exception as e:
                logging.error(f"Fehler beim Schreiben in trade_journal.csv: {e}")

    async def trigger_kill_switch(self):
        """Notbremse für den programmatischen Abbruch."""
        self.kill_event.set()
        await self.reporter.report_step_4_alert("Programmatischer Kill-Switch ausgelöst.")
        logging.critical("DAEMON GESTOPPT: Kill-Event gesetzt.")
    async def telegram_ops_listener(self):
        """Passiver Long-Polling-Listener für Telegram Ops-Befehle."""
        if not OPS_LISTENER_ENABLED:
            logging.info(f"Telegram Ops-Listener deaktiviert (OPS_LISTENER_ENABLED=False, EXECUTOR_USER={EXECUTOR_USER}).")
            return
        if not self.ops_token or self.ops_token == "dummy_token" or TELEGRAM_CHAT_ID == "dummy_chat_id":
            logging.info("Telegram Ops-Listener inaktiv (kein Token oder Chat-ID).")
            return

        url = f"https://api.telegram.org/bot{self.ops_token}"
        timeout = aiohttp.ClientTimeout(total=8.0, connect=3.0)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            offset = 0
            # Startup Queue-Flush
            try:
                async with session.get(f"{url}/getUpdates", params={"offset": -1, "timeout": 0}) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("ok") and data.get("result"):
                            offset = data["result"][-1]["update_id"] + 1
            except Exception as e:
                logging.warning(f"Ops-Listener: Fehler beim Startup-Flush: {e}")

            logging.info("Telegram Ops-Listener aktiv und bereit für Befehle.")
            while not self.kill_event.is_set():
                try:
                    params = {"offset": offset, "timeout": 5, "allowed_updates": ["message", "callback_query"]}
                    async with session.get(f"{url}/getUpdates", json=params) as resp:
                        if resp.status == 409:
                            logging.error("Ops-Listener: HTTP 409 Conflict (Doppelte Bot-Instanz?). Warte 10s...")
                            try:
                                await asyncio.wait_for(self.kill_event.wait(), timeout=10.0)
                            except asyncio.TimeoutError:
                                pass
                            continue
                        
                        resp.raise_for_status()
                        data = await resp.json()
                        
                        if not data.get("ok"):
                            continue
                            
                        for update in data.get("result", []):
                            update_id = update["update_id"]
                            offset = update_id + 1

                            cb = update.get("callback_query")
                            if cb:
                                if cb.get("from", {}).get("is_bot"):
                                    continue
                                cb_chat_id = str(
                                    cb.get("message", {}).get("chat", {}).get("id")
                                    or cb.get("from", {}).get("id")
                                    or ""
                                ).strip()
                                if cb_chat_id != str(TELEGRAM_CHAT_ID).strip():
                                    logging.warning(f"Ops-Listener: Sicherheitswarnung! Fremder Callback-Zugriff von Chat-ID {cb_chat_id} abgewiesen.")
                                    continue
                                await self._handle_semi_auto_callback(cb)
                                continue
                            
                            msg = update.get("message")
                            if not msg:
                                continue
                                
                            if msg.get("from", {}).get("is_bot"):
                                continue
                                
                            chat_id = str(msg.get("chat", {}).get("id", "")).strip()
                            if chat_id != str(TELEGRAM_CHAT_ID).strip():
                                logging.warning(f"Ops-Listener: Sicherheitswarnung! Fremder Zugriff von Chat-ID {chat_id} abgewiesen.")
                                continue
                                
                            text = str(msg.get("text", "")).strip()
                            if not text.startswith("/"):
                                continue
                                
                            raw_cmd = text.split()[0].lower()
                            cmd = raw_cmd.split("@")[0]
                            
                            await self._handle_ops_command(cmd, msg)

                except asyncio.TimeoutError:
                    pass
                except Exception as e:
                    logging.warning(f"Ops-Listener: Netzwerkfehler/Exception: {e}. Warte 2s...")
                    try:
                        await asyncio.wait_for(self.kill_event.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass

    async def _handle_ops_command(self, cmd: str, msg: dict):
        try:
            if cmd == "/status":
                await self._cmd_status()
            elif cmd == "/fleet":
                await self._cmd_fleet()
            elif cmd == "/kill":
                await self._cmd_kill_arm()
            elif cmd == "/kill_confirm":
                await self._cmd_kill_confirm()
            elif cmd == "/unlock":
                await self._cmd_unlock_arm()
            elif cmd == "/unlock_confirm":
                await self._cmd_unlock_confirm()
            elif cmd == "/sim_semi":
                await self._cmd_sim_semi()
            else:
                escaped_cmd = html.escape(cmd)
                await self.ops_reporter.send_message(f"Unbekannter Befehl: <code>{escaped_cmd}</code>\nGültig: /status, /fleet, /kill, /unlock, /sim_semi")
        except Exception as e:
            logging.error(f"Fehler im Ops-Handler für {cmd}: {e}")
            await self.ops_reporter.send_message(f"⚠️ Fehler bei der Ausführung: <code>{html.escape(str(e))}</code>")

    async def _fetch_fresh_live_price_for_approval(
        self,
        symbol: str,
        direction: str,
        account_type: str,
        fallback_price: float = 0.0,
        is_simulation: bool = False,
        signal_timestamp=None
    ) -> float:
        dir_upper = str(direction or "LONG").strip().upper()
        norm_acc_type = str(account_type or "").strip().lower()
        sym_str = str(symbol or "").strip()
        live_px = 0.0

        if norm_acc_type in ("ftmo", "darwinex") or "=X" in sym_str.upper():
            try:
                if self.ftmo.connected and MT5_AVAILABLE:
                    async with self.ftmo._mt5_lock:
                        resolved_sym = await self.ftmo._resolve_broker_symbol(sym_str)
                        tick = await asyncio.to_thread(mt5.symbol_info_tick, resolved_sym)
                    if tick is not None:
                        if dir_upper == "LONG":
                            live_px = float(getattr(tick, "ask", 0.0) or 0.0)
                        else:
                            live_px = float(getattr(tick, "bid", 0.0) or 0.0)
                        if live_px <= 0.0:
                            live_px = float(getattr(tick, "last", 0.0) or 0.0)
            except Exception as e:
                logging.warning(f"Live-Kurs Abruf (MT5) für {sym_str} fehlgeschlagen: {e}")

        elif norm_acc_type in ("apex", "eod_futures"):
            clean_sym = self.nt8._resolve_micro_symbol(sym_str)
            orig_upper = sym_str.upper()
            mapped_sym = self.nt8.YFINANCE_MAPPING.get(clean_sym, clean_sym)

            # 1) Frischen Kurs aus fleet_snapshot.json prüfen (max. 30 Sekunden alt)
            snap_path = self._get_user_dir() / "fleet_snapshot.json"
            if snap_path.exists():
                try:
                    with open(snap_path, 'r', encoding='utf-8') as f:
                        snap_data = json.load(f)
                    snap_ts_str = snap_data.get("timestamp") or snap_data.get("updated_at")
                    if snap_ts_str:
                        snap_dt = datetime.fromisoformat(str(snap_ts_str).replace("Z", "+00:00"))
                        if snap_dt.tzinfo is None:
                            snap_dt = snap_dt.replace(tzinfo=timezone.utc)
                        snap_age = (datetime.now(timezone.utc) - snap_dt).total_seconds()
                        if snap_age <= 30.0:
                            lp_map = snap_data.get("live_prices", {})
                            if isinstance(lp_map, dict):
                                px_entry = (
                                    lp_map.get(clean_sym)
                                    or lp_map.get(orig_upper)
                                    or lp_map.get(mapped_sym)
                                )
                                if isinstance(px_entry, dict):
                                    if dir_upper == "LONG":
                                        live_px = _parse_float_safe(px_entry.get("ask"), fallback=0.0)
                                    else:
                                        live_px = _parse_float_safe(px_entry.get("bid"), fallback=0.0)
                                    if live_px <= 0.0:
                                        live_px = _parse_float_safe(px_entry.get("last"), fallback=0.0)
                except Exception as e:
                    logging.warning(f"Snapshot Live-Kurs Check für {sym_str} fehlgeschlagen: {e}")

            # 2) Direkter NT8 GET_QUOTE Live-Kurs-Check
            if live_px <= 0.0 and NT8_ENABLED and self.nt8.connected:
                try:
                    quote = await self.nt8.get_quote(clean_sym, NT8_ACCOUNT)
                    if isinstance(quote, dict):
                        if dir_upper == "LONG":
                            live_px = _parse_float_safe(quote.get("ask"), fallback=0.0)
                        else:
                            live_px = _parse_float_safe(quote.get("bid"), fallback=0.0)
                        if live_px <= 0.0:
                            live_px = _parse_float_safe(quote.get("last"), fallback=0.0)
                except Exception as e:
                    logging.warning(f"NT8 GET_QUOTE Live-Kurs Check für {sym_str} fehlgeschlagen: {e}")

            # 3) Direkter NT8-Positions-Check (falls bereits eine Position mit Marktkurs offen ist)
            if live_px <= 0.0 and NT8_ENABLED and self.nt8.connected:
                try:
                    nt8_pos_list = await self.nt8.get_open_positions(NT8_ACCOUNT)
                    if nt8_pos_list:
                        for pos in nt8_pos_list:
                            if not isinstance(pos, dict):
                                continue
                            raw_pos_sym = str(pos.get("instrument") or pos.get("symbol") or "").strip()
                            if not raw_pos_sym:
                                continue
                            if self.nt8._resolve_micro_symbol(raw_pos_sym) == clean_sym:
                                for field in ("price", "market_price", "last_price"):
                                    cand_px = _parse_float_safe(pos.get(field), fallback=0.0)
                                    if cand_px > 0.0:
                                        live_px = cand_px
                                        break
                            if live_px > 0.0:
                                break
                except Exception as e:
                    logging.warning(f"NT8 Live-Positions-Kurs Check für {sym_str} fehlgeschlagen: {e}")

            # 4) Nachgelagerter Fallback über yfinance (4-stufige Kaskade, max. 5.0s Timeout)
            if live_px <= 0.0:
                try:
                    def _fetch_yf_live():
                        ticker = yf.Ticker(mapped_sym)

                        # Stufe 1: ticker.fast_info (lastPrice -> regularMarketPrice)
                        try:
                            fast_info = getattr(ticker, "fast_info", None)
                            if fast_info is not None:
                                for key in ("lastPrice", "regularMarketPrice"):
                                    raw_p = None
                                    try:
                                        raw_p = fast_info.get(key)
                                    except Exception:
                                        try:
                                            raw_p = fast_info[key]
                                        except Exception:
                                            raw_p = getattr(fast_info, key, None)
                                    if raw_p is not None:
                                        p = float(raw_p)
                                        if p > 0.0 and p != float("inf"):
                                            return p
                        except Exception:
                            pass

                        # Stufen 2-4: Intraday-Historien-Kaskade
                        for hist_period, hist_interval in (("1d", "1m"), ("2d", "5m"), ("5d", "1h")):
                            try:
                                hist = ticker.history(period=hist_period, interval=hist_interval)
                                if hist is not None and not hist.empty and "Close" in hist.columns:
                                    closes = hist["Close"].dropna()
                                    if not closes.empty:
                                        p = float(closes.iloc[-1])
                                        if p > 0.0 and p != float("inf"):
                                            return p
                            except Exception:
                                pass

                        return 0.0

                    live_px = await asyncio.wait_for(asyncio.to_thread(_fetch_yf_live), timeout=5.0)
                except asyncio.TimeoutError:
                    logging.warning(f"yfinance Live-Kurs Timeout (5.0s) für {mapped_sym}.")
                except Exception as e:
                    logging.warning(f"yfinance Live-Kurs Fehler für {mapped_sym}: {e}")

        if live_px > 0.0:
            return float(live_px)

        fb_px = _parse_float_safe(fallback_price, fallback=0.0)
        if live_px <= 0.0 and fb_px > 0.0 and signal_timestamp is not None and str(signal_timestamp).strip() != "":
            sig_dt = None
            try:
                if isinstance(signal_timestamp, (int, float)) and not isinstance(signal_timestamp, bool):
                    sig_dt = datetime.fromtimestamp(float(signal_timestamp), tz=timezone.utc)
                else:
                    ts_str = str(signal_timestamp).strip()
                    try:
                        sig_dt = datetime.fromtimestamp(float(ts_str), tz=timezone.utc)
                    except (ValueError, TypeError, OverflowError, OSError):
                        parsed_dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                        if parsed_dt.tzinfo is None:
                            parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
                        sig_dt = parsed_dt.astimezone(timezone.utc)
            except Exception as ts_err:
                logging.warning(f"Signal-Timestamp für {sym_str} nicht parsebar ({signal_timestamp}): {ts_err}")
                sig_dt = None

            if sig_dt is not None:
                sig_age = (datetime.now(timezone.utc) - sig_dt).total_seconds()
                if sig_age <= 180.0:
                    logging.warning(
                        f"Live-Kurs Fallback für {sym_str} ({norm_acc_type}): Kein frischer Broker-/yfinance-Kurs "
                        f"verfügbar, aber Signal ist erst {sig_age:.1f}s alt (<= 180.0s) – nutze Signal-Kurs {fb_px}."
                    )
                    return float(fb_px)

        return float(fb_px) if is_simulation else 0.0

    async def _handle_semi_auto_callback(self, callback_query: dict):
        cb_id = str(callback_query.get("id", "")).strip()
        cb_data = str(callback_query.get("data", "")).strip()
        msg_obj = callback_query.get("message") or {}
        chat_id = str(msg_obj.get("chat", {}).get("id", TELEGRAM_CHAT_ID)).strip()
        message_id = int(msg_obj.get("message_id", 0) or 0)

        parts = cb_data.split(":", 1)
        if len(parts) != 2 or parts[0] not in ("semi_exec", "semi_rej") or not parts[1].strip():
            await self.ops_reporter.answer_callback_query(cb_id, "Ungültiger Button-Payload")
            return

        action_prefix = parts[0]
        approval_id = parts[1].strip()

        # Stufe 1 — Doppelklick- & Idempotenz-Sperre
        already_processed = False
        approval_path = None
        signal_payload = None

        async with self._approval_lock:
            if approval_id in self._processed_approvals:
                already_processed = True
            else:
                for candidate in sorted(self.dir_awaiting_approval.glob("*.json")):
                    try:
                        with open(candidate, 'r', encoding='utf-8') as f:
                            cand_data = json.load(f)
                        if str(cand_data.get("approval_id", "")).strip() == approval_id:
                            approval_path = candidate
                            signal_payload = cand_data
                            break
                    except Exception as e:
                        logging.warning(f"Fehler beim Lesen von {candidate.name} in 05_awaiting_approval: {e}")

                self._processed_approvals.add(approval_id)

        if already_processed:
            await self.ops_reporter.answer_callback_query(cb_id, "Bereits verarbeitet.")
            return

        if approval_path is None or signal_payload is None:
            await self.ops_reporter.answer_callback_query(cb_id, "Signal nicht mehr verfügbar.")
            if message_id > 0:
                await self.ops_reporter.edit_message_after_action(
                    chat_id,
                    message_id,
                    "ℹ️ <b>Signal bereits verarbeitet oder abgelaufen.</b>"
                )
            return

        display_sym = str(signal_payload.get("symbol") or signal_payload.get("instrument") or "UNKNOWN").strip()
        sym = str(signal_payload.get("instrument") or signal_payload.get("symbol") or "").strip()
        safe_account = str(signal_payload.get("account") or signal_payload.get("account_id") or "").strip()
        direction = str(signal_payload.get("direction", "LONG")).strip().upper()

        # Zweig A — Ablehnung
        if action_prefix == "semi_rej":
            await self.ops_reporter.answer_callback_query(cb_id, "Einstieg verworfen.")
            signal_payload["status"] = "REJECTED"
            signal_payload["rejection_reason"] = "USER_REJECTED_SEMI_AUTO"
            self._archive_signal(signal_payload, approval_path, self.dir_rejected)
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                f"❌ <b>VERWORFEN: {html.escape(display_sym)} ({html.escape(direction)})</b>\nManuell durch Nutzer abgelehnt."
            )
            return

        # Zweig B — Freigabe (semi_exec)
        # Stufe 2 — KILL_SWITCH-Prüfung
        if self.kill_event.is_set() or self.kill_in_progress or KILL_SWITCH_PATH.exists():
            await self.ops_reporter.answer_callback_query(cb_id, "🛑 NOTAUS AKTIV!", show_alert=True)
            signal_payload["rejection_reason"] = "KILL_SWITCH_ACTIVE"
            self._archive_signal(signal_payload, approval_path, self.dir_rejected)
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                "🛑 <b>ABGEBROCHEN: NOTAUS (KILL_SWITCH) AKTIV</b>"
            )
            return

        # Stufe 3 — 15-Minuten-Prop-TTL-Prüfung (900 Sekunden)
        expires_at = _parse_float_safe(signal_payload.get("expires_at"), fallback=0.0)
        if expires_at <= 0.0:
            sig_ts_str = signal_payload.get("timestamp")
            if sig_ts_str:
                try:
                    parsed_dt = datetime.fromisoformat(str(sig_ts_str).replace("Z", "+00:00"))
                    if parsed_dt.tzinfo is None:
                        parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
                    expires_at = parsed_dt.timestamp() + 900.0
                except Exception:
                    expires_at = 0.0

        if expires_at > 0.0 and datetime.now(timezone.utc).timestamp() > float(expires_at):
            await self.ops_reporter.answer_callback_query(cb_id, "⏳ Zeitfenster (15 Min.) abgelaufen!", show_alert=True)
            signal_payload["rejection_reason"] = "EXPIRED_TTL"
            self._archive_signal(signal_payload, approval_path, self.dir_rejected)
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                f"⏳ <b>ABGELAUFEN (TTL &gt; 15 Min.): {html.escape(display_sym)}</b>\nSignal wurde verworfen."
            )
            return

        # Stufe 4 — Frische Live-Kurs-Abfrage & CRV-Slippage-Bremse (>= 1.25)
        is_sim = bool(signal_payload.get("is_simulation", False))
        acc_type = str(signal_payload.get("account_type", "eod_futures")).strip().lower() or "eod_futures"
        fallback_entry = _parse_float_safe(
            signal_payload.get("entry") or signal_payload.get("current_price") or signal_payload.get("price"),
            fallback=0.0
        )

        try:
            live_px = await self._fetch_fresh_live_price_for_approval(
                sym,
                direction,
                acc_type,
                fallback_price=fallback_entry,
                is_simulation=is_sim,
                signal_timestamp=signal_payload.get("timestamp")
            )
        except TypeError as te:
            if "signal_timestamp" not in str(te):
                raise
            live_px = await self._fetch_fresh_live_price_for_approval(
                sym,
                direction,
                acc_type,
                fallback_price=fallback_entry,
                is_simulation=is_sim
            )

        if live_px <= 0.0:
            await self.ops_reporter.answer_callback_query(cb_id, "⚠️ Kein frischer Live-Kurs verfügbar!", show_alert=True)
            signal_payload["rejection_reason"] = "NO_LIVE_PRICE_ON_APPROVAL"
            self._archive_signal(signal_payload, approval_path, self.dir_rejected)
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                f"⚠️ <b>ABGEBROCHEN (KEIN LIVE-KURS): {html.escape(display_sym)}</b>\nKein frischer Marktkurs zur Freigabe verfügbar."
            )
            return

        sl_raw = signal_payload.get("sl_price") if signal_payload.get("sl_price") is not None else signal_payload.get("sl")
        tp_raw = signal_payload.get("tp_price") if signal_payload.get("tp_price") is not None else signal_payload.get("tp")
        sl_val = _parse_float_safe(sl_raw, fallback=0.0)
        tp_val = _parse_float_safe(tp_raw, fallback=0.0)
        max_limit_val = _parse_float_safe(signal_payload.get("max_limit_price"), fallback=0.0)

        if not is_sim and acc_type in ("eod_futures", "apex"):
            import math
            raw_basis_offset = signal_payload.get("nt8_basis_offset")
            basis_offset = 0.0
            if raw_basis_offset is not None and not isinstance(raw_basis_offset, bool):
                try:
                    parsed_offset = float(str(raw_basis_offset).strip())
                    if math.isfinite(parsed_offset):
                        basis_offset = parsed_offset
                except (ValueError, TypeError):
                    basis_offset = 0.0

            if basis_offset != 0.0:
                if sl_val > 0.0:
                    sl_val = self.nt8._round_nt8_tick(sym, sl_val + basis_offset)
                if tp_val > 0.0:
                    tp_val = self.nt8._round_nt8_tick(sym, tp_val + basis_offset)
                if max_limit_val > 0.0:
                    max_limit_val = self.nt8._round_nt8_tick(sym, max_limit_val + basis_offset)
                logging.info(
                    f"SEMI_AUTO NT8 T0-Basisversatz angewendet [{sym} | {direction}]: "
                    f"nt8_basis_offset={basis_offset:+.6f} -> SL={sl_val}, TP={tp_val}, MaxLimit={max_limit_val}"
                )

        crv_ok = True
        risk = (live_px - sl_val) if direction == "LONG" else (sl_val - live_px)
        if sl_val > 0.0 and risk <= 0.0:
            crv_ok = False

        if crv_ok and tp_val > 0.0 and risk > 0.0:
            reward = (tp_val - live_px) if direction == "LONG" else (live_px - tp_val)
            if (reward / risk) < 1.25:
                crv_ok = False

        if crv_ok and max_limit_val > 0.0:
            if (direction == "LONG" and live_px > max_limit_val) or (direction == "SHORT" and live_px < max_limit_val):
                crv_ok = False

        if not crv_ok:
            await self.ops_reporter.answer_callback_query(cb_id, "⚠️ Slippage zu hoch (CRV < 1.25)!", show_alert=True)
            signal_payload["rejection_reason"] = "SLIPPAGE_CRV_BREACH"
            signal_payload["checked_live_price"] = live_px
            self._archive_signal(signal_payload, approval_path, self.dir_rejected)
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                f"⚠️ <b>ABGEBROCHEN (SLIPPAGE / CRV &lt; 1.25): {html.escape(display_sym)}</b>\nLive-Kurs {live_px} verletzt Chance-Risiko-Schwelle."
            )
            return

        # Stufe 5 — Simulation-Weiche ODER frischer RESONO-Check & Broker-Order
        if is_sim:
            await self.ops_reporter.answer_callback_query(cb_id, "✅ Simulation erfolgreich geprüft!")
            signal_payload["status"] = "SIMULATED_EXECUTED"
            signal_payload["simulated_live_price"] = live_px
            self._archive_signal(signal_payload, approval_path, self.dir_executed)
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                f"✅ <b>[SIMULATION BESTANDEN] {html.escape(display_sym)} ({html.escape(direction)})</b>\n"
                f"Alle 5 Schutzstufen erfolgreich durchlaufen (Live-Check-Kurs: {live_px}, keine Broker-Order gesendet)."
            )
            return

        await self.ops_reporter.answer_callback_query(cb_id, "⏳ Prüfe RESONO & platziere Order...")
        signal_payload["current_price"] = live_px
        signal_payload["entry"] = live_px

        safe_qty = signal_payload.get("qty") or signal_payload.get("shares_contracts", 1)
        raw_acc_size = signal_payload.get("account_size") if signal_payload.get("account_size") is not None else signal_payload.get("balance")
        parsed_acc_size = _parse_float_safe(raw_acc_size, fallback=0.0)
        acc_size_arg = parsed_acc_size if parsed_acc_size > 0 else None

        raw_daily_buf = signal_payload.get("daily_buffer")
        daily_buf_arg = _parse_float_safe(raw_daily_buf, fallback=None) if raw_daily_buf is not None else None

        raw_max_dd_buf = signal_payload.get("max_dd_buffer")
        max_dd_buf_arg = _parse_float_safe(raw_max_dd_buf, fallback=None) if raw_max_dd_buf is not None else None

        result = await self.process_signal(
            account_type=acc_type,
            account_id=safe_account,
            symbol=sym,
            direction=direction,
            qty=float(safe_qty),
            entry=float(live_px),
            sl=float(sl_val),
            tp=float(tp_val),
            current_price=float(live_px),
            score=signal_payload.get("score", 60),
            setup_type=signal_payload.get("setup_type", "SETUP_B"),
            is_fleet=signal_payload.get("is_fleet", False),
            balance=float(signal_payload.get("balance", 50000.0)),
            account_size=acc_size_arg,
            trailing_threshold=float(signal_payload.get("trailing_threshold", 47500.0)),
            daily_buffer=daily_buf_arg,
            max_dd_buffer=max_dd_buf_arg
        )

        semi_display_acc = self._resolve_account_display_name(
            account_type=acc_type,
            account_id=str(safe_account or ""),
            account_name=str(signal_payload.get("account_name") or "")
        )

        if result and result.get("status") == "DENIED":
            reason = str(result.get("reason", "RESONO_DENIED"))
            signal_payload["rejection_reason"] = reason
            self._archive_signal(signal_payload, approval_path, self.dir_rejected)
            await self.reporter.report_signal_rejected(semi_display_acc, sym, "RESONO_DENIED", reason, exec_mode="SEMI_AUTO")
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                f"🚫 <b>ABGEWIESEN (RESONO): {html.escape(display_sym)}</b>\nGrund: {html.escape(reason)}"
            )
        elif result and result.get("status") == "APPROVED":
            broker_res = result.get("broker_res", {})
            b_status = str(broker_res.get("status", "BROKER_REJECTED"))
            if b_status == "FILLED":
                signal_payload["broker_order_id"] = broker_res.get("order_id", "")
                if broker_res.get("price") and float(broker_res["price"]) > 0.0:
                    signal_payload["execution_price"] = float(broker_res["price"])
                    signal_payload["entry"] = float(broker_res["price"])
                if broker_res.get("qty") and float(broker_res["qty"]) > 0.0:
                    signal_payload["qty"] = float(broker_res["qty"])
                if broker_res.get("sl_price") and float(broker_res["sl_price"]) > 0.0:
                    signal_payload["sl_price"] = float(broker_res["sl_price"])
                    signal_payload["sl"] = float(broker_res["sl_price"])
                if broker_res.get("tp_price") is not None and float(broker_res["tp_price"]) >= 0.0:
                    signal_payload["tp_price"] = float(broker_res["tp_price"])
                    signal_payload["tp"] = float(broker_res["tp_price"])
                if broker_res.get("point_value_account_ccy"):
                    signal_payload["point_value_account_ccy"] = float(broker_res["point_value_account_ccy"])
                if "darwinex_has_live_specs" in broker_res:
                    signal_payload["darwinex_has_live_specs"] = bool(broker_res["darwinex_has_live_specs"])
                if broker_res.get("account_currency"):
                    signal_payload["account_currency"] = str(broker_res["account_currency"])
                signal_payload["execution_timestamp"] = datetime.now(timezone.utc).isoformat()
                signal_payload["status"] = "FILLED"
                self._archive_signal(signal_payload, approval_path, self.dir_executed)
                self._write_to_journal(signal_payload)

                exec_price = signal_payload.get("execution_price", signal_payload.get("entry", live_px))
                exec_qty = signal_payload.get("qty", safe_qty)
                await self.ops_reporter.edit_message_after_action(
                    chat_id,
                    message_id,
                    f"✅ <b>AUSGEFÜHRT: {html.escape(display_sym)} ({html.escape(direction)})</b>\n"
                    f"Konto: <code>{html.escape(safe_account)}</code> | Fill: <b>{exec_price}</b> | Qty: <b>{exec_qty}</b>"
                )
            elif b_status == "MARKET_CLOSED":
                signal_payload["rejection_reason"] = "MARKET_CLOSED"
                self._archive_signal(signal_payload, approval_path, self.dir_rejected)
                await self.reporter.report_signal_rejected(semi_display_acc, sym, "MARKET_CLOSED", exec_mode="SEMI_AUTO")
                await self.ops_reporter.edit_message_after_action(
                    chat_id,
                    message_id,
                    f"⚠️ <b>NICHT AUSGEFÜHRT: {html.escape(display_sym)}</b>\nStatus: <code>{html.escape(b_status)}</code>"
                )
            elif b_status == "VOLUME_TOO_SMALL":
                signal_payload["rejection_reason"] = "VOLUME_TOO_SMALL"
                signal_payload["rejection_detail"] = broker_res.get("reason", "")
                self._archive_signal(signal_payload, approval_path, self.dir_rejected)
                await self.reporter.report_signal_rejected(semi_display_acc, sym, "VOLUME_TOO_SMALL", signal_payload["rejection_detail"], exec_mode="SEMI_AUTO")
                await self.ops_reporter.edit_message_after_action(
                    chat_id,
                    message_id,
                    f"⚠️ <b>NICHT AUSGEFÜHRT: {html.escape(display_sym)}</b>\nStatus: <code>{html.escape(b_status)}</code>"
                )
            else:
                rej_reason = broker_res.get("reason", "BROKER_REJECTED")
                signal_payload["rejection_reason"] = rej_reason
                self._archive_signal(signal_payload, approval_path, self.dir_rejected)
                await self.reporter.report_signal_rejected(semi_display_acc, sym, "BROKER_REJECTED", str(rej_reason), exec_mode="SEMI_AUTO")
                await self.ops_reporter.edit_message_after_action(
                    chat_id,
                    message_id,
                    f"⚠️ <b>NICHT AUSGEFÜHRT: {html.escape(display_sym)}</b>\nStatus: <code>{html.escape(b_status)}</code>"
                )
        else:
            signal_payload["rejection_reason"] = "UNKNOWN_ERROR"
            self._archive_signal(signal_payload, approval_path, self.dir_rejected)
            await self.ops_reporter.edit_message_after_action(
                chat_id,
                message_id,
                f"⚠️ <b>NICHT AUSGEFÜHRT: {html.escape(display_sym)}</b>\nStatus: <code>UNKNOWN_ERROR</code>"
            )

    async def _cmd_sim_semi(self):
        apex_cfg, _ = self._load_lab_accounts_config()
        cfg_name = str(apex_cfg.get("name") or "MFFU 100k EOD").strip()
        approval_id = f"sim_{uuid.uuid4().hex[:8]}"
        now_utc = datetime.now(timezone.utc)
        expires_at = now_utc.timestamp() + 900.0

        sim_payload = {
            "is_simulation": True,
            "action": "ENTRY",
            "execution_mode": "SEMI_AUTO",
            "account_type": "eod_futures",
            "account_id": NT8_ACCOUNT,
            "account_name": cfg_name,
            "symbol": "SIM_SEMI_M6E",
            "instrument": "M6E",
            "direction": "LONG",
            "setup_type": "SETUP_B",
            "score": 75,
            "entry": 1.10000,
            "current_price": 1.10000,
            "sl_price": 1.09200,
            "tp_price": 1.11600,
            "max_limit_price": 1.10356,
            "approval_id": approval_id,
            "expires_at": expires_at,
            "status": "AWAITING_APPROVAL",
            "timestamp": now_utc.isoformat(),
            "username": EXECUTOR_USER
        }

        res = await self._send_semi_auto_approval_prompt(sim_payload, approval_id, expires_at)
        if isinstance(res, dict):
            tg_result = res.get("result")
            if isinstance(tg_result, dict):
                if tg_result.get("message_id") is not None:
                    sim_payload["telegram_message_id"] = tg_result.get("message_id")
                tg_chat = tg_result.get("chat")
                if isinstance(tg_chat, dict) and tg_chat.get("id") is not None:
                    sim_payload["telegram_chat_id"] = tg_chat.get("id")

        sim_tmp = self.dir_awaiting_approval / f"{approval_id}.tmp"
        sim_final = self.dir_awaiting_approval / f"{approval_id}.json"
        with open(sim_tmp, 'w', encoding='utf-8') as f:
            json.dump(sim_payload, f, indent=4)
        sim_tmp.replace(sim_final)
        logging.info(f"SEMI_AUTO Simulation angelegt: {sim_final.name} (approval_id={approval_id})")

    async def _cmd_unlock_arm(self):
        import time
        if not KILL_SWITCH_PATH.exists() and not self.kill_in_progress:
            await self.ops_reporter.send_message("ℹ️ Kein Notaus aktiv — das System läuft bereits im Normalbetrieb.")
            return
            
        self.unlock_confirm_deadline = time.monotonic() + 30.0
        await self.ops_reporter.send_message(
            "⚠️ <b>NOTAUS-FREIGABE VORBEREITET</b>\n"
            "Bitte bestätige die Wiederaufnahme des Live-Betriebs innerhalb von 30 Sekunden mit dem Befehl:\n"
            "<code>/unlock_confirm</code>"
        )
        
    async def _cmd_unlock_confirm(self):
        import time
        if self.unlock_confirm_deadline <= 0.0 or time.monotonic() > self.unlock_confirm_deadline:
            self.unlock_confirm_deadline = 0.0
            await self.ops_reporter.send_message("Das Zeitfenster für /unlock_confirm ist abgelaufen oder wurde nicht initiiert. Bitte sende zuerst <code>/unlock</code>.")
            return
            
        self.unlock_confirm_deadline = 0.0
        
        if KILL_SWITCH_PATH.exists():
            try:
                KILL_SWITCH_PATH.unlink()
            except OSError as e:
                logging.error(f"Fehler beim Löschen der Sperrdatei: {e}")
                
        self.kill_in_progress = False
        self.lockdown_notified = False
        
        logging.info("NOTAUS AUFGEHOBEN via Telegram (/unlock_confirm). Leite sauberen Neustart des Executor-Daemons ein...")
        
        await self.ops_reporter.send_message("🟢 <b>NOTAUS AUFGEHOBEN</b>\nSperrdatei entfernt. Executor Daemon startet in 5 Sekunden frisch neu...")
        if self.ops_token != TELEGRAM_BOT_TOKEN:
            await self.reporter.send_message("🟢 <b>NOTAUS AUFGEHOBEN</b>\nSperrdatei entfernt. Executor Daemon startet in 5 Sekunden frisch neu...")
            
        self.kill_event.set()

    async def _cmd_status(self):
        if not NT8_ENABLED:
            nt8_status = "DEAKTIVIERT"
        else:
            nt8_status = "VERBUNDEN" if self.nt8.connected else "GETRENNT"
        
        mt5_login_str = str(MT5_LOGIN)
        mt5_server_str = str(MT5_SERVER)
        if not MT5_ENABLED:
            mt5_status = "DEAKTIVIERT"
        else:
            mt5_status = "NICHT VERFÜGBAR"
            if MT5_AVAILABLE and MT5_LOGIN:
                await self.ftmo._ensure_connected()
                t_info = await asyncio.to_thread(mt5.terminal_info)
                if t_info and getattr(t_info, "connected", False):
                    mt5_status = "VERBUNDEN"
                else:
                    mt5_status = "GETRENNT"

        kill_switch_status = "AKTIV (GESPERRT)" if KILL_SWITCH_PATH.exists() else "INAKTIV (FREI)"
        
        pending_count = len(list(self.dir_pending.glob("*.json")))
        rejected_count = len(list(self.dir_rejected.glob("*.json")))
        
        darwinex_status_block = ""
        if EXECUTOR_USER == "admin" and not bool(self._load_darwinex_account_config()):
            dwx_snap_path = script_dir / "users" / "admin_darwinex" / "fleet_snapshot.json"
            dwx_snap_data = None
            if dwx_snap_path.exists():
                try:
                    with open(dwx_snap_path, 'r', encoding='utf-8') as f:
                        loaded_dwx = json.load(f)
                    if isinstance(loaded_dwx, dict):
                        dwx_snap_data = loaded_dwx
                except (PermissionError, OSError, json.JSONDecodeError, ValueError, TypeError):
                    dwx_snap_data = None
                except Exception:
                    dwx_snap_data = None

            if dwx_snap_data is None:
                darwinex_status_block = (
                    f"🦅 <b>MT5 DARWINEX (Autark)</b>\n"
                    f"Status: GETRENNT (Kein Snapshot vorhanden)\n\n"
                )
            else:
                dwx_age = None
                dwx_ts_raw = dwx_snap_data.get("updated_at") or dwx_snap_data.get("timestamp")
                if isinstance(dwx_ts_raw, str) and dwx_ts_raw.strip():
                    try:
                        dwx_ts_str = dwx_ts_raw.strip()
                        if dwx_ts_str.endswith(("Z", "z")):
                            dwx_ts_str = dwx_ts_str[:-1] + "+00:00"
                        dwx_dt = datetime.fromisoformat(dwx_ts_str)
                        if dwx_dt.tzinfo is None:
                            dwx_dt = dwx_dt.replace(tzinfo=timezone.utc)
                        dwx_age = (datetime.now(timezone.utc) - dwx_dt).total_seconds()
                    except (ValueError, TypeError):
                        dwx_age = None

                dwx_accounts = dwx_snap_data.get("accounts")
                dwx_acc = dwx_accounts.get("darwinex") if isinstance(dwx_accounts, dict) else None
                has_dwx_acc = isinstance(dwx_acc, dict) and bool(dwx_acc)

                if dwx_age is not None and dwx_age <= 180.0 and has_dwx_acc:
                    dwx_status_str = "VERBUNDEN" if dwx_acc.get("live_connected") is True else "GETRENNT (MT5 offline)"
                    dwx_login = str(dwx_acc.get("account_id") or "N/A").strip() or "N/A"
                    dwx_curr = str(dwx_acc.get("currency") or "EUR").strip() or "EUR"
                    try:
                        dwx_bal = float(dwx_acc.get("balance", 0.0) or 0.0)
                    except (ValueError, TypeError):
                        dwx_bal = 0.0
                    try:
                        dwx_eq = float(dwx_acc.get("equity", 0.0) or 0.0)
                    except (ValueError, TypeError):
                        dwx_eq = 0.0
                    darwinex_status_block = (
                        f"🦅 <b>MT5 DARWINEX (Autark)</b>\n"
                        f"Status: {dwx_status_str}\n"
                        f"Login: <code>{html.escape(dwx_login)}</code>\n"
                        f"Balance: {dwx_bal:,.2f} {html.escape(dwx_curr)}\n"
                        f"Equity: {dwx_eq:,.2f} {html.escape(dwx_curr)}\n\n"
                    )
                else:
                    if dwx_age is not None:
                        dwx_stale_status = f"VERALTET ({max(0, int(dwx_age))}s alt)"
                    else:
                        dwx_stale_status = "VERALTET"
                    if has_dwx_acc:
                        dwx_login = str(dwx_acc.get("account_id") or "N/A").strip() or "N/A"
                        dwx_curr = str(dwx_acc.get("currency") or "EUR").strip() or "EUR"
                        try:
                            dwx_bal = float(dwx_acc.get("balance", 0.0) or 0.0)
                        except (ValueError, TypeError):
                            dwx_bal = 0.0
                        try:
                            dwx_eq = float(dwx_acc.get("equity", 0.0) or 0.0)
                        except (ValueError, TypeError):
                            dwx_eq = 0.0
                        darwinex_status_block = (
                            f"🦅 <b>MT5 DARWINEX (Autark)</b>\n"
                            f"Status: {dwx_stale_status}\n"
                            f"Login: <code>{html.escape(dwx_login)}</code>\n"
                            f"Balance: {dwx_bal:,.2f} {html.escape(dwx_curr)}\n"
                            f"Equity: {dwx_eq:,.2f} {html.escape(dwx_curr)}\n\n"
                        )
                    else:
                        darwinex_status_block = (
                            f"🦅 <b>MT5 DARWINEX (Autark)</b>\n"
                            f"Status: {dwx_stale_status}\n\n"
                        )

        report = (
            f"📊 <b>SYSTEM STATUS</b>\n"
            f"Node: <code>{html.escape(NODE_ORIGIN)}</code>\n"
            f"Modus: <code>{html.escape(EXECUTOR_MODE)}</code>\n"
            f"Notaus: <b>{kill_switch_status}</b>\n\n"
            f"⚙️ <b>NINJATRADER 8</b>\n"
            f"Status: {nt8_status}\n"
            f"Host: <code>{html.escape(NT8_HOST)}:{NT8_PORT}</code>\n"
            f"Konto: <code>{html.escape(NT8_ACCOUNT)}</code>\n\n"
            f"⚙️ <b>METATRADER 5</b>\n"
            f"Status: {mt5_status}\n"
            f"Login: <code>{html.escape(mt5_login_str)}</code>\n"
            f"Server: <code>{html.escape(mt5_server_str)}</code>\n\n"
            f"{darwinex_status_block}"
            f"📂 <b>QUEUES</b>\n"
            f"Pending: {pending_count}\n"
            f"Rejected: {rejected_count}"
        )
        await self.ops_reporter.send_message(report)

    async def _cmd_fleet(self):
        apex_cfg, ftmo_cfg = self._load_lab_accounts_config()
        darwinex_cfg = self._load_darwinex_account_config()
        is_darwinex_daemon = (EXECUTOR_USER == "admin_darwinex") or bool(darwinex_cfg)

        nt8_check_str = f"{apex_cfg.get('_key', '')} {apex_cfg.get('name', '')} {apex_cfg.get('broker', '')} {apex_cfg.get('account_type', '')}".lower()
        nt8_account_type = "eod_futures" if any(kw in nt8_check_str for kw in ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")) else "apex"
        nt8_display_name = str(apex_cfg.get("name") or ("MFFU / EOD-Futures" if nt8_account_type == "eod_futures" else "Apex Account")).strip()

        # 1a. NT8-Futures-Block (nur wenn NT8_ENABLED aktiv und NT8_ACCOUNT gesetzt)
        apex_info = ""
        if NT8_ENABLED and NT8_ACCOUNT:
            apex_live = await self._resolve_live_risk_state(nt8_account_type, NT8_ACCOUNT)
            nt8_default_size = 100000.0 if nt8_account_type == "eod_futures" else 50000.0
            apex_size = apex_live.get("account_size", nt8_default_size)

            if nt8_account_type == "eod_futures":
                nt8_risk_gear = str(apex_cfg.get("risk_gear", "EVAL_TURBO")).strip().upper() or "EVAL_TURBO"
                nt8_raw_exec = str(apex_cfg.get("execution_mode", "SEMI_AUTO")).strip().upper() or "SEMI_AUTO"
                nt8_exec_mode = "SEMI_AUTO" if nt8_raw_exec == "LIVE_AUTO" else nt8_raw_exec

                if apex_live.get("live_connected"):
                    eq = apex_live.get("current_balance", 0.0)
                    hw = apex_live.get("high_watermark", 0.0)
                    d_pnl = apex_live.get("live_daily_pnl", 0.0)
                    md_buf = apex_live.get("max_dd_buffer", 0.0)
                    d_lim = float(apex_live.get("daily_loss_limit", 0.0))
                    d_buf = apex_live.get("daily_buffer", 0.0)
                    eff_buf = md_buf if d_lim <= 0.0 else min(d_buf, md_buf)

                    apex_info = (
                        f"🏎️ <b>{html.escape(nt8_display_name)} (EOD-Futures)</b>\n"
                        f"Konto: <code>{html.escape(NT8_ACCOUNT)}</code>\n"
                        f"Gang: <code>{html.escape(nt8_risk_gear)}</code> | Modus: <code>{html.escape(nt8_exec_mode)}</code>\n"
                        f"Equity: {eq:,.2f} USD\n"
                        f"High-Watermark: {hw:,.2f} USD\n"
                        f"Tages-PnL: {d_pnl:,.2f} USD\n"
                        f"Max-DD Puffer (Bottleneck): <b>{eff_buf:,.2f} USD</b>\n"
                    )
                else:
                    cfg_trail = float(apex_live.get("max_trailing_dd") or (apex_size * 0.03))
                    apex_info = (
                        f"🏎️ <b>{html.escape(nt8_display_name)} (EOD-Futures)</b>\n"
                        f"Konto: <code>{html.escape(NT8_ACCOUNT)}</code>\n"
                        f"Gang: <code>{html.escape(nt8_risk_gear)}</code> | Modus: <code>{html.escape(nt8_exec_mode)}</code>\n"
                        f"Status: Keine NT8 Live-Verbindung.\n"
                        f"Größe (Basis): {apex_size:,.2f} USD\n"
                        f"Max-DD (EOD Basis): {cfg_trail:,.2f} USD\n"
                    )
            else:
                if apex_live.get("live_connected"):
                    eq = apex_live.get("current_balance", 0.0)
                    hw = apex_live.get("high_watermark", 0.0)
                    d_pnl = apex_live.get("live_daily_pnl", 0.0)
                    d_buf = apex_live.get("daily_buffer", 0.0)
                    md_buf = apex_live.get("max_dd_buffer", 0.0)
                    eff_buf = min(d_buf, md_buf)

                    apex_info = (
                        f"🏎️ <b>APEX (Futures)</b>\n"
                        f"Konto: <code>{html.escape(NT8_ACCOUNT)}</code>\n"
                        f"Equity: {eq:,.2f} USD\n"
                        f"High-Watermark: {hw:,.2f} USD\n"
                        f"Tages-PnL: {d_pnl:,.2f} USD\n"
                        f"Max-DD Puffer: {md_buf:,.2f} USD\n"
                        f"Daily Puffer: {d_buf:,.2f} USD\n"
                        f"Bottleneck: <b>{eff_buf:,.2f} USD</b>\n"
                    )
                else:
                    cfg_trail = apex_size * 0.05
                    apex_info = (
                        f"🏎️ <b>APEX (Futures)</b>\n"
                        f"Konto: <code>{html.escape(NT8_ACCOUNT)}</code>\n"
                        f"Status: Keine NT8 Live-Verbindung.\n"
                        f"Größe (Basis): {apex_size:,.2f} USD\n"
                        f"Max DD (Basis): {cfg_trail:,.2f} USD\n"
                    )

        # 1b. Aktiver MT5-Block (dynamisch Darwinex vs. FTMO)
        mt5_acc_curr = "EUR"
        if is_darwinex_daemon:
            mt5_acc = str(MT5_LOGIN) if MT5_LOGIN > 0 else str(darwinex_cfg.get("broker_account_id") or darwinex_cfg.get("account_id") or "DARWINEX").strip()
            dwx_display_name = str(darwinex_cfg.get("name") or "Darwinex Account").strip()
            dwx_live = await self._resolve_live_risk_state("darwinex", mt5_acc)
            raw_dwx_info = dwx_live.get("raw_info") or {}
            mt5_acc_curr = str(raw_dwx_info.get("currency") or darwinex_cfg.get("currency") or "EUR").strip() or "EUR"

            if dwx_live.get("live_connected"):
                eq = float(dwx_live.get("current_balance", 0.0) or 0.0)
                bal = float(raw_dwx_info.get("balance", eq) or eq)
                d_pnl = float(dwx_live.get("live_daily_pnl", 0.0) or 0.0)
                md_buf = float(dwx_live.get("max_dd_buffer", 0.0) or 0.0)

                mt5_info = (
                    f"🦅 <b>{html.escape(dwx_display_name)} (Darwinex)</b>\n"
                    f"Konto: <code>{html.escape(mt5_acc)}</code>\n"
                    f"Balance: {bal:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Equity: {eq:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Tages-PnL: {d_pnl:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Max-DD Puffer: <b>{md_buf:,.2f} {html.escape(mt5_acc_curr)}</b>\n"
                )
            else:
                dwx_size = float(dwx_live.get("account_size", 10000.0) or 10000.0)
                dwx_dd = float(dwx_live.get("max_trailing_dd", dwx_size * 0.10) or (dwx_size * 0.10))
                mt5_info = (
                    f"🦅 <b>{html.escape(dwx_display_name)} (Darwinex)</b>\n"
                    f"Konto: <code>{html.escape(mt5_acc)}</code>\n"
                    f"Status: Keine MT5 Live-Verbindung.\n"
                    f"Größe (Basis): {dwx_size:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Max-DD (Basis): {dwx_dd:,.2f} {html.escape(mt5_acc_curr)}\n"
                )
        else:
            mt5_acc = str(MT5_LOGIN) if MT5_LOGIN > 0 else "FTMO"
            ftmo_live = await self._resolve_live_risk_state("ftmo", mt5_acc)
            raw_info = ftmo_live.get("raw_info") or {}
            mt5_acc_curr = str(raw_info.get("currency") or ftmo_cfg.get("currency") or "EUR").strip() or "EUR"

            if ftmo_live.get("live_connected"):
                eq = ftmo_live.get("current_balance", 0.0)
                d_pnl = ftmo_live.get("live_daily_pnl", 0.0)
                d_buf = ftmo_live.get("daily_buffer", 0.0)
                md_buf = ftmo_live.get("max_dd_buffer", 0.0)
                eff_buf = min(d_buf, md_buf)
                bal = raw_info.get("balance", eq)

                mt5_info = (
                    f"🌍 <b>FTMO (Forex)</b>\n"
                    f"Balance: {bal:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Equity: {eq:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Tages-PnL: {d_pnl:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Max-DD Puffer: {md_buf:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Daily Puffer: {d_buf:,.2f} {html.escape(mt5_acc_curr)}\n"
                    f"Bottleneck: <b>{eff_buf:,.2f} {html.escape(mt5_acc_curr)}</b>\n"
                )
            else:
                mt5_info = "🌍 <b>FTMO (Forex)</b>\nStatus: Keine MT5 Live-Verbindung.\n"

        # 1c. Zusätzlicher Darwinex-Snapshot-Block auf "admin"
        darwinex_autark_info = ""
        dwx_fresh_snap_data = None
        dwx_fresh_acc_snap = None
        if EXECUTOR_USER == "admin" and not is_darwinex_daemon:
            dwx_snap_path = script_dir / "users" / "admin_darwinex" / "fleet_snapshot.json"
            if dwx_snap_path.exists():
                try:
                    with open(dwx_snap_path, 'r', encoding='utf-8') as f:
                        dwx_snap_data = json.load(f)
                    if isinstance(dwx_snap_data, dict):
                        dwx_ts_str = dwx_snap_data.get("updated_at") or dwx_snap_data.get("timestamp")
                        if dwx_ts_str:
                            dwx_ts_clean = str(dwx_ts_str).strip()
                            if dwx_ts_clean.endswith(("Z", "z")):
                                dwx_ts_clean = dwx_ts_clean[:-1] + "+00:00"
                            dwx_dt = datetime.fromisoformat(dwx_ts_clean)
                            if dwx_dt.tzinfo is None:
                                dwx_dt = dwx_dt.replace(tzinfo=timezone.utc)
                            dwx_age = (datetime.now(timezone.utc) - dwx_dt).total_seconds()
                            if dwx_age <= 180.0:
                                dwx_fresh_snap_data = dwx_snap_data
                                dwx_acc_snap = (dwx_snap_data.get("accounts") or {}).get("darwinex")
                                if isinstance(dwx_acc_snap, dict) and dwx_acc_snap:
                                    dwx_fresh_acc_snap = dwx_acc_snap
                                    s_name = str(dwx_acc_snap.get("account_name") or "Darwinex").strip()
                                    s_id = str(dwx_acc_snap.get("account_id") or "").strip()
                                    s_curr = str(dwx_acc_snap.get("currency") or "EUR").strip() or "EUR"
                                    s_eq = float(dwx_acc_snap.get("equity", 0.0) or 0.0)
                                    s_dpnl = float(dwx_acc_snap.get("daily_pnl", 0.0) or 0.0)
                                    s_mdbuf = float(dwx_acc_snap.get("max_dd_buffer", 0.0) or 0.0)
                                    id_part = f" (<code>{html.escape(s_id)}</code>)" if (s_id and s_id.lower() not in s_name.lower()) else ""
                                    darwinex_autark_info = (
                                        f"🦅 <b>Darwinex (Autark)</b>\n"
                                        f"Konto: {html.escape(s_name)}{id_part}\n"
                                        f"Equity: {s_eq:,.2f} {html.escape(s_curr)}\n"
                                        f"Tages-PnL: {s_dpnl:,.2f} {html.escape(s_curr)}\n"
                                        f"Max-DD Puffer: <b>{s_mdbuf:,.2f} {html.escape(s_curr)}</b>\n"
                                    )
                except Exception as e:
                    logging.warning(f"Konnte Darwinex-Autark-Snapshot für /fleet nicht lesen: {e}")

        # 2. Offene Positionen: Journal laden & Live-Broker-Daten direkt abrufen
        journal_path = self._get_user_dir() / "trade_journal.csv"
        all_rows = []
        open_trades = []
        if journal_path.exists():
            with JournalLock(journal_path):
                try:
                    with open(journal_path, 'r', encoding='utf-8-sig') as f:
                        reader = csv.reader(f)
                        raw_rows = list(reader)
                    if raw_rows:
                        header = raw_rows[0]
                        all_rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                        open_trades = [r for r in all_rows if str(r.get("status", "")).strip().upper() == "OPEN"]
                except Exception as e:
                    logging.error(f"Fehler beim Lesen des Journals für /fleet: {e}")

        ftmo_positions = await self.ftmo.get_open_positions(mt5_acc) if (MT5_ENABLED and self.ftmo.connected) else None
        apex_positions = await self.nt8.get_open_positions(NT8_ACCOUNT) if (NT8_ENABLED and self.nt8.connected) else None

        trades_lines = []
        total_risk_eur = 0.0
        total_risk_usd = 0.0
        ftmo_risk_eur = 0.0
        darwinex_risk_eur = 0.0
        matched_journal_indices: set[int] = set()

        def _fmt_price_fleet(px: float, norm_sym: str, is_mt5_pos: bool) -> str:
            if px <= 0.0:
                return "n/a"
            ns = str(norm_sym or "").upper()
            if is_mt5_pos:
                if "JPY" in ns:
                    return f"{px:.3f}"
                if len(ns) == 6 and ns.isalpha() and not ns.startswith(("XAU", "XTI", "XAG", "XBR", "XPT", "XPD")):
                    return f"{px:.5f}"
                return f"{px:.2f}"
            if ns in ("M6E", "6E"):
                return f"{px:.5f}"
            return f"{px:.2f}"

        def _resolve_curr_sym(journal_row: dict | None, default_curr: str) -> str:
            if isinstance(journal_row, dict):
                raw_c = str(journal_row.get("currency", "")).strip()
                if raw_c in ("$", "USD"):
                    return "$"
                if raw_c in ("€", "EUR"):
                    return "€"
            return "$" if str(default_curr or "").strip().upper() in ("$", "USD") else "€"

        mt5_default_curr_sym = "$" if mt5_acc_curr.upper() in ("$", "USD") else "€"

        # 2a. MT5 Live-Positionen (FTMO / Darwinex)
        if ftmo_positions:
            for pos in ftmo_positions:
                if not isinstance(pos, dict):
                    continue
                pos_ticket = str(pos.get("ticket", "") or "").strip()
                pos_ident = str(pos.get("identifier", "") or "").strip()
                raw_pos_sym = str(pos.get("symbol", "") or "").strip()
                norm_pos_sym = _normalize_darwinex_symbol(raw_pos_sym) or raw_pos_sym.upper().split()[0].replace("=X", "")

                live_qty = _parse_float_safe(pos.get("volume"), fallback=0.0)
                live_price = _parse_float_safe(pos.get("price_current"), fallback=0.0)
                live_open_price = _parse_float_safe(pos.get("price_open"), fallback=0.0)
                live_sl = _parse_float_safe(pos.get("sl"), fallback=0.0)

                raw_dir = str(pos.get("direction", "") or "").strip().upper()
                if raw_dir in ("LONG", "BUY"):
                    pos_dir = "LONG"
                elif raw_dir in ("SHORT", "SELL"):
                    pos_dir = "SHORT"
                else:
                    pos_dir = "LONG" if int(pos.get("type", 0) or 0) == 0 else "SHORT"
                is_long = (pos_dir == "LONG")

                matched_idx = None
                matched_j = None
                # Primäre Zuordnung über Ticket / Identifier
                for idx, j_row in enumerate(open_trades):
                    if idx in matched_journal_indices:
                        continue
                    j_id = str(j_row.get("id", "")).strip()
                    if j_id and ((pos_ticket and j_id == pos_ticket) or (pos_ident and j_id == pos_ident)):
                        matched_idx = idx
                        matched_j = j_row
                        break

                # Sekundäre Zuordnung über normalisiertes Symbol
                if matched_j is None and norm_pos_sym:
                    for idx, j_row in enumerate(open_trades):
                        if idx in matched_journal_indices:
                            continue
                        j_sym_raw = str(j_row.get("symbol", "")).strip()
                        j_acc_up = str(j_row.get("account_name", "")).strip().upper()
                        j_is_mt5 = is_darwinex_daemon or ("=X" in j_sym_raw.upper()) or ("FTMO" in j_acc_up) or ("DARWINEX" in j_acc_up)
                        if not j_is_mt5:
                            continue
                        if _normalize_darwinex_symbol(j_sym_raw) == norm_pos_sym:
                            matched_idx = idx
                            matched_j = j_row
                            break

                if matched_idx is not None:
                    matched_journal_indices.add(matched_idx)

                j_entry = _parse_float_safe(matched_j.get("entry_price"), fallback=0.0) if matched_j else 0.0
                j_init_sl = _parse_float_safe(matched_j.get("sl_price"), fallback=0.0) if matched_j else 0.0
                j_cur_sl = _parse_float_safe(matched_j.get("current_sl"), fallback=0.0) if matched_j else 0.0

                ref_entry = j_entry if j_entry > 0.0 else live_open_price
                active_sl = live_sl if live_sl > 0.0 else (j_cur_sl if j_cur_sl > 0.0 else j_init_sl)

                curr_sym = _resolve_curr_sym(matched_j, mt5_default_curr_sym)
                pos_is_dwx = is_darwinex_daemon or (matched_j is not None and "DARWINEX" in str(matched_j.get("account_name", "")).upper())
                pos_acc_type = "darwinex" if pos_is_dwx else "ftmo"
                acc_display = self._resolve_account_display_name(
                    account_type=pos_acc_type,
                    account_id=mt5_acc,
                    account_name=str(matched_j.get("account_name", "") if matched_j else "")
                )

                # Offenes Restrisiko berechnen
                pos_risk = 0.0
                has_risk_val = False
                if ref_entry > 0.0 and active_sl > 0.0 and live_qty > 0.0:
                    has_risk_val = True
                    is_risk_free = (is_long and active_sl >= ref_entry) or (not is_long and active_sl <= ref_entry)
                    if is_risk_free:
                        pos_risk = 0.0
                    else:
                        pt_val = _parse_float_safe(matched_j.get("point_value"), fallback=0.0) if matched_j else 0.0
                        fx_rate = _parse_float_safe(matched_j.get("fx_rate"), fallback=1.0) if matched_j else 1.0
                        use_fx_div = not pos_is_dwx

                        if pos_is_dwx:
                            live_specs = None
                            try:
                                live_specs = await self.ftmo.get_symbol_specs(raw_pos_sym or norm_pos_sym)
                            except Exception:
                                live_specs = None
                            if isinstance(live_specs, dict) and _parse_float_safe(live_specs.get("trade_tick_value"), fallback=0.0) > 0.0 and _parse_float_safe(live_specs.get("trade_tick_size"), fallback=0.0) > 0.0:
                                pt_val = _parse_float_safe(live_specs.get("point_value_account_ccy"), fallback=pt_val)
                                fx_rate = 1.0
                                use_fx_div = False
                            else:
                                if pt_val <= 0.0:
                                    dwx_fb_pv = {"XAUUSD": 100.0, "XTIUSD": 100.0, "NDX": 1.0}
                                    if norm_pos_sym in dwx_fb_pv:
                                        pt_val = dwx_fb_pv[norm_pos_sym]
                                    elif len(norm_pos_sym) == 6 and norm_pos_sym.isalpha() and not norm_pos_sym.startswith(("XAU", "XTI", "XAG", "XBR", "XPT", "XPD")):
                                        pt_val = 100000.0
                                    else:
                                        pt_val = get_point_value(raw_pos_sym or norm_pos_sym, "Lot")
                                if pt_val == 100000.0 and norm_pos_sym in ("USDJPY", "USDCAD", "USDCHF", "EURJPY"):
                                    use_fx_div = True
                        else:
                            if pt_val <= 0.0:
                                pt_val = get_point_value(raw_pos_sym or norm_pos_sym, "Lot")
                            if matched_j is None and norm_pos_sym.endswith("USD") and fx_rate == 1.0:
                                if norm_pos_sym == "EURUSD" and ref_entry > 0.0:
                                    fx_rate = 1.0 / ref_entry
                                elif MT5_AVAILABLE and self.ftmo.connected:
                                    try:
                                        async with self.ftmo._mt5_lock:
                                            eurusd_sym = await self.ftmo._resolve_broker_symbol("EURUSD")
                                            eurusd_tick = await asyncio.to_thread(mt5.symbol_info_tick, eurusd_sym)
                                        if eurusd_tick is not None:
                                            e_px = float(getattr(eurusd_tick, "bid", 0.0) or getattr(eurusd_tick, "last", 0.0) or 0.0)
                                            if e_px > 0.0:
                                                fx_rate = 1.0 / e_px
                                    except Exception:
                                        pass

                        raw_diff = abs(ref_entry - active_sl)
                        eff_diff = get_effective_forex_risk_pts(norm_pos_sym, raw_diff, active_sl, fx_rate) if use_fx_div else raw_diff
                        pos_risk = round(eff_diff * live_qty * pt_val * fx_rate, 2)

                if has_risk_val:
                    if curr_sym == "$":
                        total_risk_usd += pos_risk
                    else:
                        total_risk_eur += pos_risk
                        if pos_is_dwx:
                            darwinex_risk_eur += pos_risk
                        else:
                            ftmo_risk_eur += pos_risk
                    risk_str = f"0.00 {curr_sym} (Risk-Free)" if pos_risk <= 0.0 else f"{pos_risk:.2f} {curr_sym}"
                else:
                    risk_str = "n/a"

                # R-Multiple aus Journal-Basis
                r_str = "n/a"
                if matched_j is not None and j_entry > 0.0 and j_init_sl > 0.0 and live_price > 0.0:
                    risk_per_unit = abs(j_entry - j_init_sl)
                    if risk_per_unit > 0.0:
                        curr_r = ((live_price - j_entry) / risk_per_unit) if is_long else ((j_entry - live_price) / risk_per_unit)
                        r_str = f"{curr_r:+.2f} R"

                qty_clean = self._format_qty_clean(live_qty)
                if matched_j is not None:
                    scope_view = dict(matched_j)
                    scope_view["position_size"] = str(live_qty)
                    scope_text = self._format_position_scope(scope_view, all_rows)
                else:
                    scope_text = f"⚠️ Nicht im Journal ({qty_clean})"

                price_str = _fmt_price_fleet(live_price, norm_pos_sym, True)
                sl_str = _fmt_price_fleet(active_sl, norm_pos_sym, True) if active_sl > 0.0 else "Kein SL"
                disp_sym = html.escape(raw_pos_sym or norm_pos_sym)
                trades_lines.append(
                    f"• <code>{disp_sym}</code> ({html.escape(pos_dir)}) auf <code>{html.escape(acc_display)}</code>\n"
                    f"  Position: <b>{html.escape(scope_text)}</b> | Kurs: {price_str} ({r_str}) | SL: {sl_str} | Risk: <b>{html.escape(risk_str)}</b>"
                )

        # 2b. NT8 Live-Positionen (Apex / EOD-Futures)
        if apex_positions:
            for pos in apex_positions:
                if not isinstance(pos, dict):
                    continue
                raw_pos_sym = str(pos.get("instrument") or pos.get("symbol") or "").strip()
                if not raw_pos_sym:
                    continue
                norm_pos_sym = self.nt8._resolve_micro_symbol(raw_pos_sym)

                raw_qty_val = pos.get("qty") if pos.get("qty") is not None else pos.get("quantity", 0.0)
                try:
                    signed_qty = float(str(raw_qty_val).strip())
                except (ValueError, TypeError):
                    signed_qty = 0.0
                live_qty = abs(signed_qty)

                live_price = 0.0
                for fld in ("price", "market_price", "last_price"):
                    cand = _parse_float_safe(pos.get(fld), fallback=0.0)
                    if cand > 0.0:
                        live_price = cand
                        break

                live_open_price = 0.0
                for fld in ("average_price", "avg_price", "entry_price", "price_open"):
                    cand = _parse_float_safe(pos.get(fld), fallback=0.0)
                    if cand > 0.0:
                        live_open_price = cand
                        break

                live_sl = 0.0
                for fld in ("sl", "stop_loss", "stop_price"):
                    cand = _parse_float_safe(pos.get(fld), fallback=0.0)
                    if cand > 0.0:
                        live_sl = cand
                        break

                matched_idx = None
                matched_j = None
                for idx, j_row in enumerate(open_trades):
                    if idx in matched_journal_indices:
                        continue
                    j_sym_raw = str(j_row.get("symbol", "")).strip()
                    j_acc_up = str(j_row.get("account_name", "")).strip().upper()
                    j_is_mt5 = ("=X" in j_sym_raw.upper()) or ("FTMO" in j_acc_up) or ("DARWINEX" in j_acc_up)
                    if j_is_mt5:
                        continue
                    if self.nt8._resolve_micro_symbol(j_sym_raw) == norm_pos_sym:
                        matched_idx = idx
                        matched_j = j_row
                        break

                if matched_idx is not None:
                    matched_journal_indices.add(matched_idx)

                raw_dir = str(pos.get("market_position") or pos.get("direction") or pos.get("side") or "").strip().upper()
                if raw_dir in ("LONG", "BUY"):
                    pos_dir = "LONG"
                elif raw_dir in ("SHORT", "SELL"):
                    pos_dir = "SHORT"
                elif signed_qty < 0.0:
                    pos_dir = "SHORT"
                elif matched_j is not None and str(matched_j.get("direction", "")).strip():
                    pos_dir = str(matched_j.get("direction", "")).strip().upper()
                else:
                    pos_dir = "LONG"
                is_long = (pos_dir == "LONG")

                j_entry = _parse_float_safe(matched_j.get("entry_price"), fallback=0.0) if matched_j else 0.0
                j_init_sl = _parse_float_safe(matched_j.get("sl_price"), fallback=0.0) if matched_j else 0.0
                j_cur_sl = _parse_float_safe(matched_j.get("current_sl"), fallback=0.0) if matched_j else 0.0

                ref_entry = j_entry if j_entry > 0.0 else live_open_price
                active_sl = live_sl if live_sl > 0.0 else (j_cur_sl if j_cur_sl > 0.0 else j_init_sl)

                curr_sym = _resolve_curr_sym(matched_j, "$")
                acc_display = self._resolve_account_display_name(
                    account_type=nt8_account_type,
                    account_id=NT8_ACCOUNT,
                    account_name=str(matched_j.get("account_name", "") if matched_j else "")
                )

                pos_risk = 0.0
                has_risk_val = False
                if ref_entry > 0.0 and active_sl > 0.0 and live_qty > 0.0:
                    has_risk_val = True
                    is_risk_free = (is_long and active_sl >= ref_entry) or (not is_long and active_sl <= ref_entry)
                    if is_risk_free:
                        pos_risk = 0.0
                    else:
                        pt_val = _parse_float_safe(matched_j.get("point_value"), fallback=0.0) if matched_j else 0.0
                        if pt_val <= 0.0:
                            pt_val = get_point_value(norm_pos_sym, "Micro")
                        fx_rate = _parse_float_safe(matched_j.get("fx_rate"), fallback=1.0) if matched_j else 1.0
                        pos_risk = round(abs(ref_entry - active_sl) * live_qty * pt_val * fx_rate, 2)

                if has_risk_val:
                    if curr_sym == "$":
                        total_risk_usd += pos_risk
                    else:
                        total_risk_eur += pos_risk
                        ftmo_risk_eur += pos_risk
                    risk_str = f"0.00 {curr_sym} (Risk-Free)" if pos_risk <= 0.0 else f"{pos_risk:.2f} {curr_sym}"
                else:
                    risk_str = "n/a"

                r_str = "n/a"
                if matched_j is not None and j_entry > 0.0 and j_init_sl > 0.0 and live_price > 0.0:
                    risk_per_unit = abs(j_entry - j_init_sl)
                    if risk_per_unit > 0.0:
                        curr_r = ((live_price - j_entry) / risk_per_unit) if is_long else ((j_entry - live_price) / risk_per_unit)
                        r_str = f"{curr_r:+.2f} R"

                qty_clean = self._format_qty_clean(live_qty)
                if matched_j is not None:
                    scope_view = dict(matched_j)
                    scope_view["position_size"] = str(live_qty)
                    scope_text = self._format_position_scope(scope_view, all_rows)
                else:
                    scope_text = f"⚠️ Nicht im Journal ({qty_clean})"

                price_str = _fmt_price_fleet(live_price, norm_pos_sym, False)
                sl_str = _fmt_price_fleet(active_sl, norm_pos_sym, False) if active_sl > 0.0 else "Kein SL"
                trades_lines.append(
                    f"• <code>{html.escape(norm_pos_sym)}</code> ({html.escape(pos_dir)}) auf <code>{html.escape(acc_display)}</code>\n"
                    f"  Position: <b>{html.escape(scope_text)}</b> | Kurs: {price_str} ({r_str}) | SL: {sl_str} | Risk: <b>{html.escape(risk_str)}</b>"
                )

        # 2c. Verbleibende offene Journal-Zeilen ohne zugeordnete Live-Broker-Position
        for idx, t in enumerate(open_trades):
            if idx in matched_journal_indices:
                continue
            t_sym_raw = str(t.get("symbol", "")).strip()
            t_dir = str(t.get("direction", "")).strip().upper()
            t_acc_raw = str(t.get("account_name", "")).strip()
            t_acc_up = t_acc_raw.upper()
            t_is_dwx = ("DARWINEX" in t_acc_up) or (EXECUTOR_USER == "admin_darwinex")
            t_is_mt5 = ("=X" in t_sym_raw.upper()) or ("FTMO" in t_acc_up) or t_is_dwx

            if t_is_dwx:
                t_acc_type = "darwinex"
            elif t_is_mt5:
                t_acc_type = "ftmo"
            else:
                t_acc_type = (
                    "eod_futures"
                    if any(kw in t_acc_up for kw in ("EOD_FUTURES", "EOD FUTURES", "EOD-FUTURES", "MFFU", "TRADEIFY"))
                    else nt8_account_type
                )

            acc_display = self._resolve_account_display_name(
                account_type=t_acc_type,
                account_id="",
                account_name=t_acc_raw
            )
            scope_text = self._format_position_scope(t, all_rows)
            c_sl = str(t.get("current_sl") or t.get("sl_price", "")).strip() or "n/a"
            t_curr_sym = _resolve_curr_sym(t, mt5_default_curr_sym if t_is_mt5 else "$")
            broker_connected = (ftmo_positions is not None) if t_is_mt5 else (apex_positions is not None)

            if broker_connected:
                trades_lines.append(
                    f"• <code>{html.escape(t_sym_raw)}</code> ({html.escape(t_dir)}) auf <code>{html.escape(acc_display)}</code>\n"
                    f"  Position: <b>{html.escape(scope_text)}</b> | SL: {html.escape(c_sl)} | <b>⚠️ Journal ohne Live-Position (Sync prüfen)</b>"
                )
            else:
                r_eur = _parse_float_safe(t.get("current_risk_eur"), fallback=0.0)
                if t_curr_sym == "$":
                    total_risk_usd += r_eur
                else:
                    total_risk_eur += r_eur
                    if t_is_dwx:
                        darwinex_risk_eur += r_eur
                    else:
                        ftmo_risk_eur += r_eur
                trades_lines.append(
                    f"• <code>{html.escape(t_sym_raw)}</code> ({html.escape(t_dir)}) auf <code>{html.escape(acc_display)}</code>\n"
                    f"  Position: <b>{html.escape(scope_text)}</b> | SL: {html.escape(c_sl)} | Risk: <b>{r_eur:.2f} {t_curr_sym}</b> <i>(Offline-Journal)</i>"
                )

        # 2d. Offene Darwinex-Positionen (Gleis 2, streng lesend aus users/admin_darwinex)
        if EXECUTOR_USER == "admin" and not is_darwinex_daemon:
            dwx_journal_path = script_dir / "users" / "admin_darwinex" / "trade_journal.csv"
            dwx_all_rows = []
            dwx_open_trades = []
            if dwx_journal_path.exists():
                with JournalLock(dwx_journal_path):
                    try:
                        with open(dwx_journal_path, 'r', encoding='utf-8-sig') as f:
                            reader = csv.reader(f)
                            dwx_raw_rows = list(reader)
                        if dwx_raw_rows:
                            dwx_header = dwx_raw_rows[0]
                            dwx_all_rows = [
                                dict(zip(dwx_header, line))
                                for line in dwx_raw_rows[1:]
                                if len(line) == len(dwx_header)
                            ]
                            dwx_open_trades = [
                                r for r in dwx_all_rows
                                if str(r.get("status", "")).strip().upper() == "OPEN"
                            ]
                    except Exception as e:
                        logging.error(f"Fehler beim Lesen des Darwinex-Journals für /fleet: {e}")

            dwx_has_fresh_snap = isinstance(dwx_fresh_snap_data, dict)
            dwx_live_prices = dwx_fresh_snap_data.get("live_prices", {}) if dwx_has_fresh_snap else {}
            if not isinstance(dwx_live_prices, dict):
                dwx_live_prices = {}

            for dwx_row in dwx_open_trades:
                dwx_sym_raw = str(dwx_row.get("symbol", "")).strip()
                dwx_norm_sym = _normalize_darwinex_symbol(dwx_sym_raw) or dwx_sym_raw.upper().split()[0].replace("=X", "")

                dwx_dir_raw = str(dwx_row.get("direction", "")).strip().upper()
                if dwx_dir_raw in ("LONG", "BUY"):
                    dwx_dir = "LONG"
                elif dwx_dir_raw in ("SHORT", "SELL"):
                    dwx_dir = "SHORT"
                else:
                    dwx_dir = dwx_dir_raw or "LONG"
                dwx_is_long = (dwx_dir == "LONG")

                dwx_acc_raw = str(dwx_row.get("account_name", "")).strip()
                if not dwx_acc_raw or dwx_acc_raw.upper() in ("AUTO_ROUTED", "DEMO_SPOOLER", "AUTO", "UNKNOWN", "NONE", "NULL"):
                    dwx_acc_display = str((dwx_fresh_acc_snap or {}).get("account_name") or "Darwinex").strip()
                else:
                    dwx_acc_display = dwx_acc_raw

                dwx_scope_text = self._format_position_scope(dwx_row, dwx_all_rows)

                dwx_entry = _parse_float_safe(dwx_row.get("entry_price"), fallback=0.0)
                dwx_init_sl = _parse_float_safe(dwx_row.get("sl_price"), fallback=0.0)
                dwx_cur_sl = _parse_float_safe(dwx_row.get("current_sl"), fallback=0.0)
                dwx_active_sl = dwx_cur_sl if dwx_cur_sl > 0.0 else dwx_init_sl

                if dwx_has_fresh_snap:
                    dwx_live_px = 0.0
                    dwx_r_str = "n/a"
                    px_entry = dwx_live_prices.get(dwx_norm_sym)
                    if not isinstance(px_entry, dict) and dwx_sym_raw:
                        px_entry = dwx_live_prices.get(dwx_sym_raw) or dwx_live_prices.get(dwx_sym_raw.upper())
                    if isinstance(px_entry, dict):
                        if dwx_is_long:
                            dwx_live_px = _parse_float_safe(px_entry.get("bid"), fallback=0.0)
                        else:
                            dwx_live_px = _parse_float_safe(px_entry.get("ask"), fallback=0.0)
                        if dwx_live_px <= 0.0:
                            dwx_live_px = _parse_float_safe(px_entry.get("last"), fallback=0.0)

                    if dwx_entry > 0.0 and dwx_init_sl > 0.0 and dwx_live_px > 0.0:
                        dwx_risk_unit = abs(dwx_entry - dwx_init_sl)
                        if dwx_risk_unit > 0.0:
                            dwx_curr_r = (
                                ((dwx_live_px - dwx_entry) / dwx_risk_unit)
                                if dwx_is_long
                                else ((dwx_entry - dwx_live_px) / dwx_risk_unit)
                            )
                            dwx_r_str = f"{dwx_curr_r:+.2f} R"

                    dwx_px_str = _fmt_price_fleet(dwx_live_px, dwx_norm_sym, True)
                    dwx_kurs_str = f"{dwx_px_str} ({dwx_r_str})"
                else:
                    dwx_kurs_str = "n/a <i>(Snapshot offline/veraltet)</i>"

                dwx_is_risk_free = (
                    dwx_entry > 0.0
                    and dwx_active_sl > 0.0
                    and (
                        (dwx_is_long and dwx_active_sl >= dwx_entry)
                        or (not dwx_is_long and dwx_active_sl <= dwx_entry)
                    )
                )
                if dwx_is_risk_free:
                    dwx_risk_val = 0.0
                else:
                    raw_dwx_curr_risk = str(dwx_row.get("current_risk_eur", "") or "").strip()
                    if raw_dwx_curr_risk != "":
                        try:
                            dwx_risk_val = max(0.0, round(float(raw_dwx_curr_risk), 2))
                        except (ValueError, TypeError):
                            dwx_risk_val = round(_parse_float_safe(dwx_row.get("planned_risk_eur"), fallback=0.0), 2)
                    else:
                        dwx_risk_val = round(_parse_float_safe(dwx_row.get("planned_risk_eur"), fallback=0.0), 2)

                if dwx_risk_val <= 0.0:
                    dwx_risk_val = 0.0
                    dwx_risk_str = "0.00 € (Risk-Free)"
                else:
                    dwx_risk_str = f"{dwx_risk_val:.2f} €"

                darwinex_risk_eur += dwx_risk_val
                total_risk_eur += dwx_risk_val

                dwx_sl_str = _fmt_price_fleet(dwx_active_sl, dwx_norm_sym, True) if dwx_active_sl > 0.0 else "Kein SL"
                dwx_disp_sym = html.escape(dwx_sym_raw or dwx_norm_sym)
                trades_lines.append(
                    f"• [DARWINEX] <code>{dwx_disp_sym}</code> ({html.escape(dwx_dir)}) auf <code>{html.escape(dwx_acc_display)}</code>\n"
                    f"  Position: <b>{html.escape(dwx_scope_text)}</b> | Kurs: {dwx_kurs_str} | SL: {dwx_sl_str} | Risk: <b>{html.escape(dwx_risk_str)}</b>"
                )

            if dwx_has_fresh_snap and isinstance(dwx_fresh_acc_snap, dict):
                raw_dwx_cnt = dwx_fresh_acc_snap.get("open_positions_count")
                if raw_dwx_cnt is not None and not isinstance(raw_dwx_cnt, bool):
                    try:
                        dwx_snap_open_cnt = int(raw_dwx_cnt)
                    except (ValueError, TypeError):
                        dwx_snap_open_cnt = None
                    if dwx_snap_open_cnt is not None and dwx_snap_open_cnt != len(dwx_open_trades):
                        trades_lines.append(
                            f"• [DARWINEX] ⚠️ <i>Sync-Hinweis: Broker meldet {dwx_snap_open_cnt} offene Position(en), "
                            f"Journal zeigt {len(dwx_open_trades)} (Sync prüfen)</i>"
                        )

        trades_info = "\n".join(trades_lines) + "\n" if trades_lines else "Keine offenen Positionen.\n"

        account_blocks = [blk for blk in (apex_info, mt5_info, darwinex_autark_info) if blk]
        accounts_section = "\n".join(account_blocks)
        if accounts_section:
            accounts_section += "\n"

        report = (
            f"📋 <b>FLEET STATUS</b>\n\n"
            f"{accounts_section}"
            f"💼 <b>OFFENE POSITIONEN (Live-Broker &amp; Journal)</b>\n"
            f"{trades_info}\n"
            f"Gesamtes Restrisiko (EUR): <b>{total_risk_eur:.2f} €</b>\n"
            f"Gesamtes Restrisiko (USD): <b>{total_risk_usd:.2f} $</b>\n"
            f"EUR-Aufschlüsselung: FTMO {ftmo_risk_eur:.2f} € | Darwinex {darwinex_risk_eur:.2f} €"
        )

        await self.ops_reporter.send_message(report)

    async def _cmd_kill_arm(self):
        import time
        self.kill_confirm_deadline = time.monotonic() + 30.0
        logging.critical("NOTBREMSE SCHARFGESCHALTET via Telegram. Warte auf /kill_confirm...")
        await self.ops_reporter.send_message(
            "⚠️ <b>KRITISCH: NOTBREMSE SCHARFGESCHALTET</b>\n"
            "Bitte bestätige den Systemabbruch innerhalb von 30 Sekunden mit dem Befehl:\n"
            "<code>/kill_confirm</code>"
        )
        
    async def _cmd_kill_confirm(self):
        import time
        if self.kill_confirm_deadline <= 0.0 or time.monotonic() > self.kill_confirm_deadline:
            self.kill_confirm_deadline = 0.0
            await self.ops_reporter.send_message("Das Zeitfenster für /kill_confirm ist abgelaufen oder wurde nicht initiiert. Bitte sende zuerst <code>/kill</code>.")
            return
            
        self.kill_confirm_deadline = 0.0
        self.kill_in_progress = True
        
        try:
            with open(KILL_SWITCH_PATH, "w") as f:
                f.write(f"TELEGRAM KILL SWITCH TRIGGERED AT {datetime.now(timezone.utc).isoformat()}")
        except Exception as e:
            logging.error(f"Fehler beim Schreiben des Kill-Switch: {e}")
            
        ftmo_acc = str(MT5_LOGIN) if MT5_LOGIN > 0 else "FTMO"
        res = await asyncio.gather(
            self.nt8.flatten_account(NT8_ACCOUNT),
            self.ftmo.flatten_account(ftmo_acc),
            return_exceptions=True
        )
        nt8_res = res[0] if not isinstance(res[0], Exception) else f"Fehler: {res[0]}"
        mt5_res = res[1] if not isinstance(res[1], Exception) else f"Fehler: {res[1]}"
        
        journal_path = self._get_user_dir() / "trade_journal.csv"
        closed_count = 0
        if journal_path.exists():
            with JournalLock(journal_path):
                with open(journal_path, 'r', encoding='utf-8-sig') as f:
                    reader = csv.reader(f)
                    raw_rows = list(reader)
                if raw_rows:
                    header = raw_rows[0]
                    rows = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                    for r in rows:
                        if str(r.get("status")).strip().upper() == "OPEN":
                            r["status"] = "CLOSED"
                            r["exit_date"] = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M")
                            r["exit_reason"] = "KILL_SWITCH_EMERGENCY"
                            r["current_risk_eur"] = "0.00"
                            ep = str(r.get("exit_price", "")).strip()
                            if not ep:
                                csl = str(r.get("current_sl", "")).strip()
                                r["exit_price"] = csl if csl else str(r.get("entry_price", "")).strip()
                            closed_count += 1
                            
                    tmp_path = journal_path.with_suffix(".tmp")
                    with open(tmp_path, 'w', newline='', encoding='utf-8') as f:
                        writer = csv.DictWriter(f, fieldnames=header)
                        writer.writeheader()
                        writer.writerows(rows)
                    tmp_path.replace(journal_path)
                    self._trigger_journal_telemetry_push()
                    
        report = (
            f"🚨 <b>Dämon (INVARIX) · Notaus</b>\n"
            f"Sperrdatei: <code>{html.escape(str(KILL_SWITCH_PATH.name))}</code> AKTIV\n"
            f"NT8 Flatten: {html.escape(str(nt8_res))}\n"
            f"MT5 Flatten: {html.escape(str(mt5_res))}\n"
            f"Journal: {closed_count} offene Trades als CLOSED markiert.\n\n"
            f"Daemon bleibt im Standby. Wiederaufnahme per <code>/unlock</code>."
        )
        await self.ops_reporter.send_message(report)
        if self.ops_token != TELEGRAM_BOT_TOKEN:
            await self.reporter.report_step_4_alert(f"<b>TELEGRAM KILL SWITCH BESTÄTIGT</b>\n{closed_count} Trades geschlossen. System friert ein.")
            
        self.lockdown_notified = True
        self.kill_in_progress = False

async def run_daemon():
    """
    Stellt den permanenten 24/7-Produktionsbetrieb sicher:
    - Initialisiert den ExecutorDaemon
    - Verbindet beide Broker-Adapter (NinjaTraderAdapter & FTMOBrokerAdapter)
    - Startet watch_signal_queue(), kill_switch_watcher() und ghost_order_guard()
    - Fängt SIGINT / SIGTERM / KeyboardInterrupt für einen sauberen Graceful Shutdown ab.
    """
    logging.info("================================================================================")
    logging.info("STARTE INVARIX EXECUTOR DAEMON (24/7 PRODUKTIV-DIENSTMODUS)")
    logging.info("================================================================================")

    daemon = ExecutorDaemon()
    daemon._cleanup_fleet_snapshot()
    loop = asyncio.get_running_loop()

    def _handle_os_signal(sig_name: str):
        if not daemon.kill_event.is_set():
            logging.warning(f"Betriebssystem-Signal '{sig_name}' empfangen. Leite Graceful Shutdown ein...")
            loop.call_soon_threadsafe(daemon.kill_event.set)

    # Betriebssystem-Signale (SIGINT / SIGTERM) plattformübergreifend registrieren
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_os_signal, sig.name)
        except (NotImplementedError, RuntimeError):
            # Windows-Fallback für ProactorEventLoop / SelectorEventLoop
            signal.signal(sig, lambda s, f, name=sig.name: _handle_os_signal(name))

    # Aktivierte Broker-Adapter initial verbinden
    nt8_connected = await daemon.nt8.connect() if NT8_ENABLED else False
    ftmo_connected = await daemon.ftmo.connect() if MT5_ENABLED else False
    nt8_label = "DISABLED" if not NT8_ENABLED else ("CONNECTED" if nt8_connected else "STANDBY/RECONNECTING")
    mt5_label = "DISABLED" if not MT5_ENABLED else ("CONNECTED" if ftmo_connected else "STANDBY/RECONNECTING")
    logging.info(
        f"Adapter-Status [{EXECUTOR_USER}] -> NinjaTrader 8: {nt8_label} | MT5: {mt5_label}"
    )

    # Permanente Hintergrund-Dienste starten
    service_tasks = [
        asyncio.create_task(daemon.watch_signal_queue(), name="watch_signal_queue"),
        asyncio.create_task(daemon.kill_switch_watcher(), name="kill_switch_watcher"),
        asyncio.create_task(daemon.ghost_order_guard(), name="ghost_order_guard"),
        asyncio.create_task(daemon.position_exit_sync_guard(), name="position_exit_sync_guard"),
    ]
    if OPS_LISTENER_ENABLED:
        service_tasks.append(
            asyncio.create_task(daemon.telegram_ops_listener(), name="telegram_ops_listener")
        )
    logging.info(
        f"Alle {len(service_tasks)} Hintergrund-Dienste aktiv "
        f"(OPS_LISTENER_ENABLED={OPS_LISTENER_ENABLED}). Daemon läuft im permanenten 24/7-Modus."
    )
    daemon._trigger_journal_telemetry_push()
    try:
        # Prozess dauerhaft aktiv halten, bis kill_event durch Signal oder Kill-Switch ausgelöst wird
        await daemon.kill_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        logging.warning("Direkte Unterbrechung erkannt. Setze kill_event...")
        daemon.kill_event.set()
    finally:
        logging.info("Graceful Shutdown: Stoppe Hintergrund-Dienste...")
        daemon.kill_event.set()

        done, pending = await asyncio.wait(service_tasks, timeout=10.0)
        for task in pending:
            logging.warning(f"Hintergrund-Task '{task.get_name()}' noch aktiv – erzwinge Abbruch.")
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        logging.info("Graceful Shutdown: Trenne Socket- und Terminal-Verbindungen...")
        if hasattr(daemon.nt8, "disconnect"):
            await daemon.nt8.disconnect()
        if hasattr(daemon.ftmo, "disconnect"):
            await daemon.ftmo.disconnect()
        await daemon._close_telemetry_session()

        daemon._cleanup_fleet_snapshot()

        logging.info("INVARIX EXECUTOR DAEMON vollständig und sauber beendet.")


async def run_test_battery():
    """Asynchrone 6-Stufen-Testbatterie laut Spezifikation."""
    daemon = ExecutorDaemon()
    daemon._telemetry_enabled = False
    await daemon.nt8.connect()
    logging.info("--- STARTING TEST 0: MT5 Connection Test ---")
    mt5_connected = await daemon.ftmo.connect()
    if mt5_connected:
        pos = await daemon.ftmo.get_open_positions("FTMO_100K_01")
        logging.info(f"Test 0: MT5 erfolgreich verbunden. {len(pos)} offene Positionen ausgelesen.")
    else:
        logging.warning("Test 0: MT5 Verbindung fehlgeschlagen (DRY_RUN Fallback aktiv).")

    # Hintergrund-Tasks starten
    watcher_task = asyncio.create_task(daemon.kill_switch_watcher())
    guard_task = asyncio.create_task(daemon.ghost_order_guard())
    spooler_task = asyncio.create_task(daemon.watch_signal_queue())

    # --- Symbol Mapping Assertions ---
    assert daemon.nt8._resolve_micro_symbol("NQ=F") == "MNQ", "Symbol mapping failed for NQ=F"
    assert daemon.nt8._resolve_micro_symbol("MNQ=F") == "MNQ", "Symbol mapping failed for MNQ=F"
    assert daemon.nt8._resolve_micro_symbol("NQ") == "MNQ", "Symbol mapping failed for NQ"
    assert daemon.nt8._resolve_micro_symbol("CL=F") == "MCL", "Symbol mapping failed for CL=F"
    assert daemon.nt8._resolve_micro_symbol("MCL=F") == "MCL", "Symbol mapping failed for MCL=F"
    assert daemon.nt8._resolve_micro_symbol("CL") == "MCL", "Symbol mapping failed for CL"
    assert daemon.nt8._resolve_micro_symbol("GC=F") == "MGC", "Symbol mapping failed for GC=F"
    assert daemon.nt8._resolve_micro_symbol("MGC=F") == "MGC", "Symbol mapping failed for MGC=F"
    assert daemon.nt8._resolve_micro_symbol("6E=F") == "M6E", "Symbol mapping failed for 6E=F"
    assert daemon.nt8._resolve_micro_symbol("M6E=F") == "M6E", "Symbol mapping failed for M6E=F"
    assert daemon.nt8._resolve_micro_symbol("6E") == "M6E", "Symbol mapping failed for 6E"
    logging.info("Test 0b: NinjaTraderAdapter Symbol-Mapping Assertions erfolgreich.")

    test_nt8_account = NT8_ACCOUNT or "DEMO_TEST_ACC"
    logging.info("--- STARTING TEST 1: Apex MNQ Long (Einzelkonto) ---")
    await daemon.process_signal("apex", test_nt8_account, "MNQ", "LONG", 1, 31230.0, 31200.0, 31290.0, current_price=31230.0, score=60, setup_type="SETUP_B", is_fleet=False, balance=51500.0, trailing_threshold=49000.0)

    logging.info("--- STARTING TEST 2: FTMO EURUSD Long (Dynamische Tick-Ausführung) ---")
    await daemon.process_signal("ftmo", "FTMO_100K_01", "EURUSD=X", "LONG", 2.5, 1.0850, 1.0820, 1.0910, current_price=1.0850, score=70, setup_type="SETUP_B", balance=100000.0, account_size=100000.0, daily_buffer=4000.0, max_dd_buffer=8000.0)

    logging.info("--- STARTING TEST 3: RESONO Veto (Blockiert) ---")
    # Simulation eines Vetos durch Manipulation des lokalen Mocks für diesen Testlauf
    global evaluate_ftmo_risk
    evaluate_ftmo_risk = lambda *args, **kwargs: {"status": "MUTED_DAILY_LIMIT", "allowed": False, "status_code": "MUTED_DAILY_LIMIT", "ui_reason": "Puffer erschöpft", "info": "Puffer erschöpft"}
    await daemon.process_signal("ftmo", "FTMO_100K_02", "GBPUSD", "SHORT", 1.0, 1.2500, 1.2520, 1.2400)

    logging.info("--- STARTING TEST 4: Ghost-Order Guard Säuberung ---")
    # Direkter Aufruf der Reporter-Methode zur Simulation der Guard-Aktion
    await daemon.reporter.report_step_3_ghost("APEX_50K_01", "TRD-99998888")

    logging.info("--- STARTING TEST 5: Signal Spooler Queue Test ---")
    test_signal = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "account_type": "apex",
        "account_id": "DEMO_SPOOLER",
        "symbol": "NQ=F",
        "direction": "SHORT",
        "qty": 1,
        "entry": 31230.0,
        "sl": 31260.0,
        "tp": 31170.0,
        "score": 85,
        "setup_type": "SETUP_A",
        "balance": 52000.0,
        "trailing_threshold": 49000.0
    }
    unique_sig_name = f"sig_test_{uuid.uuid4().hex[:8]}.json"
    signal_file = daemon.dir_pending / unique_sig_name
    with open(signal_file, "w", encoding="utf-8") as f:
        json.dump(test_signal, f, indent=4)

    await asyncio.sleep(2.0)
    logging.info(f"Test 5: Signal Spooler hat die Datei abgearbeitet (in pending existiert: {signal_file.exists()})")

    logging.info("--- STARTING TEST 6: Signal Spooler MODIFY_STOP Test ---")
    journal_path = daemon._get_user_dir() / "trade_journal.csv"
    has_open_mnq = False
    if journal_path.exists():
        try:
            with open(journal_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if str(row.get("status")).strip().upper() == "OPEN" and "MNQ" in str(row.get("symbol")).upper():
                        has_open_mnq = True
                        break
        except Exception:
            pass

    if not has_open_mnq:
        logging.info("Test 6: Seede synthetischen OPEN MNQ-Trade für isolierten Wochenend-Test...")
        seed_payload = {
            "broker_order_id": "TEST_SEED_12345",
            "account_name": test_nt8_account,
            "symbol": "MNQ",
            "direction": "Short",
            "execution_price": 31230.0,
            "sl_price": 31260.0,
            "tp_price": 31170.0,
            "qty": 1,
            "username": EXECUTOR_USER
        }
        daemon._write_to_journal(seed_payload)

    test_modify_signal = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "action": "MODIFY_STOP",
        "account_type": "apex",
        "account_id": test_nt8_account,
        "symbol": "MNQ",
        "new_sl": 31240.0,
        "username": EXECUTOR_USER
    }
    
    unique_mod_name = f"sig_mod_{uuid.uuid4().hex[:8]}.json"
    mod_file = daemon.dir_pending / unique_mod_name
    
    try:
        with open(mod_file, "w", encoding="utf-8") as f:
            json.dump(test_modify_signal, f, indent=4)

        await asyncio.sleep(3.0)
        
        exec_file = daemon.dir_executed / unique_mod_name
        rej_file = daemon.dir_rejected / unique_mod_name
        
        if exec_file.exists():
            logging.info("Test 6: MODIFY_STOP erfolgreich abgearbeitet und nach 03_executed verschoben!")
        elif rej_file.exists():
            try:
                with open(rej_file, 'r', encoding='utf-8') as f:
                    rej_data = json.load(f)
                rej_reason = str(rej_data.get("rejection_reason", "")).upper()
                if "NO_ACTIVE_POSITION" in rej_reason or "MARKET_CLOSED" in rej_reason or "REJECTED" in rej_reason:
                    logging.info(f"Test 6: MODIFY_STOP technisch erfolgreich (Gateway wies korrekt wegen Marktschluss/fehlender Position ab: {rej_reason}).")
                else:
                    logging.warning(f"Test 6: Unerwartete Ablehnung in 04_rejected gefunden: {rej_reason}")
            except Exception as e:
                logging.warning(f"Test 6: Konnte Rejection-JSON nicht lesen: {e}")
        else:
            logging.warning("Test 6: Datei weder in 03_executed noch in 04_rejected gefunden (Timeout oder Fehler).")
    finally:
        if journal_path.exists():
            try:
                with open(journal_path, 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    raw_rows = list(reader)
                if raw_rows:
                    header = raw_rows[0]
                    rows_dict = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                    clean_rows = [r for r in rows_dict if str(r.get("id", "")) != "TEST_SEED_12345"]
                    
                    if len(clean_rows) < len(rows_dict):
                        tmp_journal = journal_path.with_suffix(".tmp")
                        with open(tmp_journal, 'w', newline='', encoding='utf-8') as f:
                            writer = csv.DictWriter(f, fieldnames=header)
                            writer.writeheader()
                            writer.writerows(clean_rows)
                        tmp_journal.replace(journal_path)
                        logging.info("Test 6: Temporärer Test-Seed TEST_SEED_12345 atomar aus dem Journal entfernt.")
            except Exception as e:
                logging.error(f"Test 6: Fehler beim Journal-Teardown: {e}")
                
    logging.info("--- STARTING TEST 7: FLATTEN_POSITION ---")
    try:
        # Seede synthetischen Trade
        seed_payload = {
            "broker_order_id": "TEST_FLATTEN_99999",
            "account_name": test_nt8_account,
            "symbol": "MNQ",
            "direction": "LONG",
            "execution_price": 31200.0,
            "sl_price": 31100.0,
            "tp_price": 31300.0,
            "qty": 1,
            "username": EXECUTOR_USER
        }
        daemon._write_to_journal(seed_payload)

        test_flatten_signal = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "FLATTEN_POSITION",
            "account_type": "apex",
            "account_id": test_nt8_account,
            "symbol": "MNQ",
            "trade_id": "TEST_FLATTEN_99999",
            "exit_reason": "TEST_EOD_FLATTEN",
            "username": EXECUTOR_USER
        }
        
        unique_flat_name = f"sig_flat_{uuid.uuid4().hex[:8]}.json"
        flat_file = daemon.dir_pending / unique_flat_name
        
        with open(flat_file, "w", encoding="utf-8") as f:
            json.dump(test_flatten_signal, f, indent=4)

        await asyncio.sleep(4.0)
        
        exec_file = daemon.dir_executed / unique_flat_name
        rej_file = daemon.dir_rejected / unique_flat_name
        
        if exec_file.exists():
            logging.info("Test 7: FLATTEN_POSITION erfolgreich verarbeitet (in 03_executed).")
        elif rej_file.exists():
            with open(rej_file, 'r', encoding='utf-8') as f:
                rej_data = json.load(f)
            logging.info(f"Test 7: FLATTEN_POSITION technisch abgeschlossen (Gateway Reject/ALREADY_FLAT: {rej_data.get('rejection_reason', '')}).")
        else:
            logging.warning("Test 7: Timeout bei FLATTEN_POSITION.")

    finally:
        if journal_path.exists():
            with JournalLock(journal_path):
                with open(journal_path, 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    raw_rows = list(reader)
                if raw_rows:
                    header = raw_rows[0]
                    rows_dict = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                    clean_rows = [r for r in rows_dict if str(r.get("id", "")) != "TEST_FLATTEN_99999"]
                    
                    tmp_journal = journal_path.with_suffix(".tmp")
                    with open(tmp_journal, 'w', newline='', encoding='utf-8') as f:
                        writer = csv.DictWriter(f, fieldnames=header)
                        writer.writeheader()
                        writer.writerows(clean_rows)
                    tmp_journal.replace(journal_path)
                    logging.info("Test 7: Temporärer Test-Seed TEST_FLATTEN_99999 restlos aus dem Journal entfernt.")

    logging.info("--- STARTING TEST 7b: FLATTEN_POSITION Netto-Deal-PnL (MT5 Mock) ---")
    orig_t7b_flatten = daemon.ftmo.flatten_position
    orig_t7b_report = daemon.reporter.report_step_flatten
    t7b_reported = []
    t7b_flat_name = f"sig_flat_netpnl_{uuid.uuid4().hex[:8]}.json"

    async def _mock_t7b_flatten_position(account_id: str, symbol: str, order_id: str = "", **kwargs) -> dict:
        return {
            "status": "FILLED",
            "price": 1.2750,
            "qty": 0.5,
            "ticket": 777771,
            "has_net_pnl": True,
            "net_pnl": 44.15,
        }

    async def _mock_t7b_report_step_flatten(account_id: str, symbol: str, exit_price: float, exit_reason: str, pnl_str: str):
        t7b_reported.append((account_id, symbol, exit_price, exit_reason, pnl_str))

    try:
        daemon.ftmo.flatten_position = _mock_t7b_flatten_position
        daemon.reporter.report_step_flatten = _mock_t7b_report_step_flatten

        t7b_seed_payload = {
            "broker_order_id": "TEST_FLATTEN_NETPNL_77777",
            "account_name": "FTMO_TEST",
            "symbol": "GBPUSD=X",
            "direction": "LONG",
            "execution_price": 1.2700,
            "sl_price": 1.2650,
            "tp_price": 1.2800,
            "qty": 0.5,
            "username": EXECUTOR_USER
        }
        daemon._write_to_journal(t7b_seed_payload)

        t7b_signal = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "FLATTEN_POSITION",
            "account_type": "ftmo",
            "account_id": "FTMO_TEST",
            "symbol": "GBPUSD=X",
            "trade_id": "TEST_FLATTEN_NETPNL_77777",
            "exit_reason": "TEST_NET_PNL_FLATTEN",
            "username": EXECUTOR_USER
        }
        t7b_flat_file = daemon.dir_pending / t7b_flat_name
        t7b_flat_tmp = t7b_flat_file.with_suffix(".tmp")
        with open(t7b_flat_tmp, "w", encoding="utf-8") as f:
            json.dump(t7b_signal, f, indent=4)
        t7b_flat_tmp.replace(t7b_flat_file)

        t7b_exec_file = daemon.dir_executed / t7b_flat_name
        for _ in range(20):
            if t7b_exec_file.exists():
                break
            await asyncio.sleep(0.25)

        assert t7b_exec_file.exists(), "Test 7b: Netto-PnL FLATTEN_POSITION wurde nicht nach 03_executed verschoben!"

        t7b_row = None
        if journal_path.exists():
            with JournalLock(journal_path):
                with open(journal_path, 'r', encoding='utf-8-sig') as f:
                    for row in csv.DictReader(f):
                        if str(row.get("id", "")).strip() == "TEST_FLATTEN_NETPNL_77777":
                            t7b_row = row
                            break

        assert t7b_row is not None, "Test 7b: Temporärer Journal-Eintrag TEST_FLATTEN_NETPNL_77777 nicht gefunden!"
        assert str(t7b_row.get("status", "")).strip().upper() == "CLOSED", f"Test 7b: Erwartet CLOSED, erhalten: {t7b_row.get('status')}"
        assert str(t7b_row.get("pnl_eur", "")).strip() == "44.15", f"Test 7b: Erwartet pnl_eur='44.15', erhalten: '{t7b_row.get('pnl_eur')}'"
        assert len(t7b_reported) == 1, f"Test 7b: Erwartet genau 1 report_step_flatten Aufruf, erhalten: {len(t7b_reported)}"
        assert t7b_reported[0][4] == "44.15 €", f"Test 7b: Erwartet '44.15 €' für report_step_flatten, erhalten: '{t7b_reported[0][4]}'"
        logging.info("Test 7b: Netto-Deal-PnL Pfad (44.15 / 44.15 €) erfolgreich verifiziert.")
    finally:
        daemon.ftmo.flatten_position = orig_t7b_flatten
        daemon.reporter.report_step_flatten = orig_t7b_report
        if journal_path.exists():
            with JournalLock(journal_path):
                with open(journal_path, 'r', encoding='utf-8-sig') as f:
                    reader = csv.reader(f)
                    raw_rows = list(reader)
                if raw_rows:
                    header = raw_rows[0]
                    rows_dict = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                    clean_rows = [r for r in rows_dict if str(r.get("id", "")) != "TEST_FLATTEN_NETPNL_77777"]
                    tmp_journal = journal_path.with_suffix(".tmp")
                    with open(tmp_journal, 'w', newline='', encoding='utf-8') as f:
                        writer = csv.DictWriter(f, fieldnames=header)
                        writer.writeheader()
                        writer.writerows(clean_rows)
                    tmp_journal.replace(journal_path)
                    logging.info("Test 7b: Temporärer Test-Seed TEST_FLATTEN_NETPNL_77777 restlos aus dem Journal entfernt.")
        for q_dir in (daemon.dir_pending, daemon.dir_processing, daemon.dir_executed, daemon.dir_rejected):
            t7b_artifact = q_dir / t7b_flat_name
            if t7b_artifact.exists():
                try:
                    t7b_artifact.unlink()
                except OSError:
                    pass

    logging.info("--- STARTING TEST 8: Broker-Sync Guard Test ---")
    try:
        # Seede synthetischen OPEN Trade
        seed_payload = {
            "broker_order_id": "TEST_SYNC_88888",
            "account_name": test_nt8_account,
            "symbol": "MNQ",
            "direction": "LONG",
            "execution_price": 31200.0,
            "sl_price": 31100.0,
            "tp_price": 31300.0,
            "qty": 1,
            "username": EXECUTOR_USER
        }
        daemon._write_to_journal(seed_payload)
        
        # Vorab den aktuellen Broker-Status abfragen
        apex_pos = await daemon.nt8.get_open_positions(NT8_ACCOUNT)
        
        # Direkt den Einzeldurchlauf ausführen
        await daemon.sync_broker_exits()
        
        # Verifizieren
        if journal_path.exists():
            with open(journal_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                sync_trade = next((row for row in reader if str(row.get("id")) == "TEST_SYNC_88888"), None)
            
            if sync_trade:
                valid_exit_reasons = {"BROKER_SL_TP_HIT", "BROKER_SL_HIT", "BROKER_TP_HIT", "BROKER_BREAKEVEN_STOP", "BROKER_TRAILING_STOP"}
                if sync_trade.get("status") == "CLOSED" and sync_trade.get("exit_reason") in valid_exit_reasons and sync_trade.get("current_risk_eur") == "0.00":
                    logging.info("Test 8: Broker-Sync Guard erfolgreich. Trade als CLOSED und genullt verbucht.")
                elif sync_trade.get("status") == "OPEN" and apex_pos is None:
                    logging.info(f"Test 8: Poka-Yoke Schutzschild aktiv (Konto '{NT8_ACCOUNT}' auf lokalem NT8 nicht vorhanden -> Trade vorschriftsmäßig vor Phantom-Close geschützt).")
                else:
                    logging.warning(f"Test 8: Unerwarteter Status: {sync_trade.get('status')}")
            else:
                logging.warning("Test 8: Synthetischer Trade nicht im Journal gefunden.")
        
    finally:
        if journal_path.exists():
            with JournalLock(journal_path):
                with open(journal_path, 'r', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    raw_rows = list(reader)
                if raw_rows:
                    header = raw_rows[0]
                    rows_dict = [dict(zip(header, line)) for line in raw_rows[1:] if len(line) == len(header)]
                    clean_rows = [r for r in rows_dict if str(r.get("id", "")) != "TEST_SYNC_88888"]
                    
                    tmp_journal = journal_path.with_suffix(".tmp")
                    with open(tmp_journal, 'w', newline='', encoding='utf-8') as f:
                        writer = csv.DictWriter(f, fieldnames=header)
                        writer.writeheader()
                        writer.writerows(clean_rows)
                    tmp_journal.replace(journal_path)
                    logging.info("Test 8: Synthetischer Test-Seed TEST_SYNC_88888 restlos aus dem Journal entfernt.")

    logging.info("--- STARTING TEST 9: Telemetry Single-Flight Guard ---")
    daemon._telemetry_enabled = True
    global TELEMETRY_ENDPOINT_URL, TELEMETRY_SECRET_TOKEN
    old_url, old_token = TELEMETRY_ENDPOINT_URL, TELEMETRY_SECRET_TOKEN
    TELEMETRY_ENDPOINT_URL = "http://127.0.0.1:65535/api/telemetry/fleet"
    TELEMETRY_SECRET_TOKEN = "TEST_TOKEN"
    
    daemon._telemetry_flight_active = True
    await daemon._push_telemetry_background({"schema_version": 1})
    assert not daemon._telemetry_flight_active, "Test 9: Single-Flight-Flag wurde nicht zurückgesetzt!"
    
    TELEMETRY_ENDPOINT_URL, TELEMETRY_SECRET_TOKEN = old_url, old_token
    daemon._telemetry_enabled = False
    logging.info("Test 9: Telemetry Single-Flight Guard erfolgreich.")
    logging.info("--- STARTING TEST 10: eod_futures Micro-Mapping, 2-Positions-Limit & get_point_value 6E=F ---")
    assert get_point_value("6E=F") == 12500.0, "Test 10: get_point_value('6E=F') muss 12500.0 liefern!"
    assert get_point_value("M6E") == 12500.0, "Test 10: get_point_value('M6E') muss 12500.0 liefern!"
    assert daemon.nt8._resolve_micro_symbol("NQ=F") == "MNQ", "Test 10: NQ=F -> MNQ fehlgeschlagen!"
    assert daemon.nt8._resolve_micro_symbol("GC=F") == "MGC", "Test 10: GC=F -> MGC fehlgeschlagen!"
    assert daemon.nt8._resolve_micro_symbol("CL=F") == "MCL", "Test 10: CL=F -> MCL fehlgeschlagen!"
    assert daemon.nt8._resolve_micro_symbol("6E=F") == "M6E", "Test 10: 6E=F -> M6E fehlgeschlagen!"

    orig_nt8_positions = daemon.nt8.get_open_positions
    orig_nt8_account_info = daemon.nt8.get_account_info
    orig_nt8_place_order = daemon.nt8.place_bracket_order
    orig_load_lab_cfg = daemon._load_lab_accounts_config

    mock_eod_positions = [{"instrument": "MNQ 12-26", "qty": 1}]
    mock_order_calls = []

    async def _mock_get_open_positions(acc_id: str):
        return list(mock_eod_positions)

    async def _mock_get_account_info(acc_id: str = ""):
        return {
            "account": acc_id,
            "currency": "USD",
            "balance": 100000.0,
            "equity": 100000.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "daily_pnl": 0.0
        }

    async def _mock_place_bracket_order(account_id, symbol, direction, qty, entry_price, sl_price, tp_price):
        mock_order_calls.append((account_id, symbol, direction, qty))
        return {"status": "MARKET_CLOSED", "reason": "TEST_10_MOCK"}

    def _mock_load_lab_cfg():
        return (
            {
                "_key": "mffu_100k_test",
                "name": "MFFU 100k Test",
                "broker": "mffu",
                "account_type": "eod_futures",
                "account_size": 100000.0,
                "daily_loss_limit": 0.0,
                "max_trailing_dd": 3000.0
            },
            {}
        )

    try:
        daemon.nt8.get_open_positions = _mock_get_open_positions
        daemon.nt8.get_account_info = _mock_get_account_info
        daemon.nt8.place_bracket_order = _mock_place_bracket_order
        daemon._load_lab_accounts_config = _mock_load_lab_cfg

        # 1) 1 Position (MNQ) offen -> 2. Position in anderem Symbol (6E=F) zulassen
        res_second_ok = await daemon.process_signal(
            "eod_futures", "MFFU_TEST_100K", "6E=F", "LONG", 1,
            1.0850, 1.0730, 1.1090, current_price=1.0850, score=70, setup_type="SETUP_B",
            balance=100000.0, account_size=100000.0, trailing_threshold=97000.0
        )
        assert res_second_ok.get("status") == "APPROVED", f"Test 10: 2. Position (6E=F) wurde unerwartet blockiert: {res_second_ok}"
        assert len(mock_order_calls) == 1, "Test 10: Mock-Order fuer 2. Position wurde nicht aufgerufen!"

        # 2) Duplikat im selben Symbol (NQ=F -> MNQ) blockieren
        res_dup = await daemon.process_signal(
            "eod_futures", "MFFU_TEST_100K", "NQ=F", "LONG", 1,
            21000.0, 20960.0, 21080.0, current_price=21000.0, score=70, setup_type="SETUP_B",
            balance=100000.0, account_size=100000.0, trailing_threshold=97000.0
        )
        assert res_dup.get("status") == "DENIED" and res_dup.get("resono_status") == "VETO_DUPLICATE_SYMBOL", f"Test 10: Duplikat NQ=F nicht blockiert: {res_dup}"

        # 3) 2 Positionen offen (MNQ + M6E) -> 3. Position (GC=F) blockieren
        mock_eod_positions.append({"instrument": "M6E 12-26", "qty": 1})
        res_third = await daemon.process_signal(
            "eod_futures", "MFFU_TEST_100K", "GC=F", "LONG", 1,
            2650.0, 2635.0, 2680.0, current_price=2650.0, score=70, setup_type="SETUP_B",
            balance=100000.0, account_size=100000.0, trailing_threshold=97000.0
        )
        assert res_third.get("status") == "DENIED" and res_third.get("resono_status") == "VETO_OCCUPIED", f"Test 10: 3. Position (GC=F) nicht blockiert: {res_third}"
        assert len(mock_order_calls) == 1, "Test 10: Blockierte Signale duerfen keine Order ausloesen!"

        logging.info("Test 10: eod_futures Micro-Mapping, 2-Positions-Limit & get_point_value 6E=F erfolgreich.")
    finally:
        daemon.nt8.get_open_positions = orig_nt8_positions
        daemon.nt8.get_account_info = orig_nt8_account_info
        daemon.nt8.place_bracket_order = orig_nt8_place_order
        daemon._load_lab_accounts_config = orig_load_lab_cfg

    logging.info("--- STARTING TEST 11: SEMI_AUTO Schleuse, eod_futures-Zwangsriegel, 5-fach-Klickschutz & /sim_semi ---")
    orig_t11_fetch_price = daemon._fetch_fresh_live_price_for_approval
    orig_t11_place_order = daemon.nt8.place_bracket_order
    orig_t11_load_cfg = daemon._load_lab_accounts_config
    t11_created_files: list[Path] = []
    t11_broker_calls: list = []

    async def _mock_t11_place_bracket_order(account_id, symbol, direction, qty, entry_price, sl_price, tp_price):
        t11_broker_calls.append((account_id, symbol, direction, qty))
        return {"status": "MARKET_CLOSED", "reason": "TEST_11_MOCK"}

    def _mock_t11_load_lab_cfg():
        return (
            {
                "_key": "mffu_100k_test",
                "name": "MFFU 100k EOD Test",
                "broker": "mffu",
                "account_type": "eod_futures",
                "execution_mode": "SEMI_AUTO",
                "risk_gear": "EVAL_TURBO",
                "account_size": 100000.0,
                "daily_loss_limit": 0.0,
                "max_trailing_dd": 3000.0
            },
            {}
        )

    try:
        daemon.nt8.place_bracket_order = _mock_t11_place_bracket_order
        daemon._load_lab_accounts_config = _mock_t11_load_lab_cfg

        # Teil A: eod_futures-Zwangsriegel
        assert daemon._resolve_entry_execution_mode({"execution_mode": "LIVE_AUTO"}, "eod_futures") == "SEMI_AUTO", "Test 11A: eod_futures-Zwangsriegel fehlgeschlagen!"
        assert daemon._resolve_entry_execution_mode({"execution_mode": "LIVE_AUTO"}, "apex") == "LIVE_AUTO", "Test 11A: apex LIVE_AUTO fehlgeschlagen!"

        # Teil B: SEMI_AUTO-Spooler-Schleuse nach 05_awaiting_approval + Ablehnung & Doppelklick-Sperre
        t11_rej_name = f"sig_t11_rej_{uuid.uuid4().hex[:8]}.json"
        t11_rej_path = daemon.dir_pending / t11_rej_name
        t11_created_files.append(t11_rej_path)

        t11_rej_payload = {
            "account_type": "eod_futures",
            "execution_mode": "LIVE_AUTO",
            "account_id": "MFFU_TEST_100K",
            "symbol": "M6E",
            "direction": "LONG",
            "entry": 1.10000,
            "sl_price": 1.09200,
            "tp_price": 1.11600,
            "max_limit_price": 1.10356,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
        t11_rej_tmp = t11_rej_path.with_suffix(".tmp")
        with open(t11_rej_tmp, "w", encoding="utf-8") as f:
            json.dump(t11_rej_payload, f, indent=4)
        t11_rej_tmp.replace(t11_rej_path)

        await asyncio.sleep(1.5)
        awaiting_rej_file = daemon.dir_awaiting_approval / t11_rej_name
        for _ in range(10):
            if awaiting_rej_file.exists():
                break
            await asyncio.sleep(0.25)

        assert awaiting_rej_file.exists(), "Test 11B: Signal wurde nicht nach 05_awaiting_approval verschoben!"
        assert not (daemon.dir_executed / t11_rej_name).exists(), "Test 11B: Signal darf nicht in 03_executed liegen!"
        assert not (daemon.dir_rejected / t11_rej_name).exists(), "Test 11B: Signal darf nicht in 04_rejected liegen!"
        assert len(t11_broker_calls) == 0, "Test 11B: Broker-Order darf beim Parken nicht ausgelöst werden!"

        with open(awaiting_rej_file, "r", encoding="utf-8") as f:
            rej_parked_data = json.load(f)
        assert rej_parked_data.get("status") == "AWAITING_APPROVAL", f"Test 11B: Unerwarteter Status: {rej_parked_data.get('status')}"
        assert rej_parked_data.get("execution_mode") == "SEMI_AUTO", f"Test 11B: Zwangsriegel nicht gesetzt: {rej_parked_data.get('execution_mode')}"
        approval_id = str(rej_parked_data.get("approval_id", "")).strip()
        assert approval_id, "Test 11B: approval_id fehlt!"

        await daemon._handle_semi_auto_callback({
            "id": "cb_t11_rej_1",
            "from": {"is_bot": False, "id": TELEGRAM_CHAT_ID},
            "message": {"message_id": 101, "chat": {"id": TELEGRAM_CHAT_ID}},
            "data": f"semi_rej:{approval_id}"
        })

        rej_done_file = daemon.dir_rejected / t11_rej_name
        assert rej_done_file.exists(), "Test 11B: Abgelehntes Signal liegt nicht in 04_rejected!"
        with open(rej_done_file, "r", encoding="utf-8") as f:
            rej_done_data = json.load(f)
        assert rej_done_data.get("rejection_reason") == "USER_REJECTED_SEMI_AUTO", f"Test 11B: Falscher Ablehnungsgrund: {rej_done_data.get('rejection_reason')}"

        # Doppelklick auf dieselbe approval_id simulieren
        await daemon._handle_semi_auto_callback({
            "id": "cb_t11_rej_2",
            "from": {"is_bot": False, "id": TELEGRAM_CHAT_ID},
            "message": {"message_id": 101, "chat": {"id": TELEGRAM_CHAT_ID}},
            "data": f"semi_rej:{approval_id}"
        })
        assert rej_done_file.exists(), "Test 11B: Zustand nach Doppelklick verändert!"
        assert not (daemon.dir_executed / t11_rej_name).exists(), "Test 11B: Doppelklick darf keine Ausführung auslösen!"
        assert len(t11_broker_calls) == 0, "Test 11B: Doppelklick darf keine Broker-Order auslösen!"

        # Teil C: Slippage-CRV-Bremse beim Klick auf Einstieg ausführen
        t11_slip_name = f"sig_t11_slip_{uuid.uuid4().hex[:8]}.json"
        t11_slip_path = daemon.dir_pending / t11_slip_name
        t11_created_files.append(t11_slip_path)

        t11_slip_payload = {
            "account_type": "eod_futures",
            "account_id": "MFFU_TEST_100K",
            "symbol": "M6E",
            "direction": "LONG",
            "entry": 1.10000,
            "sl_price": 1.09200,
            "tp_price": 1.11600,
            "max_limit_price": 1.10356,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
        t11_slip_tmp = t11_slip_path.with_suffix(".tmp")
        with open(t11_slip_tmp, "w", encoding="utf-8") as f:
            json.dump(t11_slip_payload, f, indent=4)
        t11_slip_tmp.replace(t11_slip_path)

        await asyncio.sleep(1.5)
        awaiting_slip_file = daemon.dir_awaiting_approval / t11_slip_name
        for _ in range(10):
            if awaiting_slip_file.exists():
                break
            await asyncio.sleep(0.25)

        assert awaiting_slip_file.exists(), "Test 11C: Slippage-Signal liegt nicht in 05_awaiting_approval!"
        with open(awaiting_slip_file, "r", encoding="utf-8") as f:
            slip_parked_data = json.load(f)
        approval_id_slip = str(slip_parked_data.get("approval_id", "")).strip()
        assert approval_id_slip, "Test 11C: approval_id_slip fehlt!"

        async def _mock_t11_fetch_price_slippage(symbol, direction, account_type, fallback_price=0.0, is_simulation=False):
            return 1.10500

        daemon._fetch_fresh_live_price_for_approval = _mock_t11_fetch_price_slippage

        await daemon._handle_semi_auto_callback({
            "id": "cb_t11_slip_1",
            "from": {"is_bot": False, "id": TELEGRAM_CHAT_ID},
            "message": {"message_id": 102, "chat": {"id": TELEGRAM_CHAT_ID}},
            "data": f"semi_exec:{approval_id_slip}"
        })

        slip_rej_file = daemon.dir_rejected / t11_slip_name
        assert slip_rej_file.exists(), "Test 11C: Slippage-Signal liegt nicht in 04_rejected!"
        with open(slip_rej_file, "r", encoding="utf-8") as f:
            slip_rej_data = json.load(f)
        assert slip_rej_data.get("rejection_reason") == "SLIPPAGE_CRV_BREACH", f"Test 11C: Falscher Ablehnungsgrund: {slip_rej_data.get('rejection_reason')}"
        assert len(t11_broker_calls) == 0, "Test 11C: Slippage-Signal darf keine Broker-Order auslösen!"

        # Teil D: /sim_semi-Simulationstest ohne Broker-Order
        async def _mock_t11_fetch_price_valid(symbol, direction, account_type, fallback_price=0.0, is_simulation=False):
            return 1.10000

        daemon._fetch_fresh_live_price_for_approval = _mock_t11_fetch_price_valid

        pre_sim_files = set(daemon.dir_awaiting_approval.glob("*.json"))
        await daemon._cmd_sim_semi()
        post_sim_files = set(daemon.dir_awaiting_approval.glob("*.json"))

        sim_file = None
        sim_approval_id = ""
        for cand in sorted(post_sim_files - pre_sim_files):
            with open(cand, "r", encoding="utf-8") as f:
                cand_data = json.load(f)
            if cand_data.get("symbol") == "SIM_SEMI_M6E":
                sim_file = cand
                sim_approval_id = str(cand_data.get("approval_id", "")).strip()
                break

        assert sim_file is not None and sim_approval_id, "Test 11D: /sim_semi Datei SIM_SEMI_M6E nicht in 05_awaiting_approval gefunden!"
        t11_created_files.append(sim_file)

        await daemon._handle_semi_auto_callback({
            "id": "cb_t11_sim_1",
            "from": {"is_bot": False, "id": TELEGRAM_CHAT_ID},
            "message": {"message_id": 103, "chat": {"id": TELEGRAM_CHAT_ID}},
            "data": f"semi_exec:{sim_approval_id}"
        })

        sim_exec_file = daemon.dir_executed / sim_file.name
        assert sim_exec_file.exists(), "Test 11D: /sim_semi Datei liegt nicht in 03_executed!"
        with open(sim_exec_file, "r", encoding="utf-8") as f:
            sim_exec_data = json.load(f)
        assert sim_exec_data.get("status") == "SIMULATED_EXECUTED", f"Test 11D: Unerwarteter Status: {sim_exec_data.get('status')}"
        assert len(t11_broker_calls) == 0, "Test 11D: /sim_semi darf keine Broker-Order auslösen!"

        logging.info("Test 11: SEMI_AUTO Schleuse, eod_futures-Zwangsriegel, 5-fach-Klickschutz & /sim_semi erfolgreich.")
    finally:
        daemon._fetch_fresh_live_price_for_approval = orig_t11_fetch_price
        daemon.nt8.place_bracket_order = orig_t11_place_order
        daemon._load_lab_accounts_config = orig_t11_load_cfg
        for fpath in t11_created_files:
            for q_dir in (
                daemon.dir_pending,
                daemon.dir_processing,
                daemon.dir_executed,
                daemon.dir_rejected,
                daemon.dir_awaiting_approval,
            ):
                target_file = q_dir / fpath.name
                if target_file.exists():
                    try:
                        target_file.unlink()
                    except OSError:
                        pass

    logging.info("--- STARTING TEST 12: Journal Telemetry Push & Coalescing Guard ---")
    t12_old_url = TELEMETRY_ENDPOINT_URL
    t12_old_token = TELEMETRY_SECRET_TOKEN
    t12_old_journal_env = os.environ.get("TELEMETRY_JOURNAL_ENDPOINT_URL")
    try:
        if "TELEMETRY_JOURNAL_ENDPOINT_URL" in os.environ:
            del os.environ["TELEMETRY_JOURNAL_ENDPOINT_URL"]

        TELEMETRY_ENDPOINT_URL = "https://example.invalid/api/telemetry/fleet"
        assert daemon._resolve_journal_telemetry_url().endswith("/api/telemetry/journal"), "Test 12: Journal-URL-Auflösung fehlgeschlagen!"

        daemon._telemetry_enabled = True
        TELEMETRY_SECRET_TOKEN = "TEST_TOKEN"
        daemon._journal_telemetry_flight_active = True
        daemon._journal_telemetry_dirty = False
        daemon._trigger_journal_telemetry_push()
        assert daemon._journal_telemetry_dirty is True, "Test 12: Coalescing-Flag _journal_telemetry_dirty wurde nicht gesetzt!"

        TELEMETRY_ENDPOINT_URL = "http://127.0.0.1:65535/api/telemetry/fleet"
        daemon._journal_telemetry_dirty = False
        await daemon._push_journal_telemetry_background()
        assert daemon._journal_telemetry_flight_active is False, "Test 12: _journal_telemetry_flight_active wurde nicht zurückgesetzt!"

        logging.info("Test 12: Journal Telemetry Push & Coalescing Guard erfolgreich.")
    finally:
        TELEMETRY_ENDPOINT_URL = t12_old_url
        TELEMETRY_SECRET_TOKEN = t12_old_token
        if t12_old_journal_env is not None:
            os.environ["TELEMETRY_JOURNAL_ENDPOINT_URL"] = t12_old_journal_env
        elif "TELEMETRY_JOURNAL_ENDPOINT_URL" in os.environ:
            del os.environ["TELEMETRY_JOURNAL_ENDPOINT_URL"]
        daemon._telemetry_enabled = False
        daemon._journal_telemetry_dirty = False
        daemon._journal_telemetry_flight_active = False

    logging.info("--- STARTING TEST 12b: Darwinex-Huckepack-Journal-Sync ---")
    t12b_mod_globals = globals()
    t12b_old_url = TELEMETRY_ENDPOINT_URL
    t12b_old_token = TELEMETRY_SECRET_TOKEN
    t12b_old_journal_env = os.environ.get("TELEMETRY_JOURNAL_ENDPOINT_URL")
    t12b_old_executor_user = t12b_mod_globals["EXECUTOR_USER"]
    t12b_dwx_dir = script_dir / "users" / "admin_darwinex"
    t12b_dwx_journal = t12b_dwx_dir / "trade_journal.csv"
    t12b_dwx_dir_existed = t12b_dwx_dir.exists()
    t12b_dwx_journal_existed = t12b_dwx_journal.exists()
    try:
        if "TELEMETRY_JOURNAL_ENDPOINT_URL" in os.environ:
            del os.environ["TELEMETRY_JOURNAL_ENDPOINT_URL"]

        if not t12b_dwx_journal_existed:
            t12b_dwx_dir.mkdir(parents=True, exist_ok=True)
            with open(t12b_dwx_journal, "w", encoding="utf-8", newline="") as f:
                f.write("id,account_name,symbol,status\nDWX_T12B,Darwinex Zero,XAUUSD,OPEN\n")

        t12b_st = t12b_dwx_journal.stat()
        t12b_sig = (t12b_st.st_mtime_ns, t12b_st.st_size)

        t12b_mod_globals["EXECUTOR_USER"] = "admin"
        daemon._telemetry_enabled = True
        TELEMETRY_ENDPOINT_URL = "http://127.0.0.1:65535/api/telemetry/fleet"
        TELEMETRY_SECRET_TOKEN = "TEST_TOKEN"

        # 1) Unveränderte Signatur darf keinen Push und kein Dirty-Flag auslösen
        daemon._last_darwinex_journal_sig = t12b_sig
        daemon._dwx_journal_telemetry_flight_active = False
        daemon._dwx_journal_telemetry_dirty = False
        daemon._trigger_darwinex_journal_telemetry_push()
        assert daemon._dwx_journal_telemetry_flight_active is False, "Test 12b: Unveränderte Signatur darf keinen Push auslösen!"
        assert daemon._dwx_journal_telemetry_dirty is False, "Test 12b: Unveränderte Signatur darf _dwx_journal_telemetry_dirty nicht setzen!"

        # 2) Geänderte Signatur bei aktivem Flight setzt Dirty-Coalescing-Guard
        daemon._last_darwinex_journal_sig = None
        daemon._dwx_journal_telemetry_flight_active = True
        daemon._dwx_journal_telemetry_dirty = False
        daemon._trigger_darwinex_journal_telemetry_push()
        assert daemon._dwx_journal_telemetry_dirty is True, "Test 12b: Coalescing-Flag _dwx_journal_telemetry_dirty wurde nicht gesetzt!"

        # 3) Fehlgeschlagener Hintergrund-Push setzt Flight-Flag zurück, ohne Signatur vorzuziehen
        daemon._dwx_journal_telemetry_dirty = False
        daemon._dwx_journal_telemetry_flight_active = True
        daemon._last_darwinex_journal_sig = None
        await daemon._push_darwinex_journal_telemetry_background()
        assert daemon._dwx_journal_telemetry_flight_active is False, "Test 12b: _dwx_journal_telemetry_flight_active wurde nicht zurückgesetzt!"
        assert daemon._last_darwinex_journal_sig is None, "Test 12b: _last_darwinex_journal_sig darf bei fehlgeschlagenem Push nicht aktualisiert werden!"

        # 4) Gleis-2-Instanz darf Huckepack-Push nicht auslösen
        t12b_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        daemon._last_darwinex_journal_sig = None
        daemon._dwx_journal_telemetry_flight_active = False
        daemon._dwx_journal_telemetry_dirty = False
        daemon._trigger_darwinex_journal_telemetry_push()
        assert daemon._dwx_journal_telemetry_flight_active is False, "Test 12b: Nicht-admin Instanz darf Huckepack-Push nicht auslösen!"

        logging.info("Test 12b: Darwinex-Huckepack-Journal-Sync erfolgreich.")
    finally:
        TELEMETRY_ENDPOINT_URL = t12b_old_url
        TELEMETRY_SECRET_TOKEN = t12b_old_token
        t12b_mod_globals["EXECUTOR_USER"] = t12b_old_executor_user
        if t12b_old_journal_env is not None:
            os.environ["TELEMETRY_JOURNAL_ENDPOINT_URL"] = t12b_old_journal_env
        elif "TELEMETRY_JOURNAL_ENDPOINT_URL" in os.environ:
            del os.environ["TELEMETRY_JOURNAL_ENDPOINT_URL"]
        daemon._telemetry_enabled = False
        daemon._dwx_journal_telemetry_flight_active = False
        daemon._dwx_journal_telemetry_dirty = False
        daemon._dwx_journal_telemetry_last_log_time = 0.0
        daemon._dwx_journal_telemetry_error_state = False
        daemon._last_darwinex_journal_sig = None
        if not t12b_dwx_journal_existed:
            for cleanup_p in (t12b_dwx_journal, t12b_dwx_journal.with_suffix(".lock")):
                if cleanup_p.exists():
                    try:
                        cleanup_p.unlink()
                    except OSError:
                        pass
            if not t12b_dwx_dir_existed and t12b_dwx_dir.exists():
                try:
                    t12b_dwx_dir.rmdir()
                except OSError:
                    pass

    logging.info("--- STARTING TEST 13: Log-Secret-Masking Selbsttest ---")
    sample_tg_url = "https://api.telegram.org/bot123456789:ABCdef_GhI-123/getUpdates"
    masked_tg_url = _mask_sensitive_text(sample_tg_url)
    assert masked_tg_url == "https://api.telegram.org/bot***REDACTED***/getUpdates", (
        f"Test 13: Telegram-URL-Maskierung fehlgeschlagen: {masked_tg_url}"
    )

    t13_old_secret = TELEMETRY_SECRET_TOKEN
    try:
        TELEMETRY_SECRET_TOKEN = "INVARIX_TEST_SECRET_987654"
        masked_secret_msg = _mask_sensitive_text("Bearer INVARIX_TEST_SECRET_987654 abgelehnt")
        assert masked_secret_msg == "Bearer ***REDACTED*** abgelehnt", (
            f"Test 13: Secret-String-Maskierung fehlgeschlagen: {masked_secret_msg}"
        )
    finally:
        TELEMETRY_SECRET_TOKEN = t13_old_secret
    logging.info("Test 13: Log-Secret-Masking Selbsttest erfolgreich.")

    logging.info("--- STARTING TEST 14: Execution-Riegel, 5-Pip-Guard, Post-Sizing-Deckel, Netto-PnL & Währungstrennung ---")
    import shutil
    t14_tmp_dir = script_dir / "users" / f"_test14_tmp_{uuid.uuid4().hex[:8]}"
    orig_t14_get_user_dir = daemon._get_user_dir
    orig_t14_resolve_live = daemon._resolve_live_risk_state
    orig_t14_ftmo_connected = daemon.ftmo.connected
    orig_t14_ftmo_positions = daemon.ftmo.get_open_positions
    orig_t14_ftmo_place = daemon.ftmo.place_bracket_order
    orig_t14_nt8_send = daemon.nt8._send_command
    orig_t14_nt8_positions = daemon.nt8.get_open_positions
    orig_t14_nt8_execs = daemon.nt8.get_recent_executions
    orig_t14_report_exit = daemon.reporter.report_step_3_broker_exit
    orig_t14_eval_ftmo = evaluate_ftmo_risk

    t14_nt8_cmds = []
    t14_ftmo_orders = []
    t14_resono_calls = []
    t14_exit_reports = []

    async def _mock_t14_nt8_send(cmd_dict: dict, timeout: float = 10.0, allow_reconnect: bool = True) -> dict:
        t14_nt8_cmds.append(cmd_dict)
        return {"status": "FAILED", "reason": "SHOULD_NOT_BE_CALLED"}

    async def _mock_t14_ftmo_positions(account_id: str):
        return []

    async def _mock_t14_ftmo_place(account_id, symbol, direction, qty, entry_price, sl_price, tp_price) -> dict:
        t14_ftmo_orders.append((account_id, symbol, direction, qty, entry_price, sl_price, tp_price))
        return {"status": "MARKET_CLOSED", "reason": "TEST_14_MOCK"}

    async def _mock_t14_resolve_live(account_type: str, account_id: str, fb_balance: float = 0.0, fb_trailing_threshold: float = 0.0) -> dict:
        return {
            "live_connected": True,
            "account_size": 80000.0,
            "current_balance": 80000.0,
            "daily_buffer": 4000.0,
            "max_dd_buffer": 8000.0,
            "live_daily_pnl": 0.0
        }

    async def _mock_t14_nt8_positions(account_id: str):
        return []

    async def _mock_t14_nt8_execs(account_id: str):
        return [{"instrument": "MNQ 12-26", "order_name": "TP", "price": 21050.0}]

    async def _mock_t14_report_exit(account_id: str, symbol: str, exit_price: float, exit_reason: str, pnl_str: str, currency_symbol: str = "€"):
        t14_exit_reports.append((account_id, symbol, exit_price, exit_reason, pnl_str, currency_symbol))

    try:
        t14_tmp_dir.mkdir(parents=True, exist_ok=True)
        daemon._get_user_dir = lambda username=None: t14_tmp_dir
        daemon._resolve_live_risk_state = _mock_t14_resolve_live
        daemon.ftmo.connected = False
        daemon.ftmo.get_open_positions = _mock_t14_ftmo_positions
        daemon.ftmo.place_bracket_order = _mock_t14_ftmo_place
        daemon.nt8._send_command = _mock_t14_nt8_send
        daemon.nt8.get_open_positions = _mock_t14_nt8_positions
        daemon.nt8.get_recent_executions = _mock_t14_nt8_execs
        daemon.reporter.report_step_3_broker_exit = _mock_t14_report_exit

        # 14.1 Verbot stiller SL-Ausweitung (NT8 LONG mit SL >= Entry -> FAILED)
        res_t14_sl = await daemon.nt8.place_bracket_order(
            account_id="MFFU_TEST_100K",
            symbol="MNQ",
            direction="LONG",
            qty=1,
            entry_price=21000.0,
            sl_price=21010.0,
            tp_price=21060.0
        )
        assert res_t14_sl.get("status") == "FAILED", f"Test 14.1: Erwartet FAILED bei SL >= Entry, erhalten: {res_t14_sl}"
        assert len(t14_nt8_cmds) == 0, "Test 14.1: NT8 Gateway darf bei ungültigem SL nicht aufgerufen werden!"

        # 14.2 5-Pip-Forex-Schranke vor RESONO (FTMO EURUSD mit 1.2 Pips -> DENIED vor Broker-Aufruf)
        def _mock_t14_eval_ftmo_5pip(acc_data, sig_data):
            t14_resono_calls.append(sig_data)
            return {
                "status": "ALLOWED",
                "allowed": True,
                "max_lots": 1.0,
                "status_code": "ALLOWED",
                "ui_reason": "Mock OK",
                "allocated_risk_usd": 400.0
            }

        evaluate_ftmo_risk = _mock_t14_eval_ftmo_5pip
        res_t14_5pip = await daemon.process_signal(
            account_type="ftmo",
            account_id="FTMO_TEST_14",
            symbol="EURUSD=X",
            direction="LONG",
            qty=1.0,
            entry=1.08500,
            sl=1.08488,
            tp=1.08800,
            current_price=1.08500,
            score=75,
            setup_type="SETUP_B",
            balance=80000.0,
            account_size=80000.0,
            daily_buffer=4000.0,
            max_dd_buffer=8000.0
        )
        assert res_t14_5pip.get("status") == "DENIED", f"Test 14.2: Erwartet DENIED bei 1.2 Pips SL, erhalten: {res_t14_5pip}"
        assert res_t14_5pip.get("resono_status") == "VETO_MIN_SL_DISTANCE", f"Test 14.2: Erwartet VETO_MIN_SL_DISTANCE, erhalten: {res_t14_5pip}"
        assert len(t14_resono_calls) == 0, "Test 14.2: RESONO darf bei < 5 Pips SL nicht aufgerufen werden!"
        assert len(t14_ftmo_orders) == 0, "Test 14.2: Broker-Adapter darf bei < 5 Pips SL nicht aufgerufen werden!"

        # 14.3 Post-Sizing-Risikowächter (> 15% über genehmigtem Budget -> DENIED vor Broker-Aufruf)
        def _mock_t14_eval_ftmo_oversize(acc_data, sig_data):
            return {
                "status": "ALLOWED",
                "allowed": True,
                "max_lots": 5.0,
                "status_code": "ALLOWED",
                "ui_reason": "Mock Oversize",
                "allocated_risk_usd": 400.0
            }

        evaluate_ftmo_risk = _mock_t14_eval_ftmo_oversize
        res_t14_cap = await daemon.process_signal(
            account_type="ftmo",
            account_id="FTMO_TEST_14",
            symbol="EURUSD=X",
            direction="LONG",
            qty=1.0,
            entry=1.08500,
            sl=1.08400,
            tp=1.08800,
            current_price=1.08500,
            score=75,
            setup_type="SETUP_B",
            balance=80000.0,
            account_size=80000.0,
            daily_buffer=4000.0,
            max_dd_buffer=8000.0
        )
        assert res_t14_cap.get("status") == "DENIED", f"Test 14.3: Erwartet DENIED bei Risiko > 15% über Budget, erhalten: {res_t14_cap}"
        assert res_t14_cap.get("resono_status") == "VETO_POST_SIZING_RISK_CAP", f"Test 14.3: Erwartet VETO_POST_SIZING_RISK_CAP, erhalten: {res_t14_cap}"
        assert len(t14_ftmo_orders) == 0, "Test 14.3: Broker-Adapter darf bei Post-Sizing-Veto nicht aufgerufen werden!"

        # 14.4 Netto-PnL (-1.10 $/Kontrakt) & Währungstrennung ('$' statt '€') im Broker-Sync
        t14_seed_payload = {
            "broker_order_id": "TEST14_EOD_55555",
            "account_name": "MFFU 100k EOD",
            "account_type": "eod_futures",
            "symbol": "MNQ",
            "direction": "LONG",
            "execution_price": 21000.0,
            "sl_price": 20960.0,
            "tp_price": 21080.0,
            "qty": 2,
            "username": EXECUTOR_USER
        }
        daemon._write_to_journal(t14_seed_payload)

        t14_mod_cnt = await daemon.sync_broker_exits()
        assert t14_mod_cnt == 1, f"Test 14.4: Erwartet 1 synchronisierten Trade, erhalten: {t14_mod_cnt}"

        t14_journal_path = t14_tmp_dir / "trade_journal.csv"
        t14_row = None
        with open(t14_journal_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if str(row.get("id", "")).strip() == "TEST14_EOD_55555":
                    t14_row = row
                    break

        assert t14_row is not None, "Test 14.4: Simulierter EOD-Futures-Trade nicht im Journal gefunden!"
        assert str(t14_row.get("status", "")).strip().upper() == "CLOSED", f"Test 14.4: Erwartet CLOSED, erhalten: {t14_row.get('status')}"
        assert abs(float(t14_row.get("est_fees_eur", 0.0)) - 2.2) < 1e-6, f"Test 14.4: Erwartet est_fees_eur=2.2, erhalten: {t14_row.get('est_fees_eur')}"
        assert abs(float(t14_row.get("pnl_eur", 0.0)) - 197.8) < 1e-6, f"Test 14.4: Erwartet Netto-PnL 197.8 (200.0 - 2.2), erhalten: {t14_row.get('pnl_eur')}"
        assert len(t14_exit_reports) == 1, f"Test 14.4: Erwartet 1 report_step_3_broker_exit Aufruf, erhalten: {len(t14_exit_reports)}"
        assert "$" in t14_exit_reports[0][4] and "€" not in t14_exit_reports[0][4], f"Test 14.4: Erwartet '$' (nicht '€') in PnL-Meldung, erhalten: '{t14_exit_reports[0][4]}'"
        assert t14_exit_reports[0][5] == "$", f"Test 14.4: Erwartet currency_symbol='$', erhalten: '{t14_exit_reports[0][5]}'"

        logging.info("Test 14: Execution-Riegel, 5-Pip-Guard, Post-Sizing-Deckel, Netto-PnL & Währungstrennung erfolgreich.")
    finally:
        evaluate_ftmo_risk = orig_t14_eval_ftmo
        daemon._get_user_dir = orig_t14_get_user_dir
        daemon._resolve_live_risk_state = orig_t14_resolve_live
        daemon.ftmo.connected = orig_t14_ftmo_connected
        daemon.ftmo.get_open_positions = orig_t14_ftmo_positions
        daemon.ftmo.place_bracket_order = orig_t14_ftmo_place
        daemon.nt8._send_command = orig_t14_nt8_send
        daemon.nt8.get_open_positions = orig_t14_nt8_positions
        daemon.nt8.get_recent_executions = orig_t14_nt8_execs
        daemon.reporter.report_step_3_broker_exit = orig_t14_report_exit
        shutil.rmtree(t14_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 15: Darwinex Ticker-Übersetzung, Queue-Trennung, Risiko-/Journal- & Exit-Pfad ---")
    t15_mod_globals = globals()
    t15_tmp_dir = script_dir / "users" / f"_test15_tmp_{uuid.uuid4().hex[:8]}"
    orig_t15_executor_user = t15_mod_globals["EXECUTOR_USER"]
    orig_t15_mt5_enabled = t15_mod_globals["MT5_ENABLED"]
    orig_t15_nt8_enabled = t15_mod_globals["NT8_ENABLED"]
    orig_t15_mt5_available = t15_mod_globals["MT5_AVAILABLE"]
    orig_t15_mt5_module = t15_mod_globals["mt5"]
    orig_t15_get_user_dir = daemon._get_user_dir
    orig_t15_ftmo_connected = daemon.ftmo.connected
    orig_t15_ftmo_resolve_sym = daemon.ftmo._resolve_broker_symbol
    orig_t15_ftmo_account_info = daemon.ftmo.get_account_info
    orig_t15_ftmo_symbol_specs = daemon.ftmo.get_symbol_specs
    orig_t15_ftmo_open_positions = daemon.ftmo.get_open_positions
    orig_t15_ftmo_place_order = daemon.ftmo.place_bracket_order
    orig_t15_ftmo_closed_deal = daemon.ftmo.get_closed_deal_info
    orig_t15_rep_s1 = daemon.reporter.report_step_1_signal
    orig_t15_rep_s2 = daemon.reporter.report_step_2_order
    orig_t15_rep_s3 = daemon.reporter.report_step_3_broker_exit

    t15_mock_positions = []
    t15_broker_calls = []
    t15_closed_deal_syms = []

    class _T15MockTick:
        def __init__(self, px: float):
            self.bid = px
            self.ask = px
            self.last = px

    class _T15MockSymInfo:
        def __init__(self, tick_val: float, tick_size: float, contract_size: float):
            self.digits = 2
            self.point = 0.01
            self.trade_tick_value = tick_val
            self.trade_tick_value_loss = tick_val
            self.trade_tick_size = tick_size
            self.trade_contract_size = contract_size
            self.volume_min = 0.01
            self.volume_max = 100.0
            self.volume_step = 0.01

    class _T15MockAccountInfo:
        currency = "EUR"

    class _T15MockMT5:
        @staticmethod
        def symbol_info_tick(sym: str):
            norm = _normalize_darwinex_symbol(sym)
            if norm == "XAUUSD":
                return _T15MockTick(2650.0)
            if norm == "USDJPY":
                return _T15MockTick(150.0)
            return _T15MockTick(100.0)

        @staticmethod
        def symbol_info(sym: str):
            norm = _normalize_darwinex_symbol(sym)
            if norm == "XAUUSD":
                return _T15MockSymInfo(0.86, 0.01, 100.0)
            return _T15MockSymInfo(0.60, 0.001, 100000.0)

        @staticmethod
        def account_info():
            return _T15MockAccountInfo()

    async def _mock_t15_resolve_broker_symbol(sym: str) -> str:
        return _normalize_darwinex_symbol(sym) or sym

    async def _mock_t15_get_account_info(account_id: str = "") -> dict:
        return {
            "account": account_id or "DARWINEX_TEST_10K",
            "server": "Darwinex-Demo",
            "currency": "EUR",
            "balance": 10000.0,
            "equity": 10000.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "daily_pnl": 0.0,
        }

    async def _mock_t15_get_symbol_specs(sym: str) -> dict:
        norm = _normalize_darwinex_symbol(sym)
        if norm == "XAUUSD":
            return {
                "symbol": "XAUUSD",
                "digits": 2,
                "point": 0.01,
                "trade_contract_size": 100.0,
                "trade_tick_value": 0.86,
                "trade_tick_size": 0.01,
                "point_value_account_ccy": 86.0,
                "volume_min": 0.01,
                "volume_max": 100.0,
                "volume_step": 0.01,
            }
        return {
            "symbol": norm or sym,
            "digits": 3,
            "point": 0.001,
            "trade_contract_size": 100000.0,
            "trade_tick_value": 0.60,
            "trade_tick_size": 0.001,
            "point_value_account_ccy": 600.0,
            "volume_min": 0.01,
            "volume_max": 100.0,
            "volume_step": 0.01,
        }

    async def _mock_t15_get_open_positions(account_id: str) -> list:
        return list(t15_mock_positions)

    async def _mock_t15_place_bracket_order(account_id, symbol, direction, qty, entry_price, sl_price, tp_price) -> dict:
        t15_broker_calls.append((account_id, symbol, direction, float(qty), float(entry_price), float(sl_price), float(tp_price)))
        return {
            "status": "FILLED",
            "order_id": "DWX_TEST_15001",
            "price": float(entry_price),
            "qty": float(qty),
            "sl_price": float(sl_price),
            "tp_price": float(tp_price),
        }

    async def _mock_t15_get_closed_deal_info(symbol: str, ticket: int = 0) -> dict:
        t15_closed_deal_syms.append(symbol)
        return {
            "price": 2680.0,
            "profit": 129.0,
            "time": int(time.time()),
            "comment": "tp",
            "has_net_pnl": True,
            "net_pnl": 129.0,
        }

    async def _mock_t15_noop(*args, **kwargs):
        return None

    try:
        t15_tmp_dir.mkdir(parents=True, exist_ok=True)
        daemon._get_user_dir = lambda username=None: t15_tmp_dir

        # 15.1 Darwinex-Ticker-Übersetzung (_normalize_darwinex_symbol)
        assert _normalize_darwinex_symbol("GC=F") == "XAUUSD", "Test 15.1: GC=F -> XAUUSD fehlgeschlagen!"
        assert _normalize_darwinex_symbol("MGC") == "XAUUSD", "Test 15.1: MGC -> XAUUSD fehlgeschlagen!"
        assert _normalize_darwinex_symbol("CL=F") == "XTIUSD", "Test 15.1: CL=F -> XTIUSD fehlgeschlagen!"
        assert _normalize_darwinex_symbol("MCL") == "XTIUSD", "Test 15.1: MCL -> XTIUSD fehlgeschlagen!"
        assert _normalize_darwinex_symbol("NQ=F") == "NDX", "Test 15.1: NQ=F -> NDX fehlgeschlagen!"
        assert _normalize_darwinex_symbol("MNQ") == "NDX", "Test 15.1: MNQ -> NDX fehlgeschlagen!"
        assert _normalize_darwinex_symbol("EURUSD=X") == "EURUSD", "Test 15.1: EURUSD=X -> EURUSD fehlgeschlagen!"

        # 15.2 Strikte Queue-Trennung (_is_signal_owned_by_this_daemon)
        t15_sig_dwx_type = {"account_type": "darwinex", "account_id": "DWX_10K", "symbol": "GC=F"}
        t15_sig_dwx_user = {"username": "admin_darwinex", "symbol": "EURUSD=X"}
        t15_sig_ftmo = {"account_type": "ftmo", "account_id": "FTMO_80K", "symbol": "EURUSD=X"}
        t15_sig_eod = {"account_type": "eod_futures", "account_id": "MFFU_100K", "symbol": "MNQ"}

        t15_mod_globals["EXECUTOR_USER"] = "admin"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_dwx_type) is False, "Test 15.2: admin darf darwinex-Signal (account_type) nicht annehmen!"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_dwx_user) is False, "Test 15.2: admin darf darwinex-Signal (username) nicht annehmen!"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_ftmo) is True, "Test 15.2: admin muss FTMO-Signal annehmen!"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_eod) is True, "Test 15.2: admin muss EOD-Futures-Signal annehmen!"

        t15_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_dwx_type) is True, "Test 15.2: admin_darwinex muss darwinex-Signal (account_type) annehmen!"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_dwx_user) is True, "Test 15.2: admin_darwinex muss darwinex-Signal (username) annehmen!"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_ftmo) is False, "Test 15.2: admin_darwinex darf FTMO-Signal nicht annehmen!"
        assert daemon._is_signal_owned_by_this_daemon(t15_sig_eod) is False, "Test 15.2: admin_darwinex darf EOD-Futures-Signal nicht annehmen!"

        # 15.3 Isoliertes Darwinex-Konto & vollständiger Ausführungs-, Risiko-, Journal- & Ausstiegs-Pfad
        t15_cfg = {
            "lab_accounts": {
                "darwinex_zero_10k": {
                    "name": "Darwinex Zero 10k",
                    "broker": "darwinex",
                    "account_type": "darwinex",
                    "account_size": 10000.0,
                    "currency": "EUR",
                    "daily_loss_limit": 0.0,
                    "max_drawdown_pct": 0.10,
                    "fixed_risk_pct": 0.005,
                    "max_open_positions": 3,
                    "max_usd_cluster": 2,
                    "exit_profile": "ftmo_swing",
                }
            }
        }
        with open(t15_tmp_dir / "ticker_config.json", "w", encoding="utf-8") as f:
            json.dump(t15_cfg, f, indent=4)

        t15_mod_globals["MT5_ENABLED"] = True
        t15_mod_globals["NT8_ENABLED"] = False
        t15_mod_globals["MT5_AVAILABLE"] = True
        t15_mod_globals["mt5"] = _T15MockMT5()
        daemon.ftmo.connected = True
        daemon.ftmo._resolve_broker_symbol = _mock_t15_resolve_broker_symbol
        daemon.ftmo.get_account_info = _mock_t15_get_account_info
        daemon.ftmo.get_symbol_specs = _mock_t15_get_symbol_specs
        daemon.ftmo.get_open_positions = _mock_t15_get_open_positions
        daemon.ftmo.place_bracket_order = _mock_t15_place_bracket_order
        daemon.ftmo.get_closed_deal_info = _mock_t15_get_closed_deal_info
        daemon.reporter.report_step_1_signal = _mock_t15_noop
        daemon.reporter.report_step_2_order = _mock_t15_noop
        daemon.reporter.report_step_3_broker_exit = _mock_t15_noop

        # 15.3.1 Darwinex Long GC=F -> APPROVED & Durchreichung an MT5-Adapter
        res_t15_ok = await daemon.process_signal(
            account_type="darwinex",
            account_id="DARWINEX_TEST_10K",
            symbol="GC=F",
            direction="LONG",
            qty=1.0,
            entry=2650.0,
            sl=2640.0,
            tp=2680.0,
            current_price=2650.0,
            score=70,
            setup_type="SETUP_B",
            balance=10000.0,
            account_size=10000.0,
        )
        assert res_t15_ok.get("status") == "APPROVED", f"Test 15.3.1: Erwartet APPROVED für GC=F, erhalten: {res_t15_ok}"
        assert len(t15_broker_calls) == 1, f"Test 15.3.1: Erwartet 1 MT5-Orderaufruf, erhalten: {len(t15_broker_calls)}"
        t15_broker_res = res_t15_ok.get("broker_res", {})
        t15_exec_qty = float(t15_broker_res.get("qty", 0.0))
        assert t15_exec_qty > 0.0, f"Test 15.3.1: Ungültige ausgeführte Lotgröße: {t15_exec_qty}"
        assert abs(float(t15_broker_res.get("point_value_account_ccy", 0.0)) - 86.0) < 1e-6, (
            f"Test 15.3.1: Erwartet point_value_account_ccy=86.0, erhalten: {t15_broker_res.get('point_value_account_ccy')}"
        )

        # 15.3.2 Offene XAUUSD-Position -> weiteres GC=F-Signal liefert VETO_DUPLICATE_SYMBOL
        t15_mock_positions[:] = [{"symbol": "XAUUSD", "type": 0}]
        res_t15_dup = await daemon.process_signal(
            account_type="darwinex",
            account_id="DARWINEX_TEST_10K",
            symbol="GC=F",
            direction="LONG",
            qty=1.0,
            entry=2650.0,
            sl=2640.0,
            tp=2680.0,
            current_price=2650.0,
            score=70,
            setup_type="SETUP_B",
            balance=10000.0,
            account_size=10000.0,
        )
        assert res_t15_dup.get("status") == "DENIED" and res_t15_dup.get("resono_status") == "VETO_DUPLICATE_SYMBOL", (
            f"Test 15.3.2: Erwartet VETO_DUPLICATE_SYMBOL für GC=F bei offenem XAUUSD, erhalten: {res_t15_dup}"
        )
        assert len(t15_broker_calls) == 1, "Test 15.3.2: Duplikat darf keine weitere Broker-Order auslösen!"

        # 15.3.3 3 offene Positionen (XAUUSD, XTIUSD, NDX) -> 4. Signal USDJPY=X liefert VETO_OCCUPIED
        t15_mock_positions[:] = [
            {"symbol": "XAUUSD", "type": 0},
            {"symbol": "XTIUSD", "type": 0},
            {"symbol": "NDX", "type": 0},
        ]
        res_t15_full = await daemon.process_signal(
            account_type="darwinex",
            account_id="DARWINEX_TEST_10K",
            symbol="USDJPY=X",
            direction="LONG",
            qty=1.0,
            entry=150.0,
            sl=149.0,
            tp=152.0,
            current_price=150.0,
            score=70,
            setup_type="SETUP_B",
            balance=10000.0,
            account_size=10000.0,
        )
        assert res_t15_full.get("status") == "DENIED" and res_t15_full.get("resono_status") == "VETO_OCCUPIED", (
            f"Test 15.3.3: Erwartet VETO_OCCUPIED bei 3 offenen Positionen, erhalten: {res_t15_full}"
        )
        assert len(t15_broker_calls) == 1, "Test 15.3.3: 4. Signal darf keine Broker-Order auslösen!"

        # 15.4 Journal-Schreibung & Verifikation von Währung, Gebühren und dynamischem Risiko in EUR
        t15_journal_payload = {
            "broker_order_id": t15_broker_res.get("order_id", "DWX_TEST_15001"),
            "account_type": "darwinex",
            "account_name": "Darwinex Zero 10k",
            "account_id": "DARWINEX_TEST_10K",
            "symbol": "GC=F",
            "direction": "LONG",
            "execution_price": 2650.0,
            "entry": 2650.0,
            "sl_price": 2640.0,
            "tp_price": 2680.0,
            "qty": t15_exec_qty,
            "point_value_account_ccy": t15_broker_res.get("point_value_account_ccy", 86.0),
            "darwinex_has_live_specs": t15_broker_res.get("darwinex_has_live_specs", True),
            "account_currency": t15_broker_res.get("account_currency", "EUR"),
            "username": "admin_darwinex",
        }
        daemon._write_to_journal(t15_journal_payload)

        t15_journal_path = t15_tmp_dir / "trade_journal.csv"
        t15_row_open = None
        with open(t15_journal_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if str(row.get("id", "")).strip() == "DWX_TEST_15001":
                    t15_row_open = row
                    break

        assert t15_row_open is not None, "Test 15.4: Darwinex-Trade DWX_TEST_15001 nicht im Journal gefunden!"
        assert str(t15_row_open.get("currency", "")).strip() == "€", f"Test 15.4: Erwartet currency='€', erhalten: '{t15_row_open.get('currency')}'"
        assert str(t15_row_open.get("base_currency", "")).strip() == "EUR", f"Test 15.4: Erwartet base_currency='EUR', erhalten: '{t15_row_open.get('base_currency')}'"
        assert abs(float(t15_row_open.get("est_fees_eur", -1.0)) - 0.0) < 1e-6, f"Test 15.4: Erwartet est_fees_eur=0.0, erhalten: {t15_row_open.get('est_fees_eur')}"
        t15_expected_risk = 86.0 * 10.0 * t15_exec_qty
        assert abs(float(t15_row_open.get("planned_risk_eur", 0.0)) - t15_expected_risk) < 1e-6, (
            f"Test 15.4: Erwartet planned_risk_eur={t15_expected_risk}, erhalten: {t15_row_open.get('planned_risk_eur')}"
        )

        # 15.5 Broker-Exit-Sync (Position am Broker geschlossen -> Netto-PnL 129.0 EUR & Risiko genullt)
        t15_mock_positions[:] = []
        t15_sync_cnt = await daemon.sync_broker_exits()
        assert t15_sync_cnt == 1, f"Test 15.5: Erwartet 1 synchronisierten Darwinex-Exit, erhalten: {t15_sync_cnt}"
        assert t15_closed_deal_syms and t15_closed_deal_syms[0] == "XAUUSD", (
            f"Test 15.5: Erwartet kanonische Deal-Abfrage mit 'XAUUSD', erhalten: {t15_closed_deal_syms}"
        )

        t15_row_closed = None
        with open(t15_journal_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if str(row.get("id", "")).strip() == "DWX_TEST_15001":
                    t15_row_closed = row
                    break

        assert t15_row_closed is not None, "Test 15.5: Geschlossener Darwinex-Trade nicht im Journal gefunden!"
        assert str(t15_row_closed.get("status", "")).strip().upper() == "CLOSED", f"Test 15.5: Erwartet CLOSED, erhalten: {t15_row_closed.get('status')}"
        assert str(t15_row_closed.get("pnl_eur", "")).strip() == "129.0", f"Test 15.5: Erwartet pnl_eur='129.0', erhalten: '{t15_row_closed.get('pnl_eur')}'"
        assert str(t15_row_closed.get("current_risk_eur", "")).strip() == "0.00", f"Test 15.5: Erwartet current_risk_eur='0.00', erhalten: '{t15_row_closed.get('current_risk_eur')}'"

        logging.info("Test 15: Darwinex Ticker-Übersetzung, Queue-Trennung, Risiko-/Journal- & Exit-Pfad erfolgreich.")
    finally:
        t15_mod_globals["EXECUTOR_USER"] = orig_t15_executor_user
        t15_mod_globals["MT5_ENABLED"] = orig_t15_mt5_enabled
        t15_mod_globals["NT8_ENABLED"] = orig_t15_nt8_enabled
        t15_mod_globals["MT5_AVAILABLE"] = orig_t15_mt5_available
        t15_mod_globals["mt5"] = orig_t15_mt5_module
        daemon._get_user_dir = orig_t15_get_user_dir
        daemon.ftmo.connected = orig_t15_ftmo_connected
        daemon.ftmo._resolve_broker_symbol = orig_t15_ftmo_resolve_sym
        daemon.ftmo.get_account_info = orig_t15_ftmo_account_info
        daemon.ftmo.get_symbol_specs = orig_t15_ftmo_symbol_specs
        daemon.ftmo.get_open_positions = orig_t15_ftmo_open_positions
        daemon.ftmo.place_bracket_order = orig_t15_ftmo_place_order
        daemon.ftmo.get_closed_deal_info = orig_t15_ftmo_closed_deal
        daemon.reporter.report_step_1_signal = orig_t15_rep_s1
        daemon.reporter.report_step_2_order = orig_t15_rep_s2
        daemon.reporter.report_step_3_broker_exit = orig_t15_rep_s3
        shutil.rmtree(t15_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 16: Live-Kurs-Härtung (_fetch_fresh_live_price_for_approval) ---")
    from datetime import timedelta
    t16_tmp_dir = script_dir / "users" / f"_test16_tmp_{uuid.uuid4().hex[:8]}"
    orig_t16_yf_ticker = yf.Ticker
    orig_t16_get_user_dir = daemon._get_user_dir

    class _T16MockEmptyYfTicker:
        def __init__(self, sym):
            self.symbol = sym
            self.fast_info = {}

        def history(self, *args, **kwargs):
            raise RuntimeError("Simulated yfinance empty/rate-limit response")

    try:
        t16_tmp_dir.mkdir(parents=True, exist_ok=True)
        daemon._get_user_dir = lambda username=None: t16_tmp_dir
        yf.Ticker = _T16MockEmptyYfTicker

        # Fall 1: Unverzögerte Freigabe (< 30s Signalalter) -> sauberer Rückfall auf fallback_price 72.50
        t16_recent_ts = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
        t16_px_recent = await daemon._fetch_fresh_live_price_for_approval(
            symbol="CL=F",
            direction="LONG",
            account_type="eod_futures",
            fallback_price=72.50,
            is_simulation=False,
            signal_timestamp=t16_recent_ts,
        )
        assert abs(t16_px_recent - 72.50) < 1e-6, (
            f"Test 16 (Fall 1): Erwartet Fallback-Kurs 72.50 bei frischem Signal, erhalten: {t16_px_recent}"
        )

        # Fall 2: Verzögerte Freigabe (180s > 120s) -> Fail-Closed mit exakt 0.0
        t16_stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=180)).isoformat()
        t16_px_stale = await daemon._fetch_fresh_live_price_for_approval(
            symbol="CL=F",
            direction="LONG",
            account_type="eod_futures",
            fallback_price=72.50,
            is_simulation=False,
            signal_timestamp=t16_stale_ts,
        )
        assert t16_px_stale == 0.0, (
            f"Test 16 (Fall 2): Erwartet Fail-Closed 0.0 bei 180s altem Signal, erhalten: {t16_px_stale}"
        )

        logging.info("Test 16: Live-Kurs-Härtung (<= 120s Fallback vs. > 120s Fail-Closed) erfolgreich.")
    finally:
        yf.Ticker = orig_t16_yf_ticker
        daemon._get_user_dir = orig_t16_get_user_dir
        shutil.rmtree(t16_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 17: Telemetrie-Schärfung, Stufe-3-Klassifikation, _SO1-Nullung & Net-BE-Gebühren ---")
    t17_mod_globals = globals()
    t17_tmp_dir = script_dir / "users" / f"_test17_tmp_{uuid.uuid4().hex[:8]}"
    orig_t17_executor_user = t17_mod_globals["EXECUTOR_USER"]
    orig_t17_nt8_account = t17_mod_globals["NT8_ACCOUNT"]
    orig_t17_mt5_login = t17_mod_globals["MT5_LOGIN"]
    orig_t17_mt5_available = t17_mod_globals["MT5_AVAILABLE"]
    orig_t17_get_user_dir = daemon._get_user_dir
    orig_t17_ftmo_connected = daemon.ftmo.connected
    orig_t17_ftmo_partial_close = daemon.ftmo.partial_close
    orig_t17_ftmo_modify_sl = daemon.ftmo.modify_stop_loss
    orig_t17_rep_2c = daemon.reporter.report_step_2c_scale_out
    t17_so_reports = []
    t17_so_name = f"sig_t17_so_{uuid.uuid4().hex[:8]}.json"

    async def _mock_t17_partial_close(account_id: str, symbol: str, qty: float, is_long: bool, current_price: float = 0.0, order_id: str = "") -> dict:
        return {
            "status": "FILLED",
            "order_id": "T17_PC_1",
            "price": float(current_price or 1.10500),
            "qty": float(qty),
        }

    async def _mock_t17_modify_sl(account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
        return {
            "status": "MODIFIED",
            "new_sl": float(new_sl),
        }

    async def _mock_t17_report_2c(account_id, symbol, sold_qty, exit_price, pnl_str, runner_qty, new_sl, runner_risk_eur, currency_symbol="€"):
        t17_so_reports.append({
            "account_id": account_id,
            "symbol": symbol,
            "sold_qty": sold_qty,
            "exit_price": exit_price,
            "pnl_str": pnl_str,
            "runner_qty": runner_qty,
            "new_sl": new_sl,
            "runner_risk_eur": runner_risk_eur,
            "currency_symbol": currency_symbol,
        })

    try:
        t17_tmp_dir.mkdir(parents=True, exist_ok=True)
        t17_cfg = {
            "lab_accounts": {
                "ftmo_80k": {
                    "name": "FTMO 80k Auto",
                    "broker": "ftmo",
                    "account_type": "ftmo",
                    "account_size": 80000.0,
                    "currency": "EUR",
                },
                "mffu_100k": {
                    "name": "MFFU EOD Auto",
                    "broker": "mffu",
                    "account_type": "eod_futures",
                    "account_size": 100000.0,
                },
            }
        }
        with open(t17_tmp_dir / "ticker_config.json", "w", encoding="utf-8") as f:
            json.dump(t17_cfg, f, indent=4)

        t17_mod_globals["EXECUTOR_USER"] = "admin"
        t17_mod_globals["NT8_ACCOUNT"] = "DEMO10121489"
        t17_mod_globals["MT5_LOGIN"] = 1515387754
        t17_mod_globals["MT5_AVAILABLE"] = False
        daemon._get_user_dir = lambda username=None: t17_tmp_dir
        daemon.ftmo.connected = False
        daemon.ftmo.partial_close = _mock_t17_partial_close
        daemon.ftmo.modify_stop_loss = _mock_t17_modify_sl
        daemon.reporter.report_step_2c_scale_out = _mock_t17_report_2c

        # 17.1 Konto-Klartext-Auflösung
        assert daemon._resolve_account_display_name("ftmo", "AUTO_ROUTED", "") == "FTMO 80k Auto (1515387754)", (
            f"Test 17.1: FTMO AUTO_ROUTED falsch aufgelöst: {daemon._resolve_account_display_name('ftmo', 'AUTO_ROUTED', '')}"
        )
        assert daemon._resolve_account_display_name("eod_futures", "DEMO_SPOOLER", "") == "MFFU EOD Auto (DEMO10121489)", (
            f"Test 17.1: EOD DEMO_SPOOLER falsch aufgelöst: {daemon._resolve_account_display_name('eod_futures', 'DEMO_SPOOLER', '')}"
        )
        assert daemon._resolve_account_display_name("ftmo", "", "") == "FTMO 80k Auto (1515387754)", (
            f"Test 17.1: Leerer Account-String falsch aufgelöst: {daemon._resolve_account_display_name('ftmo', '', '')}"
        )

        # 17.2 Positions-Umfang (Runner vs. Gesamtposition)
        t17_scope_rows = [
            {"id": "T17_FULL", "position_size": "2.0"},
            {"id": "T17_RUN", "position_size": "0.50"},
            {"id": "T17_RUN_SO1", "position_size": "0.50"},
        ]
        t17_full_scope = daemon._format_position_scope(t17_scope_rows[0], t17_scope_rows)
        t17_run_scope = daemon._format_position_scope(t17_scope_rows[1], t17_scope_rows)
        assert t17_full_scope == "Gesamtposition (100 %, 2)", f"Test 17.2: Erwartet Gesamtposition, erhalten: {t17_full_scope}"
        assert t17_run_scope == "Runner (Restposition nach Scale-Out, 0.5)", f"Test 17.2: Erwartet Runner, erhalten: {t17_run_scope}"

        # 17.3 Differenzierte Stufe-3-Ausstiegsklassifikation
        c_tp = daemon._classify_broker_exit("LONG", 1.10000, 1.09500, 1.09500, 1.11000, 1.11000, 450.0, "[tp]")
        assert c_tp[0] == "BROKER_TP_HIT", f"Test 17.3a: Erwartet BROKER_TP_HIT, erhalten: {c_tp}"

        c_be_long = daemon._classify_broker_exit("LONG", 1.10000, 1.09500, 1.10005, 1.11000, 1.10005, 0.40, "[sl 1.10005]")
        assert c_be_long[0] == "BROKER_BREAKEVEN_STOP", f"Test 17.3b (Long): Erwartet BROKER_BREAKEVEN_STOP, erhalten: {c_be_long}"

        c_be_short = daemon._classify_broker_exit("SHORT", 1.27000, 1.27500, 1.26995, 1.25500, 1.26995, 0.35, "[sl 1.26995]")
        assert c_be_short[0] == "BROKER_BREAKEVEN_STOP", f"Test 17.3b (Short): Erwartet BROKER_BREAKEVEN_STOP, erhalten: {c_be_short}"

        c_trail = daemon._classify_broker_exit("LONG", 1.10000, 1.09500, 1.10400, 1.11500, 1.10400, 180.0, "[sl 1.10400]")
        assert c_trail[0] == "BROKER_TRAILING_STOP", f"Test 17.3c: Erwartet BROKER_TRAILING_STOP, erhalten: {c_trail}"

        c_sl = daemon._classify_broker_exit("LONG", 1.10000, 1.09500, 1.09500, 1.11500, 1.09500, -240.0, "[sl 1.09500]")
        assert c_sl[0] == "BROKER_SL_HIT", f"Test 17.3d: Erwartet BROKER_SL_HIT, erhalten: {c_sl}"

        # 17.4 _SO1-Restrisiko-Nullung & Stufe-2c-Telemetrie über watch_signal_queue()
        t17_seed_so = {
            "broker_order_id": "T17_SO_50001",
            "account_type": "ftmo",
            "account_id": "AUTO_ROUTED",
            "symbol": "EURUSD=X",
            "direction": "LONG",
            "execution_price": 1.10000,
            "sl_price": 1.09500,
            "tp_price": 1.11500,
            "qty": 1.0,
            "username": "admin",
        }
        daemon._write_to_journal(t17_seed_so)

        t17_so_payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "SCALE_OUT_AND_PROTECT",
            "account_type": "ftmo",
            "account_id": "AUTO_ROUTED",
            "trade_id": "T17_SO_50001",
            "symbol": "EURUSD=X",
            "close_qty": 0.5,
            "runner_qty": 0.5,
            "exit_price": 1.10500,
            "new_sl": 1.10010,
            "username": "admin",
        }
        t17_so_pending = daemon.dir_pending / t17_so_name
        t17_so_tmp = t17_so_pending.with_suffix(".tmp")
        with open(t17_so_tmp, "w", encoding="utf-8") as f:
            json.dump(t17_so_payload, f, indent=4)
        t17_so_tmp.replace(t17_so_pending)

        t17_so_exec = daemon.dir_executed / t17_so_name
        for _ in range(30):
            if t17_so_exec.exists():
                break
            await asyncio.sleep(0.2)

        assert t17_so_exec.exists(), "Test 17.4: SCALE_OUT_AND_PROTECT wurde nicht nach 03_executed verschoben!"

        t17_jpath = t17_tmp_dir / "trade_journal.csv"
        t17_rows_by_id = {}
        with open(t17_jpath, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                t17_rows_by_id[str(row.get("id", "")).strip()] = row

        t17_so1_row = t17_rows_by_id.get("T17_SO_50001_SO1")
        t17_runner_row = t17_rows_by_id.get("T17_SO_50001")
        assert t17_so1_row is not None, "Test 17.4: Teilverkaufs-Zeile T17_SO_50001_SO1 fehlt im Journal!"
        assert t17_runner_row is not None, "Test 17.4: Runner-Zeile T17_SO_50001 fehlt im Journal!"
        assert str(t17_so1_row.get("status", "")).strip().upper() == "CLOSED", f"Test 17.4: _SO1 erwartet CLOSED, erhalten: {t17_so1_row.get('status')}"
        assert str(t17_so1_row.get("current_risk_eur", "")).strip() == "0.00", f"Test 17.4: _SO1 erwartet current_risk_eur='0.00', erhalten: {t17_so1_row.get('current_risk_eur')}"
        assert float(t17_so1_row.get("planned_risk_eur", 0.0)) > 0.0, f"Test 17.4: _SO1 planned_risk_eur darf nicht 0 sein: {t17_so1_row.get('planned_risk_eur')}"
        assert str(t17_runner_row.get("status", "")).strip().upper() == "OPEN", f"Test 17.4: Runner erwartet OPEN, erhalten: {t17_runner_row.get('status')}"
        assert str(t17_runner_row.get("current_risk_eur", "")).strip() == "0.00", f"Test 17.4: Runner erwartet current_risk_eur='0.00', erhalten: {t17_runner_row.get('current_risk_eur')}"
        assert len(t17_so_reports) == 1, f"Test 17.4: Erwartet genau 1 report_step_2c_scale_out Aufruf, erhalten: {len(t17_so_reports)}"
        assert t17_so_reports[0]["account_id"] == "FTMO 80k Auto (1515387754)", f"Test 17.4: Klartext-Konto in 2c falsch: {t17_so_reports[0]['account_id']}"

        # 17.5 Gebührenschätzung für Netto-Break-Even in _write_to_journal
        daemon._write_to_journal({
            "broker_order_id": "T17_FEE_FTMO",
            "account_type": "ftmo",
            "account_name": "FTMO 80k Auto",
            "symbol": "EURUSD=X",
            "direction": "LONG",
            "execution_price": 1.10000,
            "sl_price": 1.09500,
            "tp_price": 1.11500,
            "qty": 1.0,
            "username": "admin",
        })
        daemon._write_to_journal({
            "broker_order_id": "T17_FEE_DWX_FX",
            "account_type": "darwinex",
            "account_name": "Darwinex Zero 10k",
            "symbol": "EURUSD=X",
            "direction": "LONG",
            "execution_price": 1.10000,
            "sl_price": 1.09500,
            "tp_price": 1.11500,
            "qty": 1.0,
            "username": "admin",
        })
        daemon._write_to_journal({
            "broker_order_id": "T17_FEE_DWX_CFD",
            "account_type": "darwinex",
            "account_name": "Darwinex Zero 10k",
            "symbol": "XAUUSD",
            "direction": "LONG",
            "execution_price": 2650.0,
            "sl_price": 2640.0,
            "tp_price": 2680.0,
            "qty": 1.0,
            "username": "admin",
        })

        t17_fee_rows = {}
        with open(t17_jpath, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                t17_fee_rows[str(row.get("id", "")).strip()] = row

        assert abs(float(t17_fee_rows["T17_FEE_FTMO"]["est_fees_eur"]) - 5.5) < 1e-6, (
            f"Test 17.5: FTMO Forex 1.0 Lot erwartet est_fees_eur=5.5, erhalten: {t17_fee_rows['T17_FEE_FTMO']['est_fees_eur']}"
        )
        assert abs(float(t17_fee_rows["T17_FEE_DWX_FX"]["est_fees_eur"]) - 5.0) < 1e-6, (
            f"Test 17.5: Darwinex Forex 1.0 Lot erwartet est_fees_eur=5.0, erhalten: {t17_fee_rows['T17_FEE_DWX_FX']['est_fees_eur']}"
        )
        assert abs(float(t17_fee_rows["T17_FEE_DWX_CFD"]["est_fees_eur"]) - 0.0) < 1e-6, (
            f"Test 17.5: Darwinex CFD XAUUSD erwartet est_fees_eur=0.0, erhalten: {t17_fee_rows['T17_FEE_DWX_CFD']['est_fees_eur']}"
        )

        logging.info("Test 17: Telemetrie-Schärfung, Stufe-3-Klassifikation, _SO1-Nullung & Net-BE-Gebühren erfolgreich.")
    finally:
        t17_mod_globals["EXECUTOR_USER"] = orig_t17_executor_user
        t17_mod_globals["NT8_ACCOUNT"] = orig_t17_nt8_account
        t17_mod_globals["MT5_LOGIN"] = orig_t17_mt5_login
        t17_mod_globals["MT5_AVAILABLE"] = orig_t17_mt5_available
        daemon._get_user_dir = orig_t17_get_user_dir
        daemon.ftmo.connected = orig_t17_ftmo_connected
        daemon.ftmo.partial_close = orig_t17_ftmo_partial_close
        daemon.ftmo.modify_stop_loss = orig_t17_ftmo_modify_sl
        daemon.reporter.report_step_2c_scale_out = orig_t17_rep_2c
        for q_dir in (daemon.dir_pending, daemon.dir_processing, daemon.dir_executed, daemon.dir_rejected):
            t17_art = q_dir / t17_so_name
            if t17_art.exists():
                try:
                    t17_art.unlink()
                except OSError:
                    pass
        shutil.rmtree(t17_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 18: /fleet-Live-Abgleich, Darwinex-Snapshot & NT8-Livekurs-Priorisierung ---")
    t18_mod_globals = globals()
    t18_tmp_dir = script_dir / "users" / f"_test18_tmp_{uuid.uuid4().hex[:8]}"
    t18_dwx_dir = script_dir / "users" / "admin_darwinex"
    t18_dwx_snap_path = t18_dwx_dir / "fleet_snapshot.json"
    t18_dwx_dir_existed = t18_dwx_dir.exists()
    t18_dwx_snap_existed = t18_dwx_snap_path.exists()
    t18_orig_dwx_snap_bytes = t18_dwx_snap_path.read_bytes() if t18_dwx_snap_existed else None

    orig_t18_executor_user = t18_mod_globals["EXECUTOR_USER"]
    orig_t18_nt8_enabled = t18_mod_globals["NT8_ENABLED"]
    orig_t18_mt5_enabled = t18_mod_globals["MT5_ENABLED"]
    orig_t18_nt8_account = t18_mod_globals["NT8_ACCOUNT"]
    orig_t18_mt5_login = t18_mod_globals["MT5_LOGIN"]
    orig_t18_mt5_available = t18_mod_globals["MT5_AVAILABLE"]
    orig_t18_yf_ticker = yf.Ticker
    orig_t18_get_user_dir = daemon._get_user_dir
    orig_t18_nt8_connected = daemon.nt8.connected
    orig_t18_ftmo_connected = daemon.ftmo.connected
    orig_t18_nt8_positions = daemon.nt8.get_open_positions
    orig_t18_ftmo_positions = daemon.ftmo.get_open_positions
    orig_t18_nt8_send = daemon.nt8._send_command
    orig_t18_resolve_live = daemon._resolve_live_risk_state
    orig_t18_ops_send = daemon.ops_reporter.send_message

    t18_yf_calls = []
    t18_fleet_msgs = []
    t18_mock_nt8_pos = []
    t18_mock_ftmo_pos = []

    class _T18MockBlockedYfTicker:
        def __init__(self, sym):
            t18_yf_calls.append(sym)
            self.fast_info = {}

        def history(self, *args, **kwargs):
            raise RuntimeError("Simulated offline yf.Ticker in Test 18")

    async def _mock_t18_nt8_positions(acc_id: str):
        return list(t18_mock_nt8_pos)

    async def _mock_t18_ftmo_positions(acc_id: str):
        return list(t18_mock_ftmo_pos)

    async def _mock_t18_nt8_send(cmd_dict: dict, timeout: float = 10.0, allow_reconnect: bool = True) -> dict:
        return {"status": "FAILED", "reason": "SHOULD_NOT_BE_CALLED"}

    async def _mock_t18_resolve_live(account_type: str, account_id: str, fb_balance: float = 0.0, fb_trailing_threshold: float = 0.0) -> dict:
        if account_type in ("eod_futures", "apex"):
            return {
                "live_connected": True,
                "account_size": 100000.0,
                "current_balance": 101200.0,
                "high_watermark": 101200.0,
                "daily_loss_limit": 0.0,
                "max_trailing_dd": 3000.0,
                "max_dd_buffer": 3000.0,
                "daily_buffer": 0.0,
                "live_daily_pnl": 250.0,
                "raw_info": {"currency": "USD"},
            }
        return {
            "live_connected": True,
            "account_size": 80000.0,
            "current_balance": 81500.0,
            "max_dd_buffer": 9500.0,
            "daily_buffer": 4000.0,
            "live_daily_pnl": 180.0,
            "raw_info": {"balance": 81320.0, "currency": "EUR"},
        }

    async def _mock_t18_ops_send(msg: str):
        t18_fleet_msgs.append(msg)

    try:
        t18_tmp_dir.mkdir(parents=True, exist_ok=True)
        t18_mod_globals["EXECUTOR_USER"] = "admin"
        t18_mod_globals["NT8_ENABLED"] = True
        t18_mod_globals["MT5_ENABLED"] = False
        t18_mod_globals["NT8_ACCOUNT"] = "DEMO10121489"
        t18_mod_globals["MT5_LOGIN"] = 1515387754
        t18_mod_globals["MT5_AVAILABLE"] = False
        yf.Ticker = _T18MockBlockedYfTicker
        daemon._get_user_dir = lambda username=None: t18_tmp_dir
        daemon.nt8.connected = True
        daemon.ftmo.connected = False
        daemon.nt8.get_open_positions = _mock_t18_nt8_positions
        daemon.ftmo.get_open_positions = _mock_t18_ftmo_positions
        daemon.nt8._send_command = _mock_t18_nt8_send
        daemon._resolve_live_risk_state = _mock_t18_resolve_live
        daemon.ops_reporter.send_message = _mock_t18_ops_send

        # 18.1a Snapshot-Alias-Spiegelung (MNQ -> MNQ und NQ=F)
        t18_live_prices = await daemon._collect_live_prices_for_snapshot(
            apex_positions=[{"instrument": "MNQ 12-26", "price": 21450.25}],
            ftmo_positions=[],
        )
        assert "MNQ" in t18_live_prices and abs(t18_live_prices["MNQ"]["last"] - 21450.25) < 1e-6, (
            f"Test 18.1a: MNQ fehlt oder falscher Kurs in live_prices: {t18_live_prices}"
        )
        assert "NQ=F" in t18_live_prices and abs(t18_live_prices["NQ=F"]["last"] - 21450.25) < 1e-6, (
            f"Test 18.1a: NQ=F Alias-Spiegelung fehlt in live_prices: {t18_live_prices}"
        )

        # 18.1b NinjaTraderAdapter.place_bracket_order ohne yf.Ticker bei ungültigem SL
        t18_yf_calls.clear()
        t18_sl_res = await daemon.nt8.place_bracket_order(
            account_id="DEMO10121489",
            symbol="MNQ",
            direction="LONG",
            qty=1,
            entry_price=21450.0,
            sl_price=21460.0,
            tp_price=21550.0,
        )
        assert t18_sl_res.get("status") == "FAILED", f"Test 18.1b: Erwartet FAILED bei SL >= Entry, erhalten: {t18_sl_res}"
        assert len(t18_yf_calls) == 0, f"Test 18.1b: yf.Ticker darf in place_bracket_order nicht aufgerufen werden! Aufrufe: {t18_yf_calls}"

        # 18.1c _fetch_fresh_live_price_for_approval aus frischer fleet_snapshot.json (NQ=F gegen MNQ)
        t18_snap_path = t18_tmp_dir / "fleet_snapshot.json"
        with open(t18_snap_path, "w", encoding="utf-8") as f:
            json.dump({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "live_prices": {
                    "MNQ": {
                        "bid": 21450.0,
                        "ask": 21450.5,
                        "last": 21450.25,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }
                },
            }, f, indent=4)

        t18_yf_calls.clear()
        t18_px_snap = await daemon._fetch_fresh_live_price_for_approval(
            symbol="NQ=F",
            direction="LONG",
            account_type="eod_futures",
            fallback_price=21000.0,
        )
        assert abs(t18_px_snap - 21450.5) < 1e-6, f"Test 18.1c (Snapshot): Erwartet 21450.5, erhalten: {t18_px_snap}"
        assert len(t18_yf_calls) == 0, f"Test 18.1c (Snapshot): yf.Ticker darf nicht aufgerufen werden! Aufrufe: {t18_yf_calls}"

        # 18.1d _fetch_fresh_live_price_for_approval aus nt8.get_open_positions ohne yf.Ticker
        t18_snap_path.unlink()
        t18_mock_nt8_pos[:] = [{"instrument": "MNQ 12-26", "market_price": 21480.75}]
        t18_yf_calls.clear()
        t18_px_pos = await daemon._fetch_fresh_live_price_for_approval(
            symbol="NQ=F",
            direction="LONG",
            account_type="eod_futures",
            fallback_price=21000.0,
        )
        assert abs(t18_px_pos - 21480.75) < 1e-6, f"Test 18.1d (NT8 Pos): Erwartet 21480.75, erhalten: {t18_px_pos}"
        assert len(t18_yf_calls) == 0, f"Test 18.1d (NT8 Pos): yf.Ticker darf nicht aufgerufen werden! Aufrufe: {t18_yf_calls}"

        # 18.1e 150s altes Signal (<= 180.0s) fällt sauber auf fallback_price zurück
        t18_mock_nt8_pos[:] = []
        t18_ts_150s = (datetime.now(timezone.utc) - timedelta(seconds=150)).isoformat()
        t18_px_150s = await daemon._fetch_fresh_live_price_for_approval(
            symbol="CL=F",
            direction="LONG",
            account_type="eod_futures",
            fallback_price=74.25,
            is_simulation=False,
            signal_timestamp=t18_ts_150s,
        )
        assert abs(t18_px_150s - 74.25) < 1e-6, f"Test 18.1e (150s Fallback): Erwartet 74.25, erhalten: {t18_px_150s}"

        # 18.2 /fleet-Live-Abgleich & Darwinex-Integration
        t18_cfg = {
            "lab_accounts": {
                "ftmo_80k": {
                    "name": "FTMO 80k Auto",
                    "broker": "ftmo",
                    "account_type": "ftmo",
                    "account_size": 80000.0,
                    "currency": "EUR",
                },
                "mffu_100k": {
                    "name": "MFFU EOD Auto",
                    "broker": "mffu",
                    "account_type": "eod_futures",
                    "execution_mode": "SEMI_AUTO",
                    "risk_gear": "EVAL_TURBO",
                    "account_size": 100000.0,
                },
            }
        }
        with open(t18_tmp_dir / "ticker_config.json", "w", encoding="utf-8") as f:
            json.dump(t18_cfg, f, indent=4)

        t18_journal_header = [
            "id", "account_name", "entry_date", "exit_date", "symbol", "name", "direction",
            "signal_price", "entry_price", "currency", "fx_rate", "position_size", "contract_type",
            "point_value", "base_currency", "invest_eur", "sl_price", "current_sl", "tp_price",
            "planned_risk_eur", "current_risk_eur", "est_fees_eur", "master_score", "setup_type",
            "mc_robustness", "atr_days", "exit_mode", "status", "exit_price", "pnl_eur",
            "pnl_pct", "r_multiple", "exit_reason", "notes", "strategy_version", "execution_type",
        ]
        t18_journal_rows = [
            {
                "id": "990001",
                "account_name": "FTMO 80k Auto (1515387754)",
                "symbol": "EURUSD=X",
                "direction": "LONG",
                "entry_price": "1.10000",
                "currency": "€",
                "fx_rate": "0.90909",
                "position_size": "0.5",
                "point_value": "100000.0",
                "sl_price": "1.09500",
                "current_sl": "1.09700",
                "planned_risk_eur": "227.27",
                "current_risk_eur": "136.36",
                "status": "OPEN",
            },
            {
                "id": "990001_SO1",
                "account_name": "FTMO 80k Auto (1515387754)",
                "symbol": "EURUSD=X",
                "direction": "LONG",
                "entry_price": "1.10000",
                "currency": "€",
                "fx_rate": "0.90909",
                "position_size": "0.5",
                "point_value": "100000.0",
                "sl_price": "1.09500",
                "current_sl": "1.09500",
                "planned_risk_eur": "227.27",
                "current_risk_eur": "0.00",
                "status": "CLOSED",
            },
            {
                "id": "990002",
                "account_name": "FTMO 80k Auto (1515387754)",
                "symbol": "GBPUSD=X",
                "direction": "SHORT",
                "entry_price": "1.27000",
                "currency": "€",
                "fx_rate": "0.90909",
                "position_size": "0.5",
                "point_value": "100000.0",
                "sl_price": "1.27500",
                "current_sl": "1.27500",
                "planned_risk_eur": "250.00",
                "current_risk_eur": "250.00",
                "status": "OPEN",
            },
            {
                "id": "990003",
                "account_name": "MFFU EOD Auto (DEMO10121489)",
                "symbol": "MNQ",
                "direction": "LONG",
                "entry_price": "21000.0",
                "currency": "$",
                "fx_rate": "1.0",
                "position_size": "1",
                "point_value": "2.0",
                "sl_price": "20950.0",
                "current_sl": "20950.0",
                "planned_risk_eur": "100.00",
                "current_risk_eur": "100.00",
                "status": "OPEN",
            },
        ]
        with open(t18_tmp_dir / "trade_journal.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=t18_journal_header)
            writer.writeheader()
            for r in t18_journal_rows:
                full_r = {k: "" for k in t18_journal_header}
                full_r.update(r)
                writer.writerow(full_r)

        t18_dwx_dir.mkdir(parents=True, exist_ok=True)
        with open(t18_dwx_snap_path, "w", encoding="utf-8") as f:
            json.dump({
                "schema_version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "accounts": {
                    "darwinex": {
                        "account_name": "Darwinex Zero 10k",
                        "account_id": "DWX_10001",
                        "currency": "EUR",
                        "equity": 10250.50,
                        "daily_pnl": 85.20,
                        "max_dd_buffer": 1250.50,
                    }
                },
            }, f, indent=4)

        t18_mod_globals["MT5_ENABLED"] = True
        daemon.ftmo.connected = True
        t18_mock_ftmo_pos[:] = [{
            "ticket": 990001,
            "identifier": 990001,
            "symbol": "EURUSD",
            "type": 0,
            "volume": 0.50,
            "price_open": 1.10000,
            "price_current": 1.10450,
            "sl": 1.09700,
        }]
        t18_mock_nt8_pos[:] = [{
            "instrument": "MNQ 12-26",
            "qty": 1,
            "market_position": "Long",
            "price": 21040.0,
            "average_price": 21000.0,
            "sl": 20950.0,
        }]

        t18_yf_calls.clear()
        t18_fleet_msgs.clear()
        await daemon._cmd_fleet()

        assert len(t18_yf_calls) == 0, f"Test 18.2: _cmd_fleet darf yf.Ticker nicht aufrufen! Aufrufe: {t18_yf_calls}"
        assert len(t18_fleet_msgs) == 1, f"Test 18.2: Erwartet genau 1 /fleet-Nachricht, erhalten: {len(t18_fleet_msgs)}"
        t18_report = t18_fleet_msgs[0]
        assert "Runner (Restposition nach Scale-Out, 0.5)" in t18_report, f"Test 18.2: Runner-Kennzeichnung fehlt im /fleet-Bericht:\n{t18_report}"
        assert "1.10450" in t18_report, f"Test 18.2: Live-Kurs 1.10450 fehlt im /fleet-Bericht:\n{t18_report}"
        assert "21040.00" in t18_report, f"Test 18.2: NT8 Live-Kurs 21040.00 fehlt im /fleet-Bericht:\n{t18_report}"
        assert "Gesamtes Restrisiko (EUR): <b>136.36 €</b>" in t18_report, f"Test 18.2: EUR-Restrisiko (ohne Phantom-Position) fehlerhaft:\n{t18_report}"
        assert "Gesamtes Restrisiko (USD): <b>100.00 $</b>" in t18_report, f"Test 18.2: USD-Restrisiko fehlerhaft:\n{t18_report}"
        assert "Journal ohne Live-Position" in t18_report, f"Test 18.2: Warnhinweis für verwaiste Journal-Position fehlt:\n{t18_report}"
        assert "Darwinex (Autark)" in t18_report and "Darwinex Zero 10k" in t18_report, f"Test 18.2: Autarker Darwinex-Block fehlt im /fleet-Bericht:\n{t18_report}"

        logging.info("Test 18: /fleet-Live-Abgleich, Darwinex-Snapshot & NT8-Livekurs-Priorisierung erfolgreich.")
    finally:
        t18_mod_globals["EXECUTOR_USER"] = orig_t18_executor_user
        t18_mod_globals["NT8_ENABLED"] = orig_t18_nt8_enabled
        t18_mod_globals["MT5_ENABLED"] = orig_t18_mt5_enabled
        t18_mod_globals["NT8_ACCOUNT"] = orig_t18_nt8_account
        t18_mod_globals["MT5_LOGIN"] = orig_t18_mt5_login
        t18_mod_globals["MT5_AVAILABLE"] = orig_t18_mt5_available
        yf.Ticker = orig_t18_yf_ticker
        daemon._get_user_dir = orig_t18_get_user_dir
        daemon.nt8.connected = orig_t18_nt8_connected
        daemon.ftmo.connected = orig_t18_ftmo_connected
        daemon.nt8.get_open_positions = orig_t18_nt8_positions
        daemon.ftmo.get_open_positions = orig_t18_ftmo_positions
        daemon.nt8._send_command = orig_t18_nt8_send
        daemon._resolve_live_risk_state = orig_t18_resolve_live
        daemon.ops_reporter.send_message = orig_t18_ops_send
        if t18_dwx_snap_existed and t18_orig_dwx_snap_bytes is not None:
            t18_dwx_snap_path.write_bytes(t18_orig_dwx_snap_bytes)
        elif t18_dwx_snap_path.exists():
            try:
                t18_dwx_snap_path.unlink()
            except OSError:
                pass
        if not t18_dwx_dir_existed and t18_dwx_dir.exists():
            try:
                t18_dwx_dir.rmdir()
            except OSError:
                pass
        shutil.rmtree(t18_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 19: NT8 GET_QUOTE-Protokoll, Snapshot-Ticks & SEMI_AUTO-Live-Quote ---")
    t19_mod_globals = globals()
    t19_tmp_dir = script_dir / "users" / f"_test19_tmp_{uuid.uuid4().hex[:8]}"
    orig_t19_nt8_enabled = t19_mod_globals["NT8_ENABLED"]
    orig_t19_mt5_enabled = t19_mod_globals["MT5_ENABLED"]
    orig_t19_nt8_account = t19_mod_globals["NT8_ACCOUNT"]
    orig_t19_nt8_connected = daemon.nt8.connected
    orig_t19_ftmo_connected = daemon.ftmo.connected
    orig_t19_nt8_send = daemon.nt8._send_command
    orig_t19_nt8_get_quote = daemon.nt8.get_quote
    orig_t19_nt8_positions = daemon.nt8.get_open_positions
    orig_t19_get_user_dir = daemon._get_user_dir
    orig_t19_load_lab_cfg = daemon._load_lab_accounts_config
    orig_t19_yf_ticker = yf.Ticker

    t19_sent_cmds = []
    t19_yf_calls = []

    class _T19MockBlockedYfTicker:
        def __init__(self, sym):
            t19_yf_calls.append(sym)
            self.fast_info = {}

        def history(self, *args, **kwargs):
            raise RuntimeError("Simulated offline yf.Ticker in Test 19")

    async def _mock_t19_send_command(cmd_dict: dict, timeout: float = 10.0, allow_reconnect: bool = True) -> dict:
        t19_sent_cmds.append(dict(cmd_dict))
        return {
            "status": "OK",
            "correlation_id": cmd_dict.get("correlation_id", ""),
            "instrument": "MNQ 12-26",
            "symbol": "MNQ",
            "last": 21500.25,
            "bid": 21500.00,
            "ask": 21500.50,
        }

    async def _mock_t19_get_quote(symbol: str, account_id: str = "") -> dict | None:
        norm = daemon.nt8._resolve_micro_symbol(symbol)
        if norm == "M6E":
            return {"symbol": "M6E", "last": 1.08500, "bid": 1.08495, "ask": 1.08515}
        if norm == "MNQ":
            return {"symbol": "MNQ", "last": 21500.25, "bid": 21500.00, "ask": 21500.50}
        return None

    async def _mock_t19_nt8_positions(acc_id: str):
        return []

    try:
        t19_tmp_dir.mkdir(parents=True, exist_ok=True)
        t19_mod_globals["NT8_ENABLED"] = True
        t19_mod_globals["MT5_ENABLED"] = False
        t19_mod_globals["NT8_ACCOUNT"] = "DEMO_NT8"
        daemon.nt8.connected = True
        daemon.ftmo.connected = False
        daemon._get_user_dir = lambda username=None: t19_tmp_dir
        daemon._load_lab_accounts_config = lambda: ({"tickers": ["NQ=F", "6E=F"]}, {})
        yf.Ticker = _T19MockBlockedYfTicker

        # 19a) NinjaTraderAdapter.get_quote("NQ=F", "DEMO_NT8") Protokoll- und Parser-Prüfung
        daemon.nt8._send_command = _mock_t19_send_command
        t19_quote = await daemon.nt8.get_quote("NQ=F", "DEMO_NT8")
        assert len(t19_sent_cmds) == 1, f"Test 19a: Erwartet 1 _send_command Aufruf, erhalten: {len(t19_sent_cmds)}"
        assert t19_sent_cmds[0].get("command") == "GET_QUOTE", f"Test 19a: Falsches Kommando: {t19_sent_cmds[0]}"
        assert t19_sent_cmds[0].get("account") == "DEMO_NT8", f"Test 19a: Falsches Konto: {t19_sent_cmds[0]}"
        t19_instr = str(t19_sent_cmds[0].get("instrument", ""))
        assert t19_instr.startswith("MNQ ") and re.match(r"^MNQ \d{2}-\d{2}$", t19_instr), (
            f"Test 19a: Falsches Instrument-Format (erwartet 'MNQ MM-YY'): {t19_sent_cmds[0]}"
        )
        assert isinstance(t19_quote, dict), f"Test 19a: Erwartet Quote-Dictionary, erhalten: {t19_quote}"
        assert abs(t19_quote["last"] - 21500.25) < 1e-6, f"Test 19a: Falscher last-Kurs: {t19_quote}"
        assert abs(t19_quote["bid"] - 21500.00) < 1e-6, f"Test 19a: Falscher bid-Kurs: {t19_quote}"
        assert abs(t19_quote["ask"] - 21500.50) < 1e-6, f"Test 19a: Falscher ask-Kurs: {t19_quote}"

        # 19b) Proaktive NT8-Live-Ticks im Snapshot bei 0 offenen Positionen (Micro + Yahoo-Alias)
        daemon.nt8.get_quote = _mock_t19_get_quote
        t19_snap_prices = await daemon._collect_live_prices_for_snapshot(apex_positions=[], ftmo_positions=[])
        assert "M6E" in t19_snap_prices, f"Test 19b: M6E fehlt in live_prices: {t19_snap_prices}"
        assert "6E=F" in t19_snap_prices, f"Test 19b: 6E=F Alias fehlt in live_prices: {t19_snap_prices}"
        assert abs(t19_snap_prices["M6E"]["ask"] - 1.08515) < 1e-6, f"Test 19b: Falscher M6E ask-Kurs: {t19_snap_prices['M6E']}"
        assert abs(t19_snap_prices["6E=F"]["last"] - 1.08500) < 1e-6, f"Test 19b: Falscher 6E=F last-Kurs: {t19_snap_prices['6E=F']}"

        # 19c) Direkter NT8 GET_QUOTE-Check bei SEMI_AUTO-Freigabe ohne Snapshot und ohne yf.Ticker
        daemon.nt8.get_open_positions = _mock_t19_nt8_positions
        t19_yf_calls.clear()
        t19_live_px = await daemon._fetch_fresh_live_price_for_approval(
            "6E=F",
            "LONG",
            "eod_futures",
            fallback_price=1.0800,
        )
        assert abs(t19_live_px - 1.08515) < 1e-6, f"Test 19c: Erwartet ask-Kurs 1.08515 aus get_quote, erhalten: {t19_live_px}"
        assert len(t19_yf_calls) == 0, f"Test 19c: yf.Ticker darf nicht aufgerufen werden! Aufrufe: {t19_yf_calls}"

        logging.info("Test 19: NT8 GET_QUOTE-Protokoll, Snapshot-Ticks & SEMI_AUTO-Live-Quote erfolgreich.")
    finally:
        t19_mod_globals["NT8_ENABLED"] = orig_t19_nt8_enabled
        t19_mod_globals["MT5_ENABLED"] = orig_t19_mt5_enabled
        t19_mod_globals["NT8_ACCOUNT"] = orig_t19_nt8_account
        daemon.nt8.connected = orig_t19_nt8_connected
        daemon.ftmo.connected = orig_t19_ftmo_connected
        daemon.nt8._send_command = orig_t19_nt8_send
        daemon.nt8.get_quote = orig_t19_nt8_get_quote
        daemon.nt8.get_open_positions = orig_t19_nt8_positions
        daemon._get_user_dir = orig_t19_get_user_dir
        daemon._load_lab_accounts_config = orig_t19_load_lab_cfg
        yf.Ticker = orig_t19_yf_ticker
        shutil.rmtree(t19_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 20: Darwinex Huckepack-Snapshot, /kill-Flatten & /status-Block ---")
    t20_mod_globals = globals()
    t20_tmp_dir = script_dir / "users" / f"_test20_tmp_{uuid.uuid4().hex[:8]}"
    t20_dwx_dir = script_dir / "users" / "admin_darwinex"
    t20_dwx_snap_path = t20_dwx_dir / "fleet_snapshot.json"
    t20_dwx_dir_existed = t20_dwx_dir.exists()
    t20_dwx_snap_existed = t20_dwx_snap_path.exists()
    t20_orig_dwx_snap_bytes = t20_dwx_snap_path.read_bytes() if t20_dwx_snap_existed else None

    orig_t20_executor_user = t20_mod_globals["EXECUTOR_USER"]
    orig_t20_ops_listener = t20_mod_globals["OPS_LISTENER_ENABLED"]
    orig_t20_nt8_enabled = t20_mod_globals["NT8_ENABLED"]
    orig_t20_mt5_enabled = t20_mod_globals["MT5_ENABLED"]
    orig_t20_mt5_login = t20_mod_globals["MT5_LOGIN"]
    orig_t20_kill_switch_path = t20_mod_globals["KILL_SWITCH_PATH"]
    orig_t20_get_user_dir = daemon._get_user_dir
    orig_t20_ftmo_flatten = daemon.ftmo.flatten_account
    orig_t20_ops_send = daemon.ops_reporter.send_message
    orig_t20_rep_alert = daemon.reporter.report_step_4_alert
    orig_t20_lockdown_notified = daemon.lockdown_notified
    orig_t20_kill_in_progress = daemon.kill_in_progress

    t20_flatten_calls = []
    t20_ops_msgs = []
    t20_alert_msgs = []

    async def _mock_t20_flatten_account(account_id: str) -> bool:
        t20_flatten_calls.append(str(account_id))
        return True

    async def _mock_t20_ops_send(msg: str):
        t20_ops_msgs.append(str(msg))

    async def _mock_t20_rep_alert(msg: str):
        t20_alert_msgs.append(str(msg))

    try:
        t20_tmp_dir.mkdir(parents=True, exist_ok=True)
        t20_dwx_dir.mkdir(parents=True, exist_ok=True)
        daemon.ftmo.flatten_account = _mock_t20_flatten_account
        daemon.ops_reporter.send_message = _mock_t20_ops_send
        daemon.reporter.report_step_4_alert = _mock_t20_rep_alert

        # Teil 20a: Huckepack-Snapshot & Telemetrie-Leser
        t20_fresh_snap = {
            "schema_version": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "accounts": {
                "darwinex": {
                    "account_id": "3000114827",
                    "currency": "EUR",
                    "live_connected": True,
                    "balance": 25000.0,
                    "equity": 25120.50,
                    "daily_buffer": 0.0,
                    "max_dd_buffer": 2500.0,
                }
            },
        }
        with open(t20_dwx_snap_path, "w", encoding="utf-8") as f:
            json.dump(t20_fresh_snap, f, indent=4)

        t20_mod_globals["EXECUTOR_USER"] = "admin"
        t20_dwx_read_admin = daemon._read_darwinex_autark_snapshot(max_age_seconds=180.0)
        assert isinstance(t20_dwx_read_admin, dict), f"Test 20a: Erwartet Dict bei admin, erhalten: {t20_dwx_read_admin}"
        assert t20_dwx_read_admin.get("account_id") == "3000114827", f"Test 20a: Falsche account_id: {t20_dwx_read_admin}"
        assert abs(float(t20_dwx_read_admin.get("equity", 0.0)) - 25120.50) < 1e-6, f"Test 20a: Falsche equity: {t20_dwx_read_admin}"

        t20_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        t20_dwx_read_dwx = daemon._read_darwinex_autark_snapshot(max_age_seconds=180.0)
        assert t20_dwx_read_dwx is None, f"Test 20a: Erwartet None bei admin_darwinex, erhalten: {t20_dwx_read_dwx}"

        t20_stale_snap = {
            "schema_version": 1,
            "updated_at": (datetime.now(timezone.utc) - timedelta(seconds=300)).isoformat(),
            "accounts": {
                "darwinex": {
                    "account_id": "3000114827",
                    "currency": "EUR",
                    "live_connected": True,
                    "balance": 25000.0,
                    "equity": 25120.50,
                    "daily_buffer": 0.0,
                    "max_dd_buffer": 2500.0,
                }
            },
        }
        with open(t20_dwx_snap_path, "w", encoding="utf-8") as f:
            json.dump(t20_stale_snap, f, indent=4)

        t20_mod_globals["EXECUTOR_USER"] = "admin"
        t20_dwx_read_stale = daemon._read_darwinex_autark_snapshot(max_age_seconds=180.0)
        assert t20_dwx_read_stale is None, f"Test 20a: Erwartet None bei veraltetem Snapshot, erhalten: {t20_dwx_read_stale}"

        # Teil 20b: /kill-Schutz für Gleis 2
        t20_ks_path = t20_tmp_dir / "KILL_SWITCH"
        t20_mod_globals["KILL_SWITCH_PATH"] = t20_ks_path
        t20_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        t20_mod_globals["OPS_LISTENER_ENABLED"] = False
        t20_mod_globals["MT5_ENABLED"] = True
        t20_mod_globals["MT5_LOGIN"] = 3000114827
        daemon._get_user_dir = lambda username=None: t20_tmp_dir
        daemon.lockdown_notified = False
        daemon.kill_in_progress = False
        t20_flatten_calls.clear()
        t20_ops_msgs.clear()

        t20_journal_header = [
            "id", "account_name", "entry_date", "exit_date", "symbol", "name", "direction",
            "signal_price", "entry_price", "currency", "fx_rate", "position_size", "contract_type",
            "point_value", "base_currency", "invest_eur", "sl_price", "current_sl", "tp_price",
            "planned_risk_eur", "current_risk_eur", "est_fees_eur", "master_score", "setup_type",
            "mc_robustness", "atr_days", "exit_mode", "status", "exit_price", "pnl_eur",
            "pnl_pct", "r_multiple", "exit_reason", "notes", "strategy_version", "execution_type",
        ]
        t20_journal_row = {col: "" for col in t20_journal_header}
        t20_journal_row.update({
            "id": "DWX_KILL_2001",
            "account_name": "Darwinex Zero",
            "symbol": "XAUUSD",
            "direction": "LONG",
            "entry_price": "2650.0",
            "sl_price": "2640.0",
            "current_sl": "2640.0",
            "planned_risk_eur": "125.00",
            "current_risk_eur": "125.00",
            "status": "OPEN",
        })
        t20_journal_path = t20_tmp_dir / "trade_journal.csv"
        with open(t20_journal_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=t20_journal_header)
            writer.writeheader()
            writer.writerow(t20_journal_row)

        with open(t20_ks_path, "w", encoding="utf-8") as f:
            f.write("TEST_20B_KILL_SWITCH")

        await asyncio.sleep(1.3)

        assert len(t20_flatten_calls) == 1, f"Test 20b: Erwartet genau 1 flatten_account-Aufruf, erhalten: {len(t20_flatten_calls)}"
        assert t20_flatten_calls[0] == "3000114827", f"Test 20b: Erwartet Account-ID '3000114827', erhalten: '{t20_flatten_calls[0]}'"
        assert len(t20_ops_msgs) >= 1, "Test 20b: Erwartet Telegram-Vollzugsmeldung nach Gleis-2-Notaus!"

        t20_closed_row = None
        with open(t20_journal_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if str(row.get("id", "")).strip() == "DWX_KILL_2001":
                    t20_closed_row = row
                    break

        assert t20_closed_row is not None, "Test 20b: Trade DWX_KILL_2001 fehlt im Journal!"
        assert str(t20_closed_row.get("status", "")).strip().upper() == "CLOSED", f"Test 20b: Erwartet CLOSED, erhalten: {t20_closed_row.get('status')}"
        assert str(t20_closed_row.get("exit_reason", "")).strip() == "KILL_SWITCH_EMERGENCY", f"Test 20b: Falscher exit_reason: {t20_closed_row.get('exit_reason')}"
        assert str(t20_closed_row.get("current_risk_eur", "")).strip() == "0.00", f"Test 20b: Erwartet current_risk_eur='0.00', erhalten: {t20_closed_row.get('current_risk_eur')}"
        assert str(t20_closed_row.get("exit_price", "")).strip() == "2640.0", f"Test 20b: Erwartet exit_price='2640.0', erhalten: {t20_closed_row.get('exit_price')}"

        t20_ks_path.unlink()
        await asyncio.sleep(0.75)

        assert daemon.lockdown_notified is False, "Test 20b: daemon.lockdown_notified wurde nach Entfernen von KILL_SWITCH nicht zurückgesetzt!"
        assert daemon.kill_in_progress is False, "Test 20b: daemon.kill_in_progress wurde nach Entfernen von KILL_SWITCH nicht zurückgesetzt!"

        # Teil 20c: /status-Ausgabe auf Haupt-Dämon
        t20_empty_user_dir = t20_tmp_dir / "empty_admin"
        t20_empty_user_dir.mkdir(parents=True, exist_ok=True)
        t20_mod_globals["EXECUTOR_USER"] = "admin"
        t20_mod_globals["NT8_ENABLED"] = False
        t20_mod_globals["MT5_ENABLED"] = False
        daemon._get_user_dir = lambda username=None: t20_empty_user_dir

        # Fall 1: Frischer Darwinex-Snapshot
        t20_fresh_snap["updated_at"] = datetime.now(timezone.utc).isoformat()
        with open(t20_dwx_snap_path, "w", encoding="utf-8") as f:
            json.dump(t20_fresh_snap, f, indent=4)

        t20_ops_msgs.clear()
        await daemon._cmd_status()
        assert len(t20_ops_msgs) == 1, f"Test 20c (Fall 1): Erwartet 1 Status-Nachricht, erhalten: {len(t20_ops_msgs)}"
        t20_msg_fresh = t20_ops_msgs[0]
        for expected_tok in ("MT5 DARWINEX (Autark)", "VERBUNDEN", "3000114827", "25,000.00", "25,120.50"):
            assert expected_tok in t20_msg_fresh, f"Test 20c (Fall 1): '{expected_tok}' fehlt in /status:\n{t20_msg_fresh}"

        # Fall 2: Veralteter Darwinex-Snapshot (> 180s)
        t20_stale_snap["updated_at"] = (datetime.now(timezone.utc) - timedelta(seconds=300)).isoformat()
        with open(t20_dwx_snap_path, "w", encoding="utf-8") as f:
            json.dump(t20_stale_snap, f, indent=4)

        t20_ops_msgs.clear()
        await daemon._cmd_status()
        assert len(t20_ops_msgs) == 1, f"Test 20c (Fall 2): Erwartet 1 Status-Nachricht, erhalten: {len(t20_ops_msgs)}"
        t20_msg_stale = t20_ops_msgs[0]
        assert "MT5 DARWINEX (Autark)" in t20_msg_stale and "VERALTET" in t20_msg_stale, (
            f"Test 20c (Fall 2): Erwartet 'MT5 DARWINEX (Autark)' und 'VERALTET' in /status:\n{t20_msg_stale}"
        )

        # Fall 3: Fehlender Darwinex-Snapshot
        t20_dwx_snap_path.unlink()
        t20_ops_msgs.clear()
        await daemon._cmd_status()
        assert len(t20_ops_msgs) == 1, f"Test 20c (Fall 3): Erwartet 1 Status-Nachricht, erhalten: {len(t20_ops_msgs)}"
        t20_msg_missing = t20_ops_msgs[0]
        assert "MT5 DARWINEX (Autark)" in t20_msg_missing and "GETRENNT" in t20_msg_missing, (
            f"Test 20c (Fall 3): Erwartet 'MT5 DARWINEX (Autark)' und 'GETRENNT' in /status:\n{t20_msg_missing}"
        )

        logging.info("Test 20: Darwinex Huckepack-Snapshot, /kill-Flatten & /status-Block erfolgreich.")
    finally:
        t20_mod_globals["EXECUTOR_USER"] = orig_t20_executor_user
        t20_mod_globals["OPS_LISTENER_ENABLED"] = orig_t20_ops_listener
        t20_mod_globals["NT8_ENABLED"] = orig_t20_nt8_enabled
        t20_mod_globals["MT5_ENABLED"] = orig_t20_mt5_enabled
        t20_mod_globals["MT5_LOGIN"] = orig_t20_mt5_login
        t20_mod_globals["KILL_SWITCH_PATH"] = orig_t20_kill_switch_path
        daemon._get_user_dir = orig_t20_get_user_dir
        daemon.ftmo.flatten_account = orig_t20_ftmo_flatten
        daemon.ops_reporter.send_message = orig_t20_ops_send
        daemon.reporter.report_step_4_alert = orig_t20_rep_alert
        daemon.lockdown_notified = orig_t20_lockdown_notified
        daemon.kill_in_progress = orig_t20_kill_in_progress
        if t20_dwx_snap_existed and t20_orig_dwx_snap_bytes is not None:
            t20_dwx_dir.mkdir(parents=True, exist_ok=True)
            t20_dwx_snap_path.write_bytes(t20_orig_dwx_snap_bytes)
        elif t20_dwx_snap_path.exists():
            try:
                t20_dwx_snap_path.unlink()
            except OSError:
                pass
        if not t20_dwx_dir_existed and t20_dwx_dir.exists():
            try:
                t20_dwx_dir.rmdir()
            except OSError:
                pass
        shutil.rmtree(t20_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 21: Anbieter-Kopfzeilen & Darwinex-Positionen in /fleet ---")
    t21_mod_globals = globals()
    t21_tmp_dir = script_dir / "users" / f"_test21_tmp_{uuid.uuid4().hex[:8]}"
    t21_dwx_dir = script_dir / "users" / "admin_darwinex"
    t21_dwx_snap_path = t21_dwx_dir / "fleet_snapshot.json"
    t21_dwx_journal_path = t21_dwx_dir / "trade_journal.csv"
    t21_dwx_dir_existed = t21_dwx_dir.exists()
    t21_dwx_snap_existed = t21_dwx_snap_path.exists()
    t21_dwx_journal_existed = t21_dwx_journal_path.exists()
    t21_orig_dwx_snap_bytes = t21_dwx_snap_path.read_bytes() if t21_dwx_snap_existed else None
    t21_orig_dwx_journal_bytes = t21_dwx_journal_path.read_bytes() if t21_dwx_journal_existed else None

    orig_t21_executor_user = t21_mod_globals["EXECUTOR_USER"]
    orig_t21_nt8_enabled = t21_mod_globals["NT8_ENABLED"]
    orig_t21_mt5_enabled = t21_mod_globals["MT5_ENABLED"]
    orig_t21_nt8_account = t21_mod_globals["NT8_ACCOUNT"]
    orig_t21_mt5_login = t21_mod_globals["MT5_LOGIN"]
    orig_t21_mt5_available = t21_mod_globals["MT5_AVAILABLE"]
    orig_t21_get_user_dir = daemon._get_user_dir
    orig_t21_nt8_connected = daemon.nt8.connected
    orig_t21_ftmo_connected = daemon.ftmo.connected
    orig_t21_nt8_positions = daemon.nt8.get_open_positions
    orig_t21_ftmo_positions = daemon.ftmo.get_open_positions
    orig_t21_resolve_live = daemon._resolve_live_risk_state
    orig_t21_rep_send = daemon.reporter.send_message
    orig_t21_ops_send = daemon.ops_reporter.send_message
    orig_t21_ops_send_kb = daemon.ops_reporter.send_message_with_keyboard

    t21_rep_msgs = []
    t21_ops_msgs = []
    t21_kb_msgs = []

    async def _mock_t21_rep_send(msg: str):
        t21_rep_msgs.append(str(msg))

    async def _mock_t21_ops_send(msg: str):
        t21_ops_msgs.append(str(msg))

    async def _mock_t21_ops_send_kb(msg: str, inline_keyboard: list):
        t21_kb_msgs.append((str(msg), inline_keyboard))
        return {"ok": True, "result": {"message_id": 2101}}

    async def _mock_t21_nt8_positions(acc_id: str):
        return []

    async def _mock_t21_ftmo_positions(acc_id: str):
        return [{
            "ticket": 991001,
            "identifier": 991001,
            "symbol": "EURUSD",
            "type": 0,
            "volume": 0.50,
            "price_open": 1.10000,
            "price_current": 1.10250,
            "sl": 1.09700,
        }]

    async def _mock_t21_resolve_live(account_type: str, account_id: str, fb_balance: float = 0.0, fb_trailing_threshold: float = 0.0) -> dict:
        if account_type in ("eod_futures", "apex"):
            return {
                "live_connected": True,
                "account_size": 100000.0,
                "current_balance": 100500.0,
                "high_watermark": 100500.0,
                "daily_loss_limit": 0.0,
                "max_trailing_dd": 3000.0,
                "max_dd_buffer": 3000.0,
                "daily_buffer": 0.0,
                "live_daily_pnl": 100.0,
                "raw_info": {"currency": "USD"},
            }
        return {
            "live_connected": True,
            "account_size": 80000.0,
            "current_balance": 80900.0,
            "max_dd_buffer": 8900.0,
            "daily_buffer": 4000.0,
            "live_daily_pnl": 120.0,
            "raw_info": {"balance": 80780.0, "currency": "EUR"},
        }

    try:
        t21_tmp_dir.mkdir(parents=True, exist_ok=True)
        daemon.reporter.send_message = _mock_t21_rep_send
        daemon.ops_reporter.send_message = _mock_t21_ops_send
        daemon.ops_reporter.send_message_with_keyboard = _mock_t21_ops_send_kb

        # Teil 21a: Anbieter-Kopfzeilen in TelegramReporter & _send_semi_auto_approval_prompt
        t21_rep_msgs.clear()
        await daemon.reporter.report_step_1_signal("EURUSD=X", "LONG", "ALLOWED", "ftmo")
        await daemon.reporter.report_step_2_order("FTMO 80k Auto (1515387754)", "EURUSD=X", 1.0, 1.10000, 1.09500, 1.11500)
        await daemon.reporter.report_step_2b_trailing("FTMO 80k Auto (1515387754)", "EURUSD", 1.09500, 1.10010, 0.0, currency_symbol="€", position_scope="Runner (Restposition nach Scale-Out, 0.5)")
        await daemon.reporter.report_step_2c_scale_out("FTMO 80k Auto (1515387754)", "EURUSD", 0.5, 1.10500, "+220.00 €", 0.5, 1.10010, 0.0, currency_symbol="€")
        await daemon.reporter.report_step_1_signal("XAUUSD", "LONG", "GREEN_FULL", "darwinex")
        await daemon.reporter.report_step_flatten("Darwinex Zero 25k (3000114827)", "XAUUSD", 2680.0, "HARD_FLATTEN", "+120.00 €", position_scope="Runner (Restposition nach Scale-Out, 0.05)")
        await daemon.reporter.report_step_3_broker_exit("Darwinex Zero 25k (3000114827)", "XAUUSD", 2690.0, "BROKER_TP_HIT", "+210.00 €", currency_symbol="€", position_scope="Runner (Restposition nach Scale-Out, 0.05)")
        await daemon.reporter.report_step_4_alert("MT5 Darwinex Verbindungsabbruch erkannt")
        await daemon.reporter.report_step_1_signal("MNQ", "LONG", "ALLOWED", "eod_futures")
        await daemon.reporter.report_signal_rejected("MFFU EOD Auto (DEMO10121489)", "MNQ", "RESONO_DENIED", "Puffer erschöpft")
        await daemon.reporter.report_step_3_ghost("APEX_50K_01", "TRD-21001")
        await daemon.reporter.report_step_4_alert("Systemweiter Notfall-Alarm ohne Kontobezug")
        await daemon.reporter.report_signal_rejected("UNBEKANNTES_KONTO", "TESTSYM", "EXPIRED_TTL", "Alter: 200s")

        t21_expected_providers = [
            "FTMO",
            "FTMO",
            "FTMO",
            "FTMO",
            "Darwinex",
            "Darwinex",
            "Darwinex",
            "Darwinex",
            "MFFU EOD",
            "MFFU EOD",
            "Apex",
            "INVARIX",
            "INVARIX",
        ]
        assert len(t21_rep_msgs) == len(t21_expected_providers), (
            f"Test 21a: Erwartet {len(t21_expected_providers)} Reporter-Nachrichten, erhalten: {len(t21_rep_msgs)}"
        )
        for idx_21, (msg_21, exp_provider) in enumerate(zip(t21_rep_msgs, t21_expected_providers), start=1):
            first_line = msg_21.splitlines()[0] if msg_21 else ""
            expected_header = f"⚙️ <b>Dämon ({exp_provider})</b>"
            assert first_line == expected_header, (
                f"Test 21a (#{idx_21}): Erwartet Kopfzeile '{expected_header}', erhalten: '{first_line}'"
            )

        t21_kb_msgs.clear()
        t21_exp_ts = datetime.now(timezone.utc).timestamp() + 900.0
        t21_semi_cases = [
            ({"account_type": "eod_futures", "account_name": "MFFU 100k EOD", "account_id": "DEMO10121489", "symbol": "M6E", "direction": "LONG", "entry": 1.1000, "sl_price": 1.0920, "tp_price": 1.1160}, "MFFU EOD"),
            ({"account_type": "darwinex", "account_name": "Darwinex Zero 25k", "account_id": "3000114827", "symbol": "XAUUSD", "direction": "LONG", "entry": 2650.0, "sl_price": 2640.0, "tp_price": 2680.0}, "Darwinex"),
            ({"account_type": "ftmo", "account_name": "FTMO 80k Auto", "account_id": "1515387754", "symbol": "EURUSD=X", "direction": "LONG", "entry": 1.1000, "sl_price": 1.0950, "tp_price": 1.1150}, "FTMO"),
            ({"account_type": "apex", "account_name": "APEX 50k", "account_id": "APEX_50K_01", "symbol": "MNQ", "direction": "LONG", "entry": 21000.0, "sl_price": 20950.0, "tp_price": 21100.0}, "Apex"),
            ({"account_type": "custom", "account_name": "Custom Desk", "account_id": "ACC_99", "symbol": "TEST", "direction": "LONG", "entry": 100.0, "sl_price": 95.0, "tp_price": 110.0}, "INVARIX"),
        ]
        for semi_pl, exp_semi_provider in t21_semi_cases:
            await daemon._send_semi_auto_approval_prompt(semi_pl, f"t21_{uuid.uuid4().hex[:6]}", t21_exp_ts)

        assert len(t21_kb_msgs) == len(t21_semi_cases), (
            f"Test 21a (Semi-Auto): Erwartet {len(t21_semi_cases)} Keyboard-Nachrichten, erhalten: {len(t21_kb_msgs)}"
        )
        for idx_semi, ((kb_msg, _), (_, exp_semi_provider)) in enumerate(zip(t21_kb_msgs, t21_semi_cases), start=1):
            kb_lines = kb_msg.splitlines() if kb_msg else []
            kb_first_line = kb_lines[0] if len(kb_lines) >= 1 else ""
            kb_second_line = kb_lines[1] if len(kb_lines) >= 2 else ""
            expected_kb_line = f"🟡 <b>Dämon ({exp_semi_provider}) · Semi-Auto</b>"
            assert kb_first_line == expected_kb_line, (
                f"Test 21a (Semi-Auto #{idx_semi}): Erwartet '{expected_kb_line}', erhalten: '{kb_first_line}'"
            )
            assert kb_second_line == "🔔 <b>Freigabe erforderlich</b>", (
                f"Test 21a (Semi-Auto #{idx_semi}): Erwartet Zeile 2 '🔔 <b>Freigabe erforderlich</b>', erhalten: '{kb_second_line}'"
            )

        # Teil 21b: /fleet mit Darwinex-Runner (Gleis 2), Live-Kurs/R-Multiple & EUR-Aufschlüsselung
        t21_cfg = {
            "lab_accounts": {
                "ftmo_80k": {
                    "name": "FTMO 80k Auto",
                    "broker": "ftmo",
                    "account_type": "ftmo",
                    "account_size": 80000.0,
                    "currency": "EUR",
                },
                "mffu_100k": {
                    "name": "MFFU EOD Auto",
                    "broker": "mffu",
                    "account_type": "eod_futures",
                    "execution_mode": "SEMI_AUTO",
                    "risk_gear": "EVAL_TURBO",
                    "account_size": 100000.0,
                },
            }
        }
        with open(t21_tmp_dir / "ticker_config.json", "w", encoding="utf-8") as f:
            json.dump(t21_cfg, f, indent=4)

        t21_journal_header = [
            "id", "account_name", "entry_date", "exit_date", "symbol", "name", "direction",
            "signal_price", "entry_price", "currency", "fx_rate", "position_size", "contract_type",
            "point_value", "base_currency", "invest_eur", "sl_price", "current_sl", "tp_price",
            "planned_risk_eur", "current_risk_eur", "est_fees_eur", "master_score", "setup_type",
            "mc_robustness", "atr_days", "exit_mode", "status", "exit_price", "pnl_eur",
            "pnl_pct", "r_multiple", "exit_reason", "notes", "strategy_version", "execution_type",
        ]

        t21_admin_rows = [
            {
                "id": "991001",
                "account_name": "FTMO 80k Auto (1515387754)",
                "symbol": "EURUSD=X",
                "direction": "LONG",
                "entry_price": "1.10000",
                "currency": "€",
                "fx_rate": "0.90909",
                "position_size": "0.5",
                "point_value": "100000.0",
                "sl_price": "1.09500",
                "current_sl": "1.09700",
                "planned_risk_eur": "227.27",
                "current_risk_eur": "136.36",
                "status": "OPEN",
            },
        ]
        with open(t21_tmp_dir / "trade_journal.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=t21_journal_header)
            writer.writeheader()
            for r in t21_admin_rows:
                full_r = {k: "" for k in t21_journal_header}
                full_r.update(r)
                writer.writerow(full_r)

        t21_dwx_dir.mkdir(parents=True, exist_ok=True)
        t21_now_iso = datetime.now(timezone.utc).isoformat()
        with open(t21_dwx_snap_path, "w", encoding="utf-8") as f:
            json.dump({
                "schema_version": 1,
                "updated_at": t21_now_iso,
                "live_prices": {
                    "XAUUSD": {
                        "bid": 2670.00,
                        "ask": 2670.50,
                        "last": 2670.25,
                        "timestamp": t21_now_iso,
                    }
                },
                "accounts": {
                    "darwinex": {
                        "account_name": "Darwinex Zero 25k",
                        "account_id": "3000114827",
                        "currency": "EUR",
                        "equity": 25340.00,
                        "daily_pnl": 140.00,
                        "max_dd_buffer": 2840.00,
                        "open_positions_count": 1,
                    }
                },
            }, f, indent=4)

        t21_dwx_rows = [
            {
                "id": "DWX_2101",
                "account_name": "Darwinex Zero 25k (3000114827)",
                "symbol": "XAUUSD",
                "direction": "LONG",
                "entry_price": "2650.00",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.05",
                "point_value": "86.0",
                "sl_price": "2640.00",
                "current_sl": "2645.00",
                "planned_risk_eur": "43.00",
                "current_risk_eur": "21.50",
                "status": "OPEN",
            },
            {
                "id": "DWX_2101_SO1",
                "account_name": "Darwinex Zero 25k (3000114827)",
                "symbol": "XAUUSD",
                "direction": "LONG",
                "entry_price": "2650.00",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.05",
                "point_value": "86.0",
                "sl_price": "2640.00",
                "current_sl": "2640.00",
                "planned_risk_eur": "43.00",
                "current_risk_eur": "0.00",
                "status": "CLOSED",
            },
        ]
        with open(t21_dwx_journal_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=t21_journal_header)
            writer.writeheader()
            for r in t21_dwx_rows:
                full_r = {k: "" for k in t21_journal_header}
                full_r.update(r)
                writer.writerow(full_r)

        t21_mod_globals["EXECUTOR_USER"] = "admin"
        t21_mod_globals["NT8_ENABLED"] = True
        t21_mod_globals["MT5_ENABLED"] = True
        t21_mod_globals["NT8_ACCOUNT"] = "DEMO10121489"
        t21_mod_globals["MT5_LOGIN"] = 1515387754
        t21_mod_globals["MT5_AVAILABLE"] = False
        daemon._get_user_dir = lambda username=None: t21_tmp_dir
        daemon.nt8.connected = True
        daemon.ftmo.connected = True
        daemon.nt8.get_open_positions = _mock_t21_nt8_positions
        daemon.ftmo.get_open_positions = _mock_t21_ftmo_positions
        daemon._resolve_live_risk_state = _mock_t21_resolve_live

        t21_ops_msgs.clear()
        await daemon._cmd_fleet()
        assert len(t21_ops_msgs) == 1, f"Test 21b: Erwartet 1 /fleet-Nachricht, erhalten: {len(t21_ops_msgs)}"
        t21_report = t21_ops_msgs[0]
        assert "OFFENE POSITIONEN" in t21_report, f"Test 21b: Abschnitt 'OFFENE POSITIONEN' fehlt:\n{t21_report}"
        t21_pos_section = t21_report.split("OFFENE POSITIONEN", 1)[1]

        for exp_pos_tok in (
            "[DARWINEX]",
            "XAUUSD",
            "Runner (Restposition nach Scale-Out, 0.05)",
            "2670.00 (+2.00 R)",
            "2645.00",
            "21.50 €",
        ):
            assert exp_pos_tok in t21_pos_section, (
                f"Test 21b: '{exp_pos_tok}' fehlt im Abschnitt OFFENE POSITIONEN:\n{t21_report}"
            )

        assert "Gesamtes Restrisiko (EUR): <b>157.86 €</b>" in t21_report, (
            f"Test 21b: EUR-Gesamtrisiko (136.36 + 21.50 = 157.86 €) fehlerhaft:\n{t21_report}"
        )
        assert "Gesamtes Restrisiko (USD): <b>0.00 $</b>" in t21_report, (
            f"Test 21b: USD-Gesamtrisiko fehlerhaft:\n{t21_report}"
        )
        assert "EUR-Aufschlüsselung: FTMO 136.36 € | Darwinex 21.50 €" in t21_report, (
            f"Test 21b: EUR-Aufschlüsselung fehlerhaft:\n{t21_report}"
        )

        logging.info("Test 21: Anbieter-Kopfzeilen & Darwinex-Positionen in /fleet erfolgreich.")
    finally:
        t21_mod_globals["EXECUTOR_USER"] = orig_t21_executor_user
        t21_mod_globals["NT8_ENABLED"] = orig_t21_nt8_enabled
        t21_mod_globals["MT5_ENABLED"] = orig_t21_mt5_enabled
        t21_mod_globals["NT8_ACCOUNT"] = orig_t21_nt8_account
        t21_mod_globals["MT5_LOGIN"] = orig_t21_mt5_login
        t21_mod_globals["MT5_AVAILABLE"] = orig_t21_mt5_available
        daemon._get_user_dir = orig_t21_get_user_dir
        daemon.nt8.connected = orig_t21_nt8_connected
        daemon.ftmo.connected = orig_t21_ftmo_connected
        daemon.nt8.get_open_positions = orig_t21_nt8_positions
        daemon.ftmo.get_open_positions = orig_t21_ftmo_positions
        daemon._resolve_live_risk_state = orig_t21_resolve_live
        daemon.reporter.send_message = orig_t21_rep_send
        daemon.ops_reporter.send_message = orig_t21_ops_send
        daemon.ops_reporter.send_message_with_keyboard = orig_t21_ops_send_kb
        if t21_dwx_snap_existed and t21_orig_dwx_snap_bytes is not None:
            t21_dwx_dir.mkdir(parents=True, exist_ok=True)
            t21_dwx_snap_path.write_bytes(t21_orig_dwx_snap_bytes)
        elif t21_dwx_snap_path.exists():
            try:
                t21_dwx_snap_path.unlink()
            except OSError:
                pass
        if t21_dwx_journal_existed and t21_orig_dwx_journal_bytes is not None:
            t21_dwx_dir.mkdir(parents=True, exist_ok=True)
            t21_dwx_journal_path.write_bytes(t21_orig_dwx_journal_bytes)
        elif t21_dwx_journal_path.exists():
            try:
                t21_dwx_journal_path.unlink()
            except OSError:
                pass
        t21_dwx_lock = t21_dwx_journal_path.with_suffix(".lock")
        if t21_dwx_lock.exists():
            try:
                t21_dwx_lock.unlink()
            except OSError:
                pass
        if not t21_dwx_dir_existed and t21_dwx_dir.exists():
            try:
                t21_dwx_dir.rmdir()
            except OSError:
                pass
        shutil.rmtree(t21_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 22: Darwinex Ticket-Wechsel nach Scale-Out, Double-Fault-Status, MODIFY_STOP-Routing & Futures-zu-CFD-Basisversatz ---")
    t22_mod_globals = globals()
    t22_tmp_dir = script_dir / "users" / f"_test22_tmp_{uuid.uuid4().hex[:8]}"
    orig_t22_executor_user = t22_mod_globals["EXECUTOR_USER"]
    orig_t22_mt5_enabled = t22_mod_globals["MT5_ENABLED"]
    orig_t22_nt8_enabled = t22_mod_globals["NT8_ENABLED"]
    orig_t22_mt5_available = t22_mod_globals["MT5_AVAILABLE"]
    orig_t22_mt5_module = t22_mod_globals["mt5"]
    orig_t22_get_user_dir = daemon._get_user_dir
    orig_t22_ftmo_connected = daemon.ftmo.connected
    orig_t22_ftmo_ensure_conn = daemon.ftmo._ensure_connected
    orig_t22_ftmo_resolve_sym = daemon.ftmo._resolve_broker_symbol
    orig_t22_ftmo_partial_close = daemon.ftmo.partial_close
    orig_t22_ftmo_modify_sl = daemon.ftmo.modify_stop_loss
    orig_t22_ftmo_open_positions = daemon.ftmo.get_open_positions
    orig_t22_ftmo_account_info = daemon.ftmo.get_account_info
    orig_t22_ftmo_symbol_specs = daemon.ftmo.get_symbol_specs
    orig_t22_ftmo_place_order = daemon.ftmo.place_bracket_order
    orig_t22_nt8_modify_sl = daemon.nt8.modify_stop_loss
    orig_t22_rep_s1 = daemon.reporter.report_step_1_signal
    orig_t22_rep_s2 = daemon.reporter.report_step_2_order
    orig_t22_rep_2b = daemon.reporter.report_step_2b_trailing
    orig_t22_rep_2c = daemon.reporter.report_step_2c_scale_out
    orig_t22_rep_4 = daemon.reporter.report_step_4_alert

    t22_created_sig_names = []
    t22_order_send_reqs = []
    t22_alert_msgs = []
    t22_mt5_mod_calls = []
    t22_nt8_mod_calls = []
    t22_rep_2b_calls = []
    t22_dwx_bracket_calls = []

    class _T22MockPos:
        def __init__(self, ticket: int, symbol: str, volume: float, magic: int, sl: float, tp: float = 0.0, pos_type: int = 0):
            self.ticket = ticket
            self.identifier = ticket
            self.symbol = symbol
            self.volume = volume
            self.magic = magic
            self.sl = sl
            self.tp = tp
            self.type = pos_type

    class _T22MockSymInfo:
        def __init__(self, digits: int = 2, point: float = 0.01, stops_level: int = 10):
            self.digits = digits
            self.point = point
            self.trade_stops_level = stops_level

    class _T22MockTick:
        def __init__(self, bid: float, ask: float, last: float = 0.0):
            self.bid = bid
            self.ask = ask
            self.last = last if last > 0.0 else bid

    class _T22MockSendRes:
        def __init__(self, retcode: int, comment: str = "Done"):
            self.retcode = retcode
            self.comment = comment

    t22_mt5_positions_state = [
        _T22MockPos(ticket=990200, symbol="XAUUSD", volume=0.10, magic=999999, sl=2640.0),
        _T22MockPos(ticket=990222, symbol="XAUUSD", volume=0.07, magic=FTMOBrokerAdapter.MAGIC_NUMBER, sl=2640.0),
    ]

    class _T22MockMT5:
        POSITION_TYPE_BUY = 0
        POSITION_TYPE_SELL = 1
        TRADE_ACTION_SLTP = 6
        TRADE_RETCODE_DONE = 10009

        @staticmethod
        def symbol_info(sym: str):
            norm = _normalize_darwinex_symbol(sym)
            if norm == "NDX":
                return _T22MockSymInfo(digits=1, point=0.1, stops_level=5)
            return _T22MockSymInfo(digits=2, point=0.01, stops_level=10)

        @staticmethod
        def positions_get(symbol=None):
            return list(t22_mt5_positions_state)

        @staticmethod
        def symbol_info_tick(sym: str):
            norm = _normalize_darwinex_symbol(sym)
            if norm == "NDX":
                return _T22MockTick(bid=26613.6, ask=26614.0, last=26613.6)
            return _T22MockTick(bid=2665.0, ask=2665.5, last=2665.2)

        @staticmethod
        def order_send(request: dict):
            t22_order_send_reqs.append(dict(request))
            return _T22MockSendRes(10009, "Done")

        @staticmethod
        def last_error():
            return (0, "OK")

    async def _mock_t22_ensure_conn() -> bool:
        return True

    async def _mock_t22_resolve_sym(sym: str) -> str:
        return _normalize_darwinex_symbol(sym) or sym

    async def _mock_t22_noop(*args, **kwargs):
        return None

    async def _mock_t22_rep_4(msg: str):
        t22_alert_msgs.append(str(msg))

    async def _mock_t22_rep_2b(account_id, symbol, old_sl, new_sl, current_risk_eur, currency_symbol="€", position_scope=""):
        t22_rep_2b_calls.append({
            "account_id": account_id,
            "symbol": symbol,
            "old_sl": old_sl,
            "new_sl": new_sl,
            "current_risk_eur": current_risk_eur,
            "currency_symbol": currency_symbol,
            "position_scope": position_scope,
        })

    try:
        t22_tmp_dir.mkdir(parents=True, exist_ok=True)
        t22_cfg = {
            "lab_accounts": {
                "darwinex_zero_25k": {
                    "name": "Darwinex Zero 25k",
                    "broker": "darwinex",
                    "account_type": "darwinex",
                    "execution_mode": "LIVE_AUTO",
                    "account_size": 25000.0,
                    "currency": "EUR",
                    "daily_loss_limit": 0.0,
                    "max_drawdown_pct": 0.10,
                    "fixed_risk_pct": 0.005,
                    "max_open_positions": 3,
                    "max_usd_cluster": 2,
                    "exit_profile": "ftmo_swing",
                }
            }
        }
        with open(t22_tmp_dir / "ticker_config.json", "w", encoding="utf-8") as f:
            json.dump(t22_cfg, f, indent=4)

        t22_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        t22_mod_globals["MT5_ENABLED"] = True
        t22_mod_globals["NT8_ENABLED"] = False
        t22_mod_globals["MT5_AVAILABLE"] = True
        t22_mod_globals["mt5"] = _T22MockMT5()
        daemon._get_user_dir = lambda username=None: t22_tmp_dir
        daemon.ftmo.connected = True
        daemon.ftmo._ensure_connected = _mock_t22_ensure_conn
        daemon.ftmo._resolve_broker_symbol = _mock_t22_resolve_sym
        daemon.reporter.report_step_1_signal = _mock_t22_noop
        daemon.reporter.report_step_2_order = _mock_t22_noop
        daemon.reporter.report_step_2b_trailing = _mock_t22_rep_2b
        daemon.reporter.report_step_2c_scale_out = _mock_t22_noop
        daemon.reporter.report_step_4_alert = _mock_t22_rep_4

        # Teil 22a: FTMOBrokerAdapter.modify_stop_loss_unlocked Ticket-Wechsel-Fallback & Rückgabe "ticket"
        t22_mod_res = await daemon.ftmo.modify_stop_loss_unlocked(
            account_id="DWX_25K",
            symbol="XAUUSD",
            new_sl=2650.50,
            order_id="990111",
            new_qty=0.07,
        )
        assert t22_mod_res.get("status") == "MODIFIED", f"Test 22a: Erwartet MODIFIED, erhalten: {t22_mod_res}"
        assert t22_mod_res.get("ticket") == 990222, f"Test 22a: Erwartet neues Ticket 990222, erhalten: {t22_mod_res}"
        assert abs(float(t22_mod_res.get("new_sl", 0.0)) - 2650.50) < 1e-6, f"Test 22a: Falscher new_sl: {t22_mod_res}"
        assert len(t22_order_send_reqs) == 1 and t22_order_send_reqs[0].get("position") == 990222, (
            f"Test 22a: order_send muss Position 990222 adressieren, erhalten: {t22_order_send_reqs}"
        )

        # Bonus-Check 22a: ALREADY_AT_PRICE liefert ebenfalls "ticket"
        t22_mt5_positions_state[1].sl = 2650.50
        t22_mod_same = await daemon.ftmo.modify_stop_loss_unlocked(
            account_id="DWX_25K",
            symbol="XAUUSD",
            new_sl=2650.50,
            order_id="990111",
            new_qty=0.07,
        )
        assert t22_mod_same.get("status") == "MODIFIED" and t22_mod_same.get("reason") == "ALREADY_AT_PRICE", (
            f"Test 22a (ALREADY_AT_PRICE): Unerwartete Antwort: {t22_mod_same}"
        )
        assert t22_mod_same.get("ticket") == 990222, f"Test 22a (ALREADY_AT_PRICE): ticket fehlt: {t22_mod_same}"

        # Teil 22b: SCALE_OUT_AND_PROTECT Double-Fault -> Status bleibt OPEN & erfolgreicher Ticket-Wechsel -> ID + OrigID
        t22_journal_path = t22_tmp_dir / "trade_journal.csv"

        async def _mock_t22_partial_close(account_id: str, symbol: str, qty: float, is_long: bool, current_price: float = 0.0, order_id: str = "") -> dict:
            return {"status": "FILLED", "order_id": "T22_PC", "price": 2660.0, "qty": float(qty)}

        async def _mock_t22_modify_sl_fail(account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
            return {"status": "REJECTED", "retcode": 10016, "reason": "Invalid stops", "detail": "SL too close"}

        daemon.ftmo.partial_close = _mock_t22_partial_close
        daemon.ftmo.modify_stop_loss = _mock_t22_modify_sl_fail

        daemon._write_to_journal({
            "broker_order_id": "220001",
            "account_type": "darwinex",
            "account_name": "Darwinex Zero 25k",
            "symbol": "XAUUSD",
            "direction": "LONG",
            "execution_price": 2650.0,
            "sl_price": 2640.0,
            "tp_price": 0.0,
            "qty": 0.10,
            "username": "admin_darwinex",
        })

        t22_so_fail_name = f"sig_so_t22_df_{uuid.uuid4().hex[:8]}.json"
        t22_created_sig_names.append(t22_so_fail_name)
        t22_so_fail_pending = daemon.dir_pending / t22_so_fail_name
        t22_so_fail_tmp = t22_so_fail_pending.with_suffix(".tmp")
        with open(t22_so_fail_tmp, "w", encoding="utf-8") as f:
            json.dump({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "SCALE_OUT_AND_PROTECT",
                "account_type": "darwinex",
                "account_id": "DWX_25K",
                "trade_id": "220001",
                "symbol": "XAUUSD",
                "close_qty": 0.03,
                "runner_qty": 0.07,
                "exit_price": 2660.0,
                "new_sl": 2650.10,
                "username": "admin_darwinex",
            }, f, indent=4)
        t22_so_fail_tmp.replace(t22_so_fail_pending)

        t22_so_fail_exec = daemon.dir_executed / t22_so_fail_name
        for _ in range(40):
            if t22_so_fail_exec.exists():
                break
            await asyncio.sleep(0.2)

        assert t22_so_fail_exec.exists(), "Test 22b (Double-Fault): Signal wurde nicht nach 03_executed verschoben!"
        t22_rows_df = {}
        with open(t22_journal_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                t22_rows_df[str(row.get("id", "")).strip()] = row
        assert "220001" in t22_rows_df, "Test 22b (Double-Fault): Runner-Zeile 220001 fehlt!"
        assert str(t22_rows_df["220001"].get("status", "")).strip().upper() == "OPEN", (
            f"Test 22b (Double-Fault): Status muss OPEN bleiben, erhalten: {t22_rows_df['220001'].get('status')}"
        )
        assert "DOUBLE_FAULT" in str(t22_rows_df["220001"].get("notes", "")), (
            f"Test 22b (Double-Fault): Warnhinweis fehlt in notes: {t22_rows_df['220001'].get('notes')}"
        )
        assert len(t22_alert_msgs) == 1, f"Test 22b (Double-Fault): Prio-1 Telegram-Alert fehlt (count={len(t22_alert_msgs)})!"

        # Teil 22b-2: Erfolgreicher Stop-Mod mit neuem Ticket -> Runner-ID + OrigID in notes
        async def _mock_t22_modify_sl_new_ticket(account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
            return {"status": "MODIFIED", "new_sl": float(new_sl), "ticket": 229999}

        daemon.ftmo.modify_stop_loss = _mock_t22_modify_sl_new_ticket

        daemon._write_to_journal({
            "broker_order_id": "220002",
            "account_type": "darwinex",
            "account_name": "Darwinex Zero 25k",
            "symbol": "XAUUSD",
            "direction": "LONG",
            "execution_price": 2650.0,
            "sl_price": 2640.0,
            "tp_price": 0.0,
            "qty": 0.10,
            "username": "admin_darwinex",
        })

        t22_so_ok_name = f"sig_so_t22_ok_{uuid.uuid4().hex[:8]}.json"
        t22_created_sig_names.append(t22_so_ok_name)
        t22_so_ok_pending = daemon.dir_pending / t22_so_ok_name
        t22_so_ok_tmp = t22_so_ok_pending.with_suffix(".tmp")
        with open(t22_so_ok_tmp, "w", encoding="utf-8") as f:
            json.dump({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "SCALE_OUT_AND_PROTECT",
                "account_type": "darwinex",
                "account_id": "DWX_25K",
                "trade_id": "220002",
                "symbol": "XAUUSD",
                "close_qty": 0.03,
                "runner_qty": 0.07,
                "exit_price": 2660.0,
                "new_sl": 2650.10,
                "username": "admin_darwinex",
            }, f, indent=4)
        t22_so_ok_tmp.replace(t22_so_ok_pending)

        t22_so_ok_exec = daemon.dir_executed / t22_so_ok_name
        for _ in range(40):
            if t22_so_ok_exec.exists():
                break
            await asyncio.sleep(0.2)

        assert t22_so_ok_exec.exists(), "Test 22b (Ticket-Wechsel): Signal wurde nicht nach 03_executed verschoben!"
        t22_rows_ok = {}
        with open(t22_journal_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                t22_rows_ok[str(row.get("id", "")).strip()] = row
        assert "220002_SO1" in t22_rows_ok, "Test 22b (Ticket-Wechsel): Teilverkauf 220002_SO1 fehlt!"
        assert "229999" in t22_rows_ok and "220002" not in t22_rows_ok, (
            f"Test 22b (Ticket-Wechsel): Runner-ID wurde nicht auf 229999 aktualisiert: {list(t22_rows_ok.keys())}"
        )
        assert str(t22_rows_ok["229999"].get("status", "")).strip().upper() == "OPEN", (
            f"Test 22b (Ticket-Wechsel): Erwartet OPEN für 229999, erhalten: {t22_rows_ok['229999'].get('status')}"
        )
        assert "OrigID:220002" in str(t22_rows_ok["229999"].get("notes", "")), (
            f"Test 22b (Ticket-Wechsel): OrigID:220002 fehlt in notes: {t22_rows_ok['229999'].get('notes')}"
        )

        # Teil 22c: MODIFY_STOP ohne explizites account_type-Feld routet XAUUSD auf MT5 (darwinex) statt NT8
        async def _mock_t22_mt5_mod_track(account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
            t22_mt5_mod_calls.append({"account_id": account_id, "symbol": symbol, "new_sl": float(new_sl), "order_id": order_id})
            return {"status": "MODIFIED", "new_sl": float(new_sl), "ticket": 229999}

        async def _mock_t22_nt8_mod_track(account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
            t22_nt8_mod_calls.append({"account_id": account_id, "symbol": symbol, "new_sl": float(new_sl), "order_id": order_id})
            return {"status": "FAILED", "reason": "SHOULD_NOT_ROUTE_TO_NT8"}

        daemon.ftmo.modify_stop_loss = _mock_t22_mt5_mod_track
        daemon.nt8.modify_stop_loss = _mock_t22_nt8_mod_track

        t22_mod_name = f"sig_mod_t22_{uuid.uuid4().hex[:8]}.json"
        t22_created_sig_names.append(t22_mod_name)
        t22_mod_pending = daemon.dir_pending / t22_mod_name
        t22_mod_tmp = t22_mod_pending.with_suffix(".tmp")
        with open(t22_mod_tmp, "w", encoding="utf-8") as f:
            json.dump({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "MODIFY_STOP",
                "trade_id": "229999",
                "symbol": "XAUUSD",
                "new_sl": 2655.00,
                "username": "admin_darwinex",
            }, f, indent=4)
        t22_mod_tmp.replace(t22_mod_pending)

        t22_mod_exec = daemon.dir_executed / t22_mod_name
        for _ in range(40):
            if t22_mod_exec.exists():
                break
            await asyncio.sleep(0.2)

        assert t22_mod_exec.exists(), "Test 22c: MODIFY_STOP für XAUUSD wurde nicht nach 03_executed verschoben!"
        assert len(t22_mt5_mod_calls) == 1, f"Test 22c: Erwartet genau 1 MT5-modify_stop_loss-Aufruf, erhalten: {len(t22_mt5_mod_calls)}"
        assert len(t22_nt8_mod_calls) == 0, f"Test 22c: NT8 darf für Darwinex XAUUSD nicht aufgerufen werden! Aufrufe: {t22_nt8_mod_calls}"
        assert len(t22_rep_2b_calls) == 1 and t22_rep_2b_calls[0]["symbol"] == "XAUUSD", (
            f"Test 22c: report_step_2b_trailing erwartet symbol='XAUUSD', erhalten: {t22_rep_2b_calls}"
        )

        # Teil 22d: Futures-zu-CFD-Basisversatz für Darwinex NQ=F Short -> NDX (Entry 26613.6, SL 26663.6, TP 26513.6)
        async def _mock_t22_get_open_positions(acc_id: str) -> list:
            return []

        async def _mock_t22_get_account_info(acc_id: str = "") -> dict:
            return {
                "account": acc_id or "DWX_25K",
                "server": "Darwinex-Demo",
                "currency": "EUR",
                "balance": 25000.0,
                "equity": 25000.0,
                "realized_pnl": 0.0,
                "unrealized_pnl": 0.0,
                "daily_pnl": 0.0,
            }

        async def _mock_t22_get_symbol_specs(sym: str) -> dict:
            return {
                "symbol": "NDX",
                "digits": 1,
                "point": 0.1,
                "trade_contract_size": 1.0,
                "trade_tick_value": 0.09,
                "trade_tick_size": 0.1,
                "point_value_account_ccy": 0.9,
                "volume_min": 0.01,
                "volume_max": 100.0,
                "volume_step": 0.01,
            }

        async def _mock_t22_place_bracket_order(account_id, symbol, direction, qty, entry_price, sl_price, tp_price) -> dict:
            t22_dwx_bracket_calls.append({
                "account_id": account_id,
                "symbol": symbol,
                "direction": direction,
                "qty": float(qty),
                "entry": float(entry_price),
                "sl": float(sl_price),
                "tp": float(tp_price),
            })
            return {
                "status": "FILLED",
                "order_id": "DWX_T22_NDX_1",
                "price": float(entry_price),
                "qty": float(qty),
                "sl_price": float(sl_price),
                "tp_price": float(tp_price),
            }

        daemon.ftmo.get_open_positions = _mock_t22_get_open_positions
        daemon.ftmo.get_account_info = _mock_t22_get_account_info
        daemon.ftmo.get_symbol_specs = _mock_t22_get_symbol_specs
        daemon.ftmo.place_bracket_order = _mock_t22_place_bracket_order

        # Leeres Journal für freien Positions-Slot in 22d
        if t22_journal_path.exists():
            t22_journal_path.unlink()

        res_t22_ndx = await daemon.process_signal(
            account_type="darwinex",
            account_id="DWX_25K",
            symbol="NQ=F",
            direction="SHORT",
            qty=1.0,
            entry=26824.5,
            sl=26874.5,
            tp=26724.5,
            current_price=26824.5,
            score=75,
            setup_type="SETUP_B",
            balance=25000.0,
            account_size=25000.0,
        )
        assert res_t22_ndx.get("status") == "APPROVED", f"Test 22d: Erwartet APPROVED für NQ=F Short auf Darwinex, erhalten: {res_t22_ndx}"
        assert len(t22_dwx_bracket_calls) == 1, f"Test 22d: Erwartet 1 place_bracket_order-Aufruf, erhalten: {len(t22_dwx_bracket_calls)}"
        t22_ord = t22_dwx_bracket_calls[0]
        assert abs(t22_ord["entry"] - 26613.6) < 1e-6, f"Test 22d: Erwartet Entry=26613.6, erhalten: {t22_ord}"
        assert abs(t22_ord["sl"] - 26663.6) < 1e-6, f"Test 22d: Erwartet SL=26663.6, erhalten: {t22_ord}"
        assert abs(t22_ord["tp"] - 26513.6) < 1e-6, f"Test 22d: Erwartet TP=26513.6, erhalten: {t22_ord}"
        assert t22_ord["tp"] < t22_ord["entry"] < t22_ord["sl"], f"Test 22d: Short-Geometrie verletzt: {t22_ord}"

        logging.info("Test 22: Darwinex Ticket-Wechsel nach Scale-Out, Double-Fault-Status, MODIFY_STOP-Routing & Futures-zu-CFD-Basisversatz erfolgreich.")
    finally:
        t22_mod_globals["EXECUTOR_USER"] = orig_t22_executor_user
        t22_mod_globals["MT5_ENABLED"] = orig_t22_mt5_enabled
        t22_mod_globals["NT8_ENABLED"] = orig_t22_nt8_enabled
        t22_mod_globals["MT5_AVAILABLE"] = orig_t22_mt5_available
        t22_mod_globals["mt5"] = orig_t22_mt5_module
        daemon._get_user_dir = orig_t22_get_user_dir
        daemon.ftmo.connected = orig_t22_ftmo_connected
        daemon.ftmo._ensure_connected = orig_t22_ftmo_ensure_conn
        daemon.ftmo._resolve_broker_symbol = orig_t22_ftmo_resolve_sym
        daemon.ftmo.partial_close = orig_t22_ftmo_partial_close
        daemon.ftmo.modify_stop_loss = orig_t22_ftmo_modify_sl
        daemon.ftmo.get_open_positions = orig_t22_ftmo_open_positions
        daemon.ftmo.get_account_info = orig_t22_ftmo_account_info
        daemon.ftmo.get_symbol_specs = orig_t22_ftmo_symbol_specs
        daemon.ftmo.place_bracket_order = orig_t22_ftmo_place_order
        daemon.nt8.modify_stop_loss = orig_t22_nt8_modify_sl
        daemon.reporter.report_step_1_signal = orig_t22_rep_s1
        daemon.reporter.report_step_2_order = orig_t22_rep_s2
        daemon.reporter.report_step_2b_trailing = orig_t22_rep_2b
        daemon.reporter.report_step_2c_scale_out = orig_t22_rep_2c
        daemon.reporter.report_step_4_alert = orig_t22_rep_4
        for sig_name in t22_created_sig_names:
            for q_dir in (daemon.dir_pending, daemon.dir_processing, daemon.dir_executed, daemon.dir_rejected):
                sig_art = q_dir / sig_name
                if sig_art.exists():
                    try:
                        sig_art.unlink()
                    except OSError:
                        pass
        shutil.rmtree(t22_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 23: OrigID-Runner-Erkennung, Stufe-2b Kurs/R-Multiple, [DARWINEX]-Fallback & CSV-Scale-Out-Deduplizierung ---")
    t23_mod_globals = globals()
    t23_tmp_dir = script_dir / "users" / f"_test23_tmp_{uuid.uuid4().hex[:8]}"
    orig_t23_executor_user = t23_mod_globals["EXECUTOR_USER"]
    orig_t23_mt5_enabled = t23_mod_globals["MT5_ENABLED"]
    orig_t23_nt8_enabled = t23_mod_globals["NT8_ENABLED"]
    orig_t23_mt5_available = t23_mod_globals["MT5_AVAILABLE"]
    orig_t23_mt5_module = t23_mod_globals["mt5"]
    orig_t23_get_user_dir = daemon._get_user_dir
    orig_t23_ftmo_connected = daemon.ftmo.connected
    orig_t23_ftmo_resolve_sym = daemon.ftmo._resolve_broker_symbol
    orig_t23_ftmo_modify_sl = daemon.ftmo.modify_stop_loss
    orig_t23_ftmo_open_positions = daemon.ftmo.get_open_positions
    orig_t23_ftmo_closed_deal = daemon.ftmo.get_closed_deal_info
    orig_t23_rep_send = daemon.reporter.send_message

    t23_created_sig_names = []
    t23_sent_msgs = []

    class _T23MockTick:
        def __init__(self, bid: float, ask: float, last: float = 0.0):
            self.bid = bid
            self.ask = ask
            self.last = last if last > 0.0 else bid

    class _T23MockMT5:
        @staticmethod
        def symbol_info_tick(sym: str):
            norm = _normalize_darwinex_symbol(sym)
            if norm == "USDJPY":
                return _T23MockTick(bid=160.953, ask=160.960, last=160.953)
            return _T23MockTick(bid=100.0, ask=100.1, last=100.0)

    async def _mock_t23_resolve_sym(sym: str) -> str:
        return _normalize_darwinex_symbol(sym) or sym

    async def _mock_t23_rep_send(msg: str):
        t23_sent_msgs.append(str(msg))

    async def _mock_t23_modify_sl(account_id: str, symbol: str, new_sl: float, order_id: str = "", oco_id: str = "", new_qty: float = 0.0) -> dict:
        return {"status": "MODIFIED", "new_sl": float(new_sl), "ticket": 230101}

    async def _mock_t23_open_positions(account_id: str) -> list:
        return []

    async def _mock_t23_closed_deal(symbol: str, ticket: int = 0) -> dict | None:
        if ticket == 230001:
            return {
                "price": 2690.0,
                "profit": 210.0,
                "time": int(time.time()),
                "comment": "tp",
                "has_net_pnl": True,
                "net_pnl": 210.0,
                "deal_count": 2,
                "position_id": 230001,
            }
        if ticket == 230099:
            return {
                "price": 75.50,
                "profit": 130.0,
                "time": int(time.time()),
                "comment": "tp",
                "has_net_pnl": True,
                "net_pnl": 130.0,
                "deal_count": 1,
                "position_id": 230099,
            }
        return None

    try:
        t23_tmp_dir.mkdir(parents=True, exist_ok=True)
        t23_cfg = {
            "lab_accounts": {
                "darwinex_zero_25k": {
                    "name": "Darwinex Zero 25k",
                    "broker": "darwinex",
                    "account_type": "darwinex",
                    "execution_mode": "LIVE_AUTO",
                    "account_size": 25000.0,
                    "currency": "EUR",
                    "exit_profile": "ftmo_swing",
                }
            }
        }
        with open(t23_tmp_dir / "ticker_config.json", "w", encoding="utf-8") as f:
            json.dump(t23_cfg, f, indent=4)

        daemon._get_user_dir = lambda username=None: t23_tmp_dir
        daemon.reporter.send_message = _mock_t23_rep_send

        # Teil 23a: _format_position_scope erkennt Runner über OrigID in notes
        assert daemon._extract_orig_trade_id("OrigID:2133997") == "2133997", "Test 23a: _extract_orig_trade_id Basis fehlgeschlagen!"
        assert daemon._extract_orig_trade_id("Notiz | OrigID:2133997; weitere Info") == "2133997", "Test 23a: _extract_orig_trade_id Delimiter fehlgeschlagen!"
        assert daemon._extract_orig_trade_id("Keine Referenz") == "", "Test 23a: _extract_orig_trade_id Leerfall fehlgeschlagen!"

        t23_scope_rows = [
            {"id": "2133997_SO1", "position_size": "0.03", "status": "CLOSED", "notes": ""},
            {"id": "2200999", "position_size": "0.07", "status": "OPEN", "notes": "OrigID:2133997"},
        ]
        t23_scope = daemon._format_position_scope(t23_scope_rows[1], t23_scope_rows)
        assert t23_scope == "Runner (Restposition nach Scale-Out, 0.07)", (
            f"Test 23a: Erwartet Runner-Erkennung via OrigID, erhalten: '{t23_scope}'"
        )

        # Teil 23b: MODIFY_STOP berechnet fehlendes current_r aus Live-Kurs, Entry & Initial-SL -> "160.953 (+1.88 R)"
        t23_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        t23_mod_globals["MT5_ENABLED"] = True
        t23_mod_globals["NT8_ENABLED"] = False
        t23_mod_globals["MT5_AVAILABLE"] = True
        t23_mod_globals["mt5"] = _T23MockMT5()
        daemon.ftmo.connected = True
        daemon.ftmo._resolve_broker_symbol = _mock_t23_resolve_sym
        daemon.ftmo.modify_stop_loss = _mock_t23_modify_sl

        t23_journal_header = [
            "id", "account_name", "entry_date", "exit_date", "symbol", "name", "direction",
            "signal_price", "entry_price", "currency", "fx_rate", "position_size", "contract_type",
            "point_value", "base_currency", "invest_eur", "sl_price", "current_sl", "tp_price",
            "planned_risk_eur", "current_risk_eur", "est_fees_eur", "master_score", "setup_type",
            "mc_robustness", "atr_days", "exit_mode", "status", "exit_price", "pnl_eur",
            "pnl_pct", "r_multiple", "exit_reason", "notes", "strategy_version", "execution_type",
        ]
        t23_journal_path = t23_tmp_dir / "trade_journal.csv"

        t23_b_rows = [
            {
                "id": "230100_SO1",
                "account_name": "Darwinex Zero 25k",
                "symbol": "USDJPY=X",
                "direction": "LONG",
                "entry_price": "160.013",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.30",
                "point_value": "600.0",
                "sl_price": "159.513",
                "current_sl": "160.020",
                "planned_risk_eur": "90.00",
                "current_risk_eur": "0.00",
                "status": "CLOSED",
                "pnl_eur": "90.00",
            },
            {
                "id": "230101",
                "account_name": "Darwinex Zero 25k",
                "symbol": "USDJPY=X",
                "direction": "LONG",
                "entry_price": "160.013",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.70",
                "point_value": "600.0",
                "sl_price": "159.513",
                "current_sl": "160.020",
                "planned_risk_eur": "210.00",
                "current_risk_eur": "0.00",
                "status": "OPEN",
                "notes": "OrigID:230100",
            },
        ]
        with open(t23_journal_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=t23_journal_header)
            writer.writeheader()
            for r in t23_b_rows:
                full_r = {k: "" for k in t23_journal_header}
                full_r.update(r)
                writer.writerow(full_r)

        t23_sent_msgs.clear()
        t23_mod_name = f"sig_mod_t23_{uuid.uuid4().hex[:8]}.json"
        t23_created_sig_names.append(t23_mod_name)
        t23_mod_pending = daemon.dir_pending / t23_mod_name
        t23_mod_tmp = t23_mod_pending.with_suffix(".tmp")
        with open(t23_mod_tmp, "w", encoding="utf-8") as f:
            json.dump({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "MODIFY_STOP",
                "account_type": "darwinex",
                "trade_id": "230101",
                "symbol": "USDJPY=X",
                "new_sl": 160.350,
                "username": "admin_darwinex",
            }, f, indent=4)
        t23_mod_tmp.replace(t23_mod_pending)

        t23_mod_exec = daemon.dir_executed / t23_mod_name
        for _ in range(40):
            if t23_mod_exec.exists():
                break
            await asyncio.sleep(0.2)

        assert t23_mod_exec.exists(), "Test 23b: MODIFY_STOP wurde nicht nach 03_executed verschoben!"
        assert len(t23_sent_msgs) == 1, f"Test 23b: Erwartet 1 Telegram-Meldung, erhalten: {len(t23_sent_msgs)}"
        t23_mod_msg = t23_sent_msgs[0]
        assert "160.953 (+1.88 R | +394.80 €)" in t23_mod_msg, f"Test 23b: Live-Kurs/R-Multiple/Netto-Buchgewinn fehlt in Stufe-2b-Meldung:\n{t23_mod_msg}"
        assert "Runner (Restposition nach Scale-Out, 0.7)" in t23_mod_msg, f"Test 23b: Runner-Erkennung via OrigID fehlt:\n{t23_mod_msg}"
        assert t23_mod_msg.splitlines()[0] == "⚙️ <b>Dämon (Darwinex) · Vollauto</b>", f"Test 23b: Darwinex-Vollauto-Kopfzeile fehlt:\n{t23_mod_msg}"

        # Teil 23c: TelegramReporter.resolve_provider_tag Prozess-Fallback bei EXECUTOR_USER == "admin_darwinex"
        t23_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        assert TelegramReporter.resolve_provider_tag("Systemweiter Alarm ohne Keyword") == "[DARWINEX]", (
            "Test 23c: Erwartet [DARWINEX]-Fallback bei admin_darwinex!"
        )
        assert TelegramReporter.resolve_provider_tag() == "[DARWINEX]", (
            "Test 23c: Erwartet [DARWINEX]-Fallback bei leerem Aufruf unter admin_darwinex!"
        )
        assert TelegramReporter.resolve_provider_tag("FTMO 80k Auto") == "[FTMO]", (
            "Test 23c: Explizites FTMO-Keyword muss Vorrang behalten!"
        )
        t23_mod_globals["EXECUTOR_USER"] = "admin"
        assert TelegramReporter.resolve_provider_tag("Systemweiter Alarm ohne Keyword") == "[INVARIX]", (
            "Test 23c: Erwartet [INVARIX]-Fallback bei admin!"
        )

        # Teil 23d: sync_broker_exits CSV-Scale-Out-Deduplizierung (deal_count == 2 vs. deal_count == 1)
        t23_mod_globals["EXECUTOR_USER"] = "admin_darwinex"
        daemon.ftmo.get_open_positions = _mock_t23_open_positions
        daemon.ftmo.get_closed_deal_info = _mock_t23_closed_deal

        t23_d_rows = [
            {
                "id": "230001_SO1",
                "account_name": "Darwinex Zero 25k",
                "symbol": "GC=F",
                "direction": "LONG",
                "entry_price": "2650.0",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.03",
                "point_value": "86.0",
                "sl_price": "2640.0",
                "current_sl": "2650.5",
                "tp_price": "2690.0",
                "planned_risk_eur": "25.80",
                "current_risk_eur": "0.00",
                "status": "CLOSED",
                "pnl_eur": "80.00",
            },
            {
                "id": "230001",
                "account_name": "Darwinex Zero 25k",
                "symbol": "GC=F",
                "direction": "LONG",
                "entry_price": "2650.0",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.07",
                "point_value": "86.0",
                "sl_price": "2640.0",
                "current_sl": "2650.5",
                "tp_price": "2690.0",
                "planned_risk_eur": "60.20",
                "current_risk_eur": "0.00",
                "status": "OPEN",
                "pnl_eur": "0.0",
            },
            {
                "id": "230002_SO1",
                "account_name": "Darwinex Zero 25k",
                "symbol": "CL=F",
                "direction": "LONG",
                "entry_price": "72.0",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.03",
                "point_value": "86.0",
                "sl_price": "71.0",
                "current_sl": "72.1",
                "tp_price": "75.5",
                "planned_risk_eur": "25.80",
                "current_risk_eur": "0.00",
                "status": "CLOSED",
                "pnl_eur": "80.00",
            },
            {
                "id": "230099",
                "account_name": "Darwinex Zero 25k",
                "symbol": "CL=F",
                "direction": "LONG",
                "entry_price": "72.0",
                "currency": "€",
                "fx_rate": "1.0",
                "position_size": "0.07",
                "point_value": "86.0",
                "sl_price": "71.0",
                "current_sl": "72.1",
                "tp_price": "75.5",
                "planned_risk_eur": "60.20",
                "current_risk_eur": "0.00",
                "status": "OPEN",
                "pnl_eur": "0.0",
                "notes": "OrigID:230002",
            },
        ]
        with open(t23_journal_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=t23_journal_header)
            writer.writeheader()
            for r in t23_d_rows:
                full_r = {k: "" for k in t23_journal_header}
                full_r.update(r)
                writer.writerow(full_r)

        t23_sent_msgs.clear()
        t23_sync_cnt = await daemon.sync_broker_exits()
        assert t23_sync_cnt == 2, f"Test 23d: Erwartet 2 geschlossene Trades, erhalten: {t23_sync_cnt}"

        t23_rows_after = {}
        with open(t23_journal_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                t23_rows_after[str(row.get("id", "")).strip()] = row

        assert str(t23_rows_after["230001"].get("status", "")).strip().upper() == "CLOSED", "Test 23d (deal_count==2): 230001 nicht CLOSED!"
        assert abs(float(t23_rows_after["230001"].get("pnl_eur", 0.0)) - 130.0) < 1e-6, (
            f"Test 23d (deal_count==2): Erwartet 130.0 (210.0 - 80.0), erhalten: {t23_rows_after['230001'].get('pnl_eur')}"
        )
        assert str(t23_rows_after["230099"].get("status", "")).strip().upper() == "CLOSED", "Test 23d (deal_count==1): 230099 nicht CLOSED!"
        assert abs(float(t23_rows_after["230099"].get("pnl_eur", 0.0)) - 130.0) < 1e-6, (
            f"Test 23d (deal_count==1): Erwartet 130.0 ohne Abzug, erhalten: {t23_rows_after['230099'].get('pnl_eur')}"
        )
        assert len(t23_sent_msgs) == 2, f"Test 23d: Erwartet 2 Stufe-3-Meldungen, erhalten: {len(t23_sent_msgs)}"
        assert any("<code>XAUUSD</code>" in m and "130.0 €" in m for m in t23_sent_msgs), (
            f"Test 23d: Kanonisches Symbol XAUUSD oder 130.0 € fehlt in Stufe-3-Meldungen: {t23_sent_msgs}"
        )
        assert any("<code>XTIUSD</code>" in m and "Runner (Restposition nach Scale-Out, 0.07)" in m for m in t23_sent_msgs), (
            f"Test 23d: Kanonisches Symbol XTIUSD oder OrigID-Runner-Scope fehlt in Stufe-3-Meldungen: {t23_sent_msgs}"
        )

        logging.info("Test 23: OrigID-Runner-Erkennung, Stufe-2b Kurs/R-Multiple, [DARWINEX]-Fallback & CSV-Scale-Out-Deduplizierung erfolgreich.")
    finally:
        t23_mod_globals["EXECUTOR_USER"] = orig_t23_executor_user
        t23_mod_globals["MT5_ENABLED"] = orig_t23_mt5_enabled
        t23_mod_globals["NT8_ENABLED"] = orig_t23_nt8_enabled
        t23_mod_globals["MT5_AVAILABLE"] = orig_t23_mt5_available
        t23_mod_globals["mt5"] = orig_t23_mt5_module
        daemon._get_user_dir = orig_t23_get_user_dir
        daemon.ftmo.connected = orig_t23_ftmo_connected
        daemon.ftmo._resolve_broker_symbol = orig_t23_ftmo_resolve_sym
        daemon.ftmo.modify_stop_loss = orig_t23_ftmo_modify_sl
        daemon.ftmo.get_open_positions = orig_t23_ftmo_open_positions
        daemon.ftmo.get_closed_deal_info = orig_t23_ftmo_closed_deal
        daemon.reporter.send_message = orig_t23_rep_send
        for sig_name in t23_created_sig_names:
            for q_dir in (daemon.dir_pending, daemon.dir_processing, daemon.dir_executed, daemon.dir_rejected):
                sig_art = q_dir / sig_name
                if sig_art.exists():
                    try:
                        sig_art.unlink()
                    except OSError:
                        pass
        shutil.rmtree(t23_tmp_dir, ignore_errors=True)

    logging.info("--- STARTING TEST 24: CME-Kontraktmonate, NT8-Basisversatz, Pre-Order-Stop-Guard & M6E-5-Pip-Parität ---")
    from datetime import date as t24_date
    t24_mod_globals = globals()
    t24_tmp_dir = script_dir / "users" / f"_test24_tmp_{uuid.uuid4().hex[:8]}"
    orig_t24_nt8_enabled = t24_mod_globals["NT8_ENABLED"]
    orig_t24_mt5_enabled = t24_mod_globals["MT5_ENABLED"]
    orig_t24_nt8_account = t24_mod_globals["NT8_ACCOUNT"]
    orig_t24_get_user_dir = daemon._get_user_dir
    orig_t24_load_lab_cfg = daemon._load_lab_accounts_config
    orig_t24_nt8_connected = daemon.nt8.connected
    orig_t24_ftmo_connected = daemon.ftmo.connected
    orig_t24_nt8_positions = daemon.nt8.get_open_positions
    orig_t24_nt8_account_info = daemon.nt8.get_account_info
    orig_t24_nt8_get_quote = daemon.nt8.get_quote
    orig_t24_nt8_place_order = daemon.nt8.place_bracket_order
    orig_t24_fetch_approval_px = daemon._fetch_fresh_live_price_for_approval
    orig_t24_rep_send = daemon.reporter.send_message
    orig_t24_ops_send = daemon.ops_reporter.send_message
    orig_t24_ops_answer = daemon.ops_reporter.answer_callback_query
    orig_t24_ops_edit = daemon.ops_reporter.edit_message_after_action

    t24_created_files = []
    t24_approval_ids = []
    t24_order_calls = []

    async def _mock_t24_noop(*args, **kwargs):
        return True

    async def _mock_t24_open_positions(acc_id: str):
        return []

    async def _mock_t24_account_info(acc_id: str = ""):
        return {
            "account": acc_id or "MFFU_TEST_24",
            "currency": "USD",
            "balance": 100000.0,
            "equity": 100000.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "daily_pnl": 0.0,
        }

    def _mock_t24_load_lab_cfg():
        return (
            {
                "_key": "mffu_100k_t24",
                "name": "MFFU 100k Test 24",
                "broker": "mffu",
                "account_type": "eod_futures",
                "execution_mode": "SEMI_AUTO",
                "risk_gear": "EVAL_TURBO",
                "account_size": 100000.0,
                "daily_loss_limit": 0.0,
                "max_trailing_dd": 3000.0,
            },
            {},
        )

    async def _mock_t24_place_order(account_id, symbol, direction, qty, entry_price, sl_price, tp_price):
        t24_order_calls.append({
            "account_id": account_id,
            "symbol": symbol,
            "direction": direction,
            "qty": qty,
            "entry": float(entry_price),
            "sl": float(sl_price),
            "tp": float(tp_price),
        })
        return {
            "status": "FILLED",
            "order_id": f"T24_ORD_{len(t24_order_calls)}",
            "price": float(entry_price),
            "qty": int(qty),
            "sl_price": float(sl_price),
            "tp_price": float(tp_price),
        }

    try:
        t24_tmp_dir.mkdir(parents=True, exist_ok=True)
        t24_mod_globals["NT8_ENABLED"] = True
        t24_mod_globals["MT5_ENABLED"] = False
        t24_mod_globals["NT8_ACCOUNT"] = "MFFU_TEST_24"
        daemon._get_user_dir = lambda username=None: t24_tmp_dir
        daemon._load_lab_accounts_config = _mock_t24_load_lab_cfg
        daemon.nt8.connected = True
        daemon.ftmo.connected = False
        daemon.nt8.get_open_positions = _mock_t24_open_positions
        daemon.nt8.get_account_info = _mock_t24_account_info
        daemon.nt8.place_bracket_order = _mock_t24_place_order
        daemon.reporter.send_message = _mock_t24_noop
        daemon.ops_reporter.send_message = _mock_t24_noop
        daemon.ops_reporter.answer_callback_query = _mock_t24_noop
        daemon.ops_reporter.edit_message_after_action = _mock_t24_noop

        # Teil 24a: Dynamische CME-Kontraktmonate in NinjaTraderAdapter._resolve_nt8_contract
        assert daemon.nt8._resolve_nt8_contract("6E=F", t24_date(2026, 12, 1)) == "M6E 12-26", "Test 24a: 6E=F am 2026-12-01 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("NQ=F", t24_date(2026, 12, 1)) == "MNQ 12-26", "Test 24a: NQ=F am 2026-12-01 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("6E=F", t24_date(2026, 12, 10)) == "M6E 03-27", "Test 24a: 6E=F am 2026-12-10 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("NQ=F", t24_date(2026, 12, 10)) == "MNQ 03-27", "Test 24a: NQ=F am 2026-12-10 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("CL=F", t24_date(2026, 12, 10)) == "MCL 01-27", "Test 24a: CL=F am 2026-12-10 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("GC=F", t24_date(2026, 12, 10)) == "MGC 02-27", "Test 24a: GC=F am 2026-12-10 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("CL=F", t24_date(2026, 12, 16)) == "MCL 02-27", "Test 24a: CL=F am 2026-12-16 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("GC=F", t24_date(2027, 1, 29)) == "MGC 04-27", "Test 24a: GC=F am 2027-01-29 fehlgeschlagen!"
        assert daemon.nt8._resolve_nt8_contract("M6E 03-27", t24_date(2026, 12, 1)) == "M6E 03-27", "Test 24a: Explizite Monatsangabe M6E 03-27 fehlgeschlagen!"

        # Teil 24b: Basisversatz-Projektion auf NT8-Quote in process_signal (CL=F)
        t24_order_calls.clear()

        async def _mock_t24b_quote(symbol: str, account_id: str = ""):
            return {"symbol": "MCL", "bid": 78.48, "ask": 78.49, "last": 78.49}

        daemon.nt8.get_quote = _mock_t24b_quote
        res_t24b = await daemon.process_signal(
            account_type="eod_futures",
            account_id="MFFU_TEST_24",
            symbol="CL=F",
            direction="LONG",
            qty=1,
            entry=78.60,
            sl=78.40,
            tp=79.00,
            current_price=78.60,
            score=75,
            setup_type="SETUP_B",
            balance=100000.0,
            account_size=100000.0,
            trailing_threshold=97000.0,
        )
        assert res_t24b.get("status") == "APPROVED", f"Test 24b: Erwartet APPROVED für CL=F mit Basis-Projektion, erhalten: {res_t24b}"
        assert len(t24_order_calls) == 1, f"Test 24b: Erwartet 1 place_bracket_order Aufruf, erhalten: {len(t24_order_calls)}"
        assert abs(t24_order_calls[0]["entry"] - 78.49) < 1e-6, f"Test 24b: Erwartet Entry=78.49, erhalten: {t24_order_calls[0]}"
        assert abs(t24_order_calls[0]["sl"] - 78.29) < 1e-6, f"Test 24b: Erwartet SL=78.29, erhalten: {t24_order_calls[0]}"
        assert abs(t24_order_calls[0]["tp"] - 78.89) < 1e-6, f"Test 24b: Erwartet TP=78.89, erhalten: {t24_order_calls[0]}"

        # Teil 24c: Pre-Order-Live-Tick-Stop-Guard unmittelbar vor place_bracket_order (MNQ)
        t24_order_calls.clear()
        t24c_quote_calls = {"n": 0}

        async def _mock_t24c_quote(symbol: str, account_id: str = ""):
            t24c_quote_calls["n"] += 1
            if t24c_quote_calls["n"] == 1:
                return {"symbol": "MNQ", "bid": 20999.75, "ask": 21000.0, "last": 21000.0}
            return {"symbol": "MNQ", "bid": 20955.0, "ask": 20956.0, "last": 20955.5}

        daemon.nt8.get_quote = _mock_t24c_quote
        res_t24c = await daemon.process_signal(
            account_type="eod_futures",
            account_id="MFFU_TEST_24",
            symbol="MNQ",
            direction="LONG",
            qty=1,
            entry=21000.0,
            sl=20960.0,
            tp=21080.0,
            current_price=21000.0,
            score=75,
            setup_type="SETUP_B",
            balance=100000.0,
            account_size=100000.0,
            trailing_threshold=97000.0,
        )
        assert res_t24c.get("status") == "DENIED" and res_t24c.get("resono_status") == "VETO_SL_BREACHED", (
            f"Test 24c: Erwartet DENIED/VETO_SL_BREACHED, erhalten: {res_t24c}"
        )
        assert len(t24_order_calls) == 0, f"Test 24c: place_bracket_order darf bei Pre-Order-Veto nicht aufgerufen werden: {t24_order_calls}"

        # Teil 24d: 5,0-Pip-Mindest-SL-Parität für 6E=F / M6E
        t24_order_calls.clear()

        async def _mock_t24d_quote(symbol: str, account_id: str = ""):
            return {"symbol": "M6E", "bid": 1.08495, "ask": 1.08500, "last": 1.08500}

        daemon.nt8.get_quote = _mock_t24d_quote
        res_t24d = await daemon.process_signal(
            account_type="eod_futures",
            account_id="MFFU_TEST_24",
            symbol="6E=F",
            direction="LONG",
            qty=1,
            entry=1.08500,
            sl=1.08475,
            tp=1.08600,
            current_price=1.08500,
            score=75,
            setup_type="SETUP_B",
            balance=100000.0,
            account_size=100000.0,
            trailing_threshold=97000.0,
        )
        assert res_t24d.get("status") == "DENIED" and res_t24d.get("resono_status") == "VETO_MIN_SL_DISTANCE", (
            f"Test 24d: Erwartet DENIED/VETO_MIN_SL_DISTANCE bei 2.5 Pips, erhalten: {res_t24d}"
        )
        assert len(t24_order_calls) == 0, f"Test 24d: place_bracket_order darf bei < 5 Pips nicht aufgerufen werden: {t24_order_calls}"

        # Teil 24e: SEMI_AUTO T0-Basisversatz vs. echte Slippage-Bremse
        t24e_now = datetime.now(timezone.utc)
        t24e_exp = t24e_now.timestamp() + 900.0

        # Fall 1: Live-Kurs == Trigger + T0-Basisversatz (1.08900) -> kein falscher Slippage-Abbruch
        t24_order_calls.clear()
        t24e_ok_id = f"t24e_ok_{uuid.uuid4().hex[:8]}"
        t24_approval_ids.append(t24e_ok_id)
        t24e_ok_name = f"sig_{t24e_ok_id}.json"
        t24_created_files.append(t24e_ok_name)
        t24e_ok_path = daemon.dir_awaiting_approval / t24e_ok_name
        t24e_ok_tmp = t24e_ok_path.with_suffix(".tmp")
        with open(t24e_ok_tmp, "w", encoding="utf-8") as f:
            json.dump({
                "action": "ENTRY",
                "execution_mode": "SEMI_AUTO",
                "status": "AWAITING_APPROVAL",
                "approval_id": t24e_ok_id,
                "expires_at": t24e_exp,
                "timestamp": t24e_now.isoformat(),
                "account_type": "eod_futures",
                "account_id": "MFFU_TEST_24",
                "symbol": "M6E",
                "direction": "LONG",
                "qty": 1,
                "entry": 1.08500,
                "current_price": 1.08500,
                "sl_price": 1.08350,
                "tp_price": 1.08800,
                "max_limit_price": 1.08567,
                "nt8_basis_offset": 0.00400,
                "score": 75,
                "setup_type": "SETUP_B",
                "balance": 100000.0,
                "account_size": 100000.0,
                "trailing_threshold": 97000.0,
                "username": EXECUTOR_USER,
            }, f, indent=4)
        t24e_ok_tmp.replace(t24e_ok_path)

        async def _mock_t24e_ok_live_px(*args, **kwargs):
            return 1.08900

        async def _mock_t24e_ok_quote(symbol: str, account_id: str = ""):
            return {"symbol": "M6E", "bid": 1.08895, "ask": 1.08900, "last": 1.08900}

        daemon._fetch_fresh_live_price_for_approval = _mock_t24e_ok_live_px
        daemon.nt8.get_quote = _mock_t24e_ok_quote

        await daemon._handle_semi_auto_callback({
            "id": "cb_t24e_ok",
            "from": {"is_bot": False, "id": TELEGRAM_CHAT_ID},
            "message": {"message_id": 2401, "chat": {"id": TELEGRAM_CHAT_ID}},
            "data": f"semi_exec:{t24e_ok_id}",
        })

        t24e_ok_exec = daemon.dir_executed / t24e_ok_name
        t24e_ok_rej = daemon.dir_rejected / t24e_ok_name
        assert t24e_ok_exec.exists() and not t24e_ok_rej.exists(), (
            f"Test 24e (Fall 1): Signal mit T0-Basisversatz wurde fälschlich abgewiesen (exec={t24e_ok_exec.exists()}, rej={t24e_ok_rej.exists()})!"
        )
        assert len(t24_order_calls) == 1, f"Test 24e (Fall 1): Erwartet 1 Broker-Order, erhalten: {len(t24_order_calls)}"
        assert abs(t24_order_calls[0]["entry"] - 1.08900) < 1e-6, f"Test 24e (Fall 1): Falscher Entry: {t24_order_calls[0]}"
        assert abs(t24_order_calls[0]["sl"] - 1.08750) < 1e-6, f"Test 24e (Fall 1): Falscher SL: {t24_order_calls[0]}"
        assert abs(t24_order_calls[0]["tp"] - 1.09200) < 1e-6, f"Test 24e (Fall 1): Falscher TP: {t24_order_calls[0]}"

        # Fall 2: Live-Kurs 1.09020 (+12 Pips echte adverse Slippage) -> SLIPPAGE_CRV_BREACH nach 04_rejected
        t24_order_calls.clear()
        t24e_slip_id = f"t24e_slip_{uuid.uuid4().hex[:8]}"
        t24_approval_ids.append(t24e_slip_id)
        t24e_slip_name = f"sig_{t24e_slip_id}.json"
        t24_created_files.append(t24e_slip_name)
        t24e_slip_path = daemon.dir_awaiting_approval / t24e_slip_name
        t24e_slip_tmp = t24e_slip_path.with_suffix(".tmp")
        with open(t24e_slip_tmp, "w", encoding="utf-8") as f:
            json.dump({
                "action": "ENTRY",
                "execution_mode": "SEMI_AUTO",
                "status": "AWAITING_APPROVAL",
                "approval_id": t24e_slip_id,
                "expires_at": t24e_exp,
                "timestamp": t24e_now.isoformat(),
                "account_type": "eod_futures",
                "account_id": "MFFU_TEST_24",
                "symbol": "M6E",
                "direction": "LONG",
                "qty": 1,
                "entry": 1.08500,
                "current_price": 1.08500,
                "sl_price": 1.08350,
                "tp_price": 1.08800,
                "max_limit_price": 1.08567,
                "nt8_basis_offset": 0.00400,
                "score": 75,
                "setup_type": "SETUP_B",
                "balance": 100000.0,
                "account_size": 100000.0,
                "trailing_threshold": 97000.0,
                "username": EXECUTOR_USER,
            }, f, indent=4)
        t24e_slip_tmp.replace(t24e_slip_path)

        async def _mock_t24e_slip_live_px(*args, **kwargs):
            return 1.09020

        daemon._fetch_fresh_live_price_for_approval = _mock_t24e_slip_live_px

        await daemon._handle_semi_auto_callback({
            "id": "cb_t24e_slip",
            "from": {"is_bot": False, "id": TELEGRAM_CHAT_ID},
            "message": {"message_id": 2402, "chat": {"id": TELEGRAM_CHAT_ID}},
            "data": f"semi_exec:{t24e_slip_id}",
        })

        t24e_slip_rej = daemon.dir_rejected / t24e_slip_name
        assert t24e_slip_rej.exists(), "Test 24e (Fall 2): Slippage-Signal liegt nicht in 04_rejected!"
        with open(t24e_slip_rej, "r", encoding="utf-8") as f:
            t24e_slip_data = json.load(f)
        assert t24e_slip_data.get("rejection_reason") == "SLIPPAGE_CRV_BREACH", (
            f"Test 24e (Fall 2): Erwartet SLIPPAGE_CRV_BREACH, erhalten: {t24e_slip_data.get('rejection_reason')}"
        )
        assert len(t24_order_calls) == 0, f"Test 24e (Fall 2): Slippage-Signal darf keine Broker-Order auslösen: {t24_order_calls}"

        logging.info("Test 24: CME-Kontraktmonate, NT8-Basisversatz, Pre-Order-Stop-Guard, M6E-5-Pip-Parität & SEMI_AUTO T0-Offset erfolgreich.")
    finally:
        t24_mod_globals["NT8_ENABLED"] = orig_t24_nt8_enabled
        t24_mod_globals["MT5_ENABLED"] = orig_t24_mt5_enabled
        t24_mod_globals["NT8_ACCOUNT"] = orig_t24_nt8_account
        daemon._get_user_dir = orig_t24_get_user_dir
        daemon._load_lab_accounts_config = orig_t24_load_lab_cfg
        daemon.nt8.connected = orig_t24_nt8_connected
        daemon.ftmo.connected = orig_t24_ftmo_connected
        daemon.nt8.get_open_positions = orig_t24_nt8_positions
        daemon.nt8.get_account_info = orig_t24_nt8_account_info
        daemon.nt8.get_quote = orig_t24_nt8_get_quote
        daemon.nt8.place_bracket_order = orig_t24_nt8_place_order
        daemon._fetch_fresh_live_price_for_approval = orig_t24_fetch_approval_px
        daemon.reporter.send_message = orig_t24_rep_send
        daemon.ops_reporter.send_message = orig_t24_ops_send
        daemon.ops_reporter.answer_callback_query = orig_t24_ops_answer
        daemon.ops_reporter.edit_message_after_action = orig_t24_ops_edit
        for aid in t24_approval_ids:
            daemon._processed_approvals.discard(aid)
        for fname in t24_created_files:
            for q_dir in (
                daemon.dir_pending,
                daemon.dir_processing,
                daemon.dir_executed,
                daemon.dir_rejected,
                daemon.dir_awaiting_approval,
            ):
                art = q_dir / fname
                if art.exists():
                    try:
                        art.unlink()
                    except OSError:
                        pass
        shutil.rmtree(t24_tmp_dir, ignore_errors=True)

    logging.info("Beende Testbatterie, räume Tasks auf...")
    daemon.kill_event.set()
    await asyncio.gather(watcher_task, guard_task, spooler_task)
    if hasattr(daemon.ftmo, 'disconnect'):
        await daemon.ftmo.disconnect()
    if hasattr(daemon.nt8, 'disconnect'):
        await daemon.nt8.disconnect()

    await daemon._close_telemetry_session()

    daemon._cleanup_fleet_snapshot()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="INVARIX Executor Daemon (MT5 / NT8 Multi-Asset Execution Engine)"
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Führt exklusiv die asynchrone 6-Stufen-Testbatterie aus und terminiert danach sauber."
    )
    cli_args = parser.parse_args()

    try:
        if cli_args.test:
            asyncio.run(run_test_battery())
        else:
            asyncio.run(run_daemon())
    except KeyboardInterrupt:
        logging.info("Executor Daemon manuell beendet (KeyboardInterrupt).")
        sys.exit(0)