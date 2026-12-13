#region IMPORTS & CONFIG
import os
import json
import subprocess
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
import streamlit as st
import yfinance as yf
import uuid
import datetime
import backtest_engine as bte
import hashlib
import resono
import shutil
import re
from cryptography.fernet import Fernet
from dotenv import load_dotenv
import secrets
import base64
import time
try:
    import zoneinfo
except ImportError:
    from backports import zoneinfo  # type: ignore
st.set_page_config(layout="wide", page_title="AEGIS MIND — Rule-Based Trading Desk")
_hdr_base = os.path.dirname(os.path.abspath(__file__))
_icon_path = os.path.join(_hdr_base, "assets", "aegis_icon2.png")
if not os.path.exists(_icon_path):
    _icon_path = os.path.join(_hdr_base, "assets", "aegis_icon.png")
if not os.path.exists(_icon_path):
    _icon_path = os.path.join(_hdr_base, "assets", "aegis_mind_logo.png")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(BASE_DIR)
env_path = os.path.abspath(os.path.join(PARENT_DIR, "RSI Bot", ".env"))
load_dotenv(env_path, override=True)

if "username" not in st.session_state:
    st.session_state.username = None
    st.session_state.role = None

if "splash_done" not in st.session_state:
    st.session_state.splash_done = False
if "inbox_prefill_active" not in st.session_state:
    st.session_state["inbox_prefill_active"] = False

if "inbox_prefill_data" not in st.session_state:
    st.session_state["inbox_prefill_data"] = {}

dev_auto_login = os.getenv('DEV_AUTO_LOGIN', 'false').lower()
if dev_auto_login == 'true' and st.session_state.username is None:
    st.session_state['authenticated'] = True
    st.session_state.username = os.getenv('DEV_USER', 'admin')
    st.session_state.role = "admin"
    st.session_state.splash_done = True

show_header = st.session_state.get("username") is not None
if show_header:
    c_hdr_icon, c_hdr_title = st.columns([0.1, 0.9], vertical_alignment="center")
    with c_hdr_icon:
        if os.path.exists(_icon_path):
            st.image(_icon_path, width=120)
    with c_hdr_title:
        st.markdown("<h2 style='margin: 0; padding: 0; line-height: 1.2;'>AEGIS MIND — Rule-Based Trading Desk</h2>", unsafe_allow_html=True)
st.markdown("""
<style>
    .stApp, div[data-testid="stAppViewContainer"] {
        background-color: #000000 !important;
        background-image: none !important;
    }
    div[data-testid="stHeader"] {
        background: transparent !important;
    }
    #MainMenu, footer, .stAppDeployButton {
        visibility: hidden !important;
        display: none !important;
    }
    .block-container {
        padding-top: 7.2rem !important;
        padding-bottom: 0rem !important;
    }
    h1, h2, h3, .stTitle { color: #ECE8E1 !important; font-weight: 600 !important; }
    p, span, label { color: #CBD5E1 !important; }
    div[data-testid="stCaptionContainer"] { color: #94A3B8 !important; }
    div[data-baseweb="input"] > div {
        background-color: #131822 !important;
        border: 1px solid #D97706 !important;
        border-radius: 6px !important;
    }
    div[data-baseweb="input"] input {
        color: #ECE8E1 !important;
    }
    div[data-baseweb="input"]:focus-within > div {
        border: 1px solid #F59E0B !important;
        box-shadow: 0 0 8px rgba(217, 119, 6, 0.4) !important;
    }
    input[type="password"], input[autocomplete="new-password"] {
        autocomplete: new-password !important;
    }
    input::-webkit-contacts-auto-fill-button,
    input::-webkit-credentials-auto-fill-button {
        visibility: hidden !important;
        display: none !important;
        pointer-events: none !important;
    }
    div[data-testid="stSidebar"] input[type="password"]::-ms-reveal,
    div[data-testid="stSidebar"] input[type="password"]::-ms-clear {
        display: none !important;
    }
    div[data-testid="stSidebar"] input {
        autocomplete: off !important;
    }
    /* Mobile Poka-Yoke & Responsive Score-Korridor (Smartphone Viewports) */
    @media (max-width: 768px) {
        /* 1. Touch-Targets für Checkboxen auf 44px vergrößern (Apple HIG / Fat-Finger-Schutz) */
        div[data-testid="stCheckbox"] label {
            min-height: 44px !important;
            min-width: 44px !important;
            display: flex !important;
            align-items: center !important;
            cursor: pointer !important;
        }

        /* 2. Score-Korridor responsiv zweizeilig umbrechen */
        div[data-testid="stMetricValue"], 
        div[data-testid="stMetricValue"] > div {
            white-space: normal !important;
            word-wrap: break-word !important;
            line-height: 1.3 !important;
            font-size: 1.4rem !important; /* Leichte Skalierung für fließenden Umbruch */
            display: inline-block !important;
        }
        
        div[data-testid="stMetricLabel"], 
        div[data-testid="stMetricLabel"] p {
            white-space: normal !important;
            word-wrap: break-word !important;
            height: auto !important;
            margin-bottom: 4px !important;
        }
        /* 3. Reiter (Tabs) flexibel umbrechen, strecken und Abstände minimieren */
        div[data-baseweb="tab-list"] {
            flex-wrap: wrap !important;
            white-space: normal !important;
        }
        button[data-baseweb="tab"] {
            flex: 1 1 auto !important;
            padding-top: 0.3rem !important;
            padding-bottom: 0.3rem !important;
            padding-left: 0.4rem !important;
            padding-right: 0.4rem !important;
        }
    }
</style>
<script>
    const inputs = window.parent.document.querySelectorAll('input');
    inputs.forEach(input => {
        input.setAttribute('autocomplete', 'new-password');
        input.setAttribute('autocorrect', 'off');
        input.setAttribute('spellcheck', 'false');
    });
</script>
""", unsafe_allow_html=True)


BOT_DIR = os.path.join(PARENT_DIR, "RSI Bot")
CONFIG_FILE = os.path.join(BOT_DIR, "ticker_config.json")
MEGA_LISTS_DIR = os.path.join(BOT_DIR, "mega_lists")
JOURNAL_FILE = os.path.join(BOT_DIR, "trade_journal.csv")
_p_inbox = os.path.join(PARENT_DIR, "RSI Bot", "state", "signal_inbox.json")
_b_inbox = os.path.join(BASE_DIR, "state", "signal_inbox.json")
_e_inbox = os.getenv("INVARIX_SIGNAL_INBOX")
_c_inbox = "/app/RSI Bot/state/signal_inbox.json"

if _e_inbox and (os.path.exists(_e_inbox) or os.path.exists(os.path.dirname(_e_inbox))):
    SIGNAL_INBOX_FILE = _e_inbox
elif os.path.exists(_p_inbox) or os.path.exists(os.path.dirname(_p_inbox)):
    SIGNAL_INBOX_FILE = _p_inbox
elif os.path.exists(_b_inbox) or os.path.exists(os.path.dirname(_b_inbox)):
    SIGNAL_INBOX_FILE = _b_inbox
elif os.path.exists(_c_inbox) or os.path.exists(os.path.dirname(_c_inbox)):
    SIGNAL_INBOX_FILE = _c_inbox
else:
    SIGNAL_INBOX_FILE = _p_inbox  # Fallback
#endregion
USERS_DIR = os.path.join(BASE_DIR, "users")
AUTH_FILE = os.path.join(USERS_DIR, "auth_credentials.json")

def hash_password(plain_text: str) -> str:
    salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac('sha256', plain_text.encode('utf-8'), salt.encode('utf-8'), 100000)
    return f"pbkdf2:sha256:100000${salt}${key.hex()}"

def verify_password(plain_text: str, stored_hash: str) -> tuple[bool, bool]:
    if not stored_hash:
        return False, False
    if stored_hash.startswith("pbkdf2:sha256:"):
        try:
            parts = stored_hash.split("$")
            if len(parts) == 3:
                _, salt, expected_hash = parts
                key = hashlib.pbkdf2_hmac('sha256', plain_text.encode('utf-8'), salt.encode('utf-8'), 100000)
                return secrets.compare_digest(key.hex(), expected_hash), False
        except Exception:
            return False, False
    # Abwärtskompatibilität für altes simples SHA-256 (64 Hex-Zeichen)
    legacy_hash = hashlib.sha256(plain_text.encode('utf-8')).hexdigest()
    if secrets.compare_digest(legacy_hash, stored_hash):
        return True, True  # Passwort stimmt, benötigt Re-Hash auf PBKDF2
    return False, False

def get_effective_permissions(username, role):
    if role == "admin" or username == "admin":
        return {"can_swing": True, "can_prop": True, "can_fleet": True}
    
    profile_path = os.path.join(USERS_DIR, username, "user_profile.json")
    perms = {"can_swing": True, "can_prop": False, "can_fleet": False}
    if os.path.exists(profile_path):
        try:
            with open(profile_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                perms_data = data.get("permissions", {})
                if perms_data:
                    perms["can_swing"] = perms_data.get("can_swing", True)
                    perms["can_prop"] = perms_data.get("can_prop", False)
                    perms["can_fleet"] = perms_data.get("can_fleet", False)
        except Exception:
            pass
    return perms

def init_auth_system():
    os.makedirs(USERS_DIR, exist_ok=True)
    admin_dir = os.path.join(USERS_DIR, "admin")
    
    # 1. Credentials anlegen falls nicht existent (Standard: admin / admin)
    if not os.path.exists(AUTH_FILE):
        default_pw_hash = hash_password("admin")
        with open(AUTH_FILE, "w", encoding="utf-8") as f:
            json.dump({"admin": default_pw_hash}, f, indent=4)
            
    # 2. Admin Silo anlegen und alte Daten migrieren falls vorhanden
    if not os.path.exists(admin_dir):
        os.makedirs(admin_dir, exist_ok=True)
        old_config = os.path.join(BOT_DIR, "ticker_config.json")
        if os.path.exists(old_config):
            shutil.move(old_config, os.path.join(admin_dir, "ticker_config.json"))
        old_journal = os.path.join(BOT_DIR, "trade_journal.csv")
        if os.path.exists(old_journal):
            shutil.move(old_journal, os.path.join(admin_dir, "trade_journal.csv"))
        with open(os.path.join(admin_dir, "user_profile.json"), "w", encoding="utf-8") as f:
            json.dump({"role": "admin", "telegram_chat_id": ""}, f, indent=4)

init_auth_system()

def purge_session_state():
    splash_val = st.session_state.get("splash_done", True)
    st.session_state.clear()
    st.session_state["splash_done"] = splash_val
    st.session_state["username"] = None
    st.session_state["role"] = None

if not st.session_state.splash_done and st.session_state.username is None:
    st.markdown("""
    <style>
        /* Versteckt den Streamlit-Header restlos */
        .stApp header { display: none !important; }
        
        .block-container {
            padding: 0 !important;
            margin: 0 !important;
            max-width: 100vw !important;
            height: 100vh !important;
            animation: splashFadeIn 1.2s ease-out forwards;
        }
        @keyframes splashFadeIn {
            0% { opacity: 0; transform: translateY(15px); }
            100% { opacity: 1; transform: translateY(0); }
        }
        
        /* Absolute CSS-Brechstange: Zwingt das Logo exakt in die Bildschirmmitte */
        div[data-testid="stImage"] {
            position: fixed !important;
            top: 50% !important;
            left: 50% !important;
            transform: translate(-50%, -50%) !important;
            z-index: 1 !important;
            display: flex !important;
            justify-content: center !important;
            align-items: center !important;
            width: 100vw !important;
            height: 100vh !important;
            pointer-events: none !important; /* Lässt Klicks zum Button durch */
        }
        div[data-testid="stImage"] img {
            max-height: 95vh !important;
            max-width: 95vw !important;
            width: auto !important;
            height: auto !important;
            object-fit: contain !important;
            margin: auto !important;
        }
        
        /* Unsichtbarer Vollbild-Button als Klick-Fläche */
        div[data-testid="stButton"] {
            position: fixed !important;
            top: 0 !important;
            left: 0 !important;
            width: 100vw !important;
            height: 100vh !important;
            z-index: 9999 !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        div[data-testid="stButton"] button {
            width: 100% !important;
            height: 100% !important;
            opacity: 0 !important;
            cursor: pointer !important;
            background: transparent !important;
            border: none !important;
        }
    </style>
    """, unsafe_allow_html=True)
    
    logo_path_splash = os.path.join(BASE_DIR, "assets", "invarix_logo2.png")
    if not os.path.exists(logo_path_splash):
        logo_path_splash = os.path.join(BASE_DIR, "assets", "invarix_logo.png")
    if not os.path.exists(logo_path_splash):
        logo_path_splash = os.path.join(BASE_DIR, "assets", "invarix_logo.jpg")
    
    if os.path.exists(logo_path_splash):
        st.image(logo_path_splash)
        
    if st.button("ENTER", key="invisible_btn"):
        st.session_state.splash_done = True
        st.rerun()
        
    st.stop()

if st.session_state.username is None:
    st.markdown("""
    <style>
        /* Bildgröße rechts skalieren (auf ca. 60% der Höhe für dezenteren Look) */
        div[data-testid="stImage"] img {
            max-height: 45vh !important;
            width: auto !important;
            object-fit: contain !important;
            margin: 0 auto;
        }
        }
        /* Titel an das Formular rücken (kompakteres Layout) */
        .block-container {
            padding-top: 1rem !important; 
        }
        
        /* Mobile Hierarchie für den Split-Login */
        @media (max-width: 768px) {
            div[data-testid="stHorizontalBlock"] {
                flex-direction: column-reverse !important;
            }
            div[data-testid="stHorizontalBlock"] div[data-testid="stHorizontalBlock"] {
                flex-direction: column !important;
            }
            div[data-testid="stImage"] img {
                max-height: 40vh !important; /* Lässt auf Mobile Platz für die Login-Maske */
            }
        }
    </style>
    """, unsafe_allow_html=True)
    c_login, c_hero = st.columns([0.44, 0.56], gap="large", vertical_alignment="center")
    with c_login:
        REG_CODE = os.getenv("REGISTRATION_CODE", "TRADING_ALPHA_2026")
        MASTER_RESET_KEY = os.getenv("MASTER_RESET_KEY", "").strip()
        
        st.markdown("""
        <style>
            div[data-testid="stForm"] {
                background-color: #111827ee !important;
                border: 1px solid rgba(217, 119, 6, 0.45) !important;
                border-radius: 12px !important;
                backdrop-filter: blur(10px) !important;
                -webkit-backdrop-filter: blur(10px) !important;
                box-shadow: 0 8px 32px 0 rgba(0, 0, 0, 0.6) !important;
            }
        </style>
        """, unsafe_allow_html=True)
        
        tab_login, tab_register, tab_forgot, tab_pwd = st.tabs(["🔐 Login", "📝 Register", "❓ Passwort", "👁️ Ansicht"])
        
        with tab_pwd:
            st.caption("Eingabe-Einstellungen")
            show_pwd = st.checkbox("Passwörter im Klartext anzeigen")
            
        pwd_type = "default" if show_pwd else "password"
        
        with tab_login:
            with st.form("login_form", border=True):
                in_user_raw = st.text_input("Benutzername")
                in_pw = st.text_input("Passwort", type=pwd_type)
                if st.form_submit_button("Login", use_container_width=True):
                    in_user = str(in_user_raw).strip().lower()
                    if not re.match(r"^[a-z0-9_]{3,20}$", in_user):
                        time.sleep(1.0)
                        st.error("Falscher Benutzername oder Passwort.")
                        st.stop()
                        
                    with open(AUTH_FILE, "r", encoding="utf-8") as f:
                        creds = json.load(f)
                        
                    stored_hash = creds.get(in_user, "")
                    is_correct, needs_rehash = verify_password(in_pw, stored_hash)
                    
                    if is_correct:
                        if needs_rehash:
                            creds[in_user] = hash_password(in_pw)
                            with open(AUTH_FILE, "w", encoding="utf-8") as f:
                                json.dump(creds, f, indent=4)
                                
                        profile_path = os.path.join(USERS_DIR, in_user, "user_profile.json")
                        role = "user"
                        is_active = True
                        
                        if os.path.exists(profile_path):
                            with open(profile_path, "r", encoding="utf-8") as pf:
                                p_data = json.load(pf)
                                role = p_data.get("role", "user")
                                is_active = p_data.get("is_active", True)
                                
                        if not is_active:
                            st.error("⛔ Dein Zugang wurde temporär deaktiviert. Bitte wende dich an den Admin.")
                            st.stop()
                            
                        purge_session_state()
                        st.session_state.username = in_user
                        st.session_state.role = role
                        st.session_state["_config_owner"] = in_user
                        st.rerun()
                    else:
                        time.sleep(1.0)
                        st.error("Falscher Benutzername oder Passwort.")
                        
        with tab_register:
            st.markdown("### 📝 Neuen Zugang anlegen")
            with st.form("register_form", border=True):
                new_user = st.text_input("Benutzername", help="3–20 Zeichen, nur Kleinbuchstaben, Zahlen und Unterstrich")
                new_code = st.text_input("Einladungscode", type=pwd_type)
                new_pw1 = st.text_input("Neues Passwort", type=pwd_type)
                new_pw2 = st.text_input("Passwort wiederholen", type=pwd_type)
                
                if st.form_submit_button("Registrieren", use_container_width=True):
                    new_user_clean = new_user.strip().lower()
                    
                    with open(AUTH_FILE, "r", encoding="utf-8") as f:
                        creds = json.load(f)
                        
                    if not re.match(r"^[a-z0-9_]{3,20}$", new_user_clean):
                        st.error("⚠️ Ungültiger Benutzername! Bitte 3-20 Zeichen (nur a-z, 0-9, _).")
                    elif new_code != REG_CODE:
                        st.error("⚠️ Falscher Einladungscode!")
                    elif len(new_pw1) < 6:
                        st.error("⚠️ Das Passwort muss mindestens 6 Zeichen lang sein.")
                    elif new_pw1 != new_pw2:
                        st.error("⚠️ Die Passwörter stimmen nicht überein.")
                    elif new_user_clean in creds or os.path.exists(os.path.join(USERS_DIR, new_user_clean)):
                        st.error("⚠️ Dieser Benutzername existiert bereits.")
                    else:
                        creds[new_user_clean] = hash_password(new_pw1)
                        with open(AUTH_FILE, "w", encoding="utf-8") as f:
                            json.dump(creds, f, indent=4)
                            
                        user_dir = os.path.join(USERS_DIR, new_user_clean)
                        os.makedirs(user_dir, exist_ok=True)
                        
                        with open(os.path.join(user_dir, "user_profile.json"), "w", encoding="utf-8") as f:
                            json.dump({"role": "user", "telegram_chat_id": "", "tos_accepted_at": None, "permissions": {"can_swing": True, "can_prop": False, "can_fleet": False}}, f, indent=4)
                            
                        default_config = {
                            "global_settings": {"rsi_defensiv": 35.0, "rsi_aggressiv": 30.0, "rsi_sell_defensiv": 70.0, "rsi_sell_aggressiv": 80.0, "ema_trend_default": 200.0, "custom_sectors": [], "risk_mode": "Festes Euro-Risiko (€)", "account_size": 10000.0, "risk_eur": 100.0, "risk_pct": 1.0, "fixed_investment": 1000.0, "currency_view": "Duale Ansicht (Original & EUR)", "dynamic_risk_scaling": False, "fee_mode": "Keine Gebühren / Raw", "tax_jurisdiction": "DE"},
                            "pro_mode_settings": {"ema200_killer": "Aktiv", "rsi_aktiv": "Aktiv", "bollinger_aktiv": "Aktiv", "macd_aktiv": "Aktiv", "volumen_aktiv": "Aktiv", "keltner_aktiv": "Aktiv", "plateau_aktiv": "Inaktiv"},
                            "esg_blacklist": {"aktiv": False, "tickers": ["NESN.SW", "GLEN.L", "RHM.DE"]}, 
                            "tab2_settings": {"tf": "1d", "rsi_buy": 30.0, "rsi_sell": 70.0},
                            "tab3_settings": {"tf_futures": "1h", "tf_forex": "4h", "rsi_short_entry": 70.0, "rsi_long_entry": 30.0},
                            "tickers": [], 
                            "screener_tickers": [], 
                            "futures_tickers": [{"symbol": "NQ=F", "name": "Nasdaq 100"}],
                            "lab_accounts": {
                                "default": {
                                    "id": "default", "name": "Privatkonto (10k)", "account_size": 10000.0, "risk_pct": 1.0, 
                                    "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Bitpanda Fusion (0.10% / 0.05%)", 
                                    "min_score": 70, "years": 5, "tickers": [], "last_backtest": None, "tax_category": "private", "exit_profile": "private_alpha",
                                    "broker_account_id": "", "execution_mode": "CO_PILOT"
                                },
                                "apex": {
                                    "id": "apex", "name": "Apex 50k Demo", "account_size": 50000.0, "risk_pct": 1.0, 
                                    "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Apex / CME Futures (Insti-Rate)", 
                                    "min_score": 60, "years": 2, "tickers": ["NQ=F"], "last_backtest": None, "tax_category": "prop_firm", "exit_profile": "apex_lock",
                                    "broker_account_id": "", "execution_mode": "CO_PILOT"
                                },
                                "ftmo": {
                                    "id": "ftmo", "name": "FTMO 50k Demo", "account_size": 50000.0, "risk_pct": 1.0, 
                                    "compounding": "inactive", "trailing_stop": "active", "broker_profile": "FTMO / Forex (Raw Spread)", 
                                    "min_score": 60, "years": 2, "tickers": ["USDJPY=X", "GBPUSD=X"], "last_backtest": None, "tax_category": "prop_firm", "exit_profile": "ftmo_swing",
                                    "broker_account_id": "", "execution_mode": "CO_PILOT"
                                }
                            },
                            "scan_universes": {}
                        }
                        with open(os.path.join(user_dir, "ticker_config.json"), "w", encoding="utf-8") as f:
                            json.dump(default_config, f, indent=4)
                            
                        cols = ['id', 'account_name', 'entry_date', 'exit_date', 'symbol', 'name', 'direction', 'signal_price', 'entry_price', 'currency', 'fx_rate', 'position_size', 'contract_type', 'point_value', 'base_currency', 'invest_eur', 'sl_price', 'current_sl', 'tp_price', 'planned_risk_eur', 'current_risk_eur', 'est_fees_eur', 'master_score', 'setup_type', 'mc_robustness', 'atr_days', 'exit_mode', 'status', 'exit_price', 'pnl_eur', 'pnl_pct', 'r_multiple', 'exit_reason', 'notes', 'strategy_version', 'execution_type']
                        pd.DataFrame(columns=cols).to_csv(os.path.join(user_dir, "trade_journal.csv"), index=False)
                        
                        with open(os.path.join(user_dir, "alert_state.json"), "w", encoding="utf-8") as f:
                            json.dump({}, f)
                            
                        purge_session_state()
                        st.session_state.username = new_user_clean
                        st.session_state.role = "user"
                        st.session_state["_config_owner"] = new_user_clean
                        st.rerun()

        with tab_forgot:
            st.markdown("### ❓ Passwort zurücksetzen")
            st.caption("Nutze deinen hinterlegten Telegram-Kanal oder den Admin-Master-Sicherheitscode.")
            
            with st.form("forgot_pw_form", border=True):
                f_user = st.text_input("Benutzername").strip().lower()
                f_code = st.text_input("Sicherheitscode (6-stelliger Telegram-PIN ODER Admin-Master-Key)", type=pwd_type)
                f_new_pw1 = st.text_input("Neues Passwort", type=pwd_type)
                f_new_pw2 = st.text_input("Neues Passwort wiederholen", type=pwd_type)
                
                c_f1, c_f2 = st.columns(2)
                with c_f1:
                    request_tg = st.form_submit_button("📲 Telegram-PIN anfordern", use_container_width=True)
                with c_f2:
                    submit_reset = st.form_submit_button("🔑 Passwort neu setzen", use_container_width=True)
                    
            if request_tg:
                if not f_user or not re.match(r"^[a-z0-9_]{3,20}$", f_user):
                    st.error("Bitte gib einen gültigen Benutzernamen ein.")
                else:
                    pf_path = os.path.join(USERS_DIR, f_user, "user_profile.json")
                    if not os.path.exists(pf_path):
                        st.error("Benutzer nicht gefunden.")
                    else:
                        with open(pf_path, "r", encoding="utf-8") as pf:
                            p_data = json.load(pf)
                            chat_id = p_data.get("telegram_chat_id", "").strip()
                            
                        tg_token = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or os.getenv("BOT_TOKEN")
                        
                        if not chat_id or not tg_token:
                            st.warning("⚠️ Keine Telegram Chat-ID für diesen Account hinterlegt. Bitte den Admin-Master-Key nutzen.")
                        else:
                            pin = f"{secrets.randbelow(900000) + 100000}"
                            expires_at = (datetime.datetime.now() + datetime.timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
                            p_data["reset_otp"] = hashlib.sha256(pin.encode()).hexdigest()
                            p_data["reset_otp_expires"] = expires_at
                            with open(pf_path, "w", encoding="utf-8") as pf:
                                json.dump(p_data, pf, indent=4)
                                
                            try:
                                url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
                                resp = requests.post(url, json={"chat_id": chat_id, "text": f"🔐 Dein 6-stelliger Trading Dashboard Reset-Code: *{pin}*\n\n(Gültig für 10 Minuten)", "parse_mode": "Markdown"}, timeout=5)
                                if resp.status_code == 200:
                                    st.success(f"✅ Reset-PIN per Telegram an Chat-ID {chat_id} gesendet (10 Min. gültig)!")
                                else:
                                    st.error("Fehler beim Senden via Telegram.")
                            except Exception as ex:
                                st.error(f"Telegram-Fehler: {ex}")
                                
            if submit_reset:
                with open(AUTH_FILE, "r", encoding="utf-8") as f:
                    creds = json.load(f)
                    
                code_valid = False
                pf_path = os.path.join(USERS_DIR, f_user, "user_profile.json")
                p_data = {}
                
                # 1. Master-Reset-Key Prüfung (nur wenn in .env definiert und nicht leer)
                if MASTER_RESET_KEY and secrets.compare_digest(f_code, MASTER_RESET_KEY):
                    code_valid = True
                    if os.path.exists(pf_path):
                        with open(pf_path, "r", encoding="utf-8") as pf:
                            p_data = json.load(pf)
                # 2. Telegram-OTP Prüfung
                elif os.path.exists(pf_path):
                    with open(pf_path, "r", encoding="utf-8") as pf:
                        p_data = json.load(pf)
                    stored_otp_hash = p_data.get("reset_otp", "")
                    expires_str = p_data.get("reset_otp_expires", "")
                    input_otp_hash = hashlib.sha256(f_code.encode()).hexdigest()
                    
                    if stored_otp_hash and expires_str and secrets.compare_digest(input_otp_hash, stored_otp_hash):
                        try:
                            exp_dt = datetime.datetime.strptime(expires_str, "%Y-%m-%d %H:%M:%S")
                            if datetime.datetime.now() < exp_dt:
                                code_valid = True
                            else:
                                st.error("⚠️ Dieser PIN ist bereits abgelaufen (Gültigkeit: 10 Minuten). Bitte fordere einen neuen an.")
                        except Exception:
                            code_valid = False
                
                if f_user not in creds:
                    time.sleep(1.0)
                    st.error("Benutzer nicht gefunden.")
                elif not code_valid:
                    time.sleep(1.0)
                    st.error("⚠️ Ungültiger Sicherheitscode oder abgelaufener PIN.")
                elif len(f_new_pw1) < 6:
                    st.error("⚠️ Das neue Passwort muss mindestens 6 Zeichen lang sein.")
                elif f_new_pw1 != f_new_pw2:
                    st.error("⚠️ Die Passwörter stimmen nicht überein.")
                else:
                    creds[f_user] = hash_password(f_new_pw1)
                    with open(AUTH_FILE, "w", encoding="utf-8") as f:
                        json.dump(creds, f, indent=4)
                        
                    # OTP restlos tilgen
                    if os.path.exists(pf_path):
                        p_data.pop("reset_otp", None)
                        p_data.pop("reset_otp_expires", None)
                        with open(pf_path, "w", encoding="utf-8") as pf:
                            json.dump(p_data, pf, indent=4)
                            
                    st.success("✅ Passwort erfolgreich neu gesetzt! Du kannst dich jetzt im Login-Bereich anmelden.")
    with c_hero:
        logo_path = os.path.join(BASE_DIR, "assets", "aegis_mind_logo2.png")
        if not os.path.exists(logo_path):
            logo_path = os.path.join(BASE_DIR, "assets", "aegis_icon2.png")
        if not os.path.exists(logo_path):
            logo_path = os.path.join(BASE_DIR, "assets", "aegis_mind_logo.png")
            
        if os.path.exists(logo_path):
            _, c_img_center, _ = st.columns([0.14, 0.72, 0.14])
            with c_img_center:
                st.image(logo_path, use_container_width=True)
    st.stop()

# Helfer für dynamische Pfade auf Basis des aktuellen Nutzers
def get_user_file(filename):
    clean_user = re.sub(r'[^a-z0-9_]', '', str(st.session_state.username).strip().lower())
    target_path = os.path.abspath(os.path.join(USERS_DIR, clean_user, os.path.basename(filename)))
    users_root = os.path.abspath(USERS_DIR)
    if not target_path.startswith(users_root):
        raise PermissionError("Path traversal attempt detected!")
    return target_path

# 🔐 DATA AT-REST: VERSCHLÜSSELUNG FÜR API-KEYS
ENC_KEY = os.getenv("ENCRYPTION_KEY")

if not ENC_KEY:
    fallback_key = Fernet.generate_key()
    st.error(f"🚨 **Sicherheitswarnung:** Kein `ENCRYPTION_KEY` in der `.env` Datei gefunden!\n\nBitte erstelle/öffne die `.env` Datei im Projektverzeichnis und trage folgenden Schlüssel ein (Kopieren & Speichern):\n\n`ENCRYPTION_KEY={fallback_key.decode()}`\n\nStarte die App danach neu.")
    st.stop()

fernet = Fernet(ENC_KEY.encode() if isinstance(ENC_KEY, str) else ENC_KEY)

def encrypt_secret(plain_text: str) -> str:
    if not plain_text: return ""
    try:
        # Prüfen, ob der String bereits das typische Fernet-Format hat
        if plain_text.startswith("gAAAAA"): return plain_text 
        return fernet.encrypt(plain_text.encode()).decode()
    except Exception:
        return plain_text

def decrypt_secret(cipher_text: str) -> str:
    if not cipher_text: return ""
    try:
        return fernet.decrypt(cipher_text.encode()).decode()
    except Exception:
        return cipher_text

# 🛡️ RECHTLICHE FIREWALL: TOS CHECK (OPT-IN)
user_profile_path = get_user_file("user_profile.json")
user_profile_data = {}
if os.path.exists(user_profile_path):
    with open(user_profile_path, "r", encoding="utf-8") as f:
        user_profile_data = json.load(f)

dev_auto_login = os.getenv('DEV_AUTO_LOGIN', 'false').lower()
if not user_profile_data.get("tos_accepted_at") and dev_auto_login != 'true':
    st.markdown("---")
    st.markdown("## ⚖️ Nutzungsbedingungen & Haftungsausschluss")
    st.warning("⚠️ **Wichtiger rechtlicher Hinweis**\n\nDas RSI Trading Management-System AEGIS MIND dient **ausschließlich der Marktbeobachtung und dem persönlichen Risikomanagement**. Es stellt **keine Anlageberatung oder Handelsempfehlung** dar.\n\nDer Betreiber übernimmt **keinerlei Haftung** für finanzielle Verluste, Verzögerungen, API-Ausfälle oder Softwarefehler. Jeder Trade wird vom Nutzer vollständig **eigenverantwortlich** platziert.")
    tos1 = st.checkbox("Ich habe die Bedingungen gelesen und verstanden.")
    tos2 = st.checkbox("Ich handle auf mein eigenes, vollständiges Risiko.")
    tos3 = st.checkbox("Ich erkenne den vollständigen Haftungsausschluss an.")
    
    st.write("")
    if st.button("Akzeptieren & Dashboard freischalten", disabled=not (tos1 and tos2 and tos3), type="primary"):
        user_profile_data["tos_accepted_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(user_profile_path, "w", encoding="utf-8") as f:
            json.dump(user_profile_data, f, indent=4)
        st.rerun()
    st.stop()
st.info("👈 **Tipp:** Klappe die linke Seitenleiste auf (Pfeil-Symbol oben links), um zum **Risikomanagement & Broker-Order-Desk** zu gelangen.")

#region DATA MANAGEMENT
import tempfile
import time
from contextlib import contextmanager

try:
    import fcntl
except ImportError:
    fcntl = None

@contextmanager
def file_lock(filepath, timeout=5.0):
    lock_path = filepath + '.lock'
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    try:
        if fcntl:
            start_time = time.time()
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.time() - start_time >= timeout:
                        raise TimeoutError(f"Konnte Lock für {filepath} nicht innerhalb von {timeout}s erhalten.")
                    time.sleep(0.05)
        yield
    finally:
        if fcntl:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception:
                pass
        os.close(fd)

def load_active_signal_inbox(max_age_seconds: int = 14400) -> list:
    if not os.path.exists(SIGNAL_INBOX_FILE):
        return []
    try:
        with open(SIGNAL_INBOX_FILE, "r", encoding="utf-8") as f:
            inbox = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    if not isinstance(inbox, list):
        return []
        
    now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
    
    # TEIL 6: 48h-Pruning für alert_state.json
    state_file = get_user_file("alert_state.json")
    alert_state = {}
    try:
        if os.path.exists(state_file):
            with open(state_file, "r", encoding="utf-8") as f:
                alert_state = json.load(f)
    except Exception:
        pass
        
    dismissed_signals = alert_state.get("dismissed_signals", [])
    state_modified = False
    valid_48h_ids = set()
    
    for entry in inbox:
        try:
            ts_val = entry.get("timestamp", "")
            if isinstance(ts_val, (int, float)):
                entry_ts = float(ts_val)
            else:
                ts_str = str(ts_val).replace("Z", "+00:00")
                dt = datetime.datetime.fromisoformat(ts_str)
                entry_ts = dt.timestamp()
            age = now_ts - entry_ts
            if age <= 172800: # 48 Stunden (172.800 Sek)
                valid_48h_ids.add(entry.get("id", ""))
        except (ValueError, TypeError, AttributeError):
            pass
            
    new_dismissed = [sid for sid in dismissed_signals if sid in valid_48h_ids]
    if len(new_dismissed) != len(dismissed_signals):
        alert_state["dismissed_signals"] = new_dismissed
        state_modified = True
        
    if state_modified:
        try:
            with open(state_file, "w", encoding="utf-8") as f:
                json.dump(alert_state, f, indent=4)
        except Exception:
            pass
            
    valid_inbox = []
    current_unix_time = time.time()
    
    for entry in inbox:
        sig_id = entry.get("id", "")
        if sig_id in alert_state.get("dismissed_signals", []):
            continue
            
        if "expires_at" in entry:
            try:
                if current_unix_time > float(entry["expires_at"]):
                    continue
            except (ValueError, TypeError):
                pass
                
        try:
            ts_val = entry.get("timestamp", "")
            if isinstance(ts_val, (int, float)):
                entry_ts = float(ts_val)
            else:
                ts_str = str(ts_val).replace("Z", "+00:00")
                dt = datetime.datetime.fromisoformat(ts_str)
                entry_ts = dt.timestamp()
                
            age = now_ts - entry_ts
            if "expires_at" in entry or age <= max_age_seconds:
                valid_inbox.append(entry)
        except (ValueError, TypeError, AttributeError):
            pass
            
    return valid_inbox

def load_trade_journal():
    cols = ['id', 'account_name', 'entry_date', 'exit_date', 'symbol', 'name', 'direction', 'signal_price', 'entry_price', 'currency', 'fx_rate', 'position_size', 'contract_type', 'point_value', 'base_currency', 'invest_eur', 'sl_price', 'current_sl', 'tp_price', 'planned_risk_eur', 'current_risk_eur', 'est_fees_eur', 'master_score', 'setup_type', 'mc_robustness', 'atr_days', 'exit_mode', 'status', 'exit_price', 'pnl_eur', 'pnl_pct', 'r_multiple', 'exit_reason', 'notes', 'strategy_version', 'execution_type']
    user_journal = get_user_file("trade_journal.csv")
    if os.path.exists(user_journal):
        try:
            df = pd.read_csv(user_journal)
            for c in cols:
                if c not in df.columns:
                    if c == 'point_value': df[c] = 1.0
                    elif c == 'base_currency': df[c] = 'EUR'
                    elif c == 'contract_type': df[c] = ''
                    elif c == 'current_sl': df[c] = df['sl_price'] if 'sl_price' in df.columns else None
                    elif c == 'current_risk_eur': df[c] = df['planned_risk_eur'] if 'planned_risk_eur' in df.columns else None
                    elif c == 'strategy_version': df[c] = 'v1.0.0'
                    elif c == 'execution_type': df[c] = 'COPILOT_MANUAL'
                    elif c == 'signal_price': df[c] = df['entry_price'] if 'entry_price' in df.columns else None
                    else: df[c] = None
                else:
                    if c == 'strategy_version': df[c] = df[c].fillna('v1.0.0')
                    elif c == 'execution_type': df[c] = df[c].fillna('COPILOT_MANUAL')
                    elif c == 'signal_price' and 'entry_price' in df.columns: df[c] = df[c].fillna(df['entry_price'])
                    elif c == 'current_sl' and 'sl_price' in df.columns: df[c] = df[c].fillna(df['sl_price'])
                    elif c == 'current_risk_eur' and 'planned_risk_eur' in df.columns: df[c] = df[c].fillna(df['planned_risk_eur'])
            return df[cols]
        except Exception:
            return pd.DataFrame(columns=cols)
    return pd.DataFrame(columns=cols)

def save_trade_journal(df, filepath=None):
    cols = ['id', 'account_name', 'entry_date', 'exit_date', 'symbol', 'name', 'direction', 'signal_price', 'entry_price', 'currency', 'fx_rate', 'position_size', 'contract_type', 'point_value', 'base_currency', 'invest_eur', 'sl_price', 'current_sl', 'tp_price', 'planned_risk_eur', 'current_risk_eur', 'est_fees_eur', 'master_score', 'setup_type', 'mc_robustness', 'atr_days', 'exit_mode', 'status', 'exit_price', 'pnl_eur', 'pnl_pct', 'r_multiple', 'exit_reason', 'notes', 'strategy_version', 'execution_type']
    for c in cols:
        if c not in df.columns:
            if c == 'current_sl' and 'sl_price' in df.columns: df[c] = df['sl_price']
            elif c == 'current_risk_eur' and 'planned_risk_eur' in df.columns: df[c] = df['planned_risk_eur']
            elif c == 'strategy_version': df[c] = 'v1.0.0'
            elif c == 'execution_type': df[c] = 'COPILOT_MANUAL'
            else: df[c] = None
            
    target_path = filepath if filepath else get_user_file("trade_journal.csv")
    target_dir = os.path.dirname(target_path)
    
    if not target_dir:
        user_dir = os.path.join(USERS_DIR, st.session_state.username)
        os.makedirs(user_dir, exist_ok=True)
        target_dir = user_dir
    else:
        os.makedirs(target_dir, exist_ok=True)
        
    with file_lock(target_path):
        fd, tmp_path = tempfile.mkstemp(prefix=".tmp_journal_", dir=target_dir, suffix=".csv")
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
                df[cols].to_csv(f, index=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, target_path)
        except Exception as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except:
                    pass
            raise e
def push_to_github():
    try:
        subprocess.run(["git", "add", "."], cwd=BOT_DIR, check=True, capture_output=True, text=True)
        commit_res = subprocess.run(["git", "commit", "-m", "Dashboard Update"], cwd=BOT_DIR, capture_output=True, text=True)
        if "nothing to commit" in commit_res.stdout or "nothing to commit" in commit_res.stderr: return True, "ℹ️ Keine Änderungen."
        subprocess.run(["git", "push"], cwd=BOT_DIR, check=True, capture_output=True, text=True)
        return True, "✅ Erfolgreich auf GitHub aktualisiert!"
    except Exception as e: return False, f"❌ Fehler: {str(e)}"

def load_config():
    config = {
        "global_settings": {"rsi_defensiv": 35.0, "rsi_aggressiv": 30.0, "rsi_sell_defensiv": 70.0, "rsi_sell_aggressiv": 80.0, "ema_trend_default": 200.0, "custom_sectors": [], "risk_mode": "Festes Euro-Risiko (€)", "account_size": 10000.0, "risk_eur": 100.0, "risk_pct": 1.0, "fixed_investment": 1000.0, "currency_view": "Duale Ansicht (Original & EUR)", "dynamic_risk_scaling": False, "fee_mode": "Keine Gebühren / Raw", "tax_jurisdiction": "DE"},
        "pro_mode_settings": {"ema200_killer": "Aktiv", "rsi_aktiv": "Aktiv", "bollinger_aktiv": "Aktiv", "macd_aktiv": "Aktiv", "volumen_aktiv": "Aktiv", "keltner_aktiv": "Aktiv", "plateau_aktiv": "Inaktiv"},
        "esg_blacklist": {"aktiv": False, "tickers": ["NESN.SW", "GLEN.L", "RHM.DE"]}, 
        "tab2_settings": {"tf": "1d", "rsi_buy": 30.0, "rsi_sell": 70.0},
        "tab3_settings": {"tf": "1h", "rsi_short_entry": 70.0, "rsi_take_profit": 30.0},
        "tickers": [], 
        "screener_tickers": [], 
        "prop_watchlist": [],
        "futures_tickers": [{"symbol": "NQ=F", "name": "Nasdaq 100"}],
        "lab_accounts": {
            "default": {
                "id": "default", "name": "Privatkonto (10k)", "account_size": 10000.0, "risk_pct": 1.0, 
                "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Bitpanda Fusion (0.10% / 0.05%)", 
                "min_score": 70, "years": 5, "tickers": [], "last_backtest": None, "tax_category": "private", "exit_profile": "private_alpha",
                "broker_account_id": "", "execution_mode": "CO_PILOT"
            },
            "apex": {
                "id": "apex", "name": "Apex 50k Demo", "account_size": 50000.0, "risk_pct": 1.0, 
                "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Apex / CME Futures (Insti-Rate)", 
                "min_score": 60, "years": 2, "tickers": ["NQ=F"], "last_backtest": None, "tax_category": "prop_firm", "exit_profile": "apex_lock",
                "broker_account_id": "", "execution_mode": "LIVE_AUTO"
            },
            "ftmo": {
                "id": "ftmo", "name": "FTMO 50k Demo", "account_size": 50000.0, "risk_pct": 1.0, 
                "compounding": "inactive", "trailing_stop": "active", "broker_profile": "FTMO / Forex (Raw Spread)", 
                "min_score": 60, "years": 2, "tickers": ["USDJPY=X", "GBPUSD=X"], "last_backtest": None, "tax_category": "prop_firm", "exit_profile": "ftmo_swing",
                "broker_account_id": "", "execution_mode": "CO_PILOT"
            }
        },
        "scan_universes": {}
    }
    
    user_config = get_user_file("ticker_config.json")
    if os.path.exists(user_config):
        try:
            with open(user_config, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    for k in config.keys():
                        if k in loaded and isinstance(loaded[k], dict):
                            config[k].update(loaded[k])
                        elif k in loaded:
                            config[k] = loaded[k]
        except Exception: pass

    os.makedirs(MEGA_LISTS_DIR, exist_ok=True)
    tag_universes = {}
    
    # 1. Alle JSON-Dateien im Ordner durchsuchen
    for filename in os.listdir(MEGA_LISTS_DIR):
        if filename.endswith(".json"):
            try:
                with open(os.path.join(MEGA_LISTS_DIR, filename), "r", encoding="utf-8") as f:
                    file_data = json.load(f)
                    # Abwärtskompatibilität: Dateiname als Standard-Tag
                    default_tag = filename.replace(".json", "").replace("_", " ").title()
                    
                    for ticker in file_data:
                        # Tags sammeln, falls nicht vorhanden: Standard-Tag nutzen
                        tags = ticker.get("tags", [default_tag])
                        if not tags: tags = [default_tag]
                        
                        for tag in tags:
                            if tag not in tag_universes:
                                tag_universes[tag] = {}
                            # Deduplizierung über Dictionary-Key (Symbol)
                            tag_universes[tag][ticker["symbol"]] = {
                                "symbol": ticker["symbol"], 
                                "name": ticker.get("name", ticker["symbol"])
                            }
            except Exception: 
                pass 

    # 2. Gesammelte Tag-Universen in die globale Config übernehmen
    config["scan_universes"] = {}
    for tag, tickers_dict in tag_universes.items():
        config["scan_universes"][tag] = {
            "is_premium": False,
            "tickers": list(tickers_dict.values())
        }
    dirty_cfg = False
    _eod_cfg_kws = ("eod_futures", "eod futures", "mffu", "tradeify")
    for acc_id, acc_data in config.get("lab_accounts", {}).items():
        if not isinstance(acc_data, dict):
            continue
        _ep_cfg = str(acc_data.get("exit_profile", "")).strip().lower()
        _tax_cfg = str(acc_data.get("tax_category", "")).strip().lower()
        _probe_cfg = f"{acc_data.get('name', '')} {acc_data.get('account_type', '')}".lower()
        is_eod_cfg = (_ep_cfg == "eod_futures") or (
            _tax_cfg == "prop_firm" and any(kw in _probe_cfg for kw in _eod_cfg_kws)
        )
        if is_eod_cfg:
            if str(acc_data.get("execution_mode", "")).strip() == "LIVE_AUTO":
                acc_data["execution_mode"] = "SEMI_AUTO"
                dirty_cfg = True
            _dl_raw = acc_data.get("daily_loss")
            try:
                _dl_val = float(_dl_raw) if _dl_raw is not None else None
            except (TypeError, ValueError):
                _dl_val = None
            if _dl_val is None or _dl_val > 0.0:
                acc_data["daily_loss"] = 0.0
                dirty_cfg = True
    for list_key in ["futures_tickers", "prop_watchlist"]:
        if list_key in config and isinstance(config[list_key], list):
            for item in config[list_key]:
                if isinstance(item, dict):
                    sym_check = str(item.get("symbol", "")).upper().strip()
                    if sym_check.endswith("=X") or "DX-Y" in sym_check:
                        if item.get("asset_class") != "Forex" or item.get("contract") != "Lot":
                            item["asset_class"] = "Forex"
                            item["contract"] = "Lot"
                            dirty_cfg = True
    if dirty_cfg:
        try:
            with open(user_config, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4)
        except Exception:
            pass
    return config

def save_config(config):
    if not st.session_state.get("username"): return
    if st.session_state.get("_config_owner") and st.session_state.get("_config_owner") != st.session_state.get("username"): return
    user_dir = os.path.join(USERS_DIR, st.session_state.username)
    os.makedirs(user_dir, exist_ok=True)
    with open(get_user_file("ticker_config.json"), "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4)

if "config" not in st.session_state or st.session_state.get("_config_owner") != st.session_state.get("username"):
    for transient_key in ["active_lab_account", "_last_synced_lab_account", "_pending_sidebar_account", "sidebar_lab_account_selector", "active_order_ticker", "active_futures_order", "inbox_order_payload", "_last_inbox_sig_id", "inbox_prefill_active", "inbox_prefill_data", "scanner_results", "watchlist_results", "futures_scan_results", "prop_watchlist_results", "scanner_favorite_tickers", "scanner_info_tickers", "watchlist_info_tickers", "futures_info_tickers", "transfer_candidates"]:
        st.session_state.pop(transient_key, None)
    st.session_state.config = load_config()
    if st.session_state.get("username"):
        st.session_state["_config_owner"] = st.session_state.username
def get_currency_symbol(ticker):
    sym = str(ticker).upper()
    if sym.endswith(".SW"): return "CHF"
    elif sym.endswith(".L"): return "£"
    elif sym.endswith(".DE") or sym.endswith(".F") or sym.endswith(".MU") or sym.endswith(".AS"): return "€"
    elif "-" in sym: return "USD" # Kryptowährungen
    elif sym.endswith("=X") and len(sym) >= 5: return sym[-5:-2] # e.g. EURUSD=X -> USD
    elif sym.endswith("=F"): return "$"
    else: return "$"

POINT_VALUES = {
    "MNQ": 2.0, "NQ=F": 2.0,
    "MES": 5.0, "ES=F": 5.0,
    "MYM": 0.5, "YM=F": 0.5,
    "M2K": 5.0, "RTY=F": 5.0,
    "MGC": 10.0, "GC=F": 10.0,
    "SIL": 10.0, "SI=F": 10.0,
    "MCL": 100.0, "CL=F": 100.0,
    "QG": 2500.0, "NG=F": 2500.0,
    "MHG": 250.0, "HG=F": 250.0,
    "M6E": 12500.0, "6E=F": 12500.0, "6E": 12500.0,
    "XAUUSD": 100.0,
    "XTIUSD": 1000.0,
    "NDX": 10.0,
    "Lot": 100000.0
}

def get_point_value(symbol, contract=""):
    sym_u = str(symbol).upper().strip()
    if sym_u.endswith("=X") or "DX-Y" in sym_u or contract == "Lot":
        return 100000.0
    if contract in POINT_VALUES: return POINT_VALUES[contract]
    if symbol in POINT_VALUES: return POINT_VALUES[symbol]
    return 1.0    
def get_effective_forex_risk_pts(symbol, raw_pts, current_price, fx_usd_eur=1.0):
    sym_u = str(symbol).upper().strip()
    cp = float(current_price) if float(current_price) > 0.0 else 1.0
    fx = float(fx_usd_eur) if float(fx_usd_eur) > 0.0 else 1.0
    
    # 1. USD-Basispaare (USDJPY, USDCAD, USDCHF)
    if any(sym_u.startswith(pair) for pair in ["USDJPY", "USDCAD", "USDCHF"]):
        return raw_pts / cp
    # 2. Cross-Pair EURJPY (JPY Kursdifferenz auf EUR und danach auf USD normieren)
    elif sym_u.startswith("EURJPY"):
        return (raw_pts / cp) / fx
    # 3. Standard-Paare mit USD als Quote (EURUSD, GBPUSD, AUDUSD)
    else:
        return raw_pts
#endregion
#region CALC CORE
def get_us_market_day_status(dt_et=None):
    if dt_et is None:
        try:
            et_tz = zoneinfo.ZoneInfo("America/New_York")
            dt_et = datetime.datetime.now(et_tz)
        except Exception:
            dt_et = datetime.datetime.now()

    d = dt_et.date() if isinstance(dt_et, datetime.datetime) else dt_et
    y = d.year

    def _nth_weekday(year, month, weekday, n):
        first = datetime.date(year, month, 1)
        offset = (weekday - first.weekday()) % 7
        return first + datetime.timedelta(days=offset + (n - 1) * 7)

    def _last_weekday(year, month, weekday):
        next_first = datetime.date(year + 1, 1, 1) if month == 12 else datetime.date(year, month + 1, 1)
        last_day = next_first - datetime.timedelta(days=1)
        offset = (last_day.weekday() - weekday) % 7
        return last_day - datetime.timedelta(days=offset)

    def _observed(dt_val):
        if dt_val.weekday() == 5:
            return dt_val - datetime.timedelta(days=1)
        if dt_val.weekday() == 6:
            return dt_val + datetime.timedelta(days=1)
        return dt_val

    def _easter_sunday(year):
        a = year % 19
        b = year // 100
        c = year % 100
        d_e = b // 4
        e = b % 4
        f = (b + 8) // 25
        g = (b - f + 1) // 3
        h = (19 * a + b - d_e - g + 15) % 30
        i = c // 4
        k = c % 4
        l = (32 + 2 * e + 2 * i - h - k) % 7
        m = (a + 11 * h + 22 * l) // 451
        month = (h + l - 7 * m + 114) // 31
        day = ((h + l - 7 * m + 114) % 31) + 1
        return datetime.date(year, month, day)

    new_year_obs = _observed(datetime.date(y, 1, 1))
    next_new_year_obs = _observed(datetime.date(y + 1, 1, 1))
    mlk_day = _nth_weekday(y, 1, 0, 3)
    presidents_day = _nth_weekday(y, 2, 0, 3)
    good_friday = _easter_sunday(y) - datetime.timedelta(days=2)
    memorial_day = _last_weekday(y, 5, 0)
    juneteenth_obs = _observed(datetime.date(y, 6, 19))
    ind_day_obs = _observed(datetime.date(y, 7, 4))
    labor_day = _nth_weekday(y, 9, 0, 1)
    thanksgiving = _nth_weekday(y, 11, 3, 4)
    xmas_obs = _observed(datetime.date(y, 12, 25))

    holidays = {
        new_year_obs,
        next_new_year_obs,
        mlk_day,
        presidents_day,
        good_friday,
        memorial_day,
        juneteenth_obs,
        ind_day_obs,
        labor_day,
        thanksgiving,
        xmas_obs,
    }

    early_closes = {thanksgiving + datetime.timedelta(days=1)}
    july_3 = datetime.date(y, 7, 3)
    if july_3.weekday() in (0, 1, 2, 3) and july_3 != ind_day_obs:
        early_closes.add(july_3)
    dec_24 = datetime.date(y, 12, 24)
    if dec_24.weekday() in (0, 1, 2, 3) and dec_24 != xmas_obs:
        early_closes.add(dec_24)

    if d in holidays:
        return ("HOLIDAY", "US-Börsenfeiertag (Markt geschlossen)")
    if d in early_closes:
        return ("EARLY_CLOSE", "US-Brückentag (Early Close 13:00 ET / 19:00 MEZ)")
    return ("REGULAR", "Regulärer Handelstag")


def is_market_open_mez(symbol, category_hint=""):
    sym_u = str(symbol).upper().strip()
    cat_u = str(category_hint).upper()
    
    # 1. Krypto: 24/7 geöffnet
    if any(ext in sym_u for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]) or "KRYPTO" in cat_u:
        return True
        
    # Lokale deutsche Zeit ermitteln (unabhängig von der Server-Zeitzone)
    try:
        berlin_tz = zoneinfo.ZoneInfo("Europe/Berlin")
        now_dt = datetime.datetime.now(berlin_tz)
    except Exception:
        now_dt = datetime.datetime.now()
        
    wd = now_dt.weekday()  # 0 = Montag ... 4 = Freitag, 5 = Samstag, 6 = Sonntag
    hr = now_dt.hour
    
    # 2. Forex Majors: Geschlossen Fr 23:00 bis So 23:00 Uhr MEZ
    if any(ext in sym_u for ext in ["=X", "DX-Y"]) or "FOREX" in cat_u:
        if (wd == 4 and hr >= 23) or (wd == 5) or (wd == 6 and hr < 23):
            return False
        return True

    # 2.5 US-Feiertags- & Early-Close-Schutz (CME Futures / Rohstoffe & US-Aktien/ETFs)
    is_cme_us = ("=F" in sym_u) or ("FUTURES" in cat_u) or ("ROHSTOFFE" in cat_u)
    eu_suffixes = (".DE", ".SW", ".L", ".F", ".MU", ".AS")
    is_us_instrument = is_cme_us or not any(sym_u.endswith(ext) for ext in eu_suffixes)
    if is_us_instrument:
        try:
            et_tz = zoneinfo.ZoneInfo("America/New_York")
            now_et = datetime.datetime.now(et_tz)
        except Exception:
            now_et = datetime.datetime.now()
        us_status, _ = get_us_market_day_status(now_et)
        if us_status == "HOLIDAY":
            return False
        if us_status == "EARLY_CLOSE" and now_et.hour >= 13:
            return False
        
    # 3. CME Futures / Rohstoffe: Geschlossen Fr 23:00 bis So 24:00 Uhr MEZ sowie täglich 23:00 bis 00:00 Uhr MEZ (Maintenance)
    if "=F" in sym_u or any(x in cat_u for x in ["FUTURES", "ROHSTOFFE"]):
        # Freitag ab 23 Uhr zu
        if wd == 4 and hr >= 23:
            return False
        # Samstag ganztägig zu
        if wd == 5:
            return False
        # Sonntag ganztägig bis Mitternacht zu (Öffnung Montag 00:00 Uhr MEZ)
        if wd == 6:
            return False
        # Tägliche 60-Minuten-Wartungspause von 23:00 bis 00:00 Uhr MEZ (Mo-Do)
        if hr == 23:
            return False
        return True
        
    # 4. Aktien / ETFs: Geschlossen Sa/So sowie werktags vor 09:00 Uhr bzw. ab 22:00 Uhr MEZ
    if sym_u.endswith(".DE"):
        if wd in [5, 6] or hr < 9 or (hr > 17) or (hr == 17 and now_dt.minute >= 30):
            return False
    else:
        if wd in [5, 6] or hr < 9 or hr >= 22:
            return False
        
    return True

@st.cache_data(ttl=3600, show_spinner=False)
def get_fx_rate(from_curr, to_curr="EUR"):
    if from_curr == "€" or from_curr == "EUR": return 1.0
    
    curr_map = {"$": "USD", "CHF": "CHF", "£": "GBP"}
    from_iso = curr_map.get(from_curr, from_curr)
    
    if from_iso == to_curr: return 1.0
    
    try:
        pair = f"{from_iso}{to_curr}=X"
        df = yf.download(pair, period="1d", interval="1m", progress=False)
        if not df.empty and "Close" in df.columns:
            val = df["Close"].iloc[-1]
            if isinstance(val, pd.Series): val = val.iloc[-1]
            return float(val)
    except:
        pass
        
    # Robust Fallback bei API-Ausfall
    fallbacks = {"USD": 0.92, "CHF": 1.05, "GBP": 1.17}
    return fallbacks.get(from_iso, 1.0)

@st.cache_data(ttl=3600)
def get_economic_calendar():
    us_status, _ = get_us_market_day_status()
    if us_status == "HOLIDAY":
        return True, "US-Börsenfeiertag", "Ganztägig", "CME Futures & US-Aktien geschlossen. Kein regulärer Handel."
    if us_status == "EARLY_CLOSE":
        return True, "US-Brückentag (Early Close)", "13:00 ET (19:00 MEZ)", "Verkürzte US-Session! Handelsstopp & EOD-Flatten greifen bereits ab 12:45 ET (18:45 MEZ)."
    today = datetime.date.today()
    
    # 1. NFP (Non-Farm Payrolls): Meistens der erste Freitag im Monat
    is_first_friday = today.weekday() == 4 and 1 <= today.day <= 7
    if is_first_friday:
        return True, "US Non-Farm Payrolls (NFP)", "14:30 Uhr", "Gefahr unkontrollierter Slippage bei Futures & Indizes. Mindestens 10 Minuten vor und nach dem Event Handelsstopp empfohlen!"
        
    # 2. Statische Fallbacks für bekannte Cluster (Mitte des Monats = oft CPI / FOMC)
    if today.day in [10, 11, 12] and today.weekday() in [1, 2, 3]: 
        return True, "US CPI Inflationsdaten", "14:30 Uhr", "Gefahr extremer Volatilität. Handelsstopp empfohlen!"
    if today.day in [16, 17, 18] and today.weekday() == 2:
        return True, "FOMC Zinsentscheid (Fed)", "20:00 Uhr", "Märkte spielen verrückt. Absolutes Trading-Verbot 15 Min davor/danach!"
        
    return False, "Keine High-Impact US-Events", "", "Reguläres Marktumfeld."

@st.cache_data(ttl=3600)
def get_macro_status():
    tickers = {"S&P 500": "^GSPC", "Nasdaq 100": "^NDX", "SMI": "^SSMI", "DAX": "^GDAXI", "Bitcoin": "BTC-USD"}
    results = {}
    bullish_count = 0
    
    try:
        b_df = yf.download(list(tickers.values()), period="1y", interval="1d", group_by="ticker", progress=False)
        
        for name, sym in tickers.items():
            if isinstance(b_df.columns, pd.MultiIndex):
                df = b_df[sym].copy() if sym in b_df.columns.levels[0] else pd.DataFrame()
            else:
                df = b_df.copy()
                
            df = df.dropna(subset=["Close"])
            
            if len(df) < 200:
                results[name] = {"price": 0.0, "is_bullish": False, "trend": "⚪ N/A"}
                continue
                
            c_p = df["Close"].iloc[-1]
            ema_200 = df["Close"].ewm(span=200, adjust=False).mean().iloc[-1]
            is_bull = c_p > ema_200
            
            if is_bull: bullish_count += 1
            
            results[name] = {
                "price": c_p,
                "is_bullish": is_bull,
                "trend": "🟢 Bullisch" if is_bull else "🔴 Bärisch"
            }
    except Exception as e:
        return None, 0, "⛅ Ladefehler", "warning", f"API-Fehler: {e}"

    if bullish_count >= 4:
        return results, bullish_count, "☀️ Sonnig (Starker Rückenwind)", "success", "Voller Rückenwind für Rebound- & Long-Setups."
    elif bullish_count >= 2:
        return results, bullish_count, "⛅ Wechselhaft (Gemischte Märkte)", "warning", "Gemischtes Bild. Normale Positionsgrößen, selektive Setups."
    else:
        return results, bullish_count, "🌧️ Sturm (Bärenmarkt)", "error", "Positionen halbieren. Hohe Vorsicht bei Long-Setups."

def validate_price_sanity(current_price, hist_df):
    df_clean = hist_df.dropna(subset=["Close"])
    if len(df_clean) < 5: return current_price, ""
    
    median_5d = df_clean["Close"].tail(5).median()
    if current_price <= 0 or abs(current_price - median_5d) / median_5d > 0.3:
        valid_prices = df_clean["Close"].tail(5)
        valid_prices = valid_prices[abs(valid_prices - median_5d) / median_5d <= 0.3]
        valid_price = valid_prices.iloc[-1] if not valid_prices.empty else median_5d
        return valid_price, "⚠️"
        
    return current_price, ""

@st.cache_data(ttl=3600, show_spinner=False)
def get_benchmark_data(symbol):
    df = yf.download(symbol, period="1y", interval="1d", progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df

@st.cache_data(ttl=900, show_spinner=False)
def fetch_market_data(tickers, period, interval):
    if not tickers: return pd.DataFrame()
    return yf.download(tickers, period=period, interval=interval, group_by="ticker", progress=False)
def extract_ticker_df(b_df, sym, total_tickers_count):
    if b_df.empty:
        return pd.DataFrame()
    if total_tickers_count == 1:
        df_single = b_df.copy()
        if isinstance(df_single.columns, pd.MultiIndex):
            # Prüfe, ob sym in Level 0 oder Level 1 steht
            if sym in df_single.columns.get_level_values(0):
                df_single = df_single[sym].copy()
            elif sym in df_single.columns.get_level_values(1):
                df_single = df_single.xs(sym, level=1, axis=1).copy()
            else:
                # Fallback: Nimm das Level, das 'Close' enthält
                if 'Close' in df_single.columns.get_level_values(0):
                    df_single.columns = df_single.columns.get_level_values(0)
                else:
                    df_single.columns = df_single.columns.get_level_values(1)
        return df_single

    if isinstance(b_df.columns, pd.MultiIndex):
        if sym in b_df.columns.get_level_values(0):
            return b_df[sym].copy()
        elif sym in b_df.columns.get_level_values(1):
            return b_df.xs(sym, level=1, axis=1).copy()
    elif "Close" in b_df.columns:
        return b_df.copy()
    return pd.DataFrame()

def calc_relative_strength(ticker_symbol, ticker_df, timeframe_days=20):
    if len(ticker_df) < timeframe_days: return None
    
    sym = str(ticker_symbol)
    
    # Multi-Asset Fallback für Futures & Forex
    if sym.endswith("=F") or sym.endswith("=X") or sym == "DX-Y.NYB":
        return 1.0
        
    tech_tickers = ["NFLX", "NVDA", "PLTR", "XPEV", "PANW", "CRWD"]
    
    if sym.endswith(".SW"): bench = "^SSMI"
    elif sym.endswith(".DE") or sym.endswith(".F") or sym.endswith(".MU"): bench = "^GDAXI"
    elif sym in tech_tickers: bench = "^NDX"
    else: bench = "^GSPC"
    
    bench_df = get_benchmark_data(bench)
    bench_df = bench_df.dropna(subset=["Close"])
    
    if bench_df.empty or len(bench_df) < timeframe_days: return None
    
    perf_aktie = (ticker_df["Close"].iloc[-1] / ticker_df["Close"].iloc[-timeframe_days]) - 1
    perf_bench = (bench_df["Close"].iloc[-1] / bench_df["Close"].iloc[-timeframe_days]) - 1
    
    return (1 + perf_aktie) / (1 + perf_bench)

def calculate_master_score(details, crv_rating, rs_ratio, latest_rsi, rsi_buy, direction="Long", is_multi_asset=False):
    pts_saeulen = details.get("pts_saeulen", 0)
    pts_signal = details.get("pts_signal", 0)
    setup_type = details.get("setup_type", "A")
    asset_cls = details.get("asset_class", "EQUITY")
    vol_missing = details.get("vol_missing", False)

    pts_crv = 0
    if "Top" in crv_rating: pts_crv = 20 if setup_type == "B" else 30
    elif "Passabel" in crv_rating: pts_crv = 10 if setup_type == "B" else 15
    max_crv = 20 if setup_type == "B" else 30

    max_saeulen = 35 if setup_type == "B" else 45
    if vol_missing or asset_cls == "FOREX": max_saeulen -= 10

    max_signal = 15 if setup_type == "B" else 25

    pts_rs = 0
    max_rs = 0
    if setup_type == "B" and asset_cls == "EQUITY" and rs_ratio is not None:
        max_rs = 30
        if rs_ratio >= 1.05: pts_rs = 30
        elif rs_ratio >= 0.95: pts_rs = 15

    achieved = pts_saeulen + pts_crv + pts_rs + pts_signal
    achievable = max_saeulen + max_crv + max_rs + max_signal
    total = int((achieved / achievable) * 100) if achievable > 0 else 0

    if direction == "Long" and ("Zu teuer" in details.get("ampel", "") or latest_rsi >= 70): total = min(total, 45)
    elif direction == "Short" and ("Zu billig" in details.get("ampel", "") or latest_rsi <= 30): total = min(total, 45)

    if not is_multi_asset and "Defensiv" in details.get("dna", ""):
        details["ampel"] = "⚪ Kein Swing-Setup (Low Volatility)"
        return 0, "⚪ N/A (Defensiv)", "Säulen:0 CRV:0 RS:0 Sig:0"

    if total >= 70:
        icon = "🟢"
    elif total <= 35:
        icon = "🟣"
    else:
        icon = "🟡"
        
    breakdown_str = f"Säulen:{int(pts_saeulen)} CRV:{int(pts_crv)} RS:{int(pts_rs)} Sig:{int(pts_signal)}"
    return total, f"{icon} {total}/100", breakdown_str
def calc_rsi_and_targets(df_ticker, t_buy, t_sell, strategy_mode="5_saeulen_core", is_dynamic=False, z_buy=-2.0, z_sell=2.0, ticker=""):
    df = df_ticker.dropna(subset=["Close"]).copy()
    if len(df) < 20: return None 

    close = df["Close"]
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(alpha=1 / 14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, adjust=False).mean()
    rs = avg_gain / avg_loss
    df["RSI"] = 100 - (100 / (1 + rs))

    df["EMA_20"] = close.ewm(span=20, adjust=False).mean()
    df["SMA_50"] = close.rolling(window=50).mean()
    df["EMA_200"] = close.ewm(span=200, adjust=False).mean()

    ema_12 = close.ewm(span=12, adjust=False).mean()
    ema_26 = close.ewm(span=26, adjust=False).mean()
    df["MACD"] = ema_12 - ema_26
    df["MACD_Signal"] = df["MACD"].ewm(span=9, adjust=False).mean()
    df["MACD_Hist"] = df["MACD"] - df["MACD_Signal"]

    if "Volume" in df.columns:
        df["Vol_SMA_20"] = df["Volume"].rolling(window=20).mean()

    sma_20_bb = close.rolling(window=20).mean()
    std_20_bb = close.rolling(window=20).std()
    df["BB_lower"] = sma_20_bb - (std_20_bb * 2)
    
    # --- START NEU: Z-Score Berechnung ---
    df["Z_Score"] = (close - sma_20_bb) / std_20_bb
    latest_z = df["Z_Score"].iloc[-1] if not pd.isna(df["Z_Score"].iloc[-1]) else 0.0
    # --- ENDE NEU ---

    if "High" in df.columns and "Low" in df.columns:
        high_low = df["High"] - df["Low"]
        high_close = (df["High"] - close.shift()).abs()
        low_close = (df["Low"] - close.shift()).abs()
        tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
        df["ATR"] = tr.rolling(window=14).mean()
        latest_atr = df["ATR"].iloc[-1] if not pd.isna(df["ATR"].iloc[-1]) else 0.0
    else:
        latest_atr = 0.0
    if "ATR" in df.columns:
        df["KC_upper"] = df["EMA_20"] + (2 * df["ATR"])
        df["KC_lower"] = df["EMA_20"] - (2 * df["ATR"])
    else:
        df["KC_upper"] = df["EMA_20"]
        df["KC_lower"] = df["EMA_20"]

    latest_close = close.iloc[-1]
    # Asset-Klassifizierung
    sym_u = str(ticker).upper() if ticker else str(df.columns.name if hasattr(df.columns, 'name') and df.columns.name else "").upper()

    if any(ext in sym_u for ext in ["=X", "DX-Y"]): asset_class = "FOREX"
    elif "=F" in sym_u: asset_class = "FUTURES"
    elif any(ext in sym_u for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]): asset_class = "CRYPTO"
    else: asset_class = "EQUITY"
    latest_ag = avg_gain.iloc[-1]
    latest_al = avg_loss.iloc[-1]
    latest_rsi = df["RSI"].iloc[-1]
    
    is_buy_zone = (latest_z <= z_buy) if is_dynamic else (latest_rsi <= t_buy)
    is_sell_zone = (latest_z >= z_sell) if is_dynamic else (latest_rsi >= t_sell)
    
    p_sell = latest_close + max(0, (t_sell / (100 - t_sell) * (latest_al * 13 / 14) * 14) - (latest_ag * 13))
    p_buy = latest_close - max(0, ((((latest_ag * 13 / 14) * 14) / (t_buy / (100 - t_buy))) - (latest_al * 13)))
    atr_pct = (latest_atr / latest_close) * 100 if latest_close > 0 else 0.0
    if atr_pct >= 2.5: dna = "🚀 High-Beta Growth"
    elif atr_pct >= 1.8: dna = "⚖️ Balanced Core"
    else: dna = "🛡️ Low-Beta Defensiv"

    dna = f"[{asset_class}] " + dna
    vol_val = df["Volume"].iloc[-1] if "Volume" in df.columns else 0
    vol_sma = df["Vol_SMA_20"].iloc[-1] if "Vol_SMA_20" in df.columns else 0
    vol_missing = True if (pd.isna(vol_val) or pd.isna(vol_sma) or vol_sma <= 0) else False
        
    details = {"score": 0, "score_max": 5, "ampel": "🟡 Warten", "strategy": strategy_mode, "breakdown": "", "is_dynamic": is_dynamic, "z_score": latest_z, "plateau": "⚪ N/A", "atr": latest_atr, "atr_pct": atr_pct, "dna": dna, "asset_class": asset_class, "vol_missing": vol_missing}
    # Asset-spezifische Schwellenwerte
    if asset_class == "CRYPTO":
        pb_low, pb_high = 42.0, 58.0
        eff_t_buy = t_buy if t_buy != 30.0 else 25.0
        eff_z_buy = z_buy if is_dynamic else min(-2.2, z_buy)
    else:
        pb_low, pb_high = 38.0, 52.0
        eff_t_buy = t_buy
        eff_z_buy = z_buy

    if strategy_mode == "5_saeulen_core":
        # Setup-Erkennung
        trend_ok = (latest_close > df["EMA_200"].iloc[-1]) if asset_class != "FOREX" else True
        is_pullback = False
        if asset_class != "FOREX" and trend_ok and (pb_low <= latest_rsi <= pb_high):
            if abs(latest_close - df["EMA_20"].iloc[-1]) / df["EMA_20"].iloc[-1] <= 0.015:
                is_pullback = True

        is_setup_a = (latest_rsi <= eff_t_buy) or (latest_z <= eff_z_buy) or (latest_close <= df["KC_lower"].iloc[-1])
            
        if is_pullback:
            details["setup_type"] = "B"
            p1 = 15 if (latest_close > df["EMA_200"].iloc[-1] or asset_class == "FOREX") else 0
            p2 = 10 if df["MACD_Hist"].iloc[-1] > 0 else 0
            p3 = 10 if (not vol_missing and vol_val > vol_sma) else 0
            details["pts_saeulen"] = p1 + p2 + p3
            details["pts_signal"] = 15
            details["breakdown"] = f"EMA200:{p1} MACD:{p2} Vol:{p3}" if not vol_missing else f"EMA200:{p1} MACD:{p2} Vol:N/A"
            details["ampel"] = "🟢 LONG (Setup B)"
        else:
            details["setup_type"] = "A"
            p1 = 15 if latest_rsi <= eff_t_buy else 0
            p2 = 10 if latest_close <= df["BB_lower"].iloc[-1] else 0
            p3 = 10 if latest_close <= df["KC_lower"].iloc[-1] else 0
            p4 = 10 if (not vol_missing and vol_val > vol_sma) else 0
            details["pts_saeulen"] = p1 + p2 + p3 + p4
            
            sig_trend = 15 if (latest_close > df["EMA_200"].iloc[-1] or asset_class == "FOREX") else (10 if latest_close > df["EMA_20"].iloc[-1] else 0)
            sig_ext = 10 if is_setup_a else 0
            details["pts_signal"] = sig_trend + sig_ext
            details["breakdown"] = f"RSI:{p1} BB:{p2} KC:{p3} Vol:{p4}" if not vol_missing else f"RSI:{p1} BB:{p2} KC:{p3} Vol:N/A"
            
            if is_sell_zone: 
                details["ampel"] = "🟣 SHORT (Setup A)"
            elif (latest_close > df["EMA_200"].iloc[-1] or asset_class == "FOREX") and sig_ext > 0: 
                details["ampel"] = "🟢 LONG (Setup A)"
            else: 
                details["ampel"] = "⚪ Neutral"
            
        pro_mode = st.session_state.config.get("pro_mode_settings", {})
        if pro_mode.get("plateau_aktiv", "Inaktiv") == "Aktiv" and (is_buy_zone or is_sell_zone):
            hits = 0
            for p in [12, 13, 15, 16]:
                if is_dynamic:
                    z_p = (close - close.rolling(window=p).mean()) / close.rolling(window=p).std()
                    if (is_buy_zone and z_p.iloc[-1] <= z_buy) or (is_sell_zone and z_p.iloc[-1] >= z_sell): hits += 1
                else:
                    rs_p = gain.ewm(alpha=1/p, adjust=False).mean() / loss.ewm(alpha=1/p, adjust=False).mean()
                    rsi_p = 100 - (100 / (1 + rs_p))
                    if (is_buy_zone and rsi_p.iloc[-1] <= t_buy) or (is_sell_zone and rsi_p.iloc[-1] >= t_sell): hits += 1
            details["plateau"] = "⛰️ Robust" if hits >= 3 else "⚠️ Instabil"

    return latest_rsi, p_buy, p_sell, df, details

def calculate_sl_tp_crv(df, current_price, p_sell, tab_mode):
    sl = tp = 0.0
    is_short = False
    
    if tab_mode == "tab1":
        ema200_sl = df["EMA_200"].iloc[-1] * 0.97
        low_20 = df["Low"].tail(20).min() if "Low" in df.columns else current_price * 0.95
        sl = max(ema200_sl, low_20)
        tp = p_sell
        
        # NEU: Zwingende SL-Regel für Long-Trades
        if sl >= current_price:
            sl = current_price * 0.95
            
    elif tab_mode == "tab2":
        ema20_sl = df["EMA_20"].iloc[-1] * 0.98
        sl = max(current_price * 0.95, ema20_sl)
        
        # NEU: Zwingende SL-Regel für Long-Trades
        if sl >= current_price:
            sl = current_price * 0.95
            
        ema200 = df["EMA_200"].iloc[-1]
        atr = df["ATR"].iloc[-1] if "ATR" in df.columns and not pd.isna(df["ATR"].iloc[-1]) else 0
        if current_price < ema200 and ema200 < current_price * 1.15:
            tp = ema200
        else:
            tp = current_price + (2.0 * atr) if atr > 0 else current_price * 1.08
            
    elif tab_mode == "tab3":
        sl = df["High"].tail(24).max() if "High" in df.columns else current_price * 1.02
        # NEU: Zwingende SL-Regel für Short-Trades
        if sl <= current_price:
            sl = current_price * 1.02
        tp = df["Low"].tail(24).min() if "Low" in df.columns else current_price * 0.98
        is_short = True
        
    if is_short:
        risk = sl - current_price
        reward = current_price - tp
    else:
        risk = current_price - sl
        reward = tp - current_price
        
    # NEU: Logische Abfrage im CRV (Reward muss positiv sein)
    if reward <= 0:
        crv_rating = "🔴 Kein Upside"
    else:
        crv = (reward / risk) if risk > 0 else 0
        
        if crv >= 2.0: crv_rating = f"🟢 Top CRV (1:{crv:.1f})"
        elif crv >= 1.5: crv_rating = f"🟡 Passabel (1:{crv:.1f})"
        else: crv_rating = f"🔴 Unattraktiv (1:{crv:.1f})"
            
    return sl, tp, crv_rating
def resolve_trade_direction(direction_val, setup_type_val="", entry_price=0.0, initial_sl=0.0):
    dir_str = str(direction_val).strip().upper() if pd.notna(direction_val) else ""
    if dir_str in ("LONG", "BUY"):
        return "Long"
    if dir_str in ("SHORT", "SELL"):
        return "Short"
    setup_str = str(setup_type_val).strip().upper() if pd.notna(setup_type_val) else ""
    if "SHORT" in setup_str and "LONG" not in setup_str:
        return "Short"
    if "LONG" in setup_str and "SHORT" not in setup_str:
        return "Long"
    try:
        ep_f = float(entry_price)
        sl_f = float(initial_sl)
        if ep_f > 0.0 and sl_f > 0.0:
            if sl_f < ep_f:
                return "Long"
            elif sl_f > ep_f:
                return "Short"
    except (TypeError, ValueError):
        pass
    return "Long"

def calculate_trailing_stop(current_price, entry_price, initial_sl, tp_price, atr_val, ema20_val=0, exit_mode="PROP_DEFENSIVE", is_crypto=False, direction="Long", net_be_price=None):
    risk = abs(entry_price - initial_sl)
    if risk <= 0: return initial_sl, "⚪ N/A"
    is_long = (resolve_trade_direction(direction, "", entry_price, initial_sl) == "Long")
    dir_m = 1 if is_long else -1
    open_profit = (current_price - entry_price) if is_long else (entry_price - current_price)
    eff_be = net_be_price if (net_be_price is not None and net_be_price > 0) else entry_price
    if net_be_price is not None and net_be_price > 0:
        net_profit = (current_price - eff_be) if is_long else (eff_be - current_price)
        current_r = net_profit / risk if risk > 0 else 0
    else:
        current_r = open_profit / risk if risk > 0 else 0
    
    if exit_mode == "DEFENSIVE_EMERGENCY":
        if current_r < 0.75:
            return initial_sl, "🚨 Slippage-Notfallmodus (Frühes BE ab +0.75 R)"
        elif current_r < 1.5:
            new_sl = max(initial_sl, eff_be) if is_long else min(initial_sl, eff_be)
            return new_sl, "🚨 Notfall-BE aktiv (50% Scale-Out & Netto-BE ab +0.75 R)"
        else:
            trail_base = current_price - (1.5 * atr_val * dir_m)
            new_sl = max(eff_be, trail_base) if is_long else min(eff_be, trail_base)
            return new_sl, "🚨 Notfall-Trail aktiv (Enger 1.5x ATR Schutz)"

    if is_crypto:
        if current_r < 1.5:
            return initial_sl, "🛡️ Initial-Schutz (Krypto-DNA: Kein frühes BE)"
        else:
            trend_trail = current_price - (3.5 * atr_val * dir_m)
            new_target_sl = max(eff_be, trend_trail) if is_long else min(eff_be, trend_trail)
            if ema20_val > 0:
                new_target_sl = max(new_target_sl, ema20_val * 0.98) if is_long else min(new_target_sl, ema20_val * 1.02)
            return new_target_sl, "🪙 Krypto-Trail aktiv (3.5x ATR, BE ab +1.5R)"
    
    if exit_mode == "TARGET_LOCKED":
        peak_protection = entry_price + (open_profit * 0.80 * dir_m)
        if current_r < 1.0:
            return initial_sl, "🛡️ Initial-Schutz"
        else:
            new_sl = max(initial_sl, peak_protection) if is_long else min(initial_sl, peak_protection)
            return new_sl, "🛡️ Apex Tightening ab +1.0 R (80% Peak Protection)"
            
    elif exit_mode == "ALPHA_CASHFLOW":
        has_valid_tp = (tp_price is not None and pd.notna(tp_price) and tp_price > 0.0 and ((tp_price > entry_price) if is_long else (tp_price < entry_price)))
        tight_trigger_profit = 0.9 * abs(tp_price - entry_price) if has_valid_tp else None
        
        if current_r < 1.0:
            return initial_sl, "🛡️ Initial-Schutz"
        elif current_r < 1.5:
            new_sl = max(initial_sl, eff_be) if is_long else min(initial_sl, eff_be)
            return new_sl, "⚖️ Scale-Out 30% & Netto-BE ab +1.0 R"
            
        new_target_sl = eff_be
        msg = "📈 Trail-Modus aktiv"
        
        if has_valid_tp and open_profit >= tight_trigger_profit:
            trail_base = current_price - (0.5 * atr_val * dir_m)
            new_target_sl = max(new_target_sl, trail_base) if is_long else min(new_target_sl, trail_base)
            msg = "🔥 90% Tightening aktiv"
        else:
            trail_base = current_price - (2.5 * atr_val * dir_m)
            new_target_sl = max(new_target_sl, trail_base) if is_long else min(new_target_sl, trail_base)
            msg = "📈 Trail-Modus aktiv (2.5x ATR)"
            
        if current_r >= 6.0:
            peak_floor = entry_price + (open_profit * 0.50 * dir_m)
            new_target_sl = max(new_target_sl, peak_floor) if is_long else min(new_target_sl, peak_floor)
            msg = "🚀 Home-Run Stufe 3 aktiv (+6.0R Peak Protection 50%)"
        elif current_r >= 4.0:
            r4_floor = entry_price + (2.5 * risk * dir_m)
            new_target_sl = max(new_target_sl, r4_floor) if is_long else min(new_target_sl, r4_floor)
            msg = "🚀 Home-Run Stufe 2 aktiv (+4.0R gesichert auf +2.5R)"
        elif current_r >= 2.5:
            r25_floor = entry_price + (1.0 * risk * dir_m)
            new_target_sl = max(new_target_sl, r25_floor) if is_long else min(new_target_sl, r25_floor)
            msg = "🚀 Home-Run Stufe 1 aktiv (+2.5R gesichert auf +1.0R)"
            
        return new_target_sl, msg
            
    elif exit_mode == "HOME_RUN_TREND":
        trend_trail = current_price - (3.0 * atr_val * dir_m)
        if ema20_val > 0:
            trend_trail = max(trend_trail, ema20_val * 0.98) if is_long else min(trend_trail, ema20_val * 1.02)
            
        new_target_sl = trend_trail
        if current_r >= 6.0:
            peak_floor = entry_price + (open_profit * 0.50 * dir_m)
            new_target_sl = max(trend_trail, peak_floor) if is_long else min(trend_trail, peak_floor)
            return new_target_sl, "🚀 Home-Run aktiv (+6.0R Peak Protection 50%)"
        elif current_r >= 4.0:
            r4_floor = entry_price + (2.5 * risk * dir_m)
            new_target_sl = max(trend_trail, r4_floor) if is_long else min(trend_trail, r4_floor)
            return new_target_sl, "🚀 Home-Run aktiv (+4.0R gesichert auf +2.5R)"
        elif current_r >= 2.5:
            r25_floor = entry_price + (1.0 * risk * dir_m)
            new_target_sl = max(trend_trail, r25_floor) if is_long else min(trend_trail, r25_floor)
            return new_target_sl, "🚀 Home-Run aktiv (+2.5R gesichert auf +1.0R)"
        elif current_r >= 1.5:
            new_target_sl = max(trend_trail, eff_be) if is_long else min(trend_trail, eff_be)
            return new_target_sl, "🚀 Home-Run aktiv (Trail 3.0x ATR & Netto-BE ab +1.5 R)"
        elif current_r >= 1.0:
            new_target_sl = max(initial_sl, eff_be) if is_long else min(initial_sl, eff_be)
            return new_target_sl, "🚀 Home-Run aktiv (Netto-BE ab +1.0 R)"
        else:
            return initial_sl, "🛡️ Initial-Schutz (Trend)"
            
    else: # PROP_DEFENSIVE
        if current_r < 1.0:
            return initial_sl, "🛡️ Initial-Schutz"
        elif current_r < 1.5:
            new_sl = max(initial_sl, eff_be) if is_long else min(initial_sl, eff_be)
            return new_sl, "⚖️ Scale-Out 50% & Netto-BE ab +1.0 R"
        else:
            trail_base = current_price - (2.0 * atr_val * dir_m)
            new_sl = max(eff_be, trail_base) if is_long else min(eff_be, trail_base)
            return new_sl, "📈 Trail-Modus aktiv (2.0x ATR)"
def run_monte_carlo_test(current_price, sl_price, tp_price, iterations=100):
    if current_price <= 0 or sl_price <= 0 or tp_price <= 0: return 0.0, "⚪ N/A"
    passes = 0
    for _ in range(iterations):
        # Slippage & Rauschen: Einstieg teurer, SL tiefer, TP tiefer
        sim_entry = current_price * (1 + np.random.uniform(0.001, 0.008))
        sim_sl = sl_price * (1 - np.random.uniform(0.002, 0.010))
        sim_tp = tp_price * (1 - np.random.uniform(0.002, 0.005))
        
        risk = sim_entry - sim_sl
        reward = sim_tp - sim_entry
        
        if risk > 0 and (reward / risk) >= 1.2:
            passes += 1
            
    mc_ratio = (passes / iterations) * 100
    if mc_ratio >= 80: label = f"🟢 Robust ({int(mc_ratio)}%)"
    elif mc_ratio >= 50: label = f"🟡 Fragil ({int(mc_ratio)}%)"
    else: label = f"🔴 Instabil ({int(mc_ratio)}%)"
    
    return mc_ratio, label

def calculate_position_size(entry_price, sl_price, tp_price, config, fx_rate=1.0):
    gs = config.get("global_settings", {})
    mode = gs.get("risk_mode", "Festes Euro-Risiko (€)")
    acc_size = float(gs.get("account_size", 10000.0))
    risk_eur = float(gs.get("risk_eur", 100.0))
    risk_pct = float(gs.get("risk_pct", 1.0))
    fixed_inv = float(gs.get("fixed_investment", 1000.0))
    dyn_scaling = gs.get("dynamic_risk_scaling", False)
    prop_guard = gs.get("prop_guard", True)
    fee_mode = gs.get("fee_mode", "Keine Gebühren / Raw")
    
    entry_eur = entry_price * fx_rate
    sl_eur = sl_price * fx_rate
    tp_eur = tp_price * fx_rate if tp_price else None
    
    risk_per_share_eur = abs(entry_eur - sl_eur)
    if entry_eur <= 0:
        return 0.0, 0.0, 0.0, 0.0, ""
        
    max_possible_shares = acc_size / entry_eur
    target_risk_base = acc_size * (risk_pct / 100.0) if mode == "Prozentuales Konto-Risiko (%)" else risk_eur
    
    modifier = 1.0
    status_msg = f"⚙️ Sizing: 1.0x Basis ({target_risk_base:.2f} €)"
    
    if mode != "Feste Investition (€)" and dyn_scaling and tp_eur is not None and risk_per_share_eur > 0:
        reward_per_share_eur = abs(tp_eur - entry_eur)
        crv = reward_per_share_eur / risk_per_share_eur
        
        if crv >= 2.0:
            modifier = 1.0 if prop_guard else 1.2
            if prop_guard:
                status_msg = f"🛡️ Smart Sizing: Aktiv (Gedeckelt auf 1.0x / {target_risk_base:.2f} € durch Prop-Guard)"
            else:
                status_msg = f"🔥 Alpha-Boost aktiv: +20% Risiko ({target_risk_base * 1.2:.2f} €) – Herausragendes CRV ({crv:.2f} : 1)"
        elif crv < 1.5:
            modifier = 0.5
            status_msg = f"🛡️ Kapitalschutz aktiv: Risiko halbiert auf {target_risk_base * 0.5:.2f} € – Rechnerisches CRV ({crv:.2f} : 1) bietet begrenzten Spielraum zum Ziel"
        else:
            status_msg = f"🟢 Standard-Sizing aktiv: 1.0x Basis ({target_risk_base:.2f} €) – Solides CRV ({crv:.2f} : 1)"
    fee_rate_pct = 0.0
    flat_fee_eur = 0.0
    if "1.49% Spread" in fee_mode or "Bitpanda Retail" in fee_mode:
        fee_rate_pct = 0.0199  # 1.49% Spread + 0.5% FX/Slippage (Pauschale 1.99%)
    elif "Bitpanda Fusion" in fee_mode or "0.10%" in fee_mode:
        fee_rate_pct = 0.0010
    elif "0.25% Gebühr" in fee_mode:
        fee_rate_pct = 0.0025
    elif "0.06%" in fee_mode or "Bybit" in fee_mode:
        fee_rate_pct = 0.0006
    elif "Apex" in fee_mode or "Tradovate" in fee_mode:
        fee_rate_pct = 0.00005 + 0.0001  # 0.005% Fee + 0.01% Slippage
    elif "FTMO" in fee_mode or "MetaTrader" in fee_mode:
        fee_rate_pct = 0.00003 + 0.00002  # 0.003% Fee + 0.002% Slippage
    elif "Aktien Broker" in fee_mode or "Interactive" in fee_mode or "Flatex" in fee_mode:
        flat_fee_eur = 2.00
    
    if mode == "Feste Investition (€)":
        target_inv = min(fixed_inv, acc_size) 
        if flat_fee_eur > 0: target_inv = max(0, target_inv - flat_fee_eur)
        position_size = round(target_inv / (entry_eur * (1 + fee_rate_pct)), 4)
        status_msg = f"⚙️ Smart Sizing: Inaktiv (Feste Investition)"
    else:
        target_risk = target_risk_base * modifier
        if flat_fee_eur > 0:
            adjusted_target_risk = max(0, target_risk - flat_fee_eur)
            loss_per_share = risk_per_share_eur
        else:
            adjusted_target_risk = target_risk
            loss_per_share = risk_per_share_eur + (entry_eur + sl_eur) * fee_rate_pct
            
        position_size = round(adjusted_target_risk / loss_per_share, 4) if loss_per_share > 0 else 0.0
        
        if position_size > max_possible_shares:
            position_size = round(max_possible_shares, 4)
            
    total_capital_eur = position_size * entry_eur
    pure_risk_eur = position_size * risk_per_share_eur
    if "1.49% Spread" in fee_mode or "Bitpanda Retail" in fee_mode:
        fee_roundtrip_eur = max(2.00, (position_size * entry_eur + position_size * sl_eur) * fee_rate_pct)
    else:
        fee_roundtrip_eur = flat_fee_eur if flat_fee_eur > 0 else (position_size * entry_eur + position_size * sl_eur) * fee_rate_pct
    
    return position_size, total_capital_eur, pure_risk_eur, fee_roundtrip_eur, status_msg
            
def calculate_smart_proposal(entry_price, sl_price, tp_price, max_r_eur, config, expected_days=0, is_short=False):
    if entry_price <= 0 or sl_price <= 0: return None
    
    # Abfangen unlogischer Trades je nach Richtung (Long vs. Short)
    if is_short and tp_price >= entry_price: return None
    if not is_short and tp_price <= entry_price: return None
    
    gs = config.get("global_settings", {})
    is_strict = gs.get("prop_guard", True)
    acc_size = float(gs.get("account_size", 10000.0))
    
    risk_per_share = abs(entry_price - sl_price)
    if risk_per_share <= 0: return None
    
    reward_per_share = abs(tp_price - entry_price)
    crv = reward_per_share / risk_per_share
    
    # Dynamische Skalierung über das CRV-Rating
    if crv >= 2.0:
        modifier = 1.2
        reason = "🔥 **Top-Setup (CRV ≥ 2.0):** "
    elif crv >= 1.5:
        modifier = 1.0
        reason = "⚖️ **Solides Setup:** "
    else:
        modifier = 0.5
        reason = "⚠️ **Schwaches CRV:** "
        
    # Prop-Firm Compliance Check & Kappung
    if is_strict and modifier > 1.0:
        modifier = 1.0
        reason += "Risiko laut Prop-Firm Modus strikt auf Limit gedeckelt."
    elif not is_strict and modifier > 1.0:
        reason += "Risiko um 20% erhöht (Gewinnmaximierung erlaubt)."
    elif modifier < 1.0:
        reason += "Positionsgröße halbiert (Kapitalschutz geht vor)."
    else:
        reason += "Standard-Risiko empfohlen."
        
    if expected_days > 0:
        reason += f" Aufgrund der ATR (ca. {int(expected_days)} Tage) wird von einem {'kurzfristigen' if expected_days <= 7 else 'mittelfristigen'} Swing-Trade ausgegangen."
        
    smart_risk = max_r_eur * modifier
    smart_pos = round(smart_risk / risk_per_share, 4)
    
    if smart_pos * entry_price > acc_size:
        smart_pos = round(acc_size / entry_price, 4)
        reason += " (Stückzahl durch Kontoguthaben limitiert)."
        
    return {
        "pos": smart_pos, "inv": smart_pos * entry_price, 
        "profit": smart_pos * reward_per_share, "risk": smart_pos * risk_per_share, 
        "reason": reason
    }
def calc_tax_report(df_journal, selected_year, jurisdiction, account_filter, accounts_config):
    df = df_journal[df_journal['status'] == 'CLOSED'].copy()
    if df.empty: return pd.DataFrame(), {}
    
    def parse_year(d_str):
        try: return datetime.datetime.strptime(str(d_str), "%d/%m/%Y %H:%M").year
        except: 
            try: return datetime.datetime.strptime(str(d_str), "%Y-%m-%d %H:%M").year
            except: return 0
            
    df['year'] = df['exit_date'].apply(parse_year)
    df = df[df['year'] == int(selected_year)]
    
    if account_filter != "Alle Konten":
        df = df[df['account_name'] == account_filter]
        
    report_lines = []
    metrics = {"brutto_gewinn": 0.0, "brutto_verlust": 0.0, "fees": 0.0, "payouts": 0.0, "challenge_fees": 0.0, "is_prop": False}
    
    for _, row in df.iterrows():
        is_cashflow = str(row.get('setup_type', '')) in ['DEPOSIT', 'WITHDRAWAL'] or str(row.get('direction', '')) in ['DEPOSIT', 'WITHDRAWAL']
        if is_cashflow:
            continue
        acc_name = row.get('account_name', '')
        tax_cat = "private"
        for acc in accounts_config.values():
            if acc["name"] == acc_name:
                tax_cat = acc.get("tax_category", "private")
                break
                
        is_payout = str(row.get('direction', '')) == 'PAYOUT' or str(row.get('setup_type', '')) == 'PAYOUT'
        is_fee = str(row.get('direction', '')) == 'CHALLENGE_FEE' or str(row.get('setup_type', '')) == 'CHALLENGE_FEE'
        
        if tax_cat == "prop_firm":
            metrics["is_prop"] = True
            if is_payout:
                amt = float(row.get('pnl_eur', 0.0))
                metrics["payouts"] += amt
                report_lines.append(row)
            elif is_fee:
                amt = abs(float(row.get('pnl_eur', 0.0)))
                metrics["challenge_fees"] += amt
                report_lines.append(row)
        else: # Private
            if is_payout or is_fee: continue 
            
            pnl = float(row.get('pnl_eur', 0.0))
            fee = float(row.get('est_fees_eur', 0.0))
            metrics["fees"] += fee
            
            sym = str(row.get('symbol', ''))
            is_termingeschaeft = sym.endswith('=F') or sym.endswith('=X') or str(row.get('contract_type')) in ['MNQ', 'MES', 'MYM', 'M2K', 'Lot', 'Micro']
            
            # Bei DE & Termingeschäften greifen Verlustverrechnungsbeschränkungen
            if pnl >= 0: metrics["brutto_gewinn"] += pnl
            else: metrics["brutto_verlust"] += abs(pnl)
            
            report_lines.append(row)
            
    metrics["netto"] = (metrics["brutto_gewinn"] - metrics["brutto_verlust"]) + metrics["payouts"] - metrics["challenge_fees"]
    return pd.DataFrame(report_lines), metrics
PROFILE_DISPLAY_NAMES = {
    "apex_lock": "Target-Lock Intraday (Apex)",
    "ftmo_swing": "Forex Swing-Runner (FTMO)",
    "eod_futures": "EOD-Futures Prop-Desk (MFFU / Tradeify)",
    "private_alpha": "Home-Run Trend (Maximal-Alpha)",
    "commodity_scale": "Scale-Out Defensiv (Rohstoff-Swing)",
    "apex_commodity_scale": "Scale-Out Defensiv (Rohstoff-Swing)",
    "commodity_alpha": "Rohstoff-Runner (Privat-Alpha)",
    "defensive_swing": "Defensiv-Swing (Teilgewinn ab +1.0 R)",
    "prop_guard": "Defensiv-Swing (Teilgewinn ab +1.0 R)",
    "sandbox": "Sandbox-Demo (Manuell)"
}

def get_profile_display_name(prof_key):
    return PROFILE_DISPLAY_NAMES.get(str(prof_key).strip(), str(prof_key))

def get_asset_strategy_recommendation(symbol):
    sym = str(symbol).upper().strip()
    if sym in ['NQ=F', 'MNQ']:
        return {"label": "🟢 Validierter Prop-Leader", "konto_typ": "EOD-Futures Prop-Desk (MFFU / Tradeify)", "profil": "EOD-Futures Prop-Desk (MFFU / Tradeify)", "valid_profiles": ["apex_lock", "eod_futures"], "timeframe": "1h (15:30–20:30 MEZ)", "hinweis": "Micro Nasdaq (MNQ) im EOD-Futures Prop-Desk. Max-SL <= 62,5 Pkt. sowie EOD-Flatten 22:00 MEZ (16:00 ET) zwingend beachten."}
    elif sym in ['6E=F', 'M6E', '6E']:
        return {"label": "🟢 Validierter EOD-FX-Future (M6E)", "konto_typ": "EOD-Futures Prop-Desk (MFFU / Tradeify)", "profil": "EOD-Futures Prop-Desk (MFFU / Tradeify)", "valid_profiles": ["eod_futures"], "timeframe": "4h (13:00–18:00 MEZ)", "hinweis": "Micro Euro FX (M6E) im EOD-Futures Prop-Desk. Max-SL <= 0,0160 sowie EOD-Flatten 22:00 MEZ zwingend beachten."}
    elif sym in ['USDJPY=X', 'GBPUSD=X', 'JPY=X', 'GBP=X']:
        return {"label": "🟢 Validierter Forex-Swing", "konto_typ": "FTMO Prop-Desk (Forex Swing)", "profil": "Forex Swing-Runner (FTMO)", "valid_profiles": ["ftmo_swing"], "timeframe": "4h", "hinweis": "Strikte 5% Sizing-Regel vom Daily Loss. Freier Trendauslauf ohne tägliches EOD-Flatten (Wochenendschluss Fr 21:30 MEZ)."}
    elif sym == 'EURUSD=X':
        return {"label": "🟢 Validierter London/NY Overlap", "konto_typ": "FTMO Prop-Desk (Forex Swing)", "profil": "Forex Swing-Runner (FTMO)", "valid_profiles": ["ftmo_swing"], "timeframe": "1h (13:00–18:00 MEZ)", "hinweis": "Nur im 1h-Takt während der Überlappung handeln (4h empirisch ungeeignet)."}
    elif sym in ['CL=F', 'MCL']:
        return {"label": "🟢 Validierter Rohstoff (EOD-Futures & Privat-Swing)", "konto_typ": "EOD-Futures Prop-Desk (MFFU / Tradeify) ODER Privates Depot (CL=F)", "profil": "EOD-Futures Prop-Desk (MFFU / Tradeify) / Scale-Out Defensiv", "valid_profiles": ["apex_lock", "eod_futures", "commodity_scale", "apex_commodity_scale"], "timeframe": "4h (09:00–18:00 MEZ EOD-Futures ODER Mehrtages-Swing)", "hinweis": "Auf EOD-Futures (MFFU) als MCL (4h, Score >= 70, Max-SL <= 2,50, EOD-Flatten 22:00 MEZ). Im Privatdepot als Mehrtages-Swing handelbar."}
    elif sym in ['GC=F', 'MGC']:
        return {"label": "⚖️ Edelmetall-Swing (Privat-Alpha / EOD-Futures)", "konto_typ": "Privates Vermögenskonto / EOD-Futures Prop-Desk (MFFU)", "profil": "Rohstoff-Runner (Privat-Alpha)", "valid_profiles": ["commodity_alpha", "eod_futures"], "timeframe": "1h (London-Session 09:00–18:00 MEZ)", "hinweis": "Freier Trendlauf ohne Scale-Out. Auf EOD-Futures (MFFU) nur Setup B (1h, Score >= 65, Max-SL <= 25,0, EOD 22:00 MEZ) zugelassen."}
    elif any(ext in sym for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]):
        return {"label": "🪙 Krypto-DNA (Volatilitäts-Modus)", "konto_typ": "Privates Krypto-Portfolio (Bybit/IBKR)", "profil": "Home-Run Trend (Maximal-Alpha)", "valid_profiles": ["private_alpha"], "timeframe": "1d", "hinweis": "Streng für Prop-Trading verboten! Kein BE vor +1.5 R, weiter 3.5x ATR Trailing-Stop."}
    elif not sym.endswith("=F") and not sym.endswith("=X") and not sym.startswith("^"):
        return {"label": "🚀 Asymmetric Alpha (Home-Run)", "konto_typ": "Privates Vermögenskonto", "profil": "Defensiv-Swing (Teilgewinn ab +1.0 R)", "valid_profiles": ["defensive_swing", "prop_guard", "private_alpha"], "timeframe": "4h (RTH 15:30–22:00 MEZ)", "hinweis": "Setup B Trend-Pullback über EMA 200. 50% Teilgewinn ab +1.0 R zur Kapitalsicherung empfohlen."}
    else:
        return {"label": "⚪ Nicht im v1.0.0 Kernkader validiert", "konto_typ": "Beliebig / Sandbox", "profil": "Defensiv-Swing (Teilgewinn ab +1.0 R)", "valid_profiles": ["defensive_swing", "prop_guard"], "timeframe": "1d", "hinweis": "Setup nicht Teil der Kernvalidierung. Nur mit Vorsicht im Demomodus testen."}

def get_action_guideline(sym, score, a_class=""):
    sym_u = str(sym).upper().strip()
    a_cls_u = str(a_class).upper().strip()
    try:
        sc = float(score)
    except Exception:
        sc = 0.0

    if sym_u == "NQ=F":
        if sc >= 70:
            return "🛑 Überdehnungsfalle: Kein Blindkauf! Rechnerisch droht ein Panik-/Crash-Abverkauf (PF bricht historisch auf 0.91 ein). Aktion: Warten, bis der Score in den Korridor 60–65 abkühlt oder eine Kerze über dem Paniktief schließt."
        elif 60 <= sc < 70:
            return "🟢 Im Ziel-Korridor: Gesunder Pullback im Aufwärtstrend. Setup regelkonform handelbar."
        else:
            return "⚪ Kein Setup: Warten auf Korrektur in den Korridor 60–65."
    elif sym_u == "GC=F":
        if sc >= 70:
            return "ℹ️ Hohe Überdehnung: Bei Gold oft starke V-Rebounds. Aktion: Prüfen, ob Makro-Filter (EMA 200) intakt und Session aktiv (09:00–18:00 MEZ). Wenn ja -> Rebound-Chance mit engem Stop."
        elif 60 <= sc < 70:
            return "🟢 Im Ziel-Korridor: Setup regelkonform handelbar."
        else:
            return "⚪ Kein Setup: Markt neutral oder im Momentum. Auf Pullback warten."
    elif sym_u in ["CL=F", "MCL"]:
        if 65 <= sc <= 70:
            return "🟢 Im Ziel-Korridor: Sweet Spot für Mehrtages-Swing (Scale-Out Defensiv)."
        elif sc > 70:
            return "⚠️ Obere Grenze: Rebound weit gelaufen, nicht über 75 hinterherkaufen."
        else:
            return "⚪ Kein Setup: Warten auf Pullback in den Ziel-Korridor 65–70."
    elif sym_u in ["USDJPY=X", "GBPUSD=X", "EURUSD=X"] or "FOREX" in a_cls_u or sym_u.endswith("=X"):
        low_b, high_b = (65, 75) if sym_u == "EURUSD=X" else (60, 70)
        if low_b <= sc <= high_b:
            return "🟢 Im Ziel-Korridor: Range-/Trend-Pullback handelbar."
        elif sc > high_b:
            return "⚠️ Range-Ende: Nur mit Session-Bestätigung agieren."
        else:
            return "⚪ Kein Setup: Warten auf klares Signal."
    elif not ("=F" in sym_u or "=X" in sym_u or "DX-Y" in sym_u or any(ext in sym_u for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]) or a_cls_u in ["FUTURES", "ROHSTOFFE", "FOREX", "KRYPTO", "CRYPTO"]):
        if 65 <= sc <= 75:
            return "🟢 Im Ziel-Korridor (65–75): Gesunder Pullback an EMA 20 im Aufwärtstrend (Setup B)."
        elif sc < 65:
            return "⚪ Unter Ziel-Korridor (< 65): Warten auf klaren Pullback im Trend."
        else:
            return "🟢 Hohe Relative Stärke: Institutioneller Kaufdruck, Trendfolge ideal."
    else:
        if sc >= 60:
            return "🟢 Im Setup-Bereich."
        else:
            return "⚪ Kein Signal: Neutral."
#endregion

#region UI COMPONENTS
def format_dynamic_price(val, ticker="", is_invest=False):
    if val is None or pd.isna(val): return "0.00"
    abs_val = abs(val)
    sym_u = str(ticker).upper().strip()
    is_fx = sym_u.endswith("=X") or "DX-Y" in sym_u
    is_euro_fx = sym_u in ("6E=F", "M6E", "6E", "M6E=F")

    if is_invest and abs_val >= 1000.0:
        return f"{int(round(val))}"
    if abs_val >= 10.0:
        return f"{val:.2f}"
    elif abs_val >= 1.0:
        if is_euro_fx:
            return f"{val:.5f}"
        return f"{val:.4f}" if is_fx else f"{val:.3f}"
    elif abs_val >= 0.01:
        return f"{val:.5f}"
    else:
        return f"{val:.6f}"

def get_number_input_args(val, ticker=""):
    if val is None or pd.isna(val): return 0.01, "%.2f"
    abs_val = abs(val)
    sym_u = str(ticker).upper().strip()
    is_fx = sym_u.endswith("=X") or "DX-Y" in sym_u
    is_euro_fx = sym_u in ("6E=F", "M6E", "6E", "M6E=F")
    
    if abs_val >= 10.0: return 0.01, "%.2f"
    elif abs_val >= 1.0:
        if is_euro_fx: return 0.00005, "%.5f"
        return (0.0001, "%.4f") if is_fx else (0.001, "%.3f")
    elif abs_val >= 0.01: return 0.00001, "%.5f"
    else: return 0.000001, "%.6f"

def render_currency_metric(col, label, val, curr, fx, view_mode, ticker=""):
    is_inv = "Investition" in label
    
    if curr == "€" or curr == "EUR":
        val_str = format_dynamic_price(val, ticker, is_inv)
        col.metric(label, f"{val_str} €")
        return

    val_orig_str = format_dynamic_price(val, ticker, is_inv)
    val_eur_str = format_dynamic_price(val * fx, ticker, is_inv)

    val_orig = f"{val_orig_str} {curr}"
    val_eur = f"{val_eur_str} €"

    if view_mode == "Nur Bitpanda EUR (€)":
        col.metric(label, val_eur)
    elif view_mode == "Nur Original":
        col.metric(label, val_orig)
    else: # Duale Ansicht
        col.metric(label, val_orig, f"💶 ≈ {val_eur}", delta_color="off")
def render_dynamic_settings(title, config_section, fields_config, key_prefix="", expanded=False, reset_label=None, defaults_to_reset=None, extra_resets=None):
    with st.expander(f"⚙️ {title}", expanded=expanded):
        counter_key = f"counter_{key_prefix}{config_section}"
        if counter_key not in st.session_state: st.session_state[counter_key] = 0
        current_counter = st.session_state[counter_key]
        
        with st.form(key=f"form_{key_prefix}{config_section}_{current_counter}", border=False):
            cols = st.columns(len(fields_config))
            new_values = {}
            for i, field in enumerate(fields_config):
                with cols[i]:
                    current_val = st.session_state.config[config_section].get(field["key"], field["default"])
                    w_key = f"{key_prefix}{field['key']}_{current_counter}"
                    if field["type"] == "number":
                        new_values[field["key"]] = st.number_input(field["label"], value=float(current_val), step=field.get("step", 1.0), key=w_key, help=field.get("help"))
                    elif field["type"] == "radio":
                        new_values[field["key"]] = st.radio(field["label"], field["options"], index=field["options"].index(current_val) if current_val in field["options"] else 0, horizontal=True, key=w_key, help=field.get("help"))
            
            submit_btn = st.form_submit_button(f"💾 {title} speichern", use_container_width=True)
            if submit_btn:
                st.session_state.config[config_section].update(new_values)
                save_config(st.session_state.config)
                st.success("Gespeichert!")
                st.rerun()

        col_b1, col_b2 = st.columns(2)
        with col_b1:
            if st.button("❌ Änderungen verwerfen", key=f"discard_{key_prefix}{config_section}", use_container_width=True):
                st.session_state[counter_key] += 1
                st.rerun()
        with col_b2:
            if reset_label and defaults_to_reset is not None:
                if st.button(reset_label, key=f"reset_{key_prefix}{config_section}", use_container_width=True):
                    st.session_state.config[config_section] = defaults_to_reset.copy()
                    if extra_resets:
                        for ex_key, ex_val in extra_resets.items(): st.session_state.config[ex_key] = ex_val.copy()
                    save_config(st.session_state.config)
                    st.session_state[counter_key] += 1
                    st.rerun()

def render_management_panel(target_list_key, show_sectors=False):
    st.subheader("🛠️ Verwaltung" + (" & Sektoren" if show_sectors else " der Watchlist"))
    col_v1, col_v2 = st.columns(2) if show_sectors else (None, st.columns(1)[0])
    
    if show_sectors:
        with col_v1:
            with st.expander("📂 Sektoren verwalten", expanded=False):
                new_sec = st.text_input("Neuer Sektor (Freitext):")
                if st.button("➕ Sektor hinzufügen") and new_sec:
                    if new_sec not in st.session_state.config["global_settings"].get("custom_sectors", []):
                        st.session_state.config["global_settings"].setdefault("custom_sectors", []).append(new_sec)
                        save_config(st.session_state.config); st.rerun()
                cust_secs = st.session_state.config["global_settings"].get("custom_sectors", [])
                del_sec = st.selectbox("Sektor löschen:", ["- Auswählen -"] + cust_secs)
                if st.button("🗑️ Sektor löschen") and del_sec != "- Auswählen -":
                    st.session_state.config["global_settings"]["custom_sectors"].remove(del_sec)
                    save_config(st.session_state.config); st.rerun()

    target_col = col_v2 if show_sectors else col_v1
    with target_col if target_col else st.container():
        with st.expander("🗑️ Ticker aus Liste entfernen", expanded=False):
            if st.session_state.config[target_list_key]:
                del_opt = {f"{t['symbol']} ({t['name']})": t['symbol'] for t in st.session_state.config[target_list_key]}
                to_delete = st.multiselect("Wähle Wertpapiere:", list(del_opt.keys()), key=f"del_{target_list_key}")
                if st.button("🗑️ Ausgewählte löschen", type="primary", key=f"btn_del_{target_list_key}") and to_delete:
                    syms_del = [del_opt[i] for i in to_delete]
                    st.session_state.config[target_list_key] = [t for t in st.session_state.config[target_list_key] if t["symbol"] not in syms_del]
                    save_config(st.session_state.config); st.rerun()

def render_search_bar(config_key, is_tab1=False):
    st.subheader("🔍 Neues Wertpapier hinzufügen")
    c_search, c_btn = st.columns([3, 1])
    with c_search: sq = st.text_input("Name, Stichwort oder Ticker eingeben:", key=f"search_{config_key}")
    suggestions = []
    if sq and len(sq.strip()) >= 2:
        sq_clean = sq.lower().replace(" ", "")
        
        # 1. Lokale Sektoren/Universen durchsuchen (z.B. "Cybersecurity")
        for tag, tag_data in st.session_state.config.get("scan_universes", {}).items():
            if sq_clean in tag.lower().replace(" ", ""):
                suggestions.append((f"TAG:{tag}", f"Sektor: {tag}", f"📁 Ganze Liste: {tag} ({len(tag_data.get('tickers', []))} Ticker)"))
                
        # 2. Yahoo Finance Suche (Freitext, ISIN, Ticker)
        try:
            # Vollständiger Browser-Header, damit Yahoo die Anfrage nicht blockiert
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
            resp = requests.get(f"https://query2.finance.yahoo.com/v1/finance/search?q={sq.strip()}&quotesCount=20", headers=headers, timeout=5)
            if resp.status_code == 200:
                seen = set()
                for q in resp.json().get("quotes", []):
                    sym = q.get("symbol")
                    if not sym or sym in seen: continue
                    seen.add(sym)
                    name = q.get("longname") or q.get("shortname") or sym
                    suggestions.append((sym, name, f"{name} ({sym}) — {q.get('exchDisp', '')}"))
        except: pass
            
    chosen_sym, chosen_name = None, None
    if suggestions:
        opt_dict = {lbl: (sym, name) for sym, name, lbl in suggestions}
        chosen_sym, chosen_name = opt_dict[st.selectbox("Treffer:", list(opt_dict.keys()), key=f"sel_{config_key}")]
        
    with c_btn:
        st.write(""); st.write("")
        if st.button("➕ Hinzufügen", use_container_width=True, key=f"add_{config_key}") and chosen_sym:
            if config_key not in st.session_state.config: st.session_state.config[config_key] = []
            
            if chosen_sym.startswith("TAG:"):
                tag_name = chosen_sym.replace("TAG:", "")
                tickers_to_add = st.session_state.config.get("scan_universes", {}).get(tag_name, {}).get("tickers", [])
                added = 0
                for t in tickers_to_add:
                    if not any(existing["symbol"] == t["symbol"] for existing in st.session_state.config[config_key]):
                        new_entry = {"symbol": t["symbol"], "name": t.get("name", t["symbol"])}
                        if is_tab1: new_entry.update({"sector": tag_name, "risk_class": "Wachstum/Aggressiv", "use_custom": False, "custom_rsi_buy": st.session_state.config["global_settings"]["rsi_aggressiv"], "custom_rsi_sell": st.session_state.config["global_settings"]["rsi_sell_aggressiv"]})
                        if config_key == "lab_tickers": new_entry.update({"account": 10000.0, "risk": 1.0})
                        st.session_state.config[config_key].append(new_entry)
                        added += 1
                if added > 0:
                    save_config(st.session_state.config)
                    st.success(f"✅ {added} Ticker aus '{tag_name}' hinzugefügt!")
                    st.rerun()
                else:
                    st.info("ℹ️ Alle Ticker dieser Liste sind bereits vorhanden.")
            else:
                if not any(t["symbol"] == chosen_sym for t in st.session_state.config[config_key]):
                    try:
                        test_interval = "1wk" if is_tab1 else "1d"
                        test_df = yf.Ticker(chosen_sym).history(period="6mo", interval=test_interval)
                        if test_df.empty or "Close" not in test_df.columns or len(test_df["Close"].dropna()) < 20:
                            st.error(f"⚠️ Zu wenig Kursdaten für '{chosen_sym}' (mind. 20 Perioden für RSI/MAs benötigt). Bitte wähle z. B. XETRA (.DE) statt illiquider Regionalbörsen.")
                        else:
                            new_entry = {"symbol": chosen_sym, "name": chosen_name}
                            if is_tab1: new_entry.update({"sector": "Standard", "risk_class": "Wachstum/Aggressiv", "use_custom": False, "custom_rsi_buy": st.session_state.config["global_settings"]["rsi_aggressiv"], "custom_rsi_sell": st.session_state.config["global_settings"]["rsi_sell_aggressiv"]})
                            if config_key == "lab_tickers": new_entry.update({"account": 10000.0, "risk": 1.0})
                            st.session_state.config[config_key].append(new_entry)
                            save_config(st.session_state.config)
                            st.toast(f"✅ {chosen_sym} erfolgreich hinzugefügt!", icon="✅")
                            st.rerun()
                    except Exception:
                        st.error(f"⚠️ Abruffehler für '{chosen_sym}'. Bitte prüfe das Kürzel.")

def render_macro_weather():
    with st.expander("🌍 Globales Marktwetter & Trend-Radar", expanded=False):
        res, b_count, sent, box_type, advice = get_macro_status()
        
        if not res:
            st.warning("Marktdaten konnten aktuell nicht geladen werden.")
            return
            
        # Krypto mit Währung, Indizes mit 'Pkt.'
        curr_map = {"S&P 500": "Pkt.", "Nasdaq 100": "Pkt.", "SMI": "Pkt.", "DAX": "Pkt.", "Bitcoin": "USD"}
        cols = st.columns(5)
        for idx, (name, data) in enumerate(res.items()):
            with cols[idx]:
                c_str = curr_map.get(name, "")
                st.metric(label=name, value=f"{data['price']:,.2f} {c_str}".strip(), delta=data['trend'], delta_color="off")
        
        st.write("") # Kleiner Abstand
        has_news, news_title, news_time, news_warn = get_economic_calendar()
        if has_news:
            st.warning(f"⚠️ **Wirtschaftskalender-Alarm:** Heute um {news_time} – **{news_title}**! {news_warn}")
        else:
            st.caption(f"🟢 **Wirtschaftskalender:** {news_title} für heute gemeldet. {news_warn}")
        if box_type == "success": st.success(f"**Gesamt-Sentiment: {sent}** | {advice}")
        elif box_type == "warning": st.warning(f"**Gesamt-Sentiment: {sent}** | {advice}")
        else: st.error(f"**Gesamt-Sentiment: {sent}** | {advice}")

#endregion

# --- NEU: Marktwetter aufrufen ---
render_macro_weather()

with st.expander("📖 Schnellstart-Anleitung & Kader-Spickzettel", expanded=False):
    st.markdown("""
    ### 🚀 In 4 Schritten zum Trade
    * **Schritt 1:** Marktwetter & Wirtschaftskalender prüfen (Sperre/Pause bei High-Impact Events wie CPI/FOMC/NFP beachten).
    * **Schritt 2:** Signal im passenden Tab suchen (Ampel 🟢 = Handlungsfreigabe):
      * LONG: 🔵 🔄 Long (Reversal) [Setup A] | 🔷 ⚡ Long (Trend) [Setup B]
      * SHORT: 🟣 🔄 Short (Reversal) [Setup A] | 🟪 ⚡ Short (Trend) [Setup B]
    * **Schritt 3:** In der Tabelle die Checkbox '🛒 Order' aktivieren -> Stückzahl, Stop-Loss und Take-Profit in der linken Seitenleiste ablesen und manuell im Broker ausführen. *(Vor dem Einbuchen neuer Einzeltitel ins Depot ist ein 5-Jahres-Walk-Forward-Check im Strategie-Labor mit OOS-PF >= 1.40 Pflicht.)*
    * **Schritt 4:** Klick auf '📝 Trade einloggen' -> Die Überwachung der Position (Netto-BE, Trailing-Stop, Stufen-Chandelier) erfolgt vollautomatisch durch den Telegram-Copiloten.

    ---
    ### 📋 Master-Kader & Profil-Spickzettel (Welches Setup wohin gehört)
    **🏢 Fremdkapital / Prop-Challenges (tax_category: prop_firm):**
    * **FTMO Swing (80k / 100k) (Majors):** Ticker `USDJPY=X` & `GBPUSD=X` (4h) | Profil: **Forex Swing-Runner (ftmo_swing)** mit 5% Daily-Loss Sizing.
    * **FTMO Swing (80k / 100k) (EURUSD):** Ticker `EURUSD=X` (1h, London/NY-Overlap 13:00–18:00 MEZ) | Setup A (Reversal, Score ≥ 70) | Profil: **Forex Swing-Runner (ftmo_swing)** mit 5% Daily-Loss Sizing. (Strikte Kernliquidität beachten!)
    * **MFFU 100k EOD:** Ticker `M6E` (4h, Max-SL ≤ 0,0160), `MGC` (1h, nur Setup B, Max-SL ≤ 25,0), `MCL` (4h, Max-SL ≤ 2,50), `MNQ` (1h, Max-SL ≤ 62,5) | EOD-Flatten 22:00 MEZ | Profil: **EOD-Futures Prop-Desk (eod_futures)** | Gänge: `EVAL_TURBO` 0,35 % / `FUNDED_SHIELD` 0,25 %.

    **👤 Privates Cashflow- & Alpha-Depot (tax_category: private):**
    * **High-Beta Tech & Growth (z.B. NVDA, PLTR, AAPL auf 4h, RTH 15:30–22:00 MEZ):** Ausschließlich Setup B Trend-Pullbacks über EMA 200. Profil: **Defensiv-Swing (defensive_swing)** für frühe Gewinnsicherung (+1.0 R) oder **Home-Run Trend (private_alpha)** für freie Mega-Trends.
    * **Träge Dividendentitel & Low-Beta (ATR < 1.8%):** Automatisch gesperrt. Binden totes Kapital und sind für unser Swing-System ungeeignet.
    * **Rohöl (CL=F auf 4h, Pit-Session 14:30–20:30 MEZ):** Profil **Scale-Out Defensiv (Rohstoff-Swing)** – Exklusiv für Mehrtages-Swings im privaten Depot.
    * **Gold (GC=F auf 1h, London/NY 09:00–18:00 MEZ):** Profil **Rohstoff-Runner (Privat-Alpha)** (volle Swings, kein TP-Deckel).

    ⚠️ **Wichtiger Grundsatz zu Score-Werten (Ziel-Korridor-Disziplin):**
    Bei Index- und Rohstoff-Futures bedeutet ein höherer Score nicht automatisch mehr Sicherheit! Werte über dem Ziel-Korridor (z. B. NQ=F >= 70) deuten oft auf panikartige Überdehnungen / fallende Messer hin. Halte dich strikt an die validierten Ziel-Korridore.

    | Asset | Ziel-Korridor | Bei Score >= 70 | Markt-Bedeutung | Konkrete Aktion |
    | :--- | :--- | :--- | :--- | :--- |
    | **NQ=F (Nasdaq)** | **55 – 65** | 🛑 Zu heiß | Panik-Abverkauf / Crash-Gefahr | **Warten**, bis Kurs sich beruhigt |
    | **CL=F (Rohöl)** | **65 – 75** | 🟢 Sweet Spot | Mehrtages-Swing im Trend (4h) | **Einstieg mit 50% Scale-Out ab +1.0 R** |
    | **GC=F (Gold)** | **60 – 65** | ℹ️ Rebound | Flummi-Effekt nach oben möglich | Kaufen, wenn Makro-Ampel grün |
    | **Forex (4h)** | **60 – 70** | ⚠️ Band-Ende | Währung stößt an Grenzen | Vorsicht vor Rücksetzern |
    | **Aktien (4h)** | **65 – 75** | 🟢 Ideal! | Gesunder Trend-Pullback im Bullenmarkt (Setup B) | **Kauf-Signal mit Teilgewinn bei +1.0 R** |
    """)
    st.info("ℹ️ Krypto-DNA (BTC/ETH/SOL): Befindet sich für v1.0.0 im experimentellen Labor-Modus (Phase 7). Reiner Handelsempfehlungs-Fokus liegt auf Futures, Rohstoffen, Forex und US-Aktien.")
    with st.expander("ℹ️ Warum ein höherer Score nicht immer besser ist", expanded=False):
        st.caption("• Indizes & Rohstoffe besitzen keine 'Relative Stärke' gegen sich selbst. Ein Score über 70 entsteht hier nur durch extreme Panik-Verkäufe (fallende Messer).\n\n• Aktien hingegen erhalten bis zu 30 Bonuspunkte für Relative Stärke gegenüber dem Gesamtmarkt. Ein hoher Score beweist hier echtes institutionelles Kaufinteresse.")

#region SIDEBAR (Risk Management & Order Desk)
with st.sidebar:
    if st.session_state.get("_pending_sidebar_account"):
        st.session_state["sidebar_lab_account_selector"] = st.session_state.pop("_pending_sidebar_account")
    
    st.markdown(f"👤 **Eingeloggt als:** {st.session_state.username} ({st.session_state.role})")
    if st.button("🚪 Logout", use_container_width=True):
        purge_session_state()
        st.rerun()
    st.markdown("---")
    with st.expander("👤 Kontosicherheit (Passwort ändern)", expanded=False):
        with st.form("pwd_change_form"):
            st.markdown("""
            <input style="display:none" type="text" name="fake_username"/>
            <input style="display:none" type="password" name="fake_password"/>
            """, unsafe_allow_html=True)
            
            show_pwd_sidebar = st.checkbox("👁️ Passwörter im Klartext anzeigen", key="show_pwd_sb")
            pw_input_type = "default" if show_pwd_sidebar else "password"
            
            old_pw = st.text_input("Aktuelles Passwort", type=pw_input_type)
            new_pw1 = st.text_input("Neues Passwort", type=pw_input_type)
            new_pw2 = st.text_input("Neues Passwort wiederholen", type=pw_input_type)
            
            if st.form_submit_button("💾 Passwort speichern", use_container_width=True):
                with open(AUTH_FILE, "r", encoding="utf-8") as f:
                    creds = json.load(f)
                
                stored_hash = creds.get(st.session_state.username, "")
                is_correct, _ = verify_password(old_pw, stored_hash)
                
                if not is_correct:
                    st.error("⚠️ Das aktuelle Passwort ist falsch.")
                elif len(new_pw1) < 6:
                    st.error("⚠️ Das neue Passwort muss mindestens 6 Zeichen lang sein.")
                elif new_pw1 != new_pw2:
                    st.error("⚠️ Die neuen Passwörter stimmen nicht überein.")
                else:
                    creds[st.session_state.username] = hash_password(new_pw1)
                    with open(AUTH_FILE, "w", encoding="utf-8") as f:
                        json.dump(creds, f, indent=4)
                    st.success("✅ Passwort erfolgreich geändert!")
    with st.expander("📲 Telegram-Benachrichtigungen verknüpfen", expanded=False):
        pf_path = get_user_file("user_profile.json")
        u_data = {}
        if os.path.exists(pf_path):
            with open(pf_path, "r", encoding="utf-8") as f:
                u_data = json.load(f)
                
        tg_chat_id = str(u_data.get("telegram_chat_id", "")).strip()
        
        if tg_chat_id and tg_chat_id != "None":
            st.markdown(f"**Status:** 🟢 Verknüpft (***{tg_chat_id[-4:]})")
            if st.button("❌ Verknüpfung trennen", use_container_width=True):
                u_data["telegram_chat_id"] = ""
                with open(pf_path, "w", encoding="utf-8") as f:
                    json.dump(u_data, f, indent=4)
                st.rerun()
        else:
            st.markdown("**Status:** ⚪ Nicht verknüpft")
            st.markdown("""
            **Anleitung:**
            1. Starte den Bot in Telegram mit `/start`.
            2. Ermittle deine numerische Chat-ID (z. B. via @userinfobot).
            3. Trage deine ID ein und sende einen Test-Ping.
            """)
            
            with st.form("tg_link_form"):
                input_tg_chat_id = st.text_input("Deine Telegram Chat-ID", placeholder="z. B. 123456789", key="input_tg_chat_id")
                if st.form_submit_button("📲 Test-Nachricht senden & verknüpfen", use_container_width=True):
                    cleaned_id = str(input_tg_chat_id).strip()
                    if not re.match(r"^-?\d+$", cleaned_id):
                        st.error("⚠️ Ungültiges Format. Die Chat-ID darf nur aus Ziffern bestehen.")
                    else:
                        id_already_used = False
                        for user_dir_name in os.listdir(USERS_DIR):
                            if user_dir_name == st.session_state.username:
                                continue
                            check_pf_path = os.path.join(USERS_DIR, user_dir_name, "user_profile.json")
                            if os.path.exists(check_pf_path):
                                try:
                                    with open(check_pf_path, "r", encoding="utf-8") as f_check:
                                        chk_data = json.load(f_check)
                                        if str(chk_data.get("telegram_chat_id", "")).strip() == cleaned_id:
                                            id_already_used = True
                                            break
                                except Exception:
                                    pass
                        
                        if id_already_used:
                            st.error("⚠️ Diese Chat-ID ist bereits mit einem anderen Benutzerkonto verknüpft.")
                        else:
                            bot_token = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or os.getenv("BOT_TOKEN")
                            if not bot_token:
                                st.error("⚠️ Kein Bot-Token auf dem Server konfiguriert.")
                            else:
                                url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
                                payload = {
                                    "chat_id": cleaned_id, 
                                    "text": "✅ <b>INVARIX — Verifikation erfolgreich!</b>\nDein Telegram-Kanal ist nun sicher mit deinem Konto verknüpft.", 
                                    "parse_mode": "HTML"
                                }
                                try:
                                    import requests, time
                                    resp = requests.post(url, json=payload, timeout=3.0)
                                    if resp.status_code == 200:
                                        u_data["telegram_chat_id"] = cleaned_id
                                        with open(pf_path, "w", encoding="utf-8") as f_save:
                                            json.dump(u_data, f_save, indent=4)
                                        st.success("✅ Verifikation erfolgreich! Chat-ID gespeichert.")
                                        time.sleep(1.5)
                                        st.rerun()
                                    elif resp.status_code == 403:
                                        st.error("🛑 Telegram-Fehler (403 Forbidden): Du hast den Bot noch nicht gestartet! Bitte öffne den Bot zuerst in Telegram und drücke auf 'Start' / sende /start. Wiederhole danach den Test.")
                                    elif resp.status_code == 400:
                                        st.error("⚠️ Telegram-Fehler (400 Bad Request): Ungültige Chat-ID oder Chat nicht gefunden.")
                                    else:
                                        st.error(f"❌ Unerwarteter Telegram-Fehler (HTTP {resp.status_code}): {resp.text}")
                                except Exception as ex:
                                    st.error(f"❌ Verbindungsfehler zu Telegram: {ex}")
    if st.session_state.role == "admin":
        admin_bypass = st.checkbox("🔓 Admin: Poka-Yoke Sperren umgehen", key="admin_poka_bypass", value=st.session_state.get("admin_poka_bypass", False))
        if admin_bypass:
            st.warning("⚠️ **Admin-Bypass aktiv:** Poka-Yoke Schutzschilde umgangen.")
    else:
        st.session_state["admin_poka_bypass"] = False
    has_news, news_title, news_time, news_warn = get_economic_calendar()
    if has_news:
        st.error(f"🛑 **Markt-Warnung:** Heute um {news_time} stehen '{news_title}' an. Erhöhtes Slippage-Risiko für alle Orders!")
    else:
        st.success("🟢 **Markt-Radar:** Keine High-Impact US-Termine heute.")

    st.markdown("---")
    
    def normalize_apex_core_symbol(sym):
        if not sym: return None
        s = str(sym).upper().replace(" ", "")
        if s.endswith("=F"): s = s[:-2]
        if s in ["NQ", "MNQ"]: return "MNQ"
        if s in ["CL", "MCL"]: return "MCL"
        return None

    def normalize_futures_micro_symbol(sym):
        if not sym: return None
        s = str(sym).upper().replace(" ", "")
        if s.endswith("=F"): s = s[:-2]
        if s in ["NQ", "MNQ"]: return "MNQ"
        if s in ["CL", "MCL"]: return "MCL"
        if s in ["GC", "MGC"]: return "MGC"
        if s in ["6E", "M6E"]: return "M6E"
        return None

    # Helfer zum Abrufen der aktuellen Order-Daten (Tab-unabhängig)
    def get_global_order_data():
        user_perms = get_effective_permissions(st.session_state.username, st.session_state.role)
        if not user_perms.get("can_prop", False):
            st.session_state["active_futures_order"] = None
            if st.session_state.get("inbox_order_payload"):
                sym = str(st.session_state["inbox_order_payload"].get("symbol", "")).upper()
                cme_list = ["MNQ", "MES", "MYM", "M2K", "MCL", "MGC", "SIL", "QG", "MHG", "M6E", "NQ", "ES", "YM", "RTY", "CL", "GC", "SI", "NG", "HG", "6E"]
                if sym.endswith("=F") or sym.endswith("=X") or "DX-Y" in sym or sym in cme_list or normalize_futures_micro_symbol(sym) is not None:
                    st.session_state["inbox_order_payload"] = None

        if st.session_state.get("inbox_order_payload"):
            sig = st.session_state["inbox_order_payload"]
            sym = str(sig.get("symbol", "")).strip()
            
            sig_id = str(sig.get("id", f"{sym}_{sig.get('timestamp', '')}_{sig.get('current_price', '')}"))
            
            if st.session_state.get("_last_inbox_sig_id") != sig_id:
                st.session_state["_last_inbox_sig_id"] = sig_id
                st.session_state["active_order_ticker"] = None
                st.session_state["active_futures_order"] = None
                
            # Poka-Yoke: Wenn der Nutzer aktiv einen anderen Ticker in der Tabelle wählt, Inbox-Payload freigeben
            active_check = st.session_state.get("active_futures_order") or st.session_state.get("active_order_ticker")
            if active_check and active_check != sym:
                st.session_state["inbox_order_payload"] = None
                st.session_state["_last_inbox_sig_id"] = None
            else:
                is_short = sig.get("direction", "").upper() == "SHORT"
                cp = float(sig.get("current_price", 0.0))
                sl = float(sig.get("sl_price", 0.0))
                tp = float(sig.get("tp_price", 0.0))
                score = float(sig.get("score", 70))
                setup = sig.get("setup", "")
                
                is_fx = sym.upper().endswith("=X") or "DX-Y" in sym.upper()
                is_fut = "=F" in sym.upper() or sym.upper() in ["MNQ", "MES", "MYM", "M2K", "M6E", "MGC", "MCL", "QG", "SIL", "6E"] or normalize_futures_micro_symbol(sym) is not None
                desk_type = "prop" if (is_fx or is_fut) else "swing"
                a_class = "Forex" if is_fx else ("Futures" if is_fut else "Aktien")
                
                dist_val = abs(cp - sl)
                dist_str = f"{dist_val * 100:.1f} Pips" if "JPY" in sym.upper() else (f"{dist_val * 10000:.1f} Pips" if is_fx else (f"{dist_val:.4f} Pkt." if dist_val < 1.0 else f"{dist_val:.2f} Pkt."))
                
                fb_atr = max(1.0, dist_val * 0.5)
                atr_val = float(sig.get("atr", fb_atr))
                
                row_data = {
                    "Ticker": sym,
                    "Name": sig.get("name") or f"{sym} (Co-Pilot)",
                    "Klasse": a_class,
                    "Signal": ("🟣 " if is_short else "🟢 ") + f"⚡ {'Short' if is_short else 'Long'} (Trend)",
                    "Ampel": "🟣 Short" if is_short else "🟢 Long",
                    "Kurs": format_dynamic_price(cp, sym),
                    "Stop Loss": format_dynamic_price(sl, sym),
                    "Take Profit": format_dynamic_price(tp, sym),
                    "Stop Loss (SL)": format_dynamic_price(sl, sym),
                    "Take Profit (TP)": format_dynamic_price(tp, sym),
                    "SL": sl, "TP": tp,
                    "ATR": atr_val,
                    "_raw_cp": cp, "_raw_sl": sl, "_raw_tp": tp,
                    "_raw_is_short": is_short,
                    "_raw_name": f"{sym} (Signal)",
                    "_raw_qty": 0,
                    "Sort_Score": score,
                    "Master-Score": f"{'🟣' if is_short else '🟢'} {int(score)}/100",
                    "Säulen-Details": "EMA200:15 MACD:10 Vol:10",
                    "DNA": f"[{a_class.upper()}] 🚀 High-Beta Growth",
                    "Abstand": dist_str
                }
                return sym, row_data, desk_type

        if st.session_state.get("active_order_ticker"):
            sym = st.session_state.active_order_ticker
            if "scanner_results" in st.session_state and not st.session_state.scanner_results.empty:
                df = st.session_state.scanner_results
                if sym in df["Ticker"].values: return sym, df[df["Ticker"] == sym].iloc[0], "swing"
            if "watchlist_results" in st.session_state and not st.session_state.watchlist_results.empty:
                df_w = st.session_state.watchlist_results
                if sym in df_w["Ticker"].values: return sym, df_w[df_w["Ticker"] == sym].iloc[0], "swing"
        if st.session_state.get("active_futures_order"):
            sym = st.session_state.active_futures_order
            if st.session_state.get("futures_scan_results"):
                df = pd.DataFrame(st.session_state.futures_scan_results["tb_data"])
                if sym in df["Ticker"].values: return sym, df[df["Ticker"] == sym].iloc[0], "prop"
            if "prop_watchlist_results" in st.session_state and not st.session_state.prop_watchlist_results.empty:
                df_pw = st.session_state.prop_watchlist_results
                if sym in df_pw["Ticker"].values: return sym, df_pw[df_pw["Ticker"] == sym].iloc[0], "prop"
        return None, None, None

    active_sym, row_data, desk_type = get_global_order_data()
    if not desk_type:
        # ZUSTAND A: RUHEZUSTAND
        st.info("👈 Wähle in der Tabelle eines Scanners die Checkbox '🛒 Order' aus, um den automatischen Positions- und Risiko-Rechner zu laden.")
    
    else:
        # INBOX-PREFILL & ENTPRELLUNG: Werte überschreiben, bevor sie ans UI / RESONO fließen
        if hasattr(row_data, "to_dict"):
            row_data = row_data.to_dict()
        elif not isinstance(row_data, dict):
            row_data = dict(row_data)

        if st.session_state.get("inbox_prefill_active", False):
            inbox_data = st.session_state.get("inbox_prefill_data", {})
            
            # Ticker-Vergleich mit Micro-Futures-Toleranz (4er-Micro-Kader: MNQ, MCL, MGC, M6E)
            sig_s = str(inbox_data.get("symbol", "")).upper().strip()
            act_s = str(active_sym).upper().strip()
            n_sig = normalize_futures_micro_symbol(sig_s)
            n_act = normalize_futures_micro_symbol(act_s)
            sym_match = (sig_s == act_s) or (n_sig is not None and n_sig == n_act)
            
            if sym_match:
                is_short_inbox = (inbox_data.get("direction", "").upper() == "SHORT")
                
                # Swing-Desk Keys überschreiben
                row_data['Ampel'] = "🟣 Short" if is_short_inbox else "🟢 Long"
                row_data['Kurs'] = str(inbox_data.get("current_price", row_data.get('Kurs', '0')))
                row_data['Stop Loss (SL)'] = str(inbox_data.get("sl_price", row_data.get('Stop Loss (SL)', 0)))
                row_data['Take Profit (TP)'] = str(inbox_data.get("tp_price", row_data.get('Take Profit (TP)', 0)))
                row_data['SL'] = float(inbox_data.get("sl_price", row_data.get('SL', 0)))
                row_data['TP'] = float(inbox_data.get("tp_price", row_data.get('TP', 0)))
                
                # Prop-Desk Keys überschreiben
                row_data['_raw_is_short'] = is_short_inbox
                row_data['_raw_cp'] = float(inbox_data.get("current_price", row_data.get('_raw_cp', 0)))
                row_data['_raw_sl'] = float(inbox_data.get("sl_price", row_data.get('_raw_sl', 0)))
                row_data['_raw_tp'] = float(inbox_data.get("tp_price", row_data.get('_raw_tp', 0)))
                
                if "score" in inbox_data:
                    row_data['Sort_Score'] = float(inbox_data["score"])
                    
            # Flag transaktional zurücksetzen (Entprellung, Poka-Yoke)
            st.session_state["inbox_prefill_active"] = False

    if desk_type == "swing":
        # ZUSTAND B: SWING-DESK (Aktien & Krypto)
        st.header("📋 Broker-Order-Desk (Aktien & Krypto)")
        if st.button("🗑️ Order-Desk leeren / Auswahl aufheben", use_container_width=True, key="global_clear_swing"):
            st.session_state.active_order_ticker = None
            st.session_state.active_futures_order = None
            st.session_state["inbox_order_payload"] = None
            st.session_state["_last_inbox_sig_id"] = None
            st.toast("Order-Desk geleert.", icon="ℹ️")
            st.rerun()
            
        acc_opts_sidebar = {acc["name"]: acc_id for acc_id, acc in st.session_state.config.get("lab_accounts", {}).items()}
        if not acc_opts_sidebar: acc_opts_sidebar = {"Standard Portfolio": "default"}
        def_acc_id_sb = st.session_state.get("active_lab_account", list(acc_opts_sidebar.values())[0])
        def_acc_name_sb = next((n for n, idx in acc_opts_sidebar.items() if idx == def_acc_id_sb), list(acc_opts_sidebar.keys())[0])
        
        konto_options = list(acc_opts_sidebar.keys()) + ["[Manuell / Sandbox-Demo]"]
        if def_acc_name_sb not in konto_options: def_acc_name_sb = konto_options[0]
        
        sel_acc_name = st.selectbox("Ziel-Konto:", konto_options, index=konto_options.index(def_acc_name_sb), key="sidebar_lab_account_selector")
        
        if sel_acc_name != "[Manuell / Sandbox-Demo]" and sel_acc_name in acc_opts_sidebar:
            chosen_acc_id = acc_opts_sidebar[sel_acc_name]
            if st.session_state.get("active_lab_account") != chosen_acc_id:
                st.session_state.active_lab_account = chosen_acc_id
                st.session_state["_last_synced_lab_account"] = chosen_acc_id

        temp_config = json.loads(json.dumps(st.session_state.config))
        is_sandbox_swing = (sel_acc_name == "[Manuell / Sandbox-Demo]")
        
        if is_sandbox_swing:
            st.warning("💡 **Sandbox-Modus:** Reine Kalkulation zur Demonstration. Das Einbuchen in Konten ist gesperrt.")
            c_sb1, c_sb2 = st.columns(2)
            sandbox_cap = c_sb1.number_input("Kontokapital (€)", value=10000.0, step=1000.0, key=f"sb_cap_swing_{active_sym}")
            sandbox_risk_mode = c_sb2.selectbox("Risiko-Modus", ["Festes Euro-Risiko (€)", "Prozentuales Konto-Risiko (%)", "Feste Investition (€)"], key=f"sb_mode_swing_{active_sym}")
            sandbox_risk_val = st.number_input("Wert (€ oder %)", value=100.0 if "Euro" in sandbox_risk_mode or "Investition" in sandbox_risk_mode else 1.0, step=10.0 if "Euro" in sandbox_risk_mode or "Investition" in sandbox_risk_mode else 0.1, key=f"sb_val_swing_{active_sym}")
            
            temp_config["global_settings"]["account_size"] = sandbox_cap
            temp_config["global_settings"]["risk_mode"] = sandbox_risk_mode
            if "Euro" in sandbox_risk_mode:
                temp_config["global_settings"]["risk_eur"] = sandbox_risk_val
            elif "Prozentual" in sandbox_risk_mode:
                temp_config["global_settings"]["risk_pct"] = sandbox_risk_val
            else:
                temp_config["global_settings"]["fixed_investment"] = sandbox_risk_val
            temp_config["global_settings"]["prop_guard"] = False
            acc_prof_sb = "sandbox"
            fee_mode_str = st.session_state.config.get("global_settings", {}).get("fee_mode", "Keine Gebühren / Raw")
            temp_config["global_settings"]["fee_mode"] = fee_mode_str
        else:
            sel_acc_id = acc_opts_sidebar[sel_acc_name]
            sel_acc_data = st.session_state.config.get("lab_accounts", {}).get(sel_acc_id, {})
            acc_prof_sb = sel_acc_data.get("exit_profile", "prop_guard")
            start_cap = float(sel_acc_data.get("account_size", 10000.0))
            
            df_j_all = load_trade_journal()
            df_j_acc = df_j_all[df_j_all['account_name'] == sel_acc_name] if not df_j_all.empty else pd.DataFrame()
            df_j_closed_sb = df_j_acc[df_j_acc['status'] == 'CLOSED'] if not df_j_acc.empty else pd.DataFrame()
            deposits_sb = df_j_closed_sb[df_j_closed_sb['setup_type'] == 'DEPOSIT']['pnl_eur'].sum() if not df_j_closed_sb.empty else 0.0
            withdrawals_sb = abs(df_j_closed_sb[df_j_closed_sb['setup_type'] == 'WITHDRAWAL']['pnl_eur'].sum()) if not df_j_closed_sb.empty else 0.0
            effective_base_sb = start_cap + deposits_sb - withdrawals_sb
            realized_pnl = df_j_closed_sb[~df_j_closed_sb['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL'])]['pnl_eur'].sum() if not df_j_closed_sb.empty else 0.0
            bound_capital = df_j_acc[df_j_acc['status'] == 'OPEN']['invest_eur'].sum() if not df_j_acc.empty else 0.0
            free_cash = max(0.0, effective_base_sb + realized_pnl - bound_capital)
            
            fee_mode_str = sel_acc_data.get("broker_profile") or sel_acc_data.get("fee_mode") or st.session_state.config.get("global_settings", {}).get("fee_mode", "Keine Gebühren / Raw")
            st.caption(f"🏦 Verfügbares freies Kapital: **{free_cash:,.2f} €** (Konto: {sel_acc_name} | Profil: {get_profile_display_name(acc_prof_sb)} | Broker: {fee_mode_str})")
            
            temp_config["global_settings"]["account_size"] = free_cash
            temp_config["global_settings"]["risk_pct"] = sel_acc_data.get("risk_pct", 1.0)
            temp_config["global_settings"]["risk_mode"] = "Prozentuales Konto-Risiko (%)"
            temp_config["global_settings"]["prop_guard"] = (acc_prof_sb in ["prop_guard", "defensive_swing", "apex_lock"])
            temp_config["global_settings"]["fee_mode"] = fee_mode_str
        profile_conflict_blocked_swing = False
        admin_bypass_swing = st.session_state.get("admin_poka_bypass", False)
        acc_tax_swing = "private" if is_sandbox_swing else sel_acc_data.get("tax_category", "private")
        is_prop_firm_swing = (acc_tax_swing == "prop_firm" or "apex" in sel_acc_name.lower() or "ftmo" in sel_acc_name.lower())

        empfehlung = get_asset_strategy_recommendation(active_sym)
        with st.container(border=True):
            st.markdown(f"**🔄 Aktive Order: {active_sym} | {empfehlung['label']}**")
            st.markdown(f"🎯 **Bestes Konto:** {empfehlung['konto_typ']} | ⏱️ **{empfehlung['timeframe']}**")
            st.caption(f"_{empfehlung['hinweis']}_")
            if acc_prof_sb in empfehlung.get("valid_profiles", [empfehlung["profil"]]):
                st.success("✅ Gewähltes Kontoprofil passt perfekt zum Setup.")
            else:
                acc_prof_disp_sb = get_profile_display_name(acc_prof_sb)
                if is_prop_firm_swing:
                    if admin_bypass_swing:
                        st.warning("⚠️ **Admin-Bypass aktiv:** Profil-Sperre aufgehoben.")
                    else:
                        st.error(f"🛑 **Prop-Guard:** Profil-Konflikt! Für {active_sym} ist ausschließlich '{empfehlung['profil']}' zugelassen. Gewählt ist '{acc_prof_disp_sb}'. Um Drawdown-Verstöße und Regelbrüche auszuschließen, ist das Einloggen gesperrt.")
                        profile_conflict_blocked_swing = True
                else:
                    st.warning(f"⚠️ **Profil-Abweichung:** Gewähltes Konto nutzt '{acc_prof_disp_sb}', validiert ist jedoch '{empfehlung['profil']}'!")
        
        einstieg_val = float(str(row_data.get('Kurs', '0')).split()[0])
        sl_val = float(row_data.get('SL', row_data.get('Stop Loss (SL)', 0)))
        tp_val = float(row_data.get('TP', row_data.get('Take Profit (TP)', 0)))
        atr_val = float(row_data.get('ATR', 0))
        
        is_multi = active_sym.endswith("=F") or any(ext in active_sym.upper() for ext in ["=X", "DX-Y"])
        is_setup_b = "EMA200" in str(row_data.get("Säulen-Details", ""))
        
        if is_multi or acc_prof_sb == "apex_lock": expected_days = 0.5
        elif is_setup_b: expected_days = 15
        else:
            expected_days = (abs(tp_val - einstieg_val) / atr_val) if atr_val > 0 else 0
            expected_days = max(3, expected_days)

        time_stop = round(expected_days * 1.5)
        fx = get_fx_rate(get_currency_symbol(active_sym))
        dyn_pos_size, dyn_inv_cap, dyn_max_r, est_fees, smart_status = calculate_position_size(einstieg_val, sl_val, tp_val, temp_config, fx)
        pos_size_str = f"{dyn_pos_size:.2f}"
        gewinn_eur_brutto = (tp_val - einstieg_val) * dyn_pos_size * fx if tp_val > einstieg_val else 0.0
                
        if "1.49% Spread" in fee_mode_str or "Bitpanda Retail" in fee_mode_str: tp_fees_eur = max(2.00, (einstieg_val + tp_val) * dyn_pos_size * fx * 0.0199)
        elif "Bitpanda Fusion" in fee_mode_str or "0.10%" in fee_mode_str: tp_fees_eur = (einstieg_val + tp_val) * dyn_pos_size * fx * 0.0010
        elif "0.25% Gebühr" in fee_mode_str: tp_fees_eur = (einstieg_val + tp_val) * dyn_pos_size * fx * 0.0025
        elif "Bybit" in fee_mode_str or "0.06%" in fee_mode_str: tp_fees_eur = (einstieg_val + tp_val) * dyn_pos_size * fx * 0.0006
        elif "Apex" in fee_mode_str or "Tradovate" in fee_mode_str: tp_fees_eur = (einstieg_val + tp_val) * dyn_pos_size * fx * (0.00005 + 0.0001)
        elif "FTMO" in fee_mode_str or "MetaTrader" in fee_mode_str: tp_fees_eur = (einstieg_val + tp_val) * dyn_pos_size * fx * (0.00003 + 0.00002)
        elif "Aktien Broker" in fee_mode_str or "Interactive" in fee_mode_str or "Flatex" in fee_mode_str: tp_fees_eur = 2.00
        else: tp_fees_eur = 0.0
                
        gewinn_eur_netto = max(0.0, gewinn_eur_brutto - tp_fees_eur)
        total_risk_eur = dyn_max_r + est_fees
        sort_score = row_data.get("Sort_Score", row_data.get("Master-Score", 0))
        if isinstance(sort_score, str):
            try: sort_score = float(sort_score.split()[1].split("/")[0])
            except: sort_score = 0
            
        if is_setup_b: rec_text = "🔵 Starkes Trend-Setup (Pullback im Bullenmarkt)"
        elif sort_score >= 75: rec_text = "🚀 Starkes Setup (Kaufzone)"
        elif sort_score >= 60: rec_text = "🟡 Auf der Watchlist beobachten (Reifendes Setup)"
        else: rec_text = "🔴 Aktuell kein Einstieg"
        
        if rec_text == "🔴 Aktuell kein Einstieg": smart_status = f"⚙️ Smart Sizing: Pausiert (Kein valides Setup)"
        status_msg = f"**Status:** {rec_text}\n\n{smart_status}"
        if expected_days == 0.5: status_msg += f"\n\n⏱️ Geplante Haltedauer: Intraday (< 1 Tag / Daytrade)"
        elif expected_days > 0: status_msg += f"\n\nAufgrund der ATR (ca. {int(expected_days)} Tage) wird von einem {'kurzfristigen' if expected_days <= 7 else 'mittelfristigen'} Swing-Trade ausgegangen."
        if "Defensiv" in str(row_data.get("DNA", "")): status_msg += "\n\n⚠️ Hinweis: Geringe Volatilität (ATR < 1.8%). Nicht optimal für kurzfristige Swings (Gefahr von Time-Stops)."   
        
        _, b_count, _, _, _ = get_macro_status()
        if b_count >= 4: st.info("💡 **Markt-Empfehlung:** Starker Bullenmarkt. Profil **Home-Run Trend (Maximal-Alpha)** empfohlen.")
        else: st.info("💡 **Markt-Empfehlung:** Defensives Marktumfeld. Profil **Defensiv-Swing / Prop-Guard** empfohlen.")
        
        # Sektor-Korrelationsschutz
        df_j_check = load_trade_journal()
        open_trades_check = df_j_check[df_j_check['status'] == 'OPEN']
        curr_sector = row_data.get('Kategorie', row_data.get('Sektor', 'Standard'))
        open_sectors = []
        for open_sym in open_trades_check['symbol'].tolist():
            s_cat = "Unbekannt"
            for tag, t_data in st.session_state.config.get("scan_universes", {}).items():
                if any(t["symbol"] == open_sym for t in t_data.get("tickers", [])):
                    s_cat = tag; break
            open_sectors.append(s_cat)
            
        same_sector_count = open_sectors.count(curr_sector)
        if same_sector_count >= 2: status_msg += f"\n\n⚠️ **Korrelations-Warnung:** Bereits {same_sector_count} offene Trades im Sektor '{curr_sector}'! Max. 2 empfohlen."
        elif same_sector_count == 1: status_msg += f"\n\nℹ️ **Diversifikation:** 1 offener Trade im Sektor '{curr_sector}'."
        else: status_msg += f"\n\n✅ **Grünes Licht:** Keine offenen Trades im Sektor '{curr_sector}'. Gute Diversifikation!" 
        
        st.info(f"Aktuelles Setup: **{active_sym}**\n\n{status_msg}")    
        
        c_order1, c_order2 = st.columns(2)
        curr = get_currency_symbol(active_sym)
        curr_view = st.session_state.config.get("global_settings", {}).get("currency_view", "Duale Ansicht (Original & EUR)")
        max_limit_price = (tp_val + 1.25 * sl_val) / 2.25
        render_currency_metric(c_order1, "Aktueller Kurs (Signal)", einstieg_val, curr, fx, curr_view, active_sym)
        c_order2.metric("Stückzahl", pos_size_str)
        
        limit_str = format_dynamic_price(max_limit_price, active_sym)
        st.info(f"🎯 Empfohlenes Kauflimit: Maximal bis {limit_str} {curr} | Slippage-Schutz: Limit-Order im Broker platzieren!")
        
        c_order3, c_order4 = st.columns(2)
        is_runner_mode = is_setup_b or (acc_prof_sb in ["private_alpha", "commodity_alpha", "HOME_RUN_TREND", "ALPHA_CASHFLOW"])
        
        render_currency_metric(c_order3, "Stop Loss", sl_val, curr, fx, curr_view, active_sym)
        if is_runner_mode:
            c_order4.metric("Take Profit", "⚪ Kein TP", "Offener Home-Run Runner")
        else:
            render_currency_metric(c_order4, "Take Profit", tp_val, curr, fx, curr_view, active_sym)
            
        st.markdown(f"**Reines Kursrisiko:** {dyn_max_r:.2f} € | **Geschätzte Gebühren:** {est_fees:.2f} €")
        
        risk_per_share = einstieg_val - sl_val
        if risk_per_share > 0:
            be_mark = einstieg_val + risk_per_share
            trail_mark = einstieg_val + (1.5 * risk_per_share)
            fees_per_share = (est_fees / dyn_pos_size) if dyn_pos_size > 0 else 0
            net_be = einstieg_val + (fees_per_share / fx) if fx > 0 else einstieg_val
            
            def fmt_trail(v):
                v_str_orig = format_dynamic_price(v, active_sym)
                v_str_eur = format_dynamic_price(v * fx, active_sym)
                if curr_view == "Nur Bitpanda EUR (€)": return f"{v_str_eur} €"
                elif curr_view == "Nur Original": return f"{v_str_orig} {curr}"
                else: return f"{v_str_orig} {curr} (≈ {v_str_eur} €)"
                
            sym_str = str(active_sym).upper()
            is_crypto_asset = any(sym_str.endswith(ext) for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF"]) or "KRYPTO" in str(row_data.get('Kategorie', row_data.get('Sektor', ''))).upper()
            
            if is_crypto_asset: st.info(f"🪙 **Krypto-DNA Matrix:**\n\n**Kein frühes BE:** Initial-SL bleibt bis +1.5 R.\n\n**Trail-Start (3.5x ATR & Netto-BE):** {fmt_trail(trail_mark)} (+1.5 R)", icon="🪙")
            elif is_setup_b: st.info(f"🎯 **Asymmetric Alpha (Setup B):**\n\n**Home-Run (Kein Scale-Out, Kein TP):**\nAb {fmt_trail(trail_mark)} (+1.5 R) greift Netto-Break-Even und offener Trend-Trail.", icon="📈")
            else: st.info(f"🎯 **Asymmetric Alpha (Setup A):**\n\n**30% Scale-Out & Netto-BE ab:** {fmt_trail(be_mark)} (+1.0 R)\n\n**Trail-Start (2.5x ATR):** {fmt_trail(trail_mark)} (+1.5 R)", icon="ℹ️") 
        
        c_order5, c_order6 = st.columns(2)
        c_order5.metric("Effektives Gesamtrisiko", f"{total_risk_eur:.2f} €")
        render_currency_metric(c_order6, "Investition", dyn_inv_cap / fx if fx > 0 else dyn_inv_cap, curr, fx, curr_view, active_sym)

        if not is_runner_mode:
            c_order7, c_order8 = st.columns(2)
            render_currency_metric(c_order7, "Möglicher Gewinn (Netto)", gewinn_eur_netto / fx if fx > 0 else gewinn_eur_netto, curr, fx, curr_view, active_sym)
            st.markdown(f"**Reiner Kursgewinn:** {gewinn_eur_brutto:.2f} € | **Gebühren bei TP:** {tp_fees_eur:.2f} €")
                
        if atr_val <= 0:
            atr_val = max(1.0, abs(einstieg_val - sl_val) * 0.5)

        if atr_val > 0:
            st.markdown(f"⏱️ **Erwartete Haltedauer:** ca. {int(expected_days)} Handelstage")
            st.markdown("---")
            is_poka_blocked = False
            admin_bypass_swing = st.session_state.get("admin_poka_bypass", False)
            
            if not is_sandbox_swing and not admin_bypass_swing:
                sym_u_poka = str(active_sym).upper()
                is_crypto_poka = any(ext in sym_u_poka for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL"]) or "KRYPTO" in str(row_data.get('Kategorie', row_data.get('Sektor', ''))).upper()
                acc_tax = sel_acc_data.get("tax_category", "private")
                
                if is_crypto_poka and (acc_tax == "prop_firm" or acc_prof_sb in ["apex_lock", "ftmo_swing", "eod_futures"]):
                    st.error("🛑 **Krypto-Guard:** Kryptowährungen sind für Prop-Firm Challenges gesperrt (Whipsaw-Risiko). Bitte ein privates Depot wählen.")
                    is_poka_blocked = True
                elif acc_prof_sb == "eod_futures" or any(kw in sel_acc_name.lower() for kw in ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")):
                    st.error("🛑 **EOD-Futures-Guard:** Auf EOD-Futures-Konten (MFFU / Tradeify) sind ausschließlich die 4 CME-Micros (MNQ, MGC, MCL, M6E) zugelassen. Aktien- und Krypto-Swings sind gesperrt.")
                    is_poka_blocked = True
                elif "apex" in acc_prof_sb.lower() or "apex" in sel_acc_name.lower():
                    st.error("🛑 **Apex-Guard:** Auf Apex-Konten sind ausschließlich CME-Futures zugelassen. Aktien- und Krypto-Swings sind gesperrt.")
                    is_poka_blocked = True
                elif "ftmo" in acc_prof_sb.lower() or "ftmo" in sel_acc_name.lower():
                    st.error("🛑 **FTMO-Guard:** Dieses Konto ist für Forex-Swings reserviert. Aktien- und Krypto-Buchungen sind gesperrt.")
                    is_poka_blocked = True
            
            btn_disabled = is_sandbox_swing or is_poka_blocked or profile_conflict_blocked_swing
            market_open_swing = is_market_open_mez(active_sym, row_data.get('Kategorie', row_data.get('Sektor', '')))
            if not market_open_swing:
                st.info("⏸️ Markt geschlossen (Wochenende / Außerbörslich). Kurse basieren auf dem letzten Schlusskurs.")
            btn_help_swing = None if market_open_swing else "Achtung: Ausführung und Fills erfolgen erst zur nächsten Marktöffnung."
            
            if rec_text == "🔴 Aktuell kein Einstieg" and not admin_bypass_swing:
                btn_disabled = True
                btn_help_swing = "Gesperrt: Setup ungültig ('🔴 Aktuell kein Einstieg')."
            st_step_swing, st_fmt_swing = get_number_input_args(einstieg_val, active_sym)
            real_fill_swing = st.number_input("Tatsächlicher Fill-Preis (Broker)", value=float(einstieg_val), step=st_step_swing, format=st_fmt_swing, key=f"fill_swing_{active_sym}", help="Übertrage hier nach der Broker-Ausführung deinen echten Kurs. Standardmäßig mit dem Signal-Kurs vorausgefüllt.")
            
            real_risk_swing = abs(real_fill_swing - sl_val)
            real_reward_swing = abs(tp_val - real_fill_swing)
            effective_crv_swing = (real_reward_swing / real_risk_swing) if real_risk_swing > 0 else 0.0

            if abs(real_fill_swing - einstieg_val) > 0.0001:
                if effective_crv_swing < 1.25:
                    st.error(f"🛑 Kritische Slippage! Reales CRV auf 1:{effective_crv_swing:.2f} eingebrochen. Einstieg gesperrt (CRV < 1.25).")
                    if not admin_bypass_swing:
                        btn_disabled = True
                        btn_help_swing = "Gesperrt: Kritisches CRV unter 1.25"
                else:
                    st.info(f"ℹ️ Reales CRV nach Fill: 1:{effective_crv_swing:.2f}")

            if st.button("📝 Trade einloggen (Snapshot)", key=f"global_log_swing_{active_sym}", use_container_width=True, disabled=btn_disabled, help=btn_help_swing):
                df_j = load_trade_journal()
                if acc_prof_sb in ["apex_lock", "prop_guard", "defensive_swing", "apex_commodity_scale", "commodity_scale"]: determined_exit_mode = "TARGET_LOCKED" if acc_prof_sb == "apex_lock" else "PROP_DEFENSIVE"
                else: determined_exit_mode = "HOME_RUN_TREND" if is_setup_b else "ALPHA_CASHFLOW"

                dyn_inv_cap_real = dyn_pos_size * real_fill_swing * fx
                dyn_risk_eur_real = dyn_pos_size * abs(real_fill_swing - sl_val) * fx
                trade_notes_swing = ""
                if effective_crv_swing < 1.25 and abs(real_fill_swing - einstieg_val) > 0.0001:
                    final_exit_mode_swing = "DEFENSIVE_EMERGENCY"
                    trade_notes_swing = f"Slippage-Alert: Signal {einstieg_val:.2f} vs Fill {real_fill_swing:.2f} (CRV: {effective_crv_swing:.2f})"
                else:
                    final_exit_mode_swing = determined_exit_mode

                tp_val_log = 0.0 if final_exit_mode_swing in ["ALPHA_CASHFLOW", "HOME_RUN_TREND"] else tp_val

                new_trade = {
                    'id': str(uuid.uuid4())[:8], 'account_name': sel_acc_name,
                    'entry_date': datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
                    'exit_date': "", 'symbol': active_sym, 'name': row_data.get('Name', active_sym),
                    'direction': 'Long', 'signal_price': einstieg_val, 'entry_price': real_fill_swing, 'currency': curr,
                    'fx_rate': fx, 'position_size': dyn_pos_size, 'contract_type': '', 'point_value': 1.0, 'base_currency': 'EUR',
                    'invest_eur': dyn_inv_cap_real,
                    'sl_price': sl_val, 'current_sl': sl_val, 'tp_price': tp_val_log, 'planned_risk_eur': dyn_risk_eur_real,
                    'current_risk_eur': dyn_risk_eur_real, 'est_fees_eur': est_fees, 'master_score': sort_score, 'setup_type': row_data.get("Ampel", ""),
                    'mc_robustness': row_data.get("Monte-Carlo", ""), 'atr_days': expected_days,
                    'exit_mode': final_exit_mode_swing, 'status': 'OPEN', 'exit_price': None, 'pnl_eur': None, 'pnl_pct': None,
                    'r_multiple': None, 'exit_reason': "", 'notes': trade_notes_swing,
                    'strategy_version': 'v1.0.0', 'execution_type': 'COPILOT_MANUAL'
                }
                df_j = pd.concat([df_j, pd.DataFrame([new_trade])], ignore_index=True)
                save_trade_journal(df_j)
                st.toast(f"✅ Trade für {active_sym} in '{sel_acc_name}' eingeloggt!", icon="📝")
                st.rerun()

    elif desk_type == "prop":
        # ZUSTAND C: PROP-DESK (Futures & Forex)
        st.header("🎯 Prop-Firm Order-Desk (Futures & Forex)")
        if st.button("🗑️ Order-Desk leeren / Auswahl aufheben", use_container_width=True, key="global_clear_prop"):
            st.session_state.active_order_ticker = None
            st.session_state.active_futures_order = None
            st.session_state["inbox_order_payload"] = None
            st.session_state["_last_inbox_sig_id"] = None
            st.toast("Order-Desk geleert.", icon="ℹ️")
            st.rerun()
                            
        is_shrt = row_data.get('_raw_is_short', False)
        dir_icon = "🟣 Short" if is_shrt else "🔵 Long"
        active_sym_u = str(active_sym).upper().strip()
        is_fx_sidebar = active_sym_u.endswith("=X") or "DX-Y" in active_sym_u or row_data.get("Klasse") == "Forex"
        if active_sym_u in ["NQ=F", "MNQ"]: c_type = "MNQ"
        elif active_sym_u in ["ES=F", "MES"]: c_type = "MES"
        elif active_sym_u in ["YM=F", "MYM"]: c_type = "MYM"
        elif active_sym_u in ["CL=F", "MCL"]: c_type = "MCL"
        elif active_sym_u in ["GC=F", "MGC"]: c_type = "MGC"
        elif active_sym_u in ["6E=F", "M6E", "6E", "M6E=F"]: c_type = "M6E"
        elif active_sym_u in ["RTY=F", "M2K"]: c_type = "M2K"
        elif row_data.get("Klasse") == "Forex" or is_fx_sidebar: c_type = "Lot"
        else: c_type = "Kontrakt"
        c_name = c_type
        
        disp_klasse_sb = "Forex" if is_fx_sidebar else row_data.get('Klasse', 'N/A')
        
        st.subheader(f"{active_sym}")
        st.markdown(f"**{disp_klasse_sb} | {row_data.get('Name', 'N/A')}**\n\n**Richtung:** {dir_icon} | **Typ:** {c_type}")
        
        acc_opts_t3 = {acc["name"]: acc_name for acc_name, acc in st.session_state.config.get("lab_accounts", {}).items()}
        if not acc_opts_t3: acc_opts_t3 = {"Standard Portfolio": "default"}
        def_acc_id_t3 = st.session_state.get("active_lab_account", list(acc_opts_t3.values())[0])
        def_acc_name_t3 = next((n for n, idx in acc_opts_t3.items() if idx == def_acc_id_t3), list(acc_opts_t3.keys())[0])
        
        konto_options_pf = list(acc_opts_t3.keys()) + ["[Manuell / Sandbox-Demo]"]
        if def_acc_name_t3 not in konto_options_pf: def_acc_name_t3 = konto_options_pf[0]
        
        sel_pf_acc_name = st.selectbox("Ziel-Konto:", konto_options_pf, index=konto_options_pf.index(def_acc_name_t3), key="sidebar_lab_account_selector")
        
        if sel_pf_acc_name != "[Manuell / Sandbox-Demo]" and sel_pf_acc_name in acc_opts_t3:
            chosen_pf_id = acc_opts_t3[sel_pf_acc_name]
            if st.session_state.get("active_lab_account") != chosen_pf_id:
                st.session_state.active_lab_account = chosen_pf_id
                st.session_state["_last_synced_lab_account"] = chosen_pf_id

        is_sandbox_prop = (sel_pf_acc_name == "[Manuell / Sandbox-Demo]")
        
        is_sandbox_prop = (sel_pf_acc_name == "[Manuell / Sandbox-Demo]")
        
        if is_sandbox_prop:
            st.warning("💡 **Sandbox-Modus:** Reine Kalkulation zur Demonstration. Das Einbuchen in Konten ist gesperrt.")
            c_sbp1, c_sbp2 = st.columns(2)
            sandbox_cap_pf = c_sbp1.number_input("Kontokapital ($/€)", value=50000.0, step=1000.0, key=f"sb_cap_prop_{active_sym}")
            sandbox_risk_mode_pf = c_sbp2.selectbox("Risiko-Modus", ["Festes Risiko ($/€)", "Prozentuales Risiko (%)"], key=f"sb_mode_prop_{active_sym}")
            sandbox_risk_val_pf = st.number_input("Wert ($/€ oder %)", value=500.0 if "Fest" in sandbox_risk_mode_pf else 1.0, step=50.0 if "Fest" in sandbox_risk_mode_pf else 0.1, key=f"sb_val_prop_{active_sym}")
            
            free_cash_pf = sandbox_cap_pf
            is_apex_lock = False
            is_eod_futures_sb = False
            sel_pf_acc_data = {}
            prof_name = "sandbox"
            dl = sandbox_cap_pf * 0.05
            mdd = sandbox_cap_pf * 0.10
            
            if "Fest" in sandbox_risk_mode_pf:
                dyn_max_risk = sandbox_risk_val_pf
            else:
                dyn_max_risk = sandbox_cap_pf * (sandbox_risk_val_pf / 100.0)
        else:
            sel_pf_acc_id = acc_opts_t3[sel_pf_acc_name]
            sel_pf_acc_data = st.session_state.config.get("lab_accounts", {}).get(sel_pf_acc_id, {})
            prof_name = sel_pf_acc_data.get("exit_profile", "prop_guard")
            _eod_kws_sb = ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")
            _acc_meta_sb = f"{sel_pf_acc_name} {sel_pf_acc_data.get('name', '')} {sel_pf_acc_data.get('account_type', '')} {sel_pf_acc_data.get('broker_profile', '')}".lower()
            is_eod_futures_sb = (prof_name == "eod_futures") or any(kw in _acc_meta_sb for kw in _eod_kws_sb)
            is_apex_lock = (prof_name == "apex_lock") and not is_eod_futures_sb
            start_cap_pf = float(sel_pf_acc_data.get("account_size", 50000.0))
            
            if is_eod_futures_sb:
                _dl_sb_raw = sel_pf_acc_data.get("daily_loss")
                _mdd_sb_raw = sel_pf_acc_data.get("trail_dd")
                dl = float(_dl_sb_raw) if _dl_sb_raw is not None else 0.0
                mdd = float(_mdd_sb_raw) if (_mdd_sb_raw is not None and float(_mdd_sb_raw) > 0) else (start_cap_pf * 0.03)
            elif prof_name == "apex_lock" or "apex" in sel_pf_acc_name.lower():
                dl = float(sel_pf_acc_data.get("daily_loss") if sel_pf_acc_data.get("daily_loss") is not None else (start_cap_pf * 0.025))
                mdd = float(sel_pf_acc_data.get("trail_dd") if sel_pf_acc_data.get("trail_dd") is not None else (start_cap_pf * 0.05))
            elif prof_name == "ftmo_swing":
                dl = float(sel_pf_acc_data.get("daily_loss") if sel_pf_acc_data.get("daily_loss") is not None else (start_cap_pf * 0.05))
                mdd = float(sel_pf_acc_data.get("trail_dd") if sel_pf_acc_data.get("trail_dd") is not None else (start_cap_pf * 0.10))
            else:
                dl = float(sel_pf_acc_data.get("daily_loss") if sel_pf_acc_data.get("daily_loss") is not None else (start_cap_pf * 0.05))
                mdd = float(sel_pf_acc_data.get("trail_dd") if sel_pf_acc_data.get("trail_dd") is not None else (start_cap_pf * 0.10))
            
            df_j_all = load_trade_journal()
            df_j_acc = df_j_all[df_j_all['account_name'] == sel_pf_acc_name] if not df_j_all.empty else pd.DataFrame()
            df_j_closed_pf = df_j_acc[df_j_acc['status'] == 'CLOSED'] if not df_j_acc.empty else pd.DataFrame()
            deposits_pf = df_j_closed_pf[df_j_closed_pf['setup_type'] == 'DEPOSIT']['pnl_eur'].sum() if not df_j_closed_pf.empty else 0.0
            withdrawals_pf = abs(df_j_closed_pf[df_j_closed_pf['setup_type'] == 'WITHDRAWAL']['pnl_eur'].sum()) if not df_j_closed_pf.empty else 0.0
            effective_base_pf = start_cap_pf + deposits_pf - withdrawals_pf
            realized_pnl_pf = df_j_closed_pf[~df_j_closed_pf['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL'])]['pnl_eur'].sum() if not df_j_closed_pf.empty else 0.0
            bound_capital_pf = df_j_acc[df_j_acc['status'] == 'OPEN']['invest_eur'].sum() if not df_j_acc.empty else 0.0
            free_cash_pf = max(0.0, effective_base_pf + realized_pnl_pf - bound_capital_pf)
            
            fee_mode_str = sel_pf_acc_data.get("broker_profile") or sel_pf_acc_data.get("fee_mode") or st.session_state.config.get("global_settings", {}).get("fee_mode", "Keine Gebühren / Raw")
            st.caption(f"🏦 Verfügbares freies Kapital: **{free_cash_pf:,.2f} €** (Konto: {sel_pf_acc_name} | Profil: {get_profile_display_name(prof_name)} | Broker: {fee_mode_str})")
            
            # --- RESONO ENGINE ---
        has_open_pos = False
        open_pos_count_sb = 0
        open_symbols_sb = []
        if not is_sandbox_prop and not df_j_acc.empty and 'OPEN' in df_j_acc['status'].values:
            df_open_acc_sb = df_j_acc[df_j_acc['status'] == 'OPEN']
            open_pos_count_sb = len(df_open_acc_sb)
            has_open_pos = (open_pos_count_sb > 0)
            for _op_s in df_open_acc_sb['symbol'].dropna().tolist():
                _norm_s = normalize_futures_micro_symbol(_op_s) or str(_op_s).upper().strip()
                if _norm_s and _norm_s not in open_symbols_sb:
                    open_symbols_sb.append(_norm_s)
            
        c_name = "Kontrakt"
        if active_sym_u in ["NQ=F", "MNQ"]: c_name = "MNQ"
        elif active_sym_u in ["ES=F", "MES"]: c_name = "MES"
        elif active_sym_u in ["YM=F", "MYM"]: c_name = "MYM"
        elif active_sym_u in ["CL=F", "MCL"]: c_name = "MCL"
        elif active_sym_u in ["GC=F", "MGC"]: c_name = "MGC"
        elif active_sym_u in ["6E=F", "M6E", "6E", "M6E=F"]: c_name = "M6E"
        elif is_fx_sidebar: c_name = "Lot"
        
        pt_val_res = 100000.0 if is_fx_sidebar else get_point_value(active_sym, c_name)
        
        raw_cp_res = float(row_data.get('_raw_cp', str(row_data.get('Kurs', '0')).split()[0]))
        raw_sl_res = float(row_data.get('_raw_sl', row_data.get('Stop Loss', 0)))
        risk_pts_dyn = abs(raw_cp_res - raw_sl_res)
        fx_usd_eur_local = get_fx_rate("$", "EUR")
        if is_fx_sidebar:
            eff_risk_pts_sb = get_effective_forex_risk_pts(active_sym, risk_pts_dyn, raw_cp_res, fx_usd_eur_local)
        else:
            eff_risk_pts_sb = risk_pts_dyn

        today_str_sidebar = datetime.datetime.now().strftime("%d/%m/%Y")
        df_closed_today_sidebar = df_j_closed_pf[df_j_closed_pf['exit_date'].astype(str).str.contains(today_str_sidebar, na=False)] if (not is_sandbox_prop and not df_j_closed_pf.empty) else pd.DataFrame()
        today_realized_pnl_sidebar = float(df_closed_today_sidebar['pnl_eur'].sum()) if not df_closed_today_sidebar.empty else 0.0
        
        open_pnl_sidebar = 0.0
        if has_open_pos:
            df_open_sidebar = df_j_acc[df_j_acc['status'] == 'OPEN']
            fx_usd_eur_local = get_fx_rate("$", "EUR")
            for _, r_op in df_open_sidebar.iterrows():
                op_sym = str(r_op['symbol']).strip()
                op_ep = float(r_op['entry_price'])
                op_qty = float(r_op['position_size'])
                op_dir = 1 if str(r_op['direction']).title() == 'Long' else -1
                op_pv = float(r_op.get('point_value', 1.0)) if pd.notna(r_op.get('point_value')) else 1.0
                op_cp = op_ep  # Basis
                # Aktuellen Kurs aus row_data nutzen wenn gleicher Ticker, sonst r_op['entry_price']
                if op_sym == active_sym:
                    op_cp = raw_cp_res
                
                raw_diff = (op_cp - op_ep) * op_dir
                if op_sym.endswith("=X") or "DX-Y" in op_sym:
                    # Devisen Währungsskalierung
                    eff_diff = get_effective_forex_risk_pts(op_sym, raw_diff, op_cp, fx_usd_eur_local)
                    open_pnl_sidebar += eff_diff * op_qty * op_pv
                else:
                    open_pnl_sidebar += raw_diff * op_qty * op_pv
        
        daily_pnl_sidebar = float(today_realized_pnl_sidebar + open_pnl_sidebar)
        cap_for_limit = float(start_cap_pf) if not is_sandbox_prop else float(sandbox_cap_pf)
        if cap_for_limit <= 0: cap_for_limit = 50000.0
        if is_eod_futures_sb:
            daily_loss_limit_sidebar = 0.0
            daily_buffer_sidebar = 0.0
        else:
            daily_loss_limit_sidebar = dl if (is_apex_lock or "apex" in sel_pf_acc_name.lower()) else (cap_for_limit * 0.05)
            daily_buffer_sidebar = daily_loss_limit_sidebar + daily_pnl_sidebar

        actual_asset_class = "Forex" if is_fx_sidebar else row_data.get("Klasse", "Futures")
        risk_gear_sb = sel_pf_acc_data.get("risk_gear", "EVAL_TURBO") if not is_sandbox_prop else "EVAL_TURBO"
        if is_eod_futures_sb:
            _acc_u_sb = str(sel_pf_acc_name).upper()
            if risk_gear_sb == "FUNDED_SHIELD" or "FUNDED" in _acc_u_sb or "PA" in _acc_u_sb:
                acc_type_sb = "funded_eod"
            else:
                acc_type_sb = "eod_futures"
        elif actual_asset_class == "Forex" or (not is_sandbox_prop and "FTMO" in sel_pf_acc_name.upper()):
            acc_type_sb = 'ftmo'
        elif not is_sandbox_prop and is_apex_lock and "PA" in sel_pf_acc_name.upper():
            acc_type_sb = 'funded_pa'
        else:
            acc_type_sb = 'evaluation'

        account_dict = {
            "account_size": cap_for_limit,
            "current_balance": float(free_cash_pf) if not is_sandbox_prop else float(sandbox_cap_pf),
            "high_watermark": max(float(free_cash_pf), cap_for_limit),
            "has_open_position": (open_pos_count_sb >= 2) if is_eod_futures_sb else has_open_pos,
            "account_type": acc_type_sb,
            "daily_loss_limit": daily_loss_limit_sidebar,
            "daily_pnl": daily_pnl_sidebar,
            "daily_buffer": daily_buffer_sidebar
        }
        if is_eod_futures_sb:
            account_dict.update({
                "max_trailing_dd": mdd,
                "risk_gear": risk_gear_sb,
                "open_positions_count": open_pos_count_sb,
                "open_symbols": open_symbols_sb
            })
        
        acc_tax_prop = "private" if is_sandbox_prop else sel_pf_acc_data.get("tax_category", "prop_firm")
        is_private_prop = (not is_sandbox_prop and acc_tax_prop == "private" and not is_eod_futures_sb)
        
        if active_sym_u in ["CL=F", "MCL"]: sig_sym = "MCL"
        elif active_sym_u in ["NQ=F", "MNQ"]: sig_sym = "MNQ"
        elif active_sym_u in ["GC=F", "MGC"]: sig_sym = "MGC"
        elif active_sym_u in ["6E=F", "M6E", "6E", "M6E=F"]: sig_sym = "M6E"
        else: sig_sym = active_sym if c_name in ["Kontrakt", "Lot", "Lots"] else c_name
        
        signal_dict = {
            "ticker": sig_sym,
            "asset_class": actual_asset_class,
            "stop_loss_distance": eff_risk_pts_sb,
            "point_value": pt_val_res,
            "score": float(row_data.get("Sort_Score", 0))
        }
        
        if is_sandbox_prop:
            resono_res = {"allowed": True, "max_contracts": 1, "max_lots": 0.1, "zone": "GREEN", "ui_reason": "⚪ RESONO Sandbox-Bypass", "buffer_to_ko": 500.0, "status_code": "BYPASS"}
        elif is_private_prop:
            priv_risk_pct = float(sel_pf_acc_data.get("risk_pct", 1.0))
            priv_risk_budget = float(free_cash_pf) * (priv_risk_pct / 100.0)
            loss_per_unit = eff_risk_pts_sb * pt_val_res
            dyn_pos_size = (priv_risk_budget / loss_per_unit) if loss_per_unit > 0 else 0.0
            resono_res = {
                "allowed": True,
                "max_contracts": max(1, int(dyn_pos_size)) if actual_asset_class in ["Futures", "Rohstoffe"] else 0,
                "max_lots": round(max(0.01, dyn_pos_size), 2) if actual_asset_class == "Forex" else 0.0,
                "zone": "GREEN",
                "ui_badge": "⚪ Privatkonto (Bypass)",
                "ui_reason": "Privates Depot aktiv: Sizing basiert rein auf eingestelltem Kontorisiko (keine Prop-Firm Restriktionen).",
                "buffer_to_ko": float(free_cash_pf),
                "risk_buffer_usd": float(free_cash_pf),
                "daily_buffer_usd": float(free_cash_pf),
                "status_code": "PRIVATE_BYPASS"
            }
        else:
            try:
                if actual_asset_class == "Forex":
                    resono_res = resono.evaluate_ftmo_risk(account_dict, signal_dict)
                else:
                    resono_res = resono.evaluate_account_risk(account_dict, signal_dict)
            except Exception as e:
                resono_res = {"allowed": True, "max_contracts": 1, "max_lots": 0.1, "zone": "GREEN", "ui_reason": f"Fallback-Freigabe wegen Fehler: {e}", "buffer_to_ko": 0.0, "status_code": "FALLBACK"}
        
        st.session_state.current_resono_res = resono_res
        st.session_state.current_resono_res["has_open_position"] = has_open_pos
        
        r_badge = "⚪" if is_private_prop else ("🟢" if resono_res.get("allowed") else ("🔴" if resono_res.get("zone") == "RED" else "🟡"))
        r_size = resono_res.get("max_contracts", 0) if actual_asset_class in ["Futures", "Rohstoffe"] else resono_res.get("max_lots", 0.0)
        
        # Korrekte Puffer-Werte für die Anzeige auslesen (Sync mit Hauptfenster)
        if actual_asset_class == "Forex":
            buf_usd = resono_res.get("daily_buffer_usd")
            buf_val = float(buf_usd) if buf_usd not in [None, 0, 0.0] else float(account_dict.get("daily_buffer", 2500.0))
        else:
            buf_val = float(resono_res.get("risk_buffer_usd", resono_res.get("buffer_to_ko", 0.0)))

        if is_private_prop:
            st.markdown(f"**RESONO Status:** {r_badge} Privatkonto (Bypass: {r_size} {c_name}) — **Kapital:** {buf_val:,.2f} €")
        elif resono_res.get("allowed"):
            st.markdown(f"**RESONO Status:** {r_badge} Freigegeben ({r_size} {c_name}) — **Puffer:** ${buf_val:,.2f}")
        else:
            st.markdown(f"**RESONO Status:** {r_badge} Stummgeschaltet")
        profile_conflict_blocked_prop = False
        admin_bypass_prop = st.session_state.get("admin_poka_bypass", False)
        is_prop_firm_prop = (not is_private_prop and (acc_tax_prop == "prop_firm" or is_eod_futures_sb or "apex" in sel_pf_acc_name.lower() or "ftmo" in sel_pf_acc_name.lower()))

        is_apex_acc_prop = not is_sandbox_prop and not is_private_prop and not is_eod_futures_sb and ("apex" in sel_pf_acc_name.lower() or prof_name == "apex_lock" or (acc_tax_prop == "prop_firm" and "ftmo" not in sel_pf_acc_name.lower() and prof_name != "ftmo_swing"))

        empfehlung = get_asset_strategy_recommendation(active_sym)
        
        # 1. Market & Session Check frühzeitig für das Banner
        market_open_prop_early = is_market_open_mez(active_sym, row_data.get('Klasse', 'Futures'))
        in_session_early = True
        try:
            ny_tz = zoneinfo.ZoneInfo("America/New_York")
            now_dt_early = datetime.datetime.now(ny_tz)
        except Exception:
            now_dt_early = datetime.datetime.now()
        wd_early = now_dt_early.weekday()
        t_float_early = now_dt_early.hour + now_dt_early.minute / 60.0
        sym_u_chk_early = str(active_sym).upper().strip()
        
        session_times = "Regulär"
        if is_eod_futures_sb:
            try:
                berlin_tz_early = zoneinfo.ZoneInfo("Europe/Berlin")
                now_mez_early = datetime.datetime.now(berlin_tz_early)
            except Exception:
                now_mez_early = datetime.datetime.now()
            wd_mez_early = now_mez_early.weekday()
            t_mez_early = now_mez_early.hour + now_mez_early.minute / 60.0
            eod_sym_early = normalize_futures_micro_symbol(sym_u_chk_early)
            if eod_sym_early == "M6E":
                session_times = "13:00–18:00"
                if wd_mez_early >= 5 or not (13.0 <= t_mez_early < 18.0): in_session_early = False
            elif eod_sym_early == "MGC":
                session_times = "09:00–18:00"
                if wd_mez_early >= 5 or not (9.0 <= t_mez_early < 18.0): in_session_early = False
            elif eod_sym_early == "MCL":
                session_times = "09:00–18:00"
                if wd_mez_early >= 5 or not (9.0 <= t_mez_early < 18.0): in_session_early = False
            elif eod_sym_early == "MNQ":
                session_times = "15:30–20:30"
                if wd_mez_early >= 5 or not (15.5 <= t_mez_early < 20.5): in_session_early = False
        else:
            sym_core_early = normalize_apex_core_symbol(sym_u_chk_early)
            if sym_core_early == "MNQ" or sym_u_chk_early in ["ES=F", "MES", "YM=F", "MYM", "RTY=F", "M2K"]:
                session_times = "09:30–15:30 ET"
                if wd_early >= 5 or not (9.5 <= t_float_early < 15.5): in_session_early = False
            elif sym_core_early == "MCL":
                session_times = "08:30–11:30 ET"
                if wd_early >= 5 or not (8.5 <= t_float_early < 11.5): in_session_early = False
            elif sym_u_chk_early == "EURUSD=X":
                session_times = "07:00–12:00 ET"
                if wd_early >= 5 or not (7.0 <= t_float_early < 12.0): in_session_early = False

        us_status_early, us_reason_early = get_us_market_day_status(now_dt_early)
        is_cme_fut_early = (
            ("=F" in sym_u_chk_early)
            or (normalize_futures_micro_symbol(sym_u_chk_early) is not None)
            or (actual_asset_class in ["Futures", "Rohstoffe"])
        )
        us_session_banner_msg = ""
        if is_cme_fut_early:
            if us_status_early == "HOLIDAY":
                in_session_early = False
                us_session_banner_msg = "⏸️ US-Börsenfeiertag: Markt geschlossen, kein Einstieg erlaubt."
            elif us_status_early == "EARLY_CLOSE" and t_float_early >= 12.75:
                in_session_early = False
                us_session_banner_msg = "⏸️ US-Brückentag (Early Close): Einstiege nur bis 12:45 ET (18:45 MEZ) erlaubt."
            
        # 2. Asset / Profile Veto Check
        asset_block_reason = ""
        prof_disp_pf = get_profile_display_name(prof_name)
        
        if is_eod_futures_sb:
            eod_micro = normalize_futures_micro_symbol(active_sym)
            if eod_micro in {"MNQ", "MGC", "MCL", "M6E"}:
                if prof_name == "eod_futures":
                    profile_conflict_blocked_prop = False
                else:
                    profile_conflict_blocked_prop = True
                    asset_block_reason = f"{active_sym} erfordert für dieses EOD-Futures-Konto zwingend das Profil 'EOD-Futures Prop-Desk (MFFU / Tradeify)' (Gewählt: {prof_disp_pf})."
            else:
                profile_conflict_blocked_prop = True
                asset_block_reason = "EOD-Futures-Guard: Auf EOD-Futures-Konten (MFFU / Tradeify) sind ausschließlich die 4 Micro-Futures MNQ (NQ=F), MGC (GC=F), MCL (CL=F) und M6E (6E=F) zugelassen."
        elif is_apex_acc_prop:
            apex_core = normalize_apex_core_symbol(active_sym)
            
            if apex_core is not None:
                if prof_name == "apex_lock" or (apex_core == "MCL" and prof_name in ["apex_lock", "apex_commodity_scale"]):
                    profile_conflict_blocked_prop = False
                else:
                    profile_conflict_blocked_prop = True
                    asset_block_reason = f"{active_sym} erfordert zwingend 'Target-Lock Intraday' oder 'Scale-Out Defensiv' (Gewählt: {prof_disp_pf})."
            else:
                profile_conflict_blocked_prop = True
                asset_block_reason = "Apex-Guard: Auf Apex-Konten sind ausschließlich der Nasdaq 100 (NQ/MNQ) und Rohöl (CL/MCL) zugelassen. Gold gehört ins private Alpha-Depot."
        elif is_prop_firm_prop and prof_name not in empfehlung.get("valid_profiles", [empfehlung["profil"]]):
            profile_conflict_blocked_prop = True
            asset_block_reason = f"{active_sym} ist für dieses Konto nicht freigegeben (erfordert {empfehlung['profil']})."
        else:
            profile_conflict_blocked_prop = False

        # 3. Direction Veto Check
        dir_block_reason = ""
        acc_dir = sel_pf_acc_data.get("direction", "both")
        is_shrt_eval = row_data.get('_raw_is_short', False)
        trade_dir = "short" if is_shrt_eval else "long"
        if acc_dir != "both" and acc_dir != trade_dir:
            dir_block_reason = f"Konto erlaubt nur {acc_dir.upper()} — Signal ist {trade_dir.upper()}."

        if admin_bypass_prop or is_private_prop:
            profile_conflict_blocked_prop = False
            dir_block_reason = ""

        res_allowed_early = st.session_state.current_resono_res.get("allowed", True)
        resono_reason_early = st.session_state.current_resono_res.get("ui_reason", "")
        
        # 4. Rendering des horizontalen Kompakt-Banners
        if profile_conflict_blocked_prop and asset_block_reason and not admin_bypass_prop and not is_private_prop:
            st.error(f"🔴 **Asset-Veto:** {asset_block_reason}")
        elif dir_block_reason and not admin_bypass_prop and not is_private_prop:
            st.error(f"🔴 **Richtungs-Veto:** {dir_block_reason}")
        elif has_open_pos and not is_private_prop and not is_eod_futures_sb:
            st.error("🔴 **RESONO Veto:** Konto belegt (Maximal 1 offener Trade)")
        elif not res_allowed_early and resono_reason_early and not is_private_prop:
            st.error(f"🔴 **RESONO Veto:** {resono_reason_early}")
        elif not market_open_prop_early or not in_session_early:
            if admin_bypass_prop or is_private_prop:
                st.success(f"🟢 **Bereit (Bypass):** {sel_pf_acc_name} | {empfehlung['timeframe']}")
            elif us_session_banner_msg:
                st.error(us_session_banner_msg)
            else:
                st.error(f"🔴 **Session inaktiv:** Handelsfenster ist {session_times} MEZ.")
        else:
            st.success(f"🟢 **Bereit:** {sel_pf_acc_name} | {empfehlung['timeframe']}")

        pt_val = pt_val_res
        raw_cp = raw_cp_res
        raw_sl = raw_sl_res
        raw_tp = float(row_data.get('_raw_tp', row_data.get('Take Profit', 0)))
        
        res_allowed = st.session_state.current_resono_res.get("allowed", True)
        a_class = actual_asset_class
        raw_qty_dyn = st.session_state.current_resono_res.get("max_contracts", 0) if a_class in ["Futures", "Rohstoffe"] else st.session_state.current_resono_res.get("max_lots", 0.0)

        is_trade_blocked = not res_allowed
        is_apex = (not is_private_prop) and (not is_eod_futures_sb) and ("apex" in sel_pf_acc_name.lower() or is_apex_lock)
        is_forex_sym = is_fx_sidebar
        
        is_ftmo = (not is_private_prop) and (not is_eod_futures_sb) and ("ftmo" in sel_pf_acc_name.lower() or prof_name == "ftmo_swing")
        is_crypto_sym = a_class == "Krypto"

        if is_eod_futures_sb and normalize_futures_micro_symbol(active_sym) not in {"MNQ", "MGC", "MCL", "M6E"}:
            if admin_bypass_prop:
                st.warning("⚠️ **Admin-Bypass aktiv:** EOD-Futures-Guard umgangen.")
            else:
                is_trade_blocked, raw_qty_dyn = True, 0
        elif is_apex and not (a_class in ["Futures", "Rohstoffe"] or "=F" in str(active_sym).upper() or str(active_sym).upper().strip() == "CL=F"):
            if admin_bypass_prop:
                st.warning("⚠️ **Admin-Bypass aktiv:** Apex-Guard umgangen.")
            else:
                st.error("🛑 **Apex-Guard:** Erlaubt strikt nur CME-Futures. Forex und Krypto sind gesperrt!")
                is_trade_blocked, raw_qty_dyn = True, 0
        elif is_ftmo and not (a_class == "Forex" or "=X" in str(active_sym).upper()):
            if admin_bypass_prop:
                st.warning("⚠️ **Admin-Bypass aktiv:** FTMO-Guard umgangen.")
            else:
                st.error("🛑 **FTMO-Guard:** Erlaubt strikt nur Forex Majors. Futures und Krypto sind gesperrt!")
                is_trade_blocked, raw_qty_dyn = True, 0
        elif is_crypto_sym and not is_private_prop and not admin_bypass_prop:
            st.error("🛑 **Krypto-Guard:** Krypto ist auf Prop-Firm Challenges gesperrt (Whipsaw-Risiko).")
            is_trade_blocked, raw_qty_dyn = True, 0
        fallback_qty = float(row_data.get('_raw_qty', 0))
        if admin_bypass_prop:
            if raw_qty_dyn <= 0:
                raw_qty_dyn = fallback_qty if fallback_qty > 0 else (1.0 if a_class in ["Futures", "Rohstoffe"] else 0.1)
        elif not res_allowed or raw_qty_dyn <= 0:
            raw_qty_dyn = 0.0

        if admin_bypass_prop or is_private_prop:
            is_trade_blocked = False
            res_allowed = True
            profile_conflict_blocked_prop = False

        if a_class in ["Futures", "Rohstoffe"]:
            qty_dyn = int(raw_qty_dyn)
            size_str_dyn = f"{qty_dyn} {c_name}" if qty_dyn >= 1 else "⚠️ RESONO Veto"
            actual_risk_dyn = qty_dyn * risk_pts_dyn * pt_val
        else:
            qty_dyn = round(raw_qty_dyn, 2) if a_class == "Forex" else round(raw_qty_dyn, 4)
            size_str_dyn = f"{qty_dyn:.2f} {c_name}" if (a_class == "Forex" and qty_dyn > 0) else (f"{qty_dyn} {c_name}" if qty_dyn > 0 else "⚠️ RESONO Veto")
            actual_risk_dyn = qty_dyn * eff_risk_pts_sb * pt_val
            
        if is_trade_blocked or raw_qty_dyn <= 0:
            qty_dyn = 0
            size_str_dyn = "🚫 Gesperrt"
            actual_risk_dyn = 0.0
        
        c_b1, c_b2 = st.columns(2)
        c_b1.metric("Einstieg", format_dynamic_price(raw_cp, active_sym))
        c_b2.metric("Größe", size_str_dyn)
        
        c_b3, c_b4 = st.columns(2)
        c_b3.metric("Stop Loss", format_dynamic_price(raw_sl, active_sym))
        c_b4.metric("Take Profit", format_dynamic_price(raw_tp, active_sym))
        
        max_slip_price = (raw_tp + 1.25 * raw_sl) / 2.25 if not is_shrt else (raw_tp + 1.25 * raw_sl) / 2.25
        current_price = raw_cp
        entry_price = raw_cp 

        is_futures = ("=F" in active_sym_u or "apex" in sel_pf_acc_name.lower() or is_eod_futures_sb or actual_asset_class in ["Futures", "Rohstoffe"])

        if is_futures:
            if not is_shrt:
                if current_price > entry_price and current_price <= max_slip_price:
                    order_typ = "🟡 NT8: STOP MARKET (Buy Stop)"
                    order_detail = "Kurs liegt über Einstieg; Einstieg erfordert Stop-Order (Ausbruch)."
                elif current_price < entry_price:
                    order_typ = "🔵 NT8: LIMIT (Buy Limit)"
                    order_detail = "Einstieg liegt unter dem Markt; Rücksetzer abwarten."
                else:
                    order_typ = "🟢 NT8: MARKET (Buy Market)"
                    order_detail = "Kurs steht vorteilhaft oder am Signal. Sofortkauf möglich."
            else:
                if current_price < entry_price and current_price >= max_slip_price:
                    order_typ = "🟡 NT8: STOP MARKET (Sell Stop)"
                    order_detail = "Kurs liegt unter Einstieg; Einstieg erfordert Stop-Order (Ausbruch)."
                elif current_price > entry_price:
                    order_typ = "🔵 NT8: LIMIT (Sell Limit)"
                    order_detail = "Einstieg liegt über dem Markt; Erholung abwarten."
                else:
                    order_typ = "🟣 NT8: MARKET (Sell Market)"
                    order_detail = "Kurs steht vorteilhaft oder am Signal. Sofortverkauf möglich."
        else:
            if not is_shrt:
                if current_price > entry_price and current_price <= max_slip_price:
                    order_typ = "🟡 MT5: STOP ORDER (Buy Stop)"
                    order_detail = "Kurs liegt über Einstieg; Einstieg erfordert Stop-Order (Ausbruch)."
                elif current_price < entry_price:
                    order_typ = "🔵 MT5: LIMIT ORDER (Buy Limit)"
                    order_detail = "Einstieg liegt unter dem Markt; Rücksetzer abwarten."
                else:
                    order_typ = "🟢 MT5: MARKTAUSFÜHRUNG (Kauf per Markt)"
                    order_detail = "Kurs steht vorteilhaft oder am Signal. Sofortkauf möglich."
            else:
                if current_price < entry_price and current_price >= max_slip_price:
                    order_typ = "🟡 MT5: STOP ORDER (Sell Stop)"
                    order_detail = "Kurs liegt unter Einstieg; Einstieg erfordert Stop-Order (Ausbruch)."
                elif current_price > entry_price:
                    order_typ = "🔵 MT5: LIMIT ORDER (Sell Limit)"
                    order_detail = "Einstieg liegt über dem Markt; Erholung abwarten."
                else:
                    order_typ = "🟣 MT5: MARKTAUSFÜHRUNG (Verkauf per Markt)"
                    order_detail = "Kurs steht vorteilhaft oder am Signal. Sofortverkauf möglich."

        st.markdown(f"""
<div style="border: 1px solid #334155; padding: 12px; border-radius: 6px; background-color: #0F172A; margin-top: 15px; margin-bottom: 15px;">
    <strong style="font-size: 1.05em;">{order_typ}</strong><br>
    <span style="color: #94A3B8; font-size: 0.9em;">{order_detail}</span><br>
    <span style="color: #64748B; font-size: 0.85em; margin-top: 4px; display: inline-block;">Limit-Grenze (CRV ≥ 1.25): {format_dynamic_price(max_slip_price, active_sym)}</span>
</div>
""", unsafe_allow_html=True)
        
        if is_forex_sym:
            st.markdown(f"**Abstand:** {row_data.get('Abstand', 'N/A')} | **Punktwert:** $10.00 pro Pip (bzw. ${pt_val:,.2f} pro {c_name})")
        else:
            st.markdown(f"**Abstand:** {row_data.get('Abstand', 'N/A')} | **Punktwert:** ${pt_val:.2f} pro {c_type}")
        
        # --- RISIKO & GEBÜHREN BERECHNUNG ---
        fx_usd_eur = get_fx_rate("$", "EUR")
        
        if is_sandbox_prop:
            fee_mode_str = st.session_state.config.get("global_settings", {}).get("fee_mode", "Keine Gebühren / Raw")
        # fee_mode_str für reguläre Konten wurde bereits weiter oben gesetzt
        
        # NEU: Dreiteilung des Nominalwerts VOR den Gebühren berechnen
        if a_class == "Forex" or is_fx_sidebar:
            # 1. USD-Basispaare (USDJPY, USDCAD, USDCHF) -> 1 Lot = 100.000 USD
            if any(active_sym_u.startswith(p) for p in ["USDJPY", "USDCAD", "USDCHF"]):
                nom_usd = qty_dyn * 100000.0
                nom_eur = nom_usd * fx_usd_eur
            # 2. Cross-Pair EURJPY -> 1 Lot = 100.000 EUR
            elif active_sym_u.startswith("EURJPY"):
                nom_eur = qty_dyn * 100000.0
                nom_usd = nom_eur / fx_usd_eur if fx_usd_eur > 0 else nom_eur
            # 3. Standard-Paare mit USD als Quote (EURUSD, GBPUSD, AUDUSD)
            else:
                nom_usd = qty_dyn * 100000.0 * raw_cp
                nom_eur = nom_usd * fx_usd_eur
            
            margin_usd = nom_usd / 30.0
            margin_eur = nom_eur / 30.0
        else:
            nom_usd = qty_dyn * raw_cp * pt_val
            nom_eur = nom_usd * fx_usd_eur
            if active_sym_u in ["NQ=F", "MNQ", "CL=F", "MCL", "GC=F", "MGC", "6E=F", "M6E", "6E", "M6E=F"]: margin_per_contract = 100.0
            elif active_sym_u in ["ES=F", "MES", "YM=F", "MYM", "RTY=F", "M2K"]: margin_per_contract = 50.0
            else: margin_per_contract = 100.0
            margin_usd = qty_dyn * margin_per_contract
            margin_eur = margin_usd * fx_usd_eur
            
        # Poka-Yoke Gebühren-Routing nach Asset-Klasse (Prop-Desk)
        if "Keine Gebühren / Raw" in fee_mode_str:
            est_fees_usd = 0.0
        elif a_class == "Forex" or is_fx_sidebar:
            # Exakte 6,00 $ Roundtrip pro Standard-Lot (0.003% pro Half-Turn auf Nominalwert)
            est_fees_usd = nom_usd * 2.0 * 0.00003
        elif a_class in ["Futures", "Rohstoffe"] or "=F" in str(active_sym).upper():
            est_fees_usd = (raw_cp + raw_tp) * qty_dyn * pt_val * 0.00005
        else:
            est_fees_usd = 0.0
        
        est_fees_eur = est_fees_usd * fx_usd_eur
            
        pure_risk_usd = actual_risk_dyn
        planned_risk_eur = pure_risk_usd * fx_usd_eur
        total_risk_usd = pure_risk_usd + est_fees_usd
        total_risk_eur = planned_risk_eur + est_fees_eur
        
        puffer_pct = (total_risk_usd / buf_val * 100.0) if buf_val > 0 else 0.0
        
        col_n1, col_n2 = st.columns(2)
        col_n1.metric("Nominalwert", f"{nom_eur:,.2f} €", f"≈ ${nom_usd:,.2f}", delta_color="off")
        col_n2.metric("Margin (Kaution)", f"{margin_eur:,.2f} €", f"≈ ${margin_usd:,.2f}", delta_color="off")

        # Risiko Kacheln
        c_r1, c_r2 = st.columns(2)
        c_r1.metric("Reines Kursrisiko", f"${pure_risk_usd:.2f}", f"≈ {planned_risk_eur:.2f} €", delta_color="off")
        c_r2.metric("Effektives Gesamtrisiko", f"${total_risk_usd:.2f}", f"≈ {total_risk_eur:.2f} €", delta_color="off", help="Die Broker-Ordermaske (z. B. MT5 / NT8) zeigt im Vorfeld weniger Verlust an, da sie ab dem aktuellen Live-Tick misst und Kommissionen ignoriert. INVARIX berechnet den realen Maximalverlust ab Entry inklusive Broker-Gebühren.")
        st.caption(f"Geschätzte Gebühren: ${est_fees_usd:.2f} (≈ {est_fees_eur:.2f} €)")
        st.caption(f"🛡️ Puffer-Belastung: {puffer_pct:.1f}% des aktuellen RESONO-Puffers (${buf_val:,.2f})")

        # Gewinn / TP Fallunterscheidung
        is_trend_runner = prof_name in ["private_alpha", "commodity_alpha", "ftmo_swing"] or "Trend" in str(row_data.get("Signal", ""))
        
        if prof_name in ["apex_lock", "eod_futures", "prop_guard", "defensive_swing", "commodity_scale", "apex_commodity_scale"] and not is_trend_runner:
            pure_reward_usd = qty_dyn * abs(raw_tp - raw_cp) * pt_val
            net_reward_usd = pure_reward_usd - est_fees_usd
            net_reward_eur = net_reward_usd * fx_usd_eur
            c_p1, c_p2 = st.columns(2)
            c_p1.metric("Möglicher Gewinn (Netto)", f"${net_reward_usd:.2f}", f"≈ {net_reward_eur:.2f} €", delta_color="off")
            st.caption(f"Brutto-Ziel: ${pure_reward_usd:.2f}")
        else:
            st.markdown("🎯 **Alpha-Meilensteine (Orientierung für Runner):**")
            milestones = [1.0, 2.5, 4.0, 6.0]
            dir_m = -1 if is_shrt else 1
            ms_html = "<table style='width:100%; text-align:left; color:#CBD5E1; font-size:0.9em;'><tr><th>R-Multiple</th><th>Kurs-Ziel</th><th>Gewinn ($)</th><th>Gewinn (€)</th></tr>"
            for m in milestones:
                t_price = raw_cp + (m * abs(raw_cp - raw_sl) * dir_m)
                t_prof_usd = m * pure_risk_usd
                t_prof_eur = t_prof_usd * fx_usd_eur
                ms_html += f"<tr><td>+{m} R</td><td>{format_dynamic_price(t_price, active_sym)}</td><td>${t_prof_usd:.2f}</td><td>{t_prof_eur:.2f} €</td></tr>"
            ms_html += "</table><br>"
            st.markdown(ms_html, unsafe_allow_html=True)
        
        st.markdown("---")
        is_multi_t3 = active_sym.endswith("=F") or any(ext in active_sym.upper() for ext in ["=X", "DX-Y"])
        if is_multi_t3 or is_apex_lock or is_eod_futures_sb: exp_days_t3 = 0.5
        else: exp_days_t3 = 15 if "Trend" in str(row_data.get("Signal", "")) else 3
        
        if exp_days_t3 == 0.5: st.markdown("⏱️ **Geplante Haltedauer:** Intraday (< 1 Tag / Daytrade)")
        else: st.markdown(f"⏱️ **Erwartete Haltedauer:** ca. {exp_days_t3} Handelstage")

        _, b_count, _, _, _ = get_macro_status()
        if b_count >= 4: st.info("💡 **Markt-Empfehlung:** Starker Bullenmarkt. Profil **Home-Run Trend (Maximal-Alpha)** empfohlen.")
        else: st.info("💡 **Markt-Empfehlung:** Defensives Marktumfeld. Profil **Defensiv-Swing / Prop-Guard** empfohlen.")
        
        btn_disabled_prop = is_trade_blocked or is_sandbox_prop or profile_conflict_blocked_prop
        market_open_prop = is_market_open_mez(active_sym, row_data.get('Klasse', 'Futures'))
        admin_bypass_prop = st.session_state.get("admin_poka_bypass", False)
        
        in_session = True
        try:
            ny_tz = zoneinfo.ZoneInfo("America/New_York")
            now_dt = datetime.datetime.now(ny_tz)
        except Exception:
            now_dt = datetime.datetime.now()
        
        wd = now_dt.weekday()
        t_float = now_dt.hour + now_dt.minute / 60.0
        sym_u_chk = str(active_sym).upper().strip()
        
        if is_eod_futures_sb:
            try:
                berlin_tz_late = zoneinfo.ZoneInfo("Europe/Berlin")
                now_mez_late = datetime.datetime.now(berlin_tz_late)
            except Exception:
                now_mez_late = datetime.datetime.now()
            wd_mez_late = now_mez_late.weekday()
            t_mez_late = now_mez_late.hour + now_mez_late.minute / 60.0
            eod_sym_late = normalize_futures_micro_symbol(sym_u_chk)
            if eod_sym_late == "M6E" and (wd_mez_late >= 5 or not (13.0 <= t_mez_late < 18.0)): in_session = False
            elif eod_sym_late == "MGC" and (wd_mez_late >= 5 or not (9.0 <= t_mez_late < 18.0)): in_session = False
            elif eod_sym_late == "MCL" and (wd_mez_late >= 5 or not (9.0 <= t_mez_late < 18.0)): in_session = False
            elif eod_sym_late == "MNQ" and (wd_mez_late >= 5 or not (15.5 <= t_mez_late < 20.5)): in_session = False
        else:
            sym_core_late = normalize_apex_core_symbol(sym_u_chk)
            
            if (sym_core_late == "MNQ" or sym_u_chk in ["ES=F", "MES", "YM=F", "MYM", "RTY=F", "M2K"]) and (wd >= 5 or not (9.5 <= t_float < 15.5)): in_session = False
            elif (sym_core_late == "MCL") and (wd >= 5 or not (8.5 <= t_float < 11.5)): in_session = False
            elif sym_u_chk == "EURUSD=X" and (wd >= 5 or not (7.0 <= t_float < 12.0)): in_session = False
        
        us_status, us_reason = get_us_market_day_status(now_dt)
        is_cme_fut_late = (
            ("=F" in sym_u_chk)
            or (normalize_futures_micro_symbol(sym_u_chk) is not None)
            or (actual_asset_class in ["Futures", "Rohstoffe"])
        )
        us_session_warn_msg = ""
        if is_cme_fut_late:
            if us_status == "HOLIDAY":
                in_session = False
                us_session_warn_msg = "⏸️ US-Börsenfeiertag: Markt geschlossen, kein Einstieg erlaubt."
            elif us_status == "EARLY_CLOSE" and t_float >= 12.75:
                in_session = False
                us_session_warn_msg = "⏸️ US-Brückentag (Early Close): Einstiege nur bis 12:45 ET (18:45 MEZ) erlaubt."

        if us_session_warn_msg:
            st.warning(us_session_warn_msg)
            if not admin_bypass_prop:
                btn_disabled_prop = True
        elif not market_open_prop:
            st.info("⏸️ Markt geschlossen (Wochenende / Außerbörslich). Kurse basieren auf dem letzten Schlusskurs.")
            if not admin_bypass_prop:
                btn_disabled_prop = True
        elif not in_session:
            if is_eod_futures_sb:
                st.warning("⏸️ Außerhalb des validierten EOD-Session-Fensters: Kein Einstieg erlaubt. (M6E: 13:00–18:00 MEZ | MGC/MCL: 09:00–18:00 MEZ | MNQ: 15:30–20:30 MEZ).")
            else:
                st.warning("⏸️ Außerhalb des validierten Session-Fensters: Kein Einstieg erlaubt. (NQ: 15:30–21:30 MEZ | Öl: 14:30–17:30 MEZ | EURUSD: 13:00–18:00 MEZ).")
            if not admin_bypass_prop:
                btn_disabled_prop = True
                
        resono_reason = st.session_state.get("current_resono_res", {}).get("ui_reason", "")
        
        sperrgruende = []
        if has_open_pos and not is_private_prop and not is_eod_futures_sb:
            sperrgruende.append("Konto belegt (Maximal 1 offener Trade)")
            
        if (not market_open_prop or not in_session) and not admin_bypass_prop and not is_private_prop:
            sperrgruende.append("Außerhalb des validierten Session-Fensters")
            
        if profile_conflict_blocked_prop or is_trade_blocked:
            sperrgruende.append("Profil-/Asset-Konflikt für dieses Konto")

        if dir_block_reason:
            sperrgruende.append(dir_block_reason)
            
        if not res_allowed and (not has_open_pos or is_eod_futures_sb) and resono_reason and not is_private_prop:
            sperrgruende.append(resono_reason)
            
        if is_sandbox_prop:
            sperrgruende.append("Sandbox-Modus aktiv")
        if is_private_prop and not is_sandbox_prop:
            btn_disabled_prop = False
            sperrgruende = []
            btn_help_prop = "Bereit zum Einloggen ins Journal (Privatkonto-Bypass)"
        elif admin_bypass_prop:
            btn_disabled_prop = False
            is_trade_blocked = False
            res_allowed = True
            profile_conflict_blocked_prop = False
            sperrgruende = []
            btn_help_prop = "Bereit zum Einloggen ins Journal (Admin-Bypass aktiv)"
        elif sperrgruende:
            btn_disabled_prop = True
            btn_help_prop = "Gesperrt: " + " | ".join(sperrgruende)
        else:
            btn_help_prop = "Bereit zum Einloggen ins Journal"

        st_step_prop, st_fmt_prop = get_number_input_args(raw_cp, active_sym)
        
        real_fill_prop = st.number_input("Tatsächlicher Fill-Preis (Broker)", value=float(raw_cp), step=st_step_prop, format=st_fmt_prop, key=f"fill_prop_{active_sym}", help="Übertrage hier nach der Broker-Ausführung deinen echten Kurs. Standardmäßig mit dem Signal-Kurs vorausgefüllt.")
        real_risk_prop = abs(real_fill_prop - raw_sl)
        real_reward_prop = abs(raw_tp - real_fill_prop)
        effective_crv_prop = (real_reward_prop / real_risk_prop) if real_risk_prop > 0 else 0.0

        if abs(real_fill_prop - raw_cp) > 0.0001:
            if effective_crv_prop < 1.25:
                st.error(f"🛑 Kritische Slippage! Reales CRV auf 1:{effective_crv_prop:.2f} eingebrochen. Einstieg gesperrt (CRV < 1.25).")
                if not admin_bypass_prop:
                    btn_disabled_prop = True
                    if "Kritisches CRV unter 1.25" not in sperrgruende:
                        sperrgruende.append("Kritisches CRV unter 1.25")
                    btn_help_prop = "Gesperrt: " + " | ".join(sperrgruende)
            else:
                st.info(f"ℹ️ Reales CRV nach Fill: 1:{effective_crv_prop:.2f}")

        if st.button("📝 In Prop-Journal einloggen", type="primary", use_container_width=True, key=f"global_log_pf_{active_sym}", disabled=btn_disabled_prop, help=btn_help_prop):
            df_j = load_trade_journal()
            fx_usd_eur = get_fx_rate("$", "EUR")
            
            if is_private_prop:
                if prof_name in ["defensive_swing", "prop_guard", "commodity_scale", "apex_commodity_scale"]:
                    determined_exit_mode = "PROP_DEFENSIVE"
                else:
                    determined_exit_mode = "HOME_RUN_TREND" if "Trend" in str(row_data.get("Signal", "")) else "ALPHA_CASHFLOW"
            elif prof_name in ["apex_lock", "eod_futures", "prop_guard", "defensive_swing", "apex_commodity_scale", "commodity_scale"]:
                determined_exit_mode = "TARGET_LOCKED" if prof_name in ["apex_lock", "eod_futures"] else "PROP_DEFENSIVE"
            else:
                determined_exit_mode = "HOME_RUN_TREND" if "Trend" in str(row_data.get("Signal", "")) else "ALPHA_CASHFLOW"

            pure_risk_usd_real = qty_dyn * real_risk_prop * pt_val
            planned_risk_eur_real = pure_risk_usd_real * fx_usd_eur
            
            if "Keine Gebühren / Raw" in fee_mode_str:
                est_fees_usd_real = 0.0
            elif a_class == "Forex" or is_fx_sidebar:
                est_fees_usd_real = (real_fill_prop + raw_tp) * qty_dyn * pt_val * 0.00003
            elif a_class in ["Futures", "Rohstoffe"] or "=F" in str(active_sym).upper():
                est_fees_usd_real = (real_fill_prop + raw_tp) * qty_dyn * pt_val * 0.00005
            else:
                est_fees_usd_real = 0.0
            
            est_fees_eur_real = est_fees_usd_real * fx_usd_eur

            if effective_crv_prop < 1.25 and abs(real_fill_prop - raw_cp) > 0.0001:
                final_exit_mode_prop = "DEFENSIVE_EMERGENCY"
                trade_notes_prop = f"Prop-Desk ({size_str_dyn}) | Slippage-Alert: Signal {format_dynamic_price(raw_cp, active_sym)} vs Fill {format_dynamic_price(real_fill_prop, active_sym)} (CRV: {effective_crv_prop:.2f})"
            else:
                final_exit_mode_prop = determined_exit_mode
                trade_notes_prop = f"Prop-Desk ({size_str_dyn})"

            new_trade = {
                'id': str(uuid.uuid4())[:8], 'account_name': sel_pf_acc_name,
                'entry_date': datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
                'exit_date': "", 'symbol': active_sym, 'name': row_data.get("_raw_name", active_sym),
                'direction': 'Short' if is_shrt else 'Long',
                'signal_price': raw_cp, 'entry_price': real_fill_prop, 'currency': get_currency_symbol(active_sym),
                'fx_rate': fx_usd_eur, 'position_size': qty_dyn,
                'contract_type': c_type, 'point_value': pt_val, 'base_currency': "USD",
                'invest_eur': round(margin_eur, 2) if margin_eur > 0 else 0.0, 'sl_price': raw_sl, 'current_sl': raw_sl, 'tp_price': raw_tp, 
                'planned_risk_eur': planned_risk_eur_real, 'current_risk_eur': planned_risk_eur_real, 'est_fees_eur': est_fees_eur_real,
                'master_score': row_data.get("Sort_Score", 0), 'setup_type': row_data.get("Signal", ""),
                'mc_robustness': "Prop-Firm Validated", 'atr_days': exp_days_t3,
                'exit_mode': final_exit_mode_prop, 'status': 'OPEN', 'exit_price': None, 'pnl_eur': None, 'pnl_pct': None,
                'r_multiple': None, 'exit_reason': "", 'notes': trade_notes_prop,
                'strategy_version': 'v1.0.0', 'execution_type': 'COPILOT_MANUAL'
            }
            df_j = pd.concat([df_j, pd.DataFrame([new_trade])], ignore_index=True)
            save_trade_journal(df_j)
            st.toast(f"✅ Trade für {active_sym} in '{sel_pf_acc_name}' eingeloggt!", icon="📝")
            st.rerun()
    
#endregion

#region MAIN APP TABS
class DummyTabContext:
    def __enter__(self): return self
    def __exit__(self, exc_type, exc_val, exc_tb): return exc_type is StopIteration

user_perms = get_effective_permissions(st.session_state.username, st.session_state.role)

tab_defs = []
if user_perms.get("can_swing", False):
    tab_defs.append(("⚡ Swing-Scanner", "swing"))
if user_perms.get("can_prop", False):
    tab_defs.append(("🎯 Prop-Desk", "prop"))
tab_defs.append(("🏦 Konto/Lab", "lab"))
if user_perms.get("can_fleet", False):
    tab_defs.append(("🚀 Flotten-Cockpit", "fleet"))

tab_labels = [t[0] for t in tab_defs]
tab_keys = [t[1] for t in tab_defs]

tabs_created = st.tabs(tab_labels)
tab_dict = {k: v for k, v in zip(tab_keys, tabs_created)}

#region TAB 1 UI (DEAKTIVIERT)
_UNUSED_TAB_1_CODE = '''
with tab_watch:

    with st.expander("⚙️ 🛠️ Pro-Modus (Longterm Einstellungen)", expanded=False):
        c_key = "counter_tab1_settings"
        if c_key not in st.session_state: st.session_state[c_key] = 0
        cc = st.session_state[c_key]
        
        with st.form(key=f"form_tab1_{cc}", border=False):
            gs = st.session_state.config.get("global_settings", {})
            new_vals = {}
            
            st.markdown("#### 1. Indikatoren-Schwellenwerte")
            c1, c2, c3, c4, c5 = st.columns(5)
            with c1: new_vals["threshold_mode"] = st.radio("Modus", ["Statisch", "Dynamisch (Z-Score)"], index=["Statisch", "Dynamisch (Z-Score)"].index(gs.get("threshold_mode", "Statisch")), key=f"tm_{cc}")
            with c2: new_vals["rsi_defensiv"] = st.number_input("RSI Kauf (Def)", value=float(gs.get("rsi_defensiv", 35.0)), step=1.0, key=f"rd_{cc}")
            with c3: new_vals["rsi_aggressiv"] = st.number_input("RSI Kauf (Agg)", value=float(gs.get("rsi_aggressiv", 30.0)), step=1.0, key=f"ra_{cc}")
            with c4: new_vals["rsi_sell_defensiv"] = st.number_input("RSI Verkauf (Def)", value=float(gs.get("rsi_sell_defensiv", 70.0)), step=1.0, key=f"rsd_{cc}")
            with c5: new_vals["rsi_sell_aggressiv"] = st.number_input("RSI Verkauf (Agg)", value=float(gs.get("rsi_sell_aggressiv", 80.0)), step=1.0, key=f"rsa_{cc}")
            
            c6, c7, _, _, _ = st.columns(5)
            with c6: new_vals["z_score_buy"] = st.number_input("Z-Score Kauf", value=float(gs.get("z_score_buy", -2.0)), step=0.5, key=f"zb_{cc}")
            with c7: new_vals["z_score_sell"] = st.number_input("Z-Score Verkauf", value=float(gs.get("z_score_sell", 2.0)), step=0.5, key=f"zs_{cc}")
            
            if st.form_submit_button("💾 Einstellungen speichern", use_container_width=True):
                st.session_state.config["global_settings"].update(new_vals)
                save_config(st.session_state.config)
                st.success("Gespeichert!")
                st.rerun()

        col_b1, col_b2 = st.columns(2)
        with col_b1:
            if st.button("❌ Änderungen verwerfen", key="discard_tab1", use_container_width=True):
                st.session_state[c_key] += 1
                st.rerun()
        with col_b2:
            if st.button("🔄 Tab 1 Einstellungen zurücksetzen", key="reset_tab1", use_container_width=True):
                st.session_state.config["global_settings"] = {"threshold_mode": "Statisch", "rsi_defensiv": 35.0, "rsi_aggressiv": 30.0, "rsi_sell_defensiv": 70.0, "rsi_sell_aggressiv": 80.0, "z_score_buy": -2.0, "z_score_sell": 2.0, "ema_trend_default": 200.0, "custom_sectors": [], "risk_mode": "Festes Euro-Risiko (€)", "account_size": 10000.0, "risk_eur": 100.0, "risk_pct": 1.0, "fixed_investment": 1000.0}
                save_config(st.session_state.config)
                st.session_state[c_key] += 1
                st.rerun()

    # --- START NEU: ESG UI ---
    with st.expander("🌱 ESG & Ethik-Filter (Blacklist)", expanded=False):
        esg_cfg = st.session_state.config.get("esg_blacklist", {"aktiv": False, "tickers": []})
        c_esg1, c_esg2 = st.columns([1, 2])
        with c_esg1:
            esg_aktiv = st.checkbox("Ethik-Filter (ESG Blacklist) aktivieren", value=esg_cfg.get("aktiv", False))
            if esg_aktiv != esg_cfg.get("aktiv", False):
                st.session_state.config["esg_blacklist"]["aktiv"] = esg_aktiv
                save_config(st.session_state.config)
                st.rerun()
        with c_esg2:
            current_esg_tickers = esg_cfg.get("tickers", [])
            selected_esg = st.multiselect("Aktuelle Blacklist:", options=current_esg_tickers, default=current_esg_tickers)
            new_esg = st.text_input("Neuen Ticker sperren (z.B. RHM.DE):")
            if st.button("💾 Blacklist speichern", use_container_width=True):
                updated_esg = list(set(selected_esg))
                if new_esg and new_esg.strip().upper() not in updated_esg:
                    updated_esg.append(new_esg.strip().upper())
                st.session_state.config["esg_blacklist"]["tickers"] = updated_esg
                save_config(st.session_state.config)
                st.success("Blacklist aktualisiert!")
                st.rerun()

    render_search_bar("tickers", is_tab1=True)
    render_management_panel("tickers", show_sectors=True)

    with st.expander("⚙️ Individuelle Ticker-Einstellungen (Tabelle)", expanded=False):
        df_c = pd.DataFrame([{"#": i+1, "Ticker": t["symbol"], "Name": t["name"], "Sektor": t.get("sector", "Standard"), "Risiko": t.get("risk_class", "Wachstum/Aggressiv"), "Custom?": t.get("use_custom", False), "Ziel RSI Unten": float(t.get("custom_rsi_buy", 30)), "Ziel RSI Oben": float(t.get("custom_rsi_sell", 70))} for i, t in enumerate(st.session_state.config["tickers"])])
        if not df_c.empty:
            opts_sec = sorted(list(set(["Standard", "Cybersecurity", "Tech", "ETF", "Industrie", "Krypto"] + st.session_state.config["global_settings"].get("custom_sectors", []) + [t.get("sector", "Standard") for t in st.session_state.config["tickers"]])))
            edited = st.data_editor(df_c, hide_index=True, use_container_width=True, disabled=["#", "Ticker", "Name"], column_config={"Sektor": st.column_config.SelectboxColumn(options=opts_sec), "Risiko": st.column_config.SelectboxColumn(options=["Defensiv", "Wachstum/Aggressiv"])})
            upd = [{"symbol": r["Ticker"], "name": r["Name"], "sector": r["Sektor"], "risk_class": r["Risiko"], "use_custom": r["Custom?"], "custom_rsi_buy": float(r["Ziel RSI Unten"]), "custom_rsi_sell": float(r["Ziel RSI Oben"])} for _, r in edited.iterrows()]
            if upd != st.session_state.config["tickers"]: st.session_state.config["tickers"] = upd; save_config(st.session_state.config); st.rerun()

    st.markdown("---")
    if st.button("🔔 Alarm Bot aktualisieren (GitHub Push)", use_container_width=True):
        ok, msg = push_to_github()
        st.success(msg) if ok else st.error(msg)

    t_list = [t["symbol"] for t in st.session_state.config["tickers"]]
    if t_list:
        with st.spinner("Lade Wochen-Daten..."):
            try:
                b_df = fetch_market_data(t_list, "5y", "1wk")
                if isinstance(b_df.columns, pd.MultiIndex) and len(t_list) == 1: b_df.columns = b_df.columns.get_level_values(0)
                res_t1, tb_data = {}, []
                for t_dict in st.session_state.config["tickers"]:
                    sym, rsk, cst = t_dict["symbol"], t_dict["risk_class"], t_dict["use_custom"]
                    t_b = float(t_dict["custom_rsi_buy"]) if cst else st.session_state.config["global_settings"]["rsi_defensiv" if rsk == "Defensiv" else "rsi_aggressiv"]
                    t_s = float(t_dict["custom_rsi_sell"]) if cst else st.session_state.config["global_settings"]["rsi_sell_defensiv" if rsk == "Defensiv" else "rsi_sell_aggressiv"]
                    
                    df_t = b_df[sym].copy() if len(t_list) > 1 else b_df.copy()
                    if not df_t.empty and "Close" in df_t:
                        glob_cfg = st.session_state.config.get("global_settings", {})
                        dyn_mode = glob_cfg.get("threshold_mode", "Statisch") == "Dynamisch (Z-Score)"
                        z_b_val = float(glob_cfg.get("z_score_buy", -2.0))
                        z_s_val = float(glob_cfg.get("z_score_sell", 2.0))
                        
                        calc = calc_rsi_and_targets(df_t, t_b, t_s, strategy_mode="5_saeulen_core", is_dynamic=dyn_mode, z_buy=z_b_val, z_sell=z_s_val)
                        if calc:
                            r, p_b, p_s, plot, details = calc
                            res_t1[sym] = (plot, t_b, t_s, t_dict["name"], t_dict["sector"])
                            c_p_raw = plot['Close'].iloc[-1]
                            c_p, warn_icon = validate_price_sanity(c_p_raw, plot)
                            
                            rs_ratio = calc_relative_strength(sym, plot)
                            if rs_ratio is None: rs_str = "⚪ N/A"
                            elif rs_ratio >= 1.05: rs_str = f"🟢 {rs_ratio:.2f}"
                            elif rs_ratio < 0.95: rs_str = f"🔴 {rs_ratio:.2f}"
                            else: rs_str = f"⚪ {rs_ratio:.2f}"
                            
                            ema_200 = plot['EMA_200'].iloc[-1]
                            ema_20 = plot['EMA_20'].iloc[-1]
                            
                            esg_cfg = st.session_state.config.get("esg_blacklist", {})
                            is_esg_blocked = esg_cfg.get("aktiv", False) and sym in esg_cfg.get("tickers", [])

                            if is_esg_blocked: signal_text = "🚫 ESG-Sperre"
                            elif r >= t_s: signal_text = "🔴 Zu teuer"
                            elif r <= t_b:
                                if c_p > ema_200: signal_text = "🟢 Kaufen"
                                elif c_p > ema_20: signal_text = "🟠 Bodenbildung (Rebound)"
                                else: signal_text = "🔴 Blockiert (Trend)"
                            else: signal_text = "➖ Warten"
                            if is_esg_blocked: signal_text = "🚫 ESG-Sperre"
                            elif r >= t_s: signal_text = "🔴 Zu teuer"
                            elif "Trend-Kauf" in details["ampel"]: signal_text = details["ampel"]
                            elif r <= t_b:
                                if c_p > ema_200: signal_text = "🟢 Kaufen"
                                elif c_p > ema_20: signal_text = "🟠 Bodenbildung (Rebound)"
                                else: signal_text = "🔴 Blockiert (Trend)"
                            else: signal_text = "➖ Warten"
                            sl, tp, crv_rating = calculate_sl_tp_crv(plot, c_p, p_s, "tab1")

                            mc_ratio, mc_label = run_monte_carlo_test(c_p, sl, tp)
                            fx_rate = get_fx_rate(get_currency_symbol(sym))
                            pos_size, inv_cap, _, _, _ = calculate_position_size(c_p, sl, tp, st.session_state.config, fx_rate)
                            pos_size_str = f"{int(pos_size)} Stk." if float(pos_size).is_integer() else f"{pos_size:.4f} Stk."
                        
                            tb_data.append({
                            "Sektor": t_dict["sector"], "Ticker": sym, "Name": t_dict["name"], 
                            "Kurs": f"{c_p:.2f} {warn_icon}".strip(), "RSI": f"{r:.2f}", "Z-Score": f"{details.get('z_score', 0):.2f}",
                            "Säulen-Details": details["breakdown"], "Rel. Stärke": rs_str, 
                            "Kauf-Zielpreis": f"{p_b:.2f}", "Verkauf-Zielpreis": f"{p_s:.2f}", 
                            "Stop Loss (SL)": f"{sl:.2f}", "Take Profit (TP)": f"{tp:.2f}", 
                            "CRV Rating": crv_rating, "Signal": signal_text, 
                            "Plateau": details.get("plateau", "⚪ N/A"), "Monte-Carlo": mc_label,
                            "Stückzahl": pos_size_str, "Investition": f"{inv_cap:,.2f} €"
                            })
                if tb_data:
                    st.subheader("📊 Live-Auswertung")
                    df_res = pd.DataFrame(tb_data)
                    sel_sec = st.selectbox("📂 Nach Sektor filtern:", ["Alle"] + sorted(list(df_res["Sektor"].unique())))
                    f_res = df_res if sel_sec == "Alle" else df_res[df_res["Sektor"] == sel_sec]
                   
                    def highlight_tab1(row):
                        sig = str(row["Signal"])
                        if "ESG-Sperre" in sig: return ["background-color: #e2e3e5; color: #383d41; text-decoration: line-through;"] * len(row)
                        if "Zu teuer" in sig or "Blockiert" in sig: return ["background-color: #f8d7da; color: #721c24; font-weight: bold"] * len(row)
                        if "Bodenbildung" in sig: return ["background-color: #fff3cd; color: #856404; font-weight: bold"] * len(row)
                        if "Kaufen" in sig: return ["background-color: #d4edda; color: #155724; font-weight: bold"] * len(row)
                        if "Trend-Kauf" in sig: return ["background-color: #cce5ff; color: #004085; font-weight: bold"] * len(row)
                        return [""] * len(row)
                    st.dataframe(f_res.style.apply(highlight_tab1, axis=1), use_container_width=True, hide_index=True)
                    
            except Exception as e: st.error(f"Fehler: {e}")
'''
#endregion

#region TAB 2 UI
tab_screen = tab_dict.get("swing", DummyTabContext())
with tab_screen:
    if "swing" not in tab_dict: raise StopIteration
    st.header("⚡ Shortterm Scanner & Scoring")
    st.markdown("Durchsuche vordefinierte Markt-Universen nach deinen Kriterien und speichere die besten Setups als Favoriten.")
    active_signals = load_active_signal_inbox()
    cme_list = ["MNQ", "MES", "MYM", "M2K", "MCL", "MGC", "SIL", "QG", "MHG", "M6E", "NQ", "ES", "YM", "RTY", "CL", "GC", "SI", "NG", "HG", "6E"]
    
    swing_signals = []
    for sig in active_signals:
        s_sym = str(sig.get("symbol", "")).upper().strip()
        is_fut_fx = s_sym.endswith("=F") or s_sym.endswith("=X") or "DX-Y" in s_sym or s_sym in cme_list
        if not is_fut_fx:
            swing_signals.append(sig)
            
    if swing_signals:
        swing_signals = sorted(swing_signals, key=lambda x: float(x.get("score", 0)), reverse=True)
        with st.container(border=True):
            st.markdown("#### ⚡ Aktive Co-Pilot Signale (Aktien & Krypto)")
            unique_swing_syms = list(set([s.get("symbol") for s in swing_signals if s.get("symbol")]))
            live_prices_swing = {}
            if unique_swing_syms:
                try:
                    df_live_swing = fetch_market_data(unique_swing_syms, "5d", "1d")
                    for sym in unique_swing_syms:
                        live_p = None
                        if isinstance(df_live_swing.columns, pd.MultiIndex):
                            if sym in df_live_swing.columns.get_level_values(0):
                                live_p = float(df_live_swing[sym]["Close"].dropna().iloc[-1])
                            elif sym in df_live_swing.columns.get_level_values(1):
                                live_p = float(df_live_swing.xs(sym, level=1, axis=1)["Close"].dropna().iloc[-1])
                        elif "Close" in df_live_swing.columns:
                            live_p = float(df_live_swing["Close"].dropna().iloc[-1])
                        if live_p is not None:
                            live_prices_swing[sym] = live_p
                except Exception:
                    pass

            for idx, sig in enumerate(swing_signals):
                try:
                    ts_val = sig.get("timestamp", "")
                    if isinstance(ts_val, (int, float)):
                        entry_ts = float(ts_val)
                    else:
                        ts_str = str(ts_val).replace("Z", "+00:00")
                        sig_ts = datetime.datetime.fromisoformat(ts_str)
                        entry_ts = sig_ts.timestamp()
                    age_min = int((datetime.datetime.now(datetime.timezone.utc).timestamp() - entry_ts) / 60)
                except (ValueError, TypeError, AttributeError, Exception):
                    age_min = 0

                is_short = sig.get("direction", "").upper() == "SHORT"
                dir_badge = "🟣 SHORT" if is_short else "🟢 LONG"
                
                c_sig1, c_sig2, c_sig3 = st.columns([3, 4, 3])
                with c_sig1:
                    st.markdown(f"**{sig.get('symbol', 'N/A')}** | {dir_badge} | Timeframe: `{sig.get('timeframe', 'N/A')}`")
                    st.markdown(f"*{sig.get('setup', 'N/A')}* | Master-Score: **{sig.get('score', 0)}/100**")
                    st.caption(f"⏱️ vor {age_min} Min.")
                with c_sig2:
                    st.markdown(f"**Trigger:** {sig.get('current_price', 'N/A')} | **Max. Limit:** {sig.get('max_limit_price', 'N/A')}")
                    st.markdown(f"**Stop-Loss:** {sig.get('sl_price', 'N/A')} | **Take-Profit (+1.0 R):** {sig.get('tp_price', 'N/A')}")
                with c_sig3:
                    acc_list = sig.get('accounts', [])
                    routing_recs = sig.get('routing_recommendations', [])
                    if routing_recs:
                        badges = []
                        for rec in routing_recs:
                            acc_name = rec.get("name", "Unbekannt")
                            a_type = str(rec.get("type", "")).upper()
                            a_prof = rec.get("profile", "")
                            badges.append(f"<span style='background-color:#1E293B; border:1px solid #475569; color:#E2E8F0; padding:2px 6px; border-radius:4px; font-size:0.8em; margin-right:4px; display:inline-block; margin-bottom:4px;'>🎯 [{a_type}] {acc_name} - {a_prof}</span>")
                        st.markdown(f"<div style='margin-bottom:8px;'>{''.join(badges)}</div>", unsafe_allow_html=True)
                    elif acc_list:
                        badges = []
                        for acc in acc_list:
                            badges.append(f"<span style='background-color:#1E293B; border:1px solid #475569; color:#E2E8F0; padding:2px 6px; border-radius:4px; font-size:0.8em; margin-right:4px;'>🎯 {acc}</span>")
                        st.markdown(f"<div style='margin-bottom:8px;'>{''.join(badges)}</div>", unsafe_allow_html=True)
                        
                    c_btn_load, c_btn_dismiss = st.columns([4, 1])
                    with c_btn_load:
                        sym = sig.get('symbol', '')
                        live_price = live_prices_swing.get(sym)
                        try:
                            max_lim = float(sig.get('max_limit_price', 0))
                        except (ValueError, TypeError):
                            max_lim = 0.0
                            
                        limit_destroyed = False
                        if live_price and max_lim > 0:
                            if is_short and live_price < max_lim: limit_destroyed = True
                            elif not is_short and live_price > max_lim: limit_destroyed = True
                            
                        if limit_destroyed:
                            st.button("🚫 Invalidiert (Limit überschritten)", key=f"btn_inbox_load_t1_{sig.get('id', idx)}", use_container_width=True, disabled=True)
                        else:
                            if st.button("🎯 In Order-Desk laden", key=f"btn_inbox_load_t1_{sig.get('id', idx)}", use_container_width=True):
                                st.session_state["inbox_order_payload"] = sig
                                st.session_state["active_order_ticker"] = sig.get("symbol")
                                st.session_state["active_futures_order"] = None
                                st.toast(f"🎯 Signal {sig.get('symbol')} ({sig.get('direction', '')}) in Order-Desk übertragen!", icon="⚡")
                                st.rerun()
                    with c_btn_dismiss:
                        if st.button("✕", key=f"btn_inbox_dismiss_t1_{sig.get('id', idx)}", help="Signal ignorieren/ausblenden", use_container_width=True):
                            sig_id = sig.get('id')
                            if sig_id:
                                try:
                                    state_file = get_user_file("alert_state.json")
                                    a_state = {}
                                    if os.path.exists(state_file):
                                        with open(state_file, "r", encoding="utf-8") as f: a_state = json.load(f)
                                    a_state.setdefault("dismissed_signals", [])
                                    if sig_id not in a_state["dismissed_signals"]:
                                        a_state["dismissed_signals"].append(sig_id)
                                    with open(state_file, "w", encoding="utf-8") as f: json.dump(a_state, f, indent=4)
                                    if st.session_state.get("inbox_order_payload", {}).get("id") == sig_id:
                                        st.session_state["inbox_order_payload"] = None
                                except Exception: pass
                            st.rerun()
                st.markdown("---")
    else:
        st.caption("⚪ Keine neuen Swing-Signale (Aktien/Krypto) in den letzten 4 Stunden.")

    with st.expander("🛠️ AEGIS MIND Engine — Säulen & Konfluenz", expanded=False):
        st.info("💡 **Poka-Yoke (Fehlervermeidung):** Die Indikator-Aktivierung erfolgt vollautomatisch und dynamisch über die Asset-DNA des jeweiligen Marktes. Ein manuelles Deaktivieren ist zum Schutz der Strategie-Integrität ('Rules Never Bend') ausgeschlossen.")
        
        c_pm1, c_pm2, c_pm3, c_pm4 = st.columns(4)
        with c_pm1:
            st.metric("EMA 200 (Killerkriterium)", "🟢 Aktiv", help="Prüft den übergeordneten Trend. Kurse unter dem EMA 200 blockieren Reversals bei Aktien (Schutz vor fallenden Messern).")
            st.metric("Volumen-Validierung", "🟢 Aktiv", help="Prüft überdurchschnittliches Handelsvolumen (> 20er SMA). Neutralisiert sich bei Datenfeeds ohne Volumendaten automatisch.")
        with c_pm2:
            st.metric("Wilder's RSI", "🟢 Aktiv", help="Misst extreme Übertreibungen nach Wilder's Glättung (Setup A: <30 bzw. <25 bei Krypto; Setup B: Ruhezone 38–52).")
            st.metric("Keltner-Kanal", "🟢 Aktiv", help="ATR-basierter Volatilitätskanal (EMA 20 + 2.0x ATR) zur frühzeitigen Identifikation dynamischer Trend-Ausbrüche.")
        with c_pm3:
            st.metric("Bollinger Bänder", "🟢 Aktiv", help="Erkennt statistische Überdehnungen anhand von 2 Standardabweichungen vom gleitenden Durchschnitt.")
            st.metric("Plateau-Check", "🟢 Aktiv", help="Schutzschild 2: Testet Nachbarperioden gegen Curve-Fitting und bestraft isolierte statistische Zufallstreffer.")
        with c_pm4:
            st.metric("MACD Momentum", "🟢 Aktiv", help="Bestätigt die Richtungsdynamik und das Einsetzen von neuem Momentum in Trendrichtung.")
    st.subheader("📂 Universen & Listen verwalten")
    col_u1, col_u2 = st.columns(2)
    with col_u1:
        with st.expander("📂 Listen verwalten (Neu / Löschen)", expanded=False):
            new_u = st.text_input("Neue Liste erstellen (z.B. 'Meine Tech Aktien'):", key="new_u")
            if st.button("➕ Liste erstellen") and new_u:
                f_name = new_u.replace(" ", "_").lower() + ".json"
                os.makedirs(MEGA_LISTS_DIR, exist_ok=True)
                with open(os.path.join(MEGA_LISTS_DIR, f_name), "w", encoding="utf-8") as f: json.dump([], f)
                st.success(f"Liste '{new_u}' erstellt!"); st.rerun()
            st.markdown("---")
            available_universes = list(st.session_state.config.get("scan_universes", {}).keys())
            del_u = st.selectbox("Liste komplett löschen:", ["- Auswählen -"] + available_universes, key="del_u_list")
            if st.button("🗑️ Liste löschen") and del_u != "- Auswählen -":
                f_name = del_u.replace(" ", "_").lower() + ".json"
                f_path = os.path.join(MEGA_LISTS_DIR, f_name)
                if os.path.exists(f_path): os.remove(f_path)
                del st.session_state.config["scan_universes"][del_u]
                st.success(f"Liste '{del_u}' wurde physisch gelöscht!"); st.rerun()

    with col_u2:
        with st.expander("✏️ Ticker in Liste bearbeiten / löschen", expanded=False):
            if available_universes:
                sel_u = st.selectbox("Liste auswählen:", available_universes, key="sel_u")
                tickers_in_list = st.session_state.config["scan_universes"][sel_u].get("tickers", [])
                del_opt = {f"{t['symbol']} ({t['name']})": t['symbol'] for t in tickers_in_list}
                to_delete = st.multiselect("Wähle Wertpapiere zum Löschen:", list(del_opt.keys()), key="del_u_tickers")
                if st.button("🗑️ Ausgewählte Ticker löschen", type="primary", key="btn_del_u_tickers") and to_delete:
                    syms_del = [del_opt[i] for i in to_delete]
                    new_data = [t for t in tickers_in_list if t["symbol"] not in syms_del]
                    f_name = sel_u.replace(" ", "_").lower() + ".json"
                    with open(os.path.join(MEGA_LISTS_DIR, f_name), "w", encoding="utf-8") as f: json.dump(new_data, f, indent=4)
                    st.success("Ticker erfolgreich gelöscht!"); st.rerun()
                st.markdown("---")
                st.write("Schnelleingabe (Tabelle):")
                df_u = pd.DataFrame(tickers_in_list)
                if df_u.empty: df_u = pd.DataFrame(columns=["symbol", "name"])
                ed_u = st.data_editor(df_u, num_rows="dynamic", use_container_width=True, key="ed_u")
                if st.button("💾 Tabellen-Änderungen speichern", key="save_u"):
                    new_data = [{"symbol": r["symbol"], "name": r["name"]} for _, r in ed_u.iterrows() if pd.notna(r.get("symbol")) and str(r.get("symbol")).strip() != ""]
                    f_name = sel_u.replace(" ", "_").lower() + ".json"
                    with open(os.path.join(MEGA_LISTS_DIR, f_name), "w", encoding="utf-8") as f: json.dump(new_data, f, indent=4)
                    st.success(f"{sel_u} wurde aktualisiert!"); st.rerun()
            else: st.info("Keine Listen vorhanden.")
    st.markdown("---")
    st.subheader("⚙️ Scanner-Kriterien & Universum")
    available_universes = list(st.session_state.config.get("scan_universes", {}).keys())
    
    # Sektoren filtern basierend auf Anlageklasse
    crypto_tags = []
    equity_tags = []
    for tag in available_universes:
        tag_upper = tag.upper()
        is_crypto_tag = ("KRYPTO" in tag_upper) or ("CRYPTO" in tag_upper)
        if not is_crypto_tag:
            for t in st.session_state.config.get("scan_universes", {}).get(tag, {}).get("tickers", []):
                if any(ext in str(t.get("symbol", "")).upper() for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]):
                    is_crypto_tag = True
                    break
        
        if is_crypto_tag and not ("FUTURES" in tag_upper or "CME" in tag_upper):
            crypto_tags.append(tag)
        elif not is_crypto_tag:
            equity_tags.append(tag)
    
    scan_asset_filter = st.radio(
        "Anlageklasse für den Scan (Primärer Fokus: Aktien & ETFs):", 
        ['📈 Aktien & ETFs', '🪙 Krypto'],
        index=0,
        format_func=lambda x: "🪙 Krypto (Labor-Modus)" if x == "🪙 Krypto" else x,
        horizontal=True
    )

    scan_mode_z = st.radio("Berechnungs-Modus (RSI vs. Z-Score):", ["Statisch (RSI)", "Dynamisch (Z-Score)"], horizontal=True, key="scan_mode_z")
    
    valid_tags = crypto_tags if scan_asset_filter == '🪙 Krypto' else equity_tags
    default_tags = valid_tags if valid_tags else None

    if scan_asset_filter == '🪙 Krypto':
        scan_all_tags = True
        selected_tags = valid_tags
        st.caption(f"📁 Scanne automatisch alle {len(valid_tags)} Krypto-Listen ({', '.join(valid_tags[:4])}...)")
    else:
        scan_all_tags = st.checkbox("🌐 Alle verfügbaren Listen dieser Klasse scannen", value=True, key="scan_all_tags_cb")
        if scan_all_tags:
            st.caption(f"📁 Scanne alle {len(valid_tags)} Listen dieser Anlageklasse ({', '.join(valid_tags[:4])}...)")
            selected_tags = valid_tags
        else:
            selected_tags = st.multiselect("Gezielte Listen auswählen:", valid_tags, default=valid_tags[:3] if len(valid_tags) >= 3 else valid_tags)

    with st.form(key="scanner_form", border=False):
        c1, c2, c3 = st.columns(3)
        with c1: scan_tf = st.radio("Timeframe:", ["1d", "1wk"], key="scan_tf", horizontal=True)
        with c2: 
            default_rsi = 25.0 if scan_asset_filter == '🪙 Krypto' else 30.0
            default_z = -2.2 if scan_asset_filter == '🪙 Krypto' else -2.0
            asset_key_suffix = "crypto" if scan_asset_filter == '🪙 Krypto' else "equity"
            if scan_mode_z == "Statisch (RSI)":
                scan_limit = st.number_input("RSI Grenzwert:", value=default_rsi, step=1.0, key=f"scan_limit_rsi_{asset_key_suffix}")
            else:
                scan_limit = st.number_input("Z-Score Grenzwert:", value=default_z, step=0.5, key=f"scan_limit_z_{asset_key_suffix}")
        with c3: 
            st.write("")
        run_scanner = st.form_submit_button("🚀 Scanner starten", type="primary", use_container_width=True)

    st.markdown("---")
    st.subheader("📋 Suchergebnisse & Favoriten-Auswahl")
    
    if "scanner_results" not in st.session_state: st.session_state.scanner_results = pd.DataFrame()
    
    if run_scanner:
        if not selected_tags:
            st.warning("⚠️ Bitte wähle mindestens einen Tag aus.")
        else:
            with st.spinner("Initialisiere Live-Scan..."):
                all_tickers_to_scan = []
                seen_symbols = set()
                
                for tag in selected_tags:
                    tag_data = st.session_state.config.get("scan_universes", {}).get(tag, {})
                    for t_dict in tag_data.get("tickers", []):
                        sym = str(t_dict["symbol"]).strip()
                        sym_u = sym.upper()
                        tag_u = str(tag).upper()
                        
                        # Strict Asset-Check basierend auf der Pill-Auswahl
                        is_crypto_sym = any(ext in sym_u for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]) or ("KRYPTO" in tag_u or "CRYPTO" in tag_u)
                        is_forex_sym = any(ext in sym_u for ext in ["=X", "DX-Y"])
                        is_future_sym = "=F" in sym_u
                        
                        keep = False
                        if scan_asset_filter == '📈 Aktien & ETFs' and not (is_crypto_sym or is_forex_sym or is_future_sym):
                            keep = True
                        elif scan_asset_filter == '🪙 Krypto' and is_crypto_sym and not (is_forex_sym or is_future_sym):
                            keep = True
                            if "-" not in sym_u and "." not in sym_u:
                                sym = f"{sym_u}-USD"
                        
                        if keep and sym not in seen_symbols:
                            seen_symbols.add(sym)
                            merged_t = t_dict.copy()
                            merged_t["symbol"] = sym
                            merged_t["source_universe"] = tag
                            all_tickers_to_scan.append(merged_t)
                            
            if not all_tickers_to_scan:
                st.warning("Keine Ticker in den ausgewählten Tags gefunden.")
            else:
                # Setup für Progressive Live-Loading (Batching / Chunking)
                BATCH_SIZE = 25
                total_tickers = len(all_tickers_to_scan)
                scan_results_list = []
                
                # Container für Live-UI Updates
                live_status = st.empty()
                live_progress = st.progress(0)
                live_table_preview = st.empty()
                
                esg_cfg = st.session_state.config.get("esg_blacklist", {})
                period = "1y" if scan_tf == "1d" else "5y"
                
                for i in range(0, total_tickers, BATCH_SIZE):
                    batch = all_tickers_to_scan[i:i + BATCH_SIZE]
                    batch_symbols = [t["symbol"] for t in batch]
                    
                    live_status.text("Laden...")
                    live_progress.progress(min((i + BATCH_SIZE) / total_tickers, 1.0))
                    
                    try:
                        b_df = fetch_market_data(batch_symbols, period, scan_tf)
                        if isinstance(b_df.columns, pd.MultiIndex) and len(batch_symbols) == 1: 
                            b_df.columns = b_df.columns.get_level_values(0)
                            
                        for t_dict in batch:
                            sym, name, source_u = t_dict["symbol"], t_dict["name"], t_dict["source_universe"]
                            
                            if esg_cfg.get("aktiv", False) and sym in esg_cfg.get("tickers", []):
                                continue
                                
                            try:
                                df_t = b_df[sym].copy() if (isinstance(b_df.columns, pd.MultiIndex) and sym in b_df.columns.get_level_values(0)) else (b_df.xs(sym, level=1, axis=1).copy() if isinstance(b_df.columns, pd.MultiIndex) else b_df.copy())
                            except Exception:
                                continue
                                
                            if not df_t.empty and "Close" in df_t:
                                t_sell = st.session_state.config["tab2_settings"].get("rsi_sell", 70.0)
                                is_dyn = (scan_mode_z == "Dynamisch (Z-Score)")
                                calc = calc_rsi_and_targets(df_t, scan_limit if not is_dyn else 30.0, t_sell, strategy_mode="5_saeulen_core", is_dynamic=is_dyn, z_buy=scan_limit if is_dyn else -2.0, ticker=sym)
                                
                                if calc:
                                    r, p_b, p_s, plot, details = calc
                                    is_crypto_scan = (details.get("asset_class") == "CRYPTO")
                                    ampel_str = str(details.get("ampel", ""))
                                    is_hit = (
                                        (details.get("z_score", 0) <= scan_limit if is_dyn else r <= scan_limit)
                                        or ("Long" in ampel_str)
                                        or ("Kauf" in ampel_str)
                                    )
                                    min_atr_req = 1.5 if is_crypto_scan else 2.5
                                    if not is_hit or details.get("atr_pct", 0.0) < min_atr_req:
                                        continue
                                    c_p_raw = plot['Close'].iloc[-1]
                                    c_p, warn_icon = validate_price_sanity(c_p_raw, plot)
                                    rs_ratio = calc_relative_strength(sym, plot)
                                    sl, tp, crv_rating = calculate_sl_tp_crv(plot, c_p, p_s, "tab2")
                                    
                                    mc_ratio, mc_label = run_monte_carlo_test(c_p, sl, tp)
                                    fx_rate = get_fx_rate(get_currency_symbol(sym))
                                    pos_size, inv_cap, max_r_eur, fee_rt, _ = calculate_position_size(c_p, sl, tp, st.session_state.config, fx_rate)
                                    m_score_val, m_score_str, m_score_breakdown = calculate_master_score(details, crv_rating, rs_ratio, r, scan_limit)

                                    if m_score_val >= 70:
                                        ampel_display = "🟢 Long"
                                    elif m_score_val <= 35:
                                        ampel_display = "🟣 Short"
                                    else:
                                        ampel_display = "⚪ Neutral"
                                        
                                    if esg_cfg.get("aktiv", False) and sym in esg_cfg.get("tickers", []):
                                        ampel_display = "🚫 ESG-Sperre"

                                    rsi_display = f"{r:.2f} (Z: {details.get('z_score', 0):.2f})" if details.get("is_dynamic") else f"{r:.2f}"
                                    scan_results_list.append({
                                        "Favorit": False, "Kategorie": source_u, "Ticker": sym, "Name": name, 
                                        "DNA": details.get("dna", "⚪ N/A"), "ATR%": details.get("atr_pct", 0.0),
                                        "Kurs": f"{format_dynamic_price(c_p, sym)} {warn_icon}".strip(), "RSI": rsi_display, 
                                        "Master-Score": m_score_str, "Score-Details": m_score_breakdown, 
                                        "Ampel": ampel_display, "Säulen": f"{details['score']}/{details['score_max']}", 
                                        "Säulen-Details": details["breakdown"], "Plateau": details.get("plateau", "⚪ N/A"), 
                                        "Sort_Score": m_score_val, "CRV Rating": crv_rating, 
                                        "Rel. Stärke": f"{rs_ratio:.2f}" if rs_ratio else "N/A",
                                        "MC_Ratio": mc_ratio, "Monte-Carlo": mc_label,
                                        "Stückzahl": f"{int(pos_size)} Stk." if float(pos_size).is_integer() else f"{pos_size:.4f} Stk.", 
                                        "Investition": f"{inv_cap:,.2f} €",
                                        "SL": sl, "TP": tp, "MaxRiskEur": max_r_eur,
                                        "ATR": details.get("atr", 0.0)
                                    })
                    except Exception:
                        pass
                    
                    # Nach jedem Batch: Puffer aktualisieren und Live-Tabelle sortiert ausgeben
                    if scan_results_list:
                        temp_df = pd.DataFrame(scan_results_list).sort_values(by=["Sort_Score", "RSI"], ascending=[False, True])
                        st.session_state.scanner_results = temp_df
                        with live_table_preview.container():
                            st.caption(f"🔄 Live-Zwischenstand ({len(scan_results_list)} Treffer bisher gefiltert)...")
                            st.dataframe(temp_df[["Kategorie", "Ticker", "Name", "Kurs", "Master-Score", "Ampel"]].head(5), use_container_width=True, hide_index=True)

                # Aufräumen der Live-Anzeigen nach Beendigung
                live_status.empty()
                live_progress.empty()
                live_table_preview.empty()
                if scan_results_list:
                    st.success(f"✅ Scan abgeschlossen! {len(scan_results_list)} relevante Setups gefunden.")
                else:
                    st.session_state.scanner_results = pd.DataFrame()
                    st.info(f"ℹ️ Scan über {total_tickers} Werte abgeschlossen: Aktuell notiert kein Wert in der überverkauften Extremzone (Z <= {scan_limit} bzw. RSI <= {scan_limit}). Alle geprüften Werte sind aktuell neutral oder überhitzt.")

    if "scanner_results" in st.session_state and not st.session_state.scanner_results.empty:
        st.info("Wähle deine Favoriten in der linken Spalte aus und speichere sie ab.")
        disp_df = st.session_state.scanner_results.copy()
        
        # --- NEU: Gesamtsieger (Overall Top 3) ---
        st.markdown("### 🏆 Top Picks (Gesamtauswahl)")
        overall_top3 = disp_df.head(3)
        if not overall_top3.empty:
            cols_ov = st.columns(3)
            medals = ["🥇 1. Platz", "🥈 2. Platz", "🥉 3. Platz"]
            for i, (_, row) in enumerate(overall_top3.iterrows()):
                with cols_ov[i]:
                    # Zeigt auch an, aus welchem Universum der Gesamtsieger stammt
                    score_val = row["Sort_Score"]
                    if score_val >= 70:
                        delta_str = "↑ 🟢 Long"
                    elif score_val <= 35:
                        delta_str = "↓ 🟣 Short"
                    else:
                        delta_str = "→ ⚪ Neutral"
                    st.metric(label=f"{medals[i]}: {row['Ticker']} ({row['Kategorie']})", value=row["Master-Score"], delta=delta_str, delta_color="off")
        st.markdown("---")
        
        # 1. Top-Picks pro Universum anzeigen (Kacheln)
        st.markdown("### 🏅 Top 3 pro Universum")
        for univ in disp_df["Kategorie"].unique():
            univ_df = disp_df[disp_df["Kategorie"] == univ].head(3) 
            if not univ_df.empty:
                st.markdown(f"**{univ}**")
                cols = st.columns(3)
                for i, (_, row) in enumerate(univ_df.iterrows()):
                    with cols[i]:
                        score_val = row["Sort_Score"]
                        if score_val >= 70:
                            delta_str = "↑ 🟢 Long"
                        elif score_val <= 35:
                            delta_str = "↓ 🟣 Short"
                        else:
                            delta_str = "→ ⚪ Neutral"
                        st.metric(label=f"{medals[i]}: {row['Ticker']}", value=row["Master-Score"], delta=delta_str, delta_color="off")
        
        st.markdown("---")
        
        # --- FIX: Die Farb-Funktion wieder einfügen! ---
        def highlight_ampel(val):
            val_str = str(val)
            if "🟢 Long" in val_str: return "background-color: rgba(16, 185, 129, 0.15); color: #10B981; font-weight: bold"
            if "🟣 Short" in val_str: return "background-color: rgba(168, 85, 247, 0.15); color: #C084FC; font-weight: bold"
            if "⚪ Neutral" in val_str: return "background-color: transparent; color: #94A3B8;"
            if "Blockiert" in val_str or "Zu teuer" in val_str or "ESG-Sperre" in val_str: return "background-color: rgba(239, 68, 68, 0.15); color: #EF4444; font-weight: bold"
            return ""
        # 2. Dynamischer Filter für die Haupttabelle
        sel_univ = st.selectbox("📂 Universum filtern:", ["Alle Universen"] + sorted(list(disp_df["Kategorie"].unique())), key="swing_scanner_univ_filter")
        filtered_df = disp_df if sel_univ == "Alle Universen" else disp_df[disp_df["Kategorie"] == sel_univ]
        
        if not filtered_df.empty:
            filtered_df_clean = filtered_df.drop(columns=["Sort_Score"]).reset_index(drop=True)
            
            if "scanner_favorite_tickers" not in st.session_state: st.session_state.scanner_favorite_tickers = []
            if "active_order_ticker" not in st.session_state: st.session_state.active_order_ticker = None
            if "scanner_info_tickers" not in st.session_state: st.session_state.scanner_info_tickers = []
            
            filtered_df_clean.drop(columns=["🛒 Order", "🔍 Info", "Favorit"], inplace=True, errors='ignore')
            filtered_df_clean["Favorit"] = filtered_df_clean["Ticker"].isin(st.session_state.scanner_favorite_tickers)
            filtered_df_clean.insert(1, "🛒 Order", filtered_df_clean["Ticker"] == st.session_state.active_order_ticker)
            filtered_df_clean.insert(2, "🔍 Info", filtered_df_clean["Ticker"].isin(st.session_state.scanner_info_tickers))
            display_cols = ["Favorit", "🛒 Order", "🔍 Info", "Ticker", "Name", "Kategorie", "DNA", "Kurs", "Master-Score", "Ampel"]
            edited_df = st.data_editor(
                filtered_df_clean[display_cols].style.map(highlight_ampel, subset=["Ampel"]), 
                hide_index=True, 
                use_container_width=True, 
                disabled=["Ticker", "Name", "Kategorie", "DNA", "Kurs", "Master-Score", "Ampel"], 
                column_config={
                    "Favorit": st.column_config.CheckboxColumn("📌 Speichern", default=False),
                    "🛒 Order": st.column_config.CheckboxColumn("🛒 Order", default=False),
                    "🔍 Info": st.column_config.CheckboxColumn("🔍 Info", default=False)
                },
                key="scanner_editor"
            )
            
            # Info-Boxen (Multi-Select fähig)
            new_infos = edited_df[edited_df["🔍 Info"] == True]["Ticker"].tolist()
            if set(new_infos) != set(st.session_state.scanner_info_tickers):
                st.session_state.scanner_info_tickers = new_infos

            # Favoriten State-Sicherung (View-Ebene vs. Global)
            new_favs_view = edited_df[edited_df["Favorit"] == True]["Ticker"].tolist()
            view_tickers = filtered_df_clean["Ticker"].tolist()
            current_favs = set(st.session_state.scanner_favorite_tickers)
            for t in view_tickers:
                if t in new_favs_view: current_favs.add(t)
                else: current_favs.discard(t)
            st.session_state.scanner_favorite_tickers = list(current_favs)

            # Sidebar Broker-Order (Exklusivitäts-Logik mit Toast)
            current_orders = edited_df[edited_df["🛒 Order"] == True]["Ticker"].tolist()
            
            new_selection = None
            if current_orders:
                candidates = [t for t in current_orders if t != st.session_state.get("active_order_ticker")]
                if candidates:
                    new_selection = candidates[-1]
                elif len(current_orders) == 1 and current_orders[0] != st.session_state.get("active_order_ticker"):
                    new_selection = current_orders[0]
            
            if new_selection and new_selection != st.session_state.get("active_order_ticker"):
                st.session_state.active_futures_order = None
                st.session_state["inbox_order_payload"] = None
                st.session_state["_last_inbox_sig_id"] = None
                st.session_state.active_order_ticker = new_selection
                st.session_state.pop("scanner_editor", None)
                st.toast(f"🛒 Order-Desk geladen für: {new_selection}", icon="✅")
                st.rerun()
            elif not current_orders and st.session_state.get("active_order_ticker") in filtered_df_clean["Ticker"].values:
                st.session_state.active_order_ticker = None
                st.session_state.pop("scanner_editor", None)
                st.toast("Order-Desk geleert.", icon="ℹ️")
                st.rerun()

            for sym in st.session_state.scanner_info_tickers:
                if sym in disp_df["Ticker"].values:
                    row_data = disp_df[disp_df["Ticker"] == sym].iloc[0]
                    breakdown_str = row_data.get('Score-Details', '')
                    parts = breakdown_str.split()
                    pts_saeulen = int(parts[0].split(":")[1]) if len(parts) > 0 else 0
                    pts_crv = int(parts[1].split(":")[1]) if len(parts) > 1 else 0
                    pts_rs = int(parts[2].split(":")[1]) if len(parts) > 2 else 0
                    pts_signal = int(parts[3].split(":")[1]) if len(parts) > 3 else 0
                    
                    with st.container(border=True):
                        st.markdown(f"### 🔍 Detail-Analyse: **{row_data['Ticker']}** ({row_data['Name']})")
                        sym_u_scan = str(sym).upper().strip()
                        if sym_u_scan == "NQ=F":
                            richtwert_str = "Ziel-Korridor: 60–65 (Deckel: Werte >= 70 meiden)"
                        elif sym_u_scan in ["CL=F", "MCL"]:
                            richtwert_str = "Ziel-Korridor: 65–70"
                        elif sym_u_scan in ["USDJPY=X", "GBPUSD=X"]:
                            richtwert_str = "Ziel-Korridor: 60–70"
                        elif sym_u_scan == "EURUSD=X":
                            richtwert_str = "Ziel-Korridor: 65–75"
                        elif any(ext in sym_u_scan for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]):
                            richtwert_str = "Ziel-Korridor: 65–80"
                        elif "=F" in sym_u_scan or any(ext in sym_u_scan for ext in ["=X", "DX-Y"]):
                            richtwert_str = "Ziel-Korridor: 60–70"
                        else:
                            richtwert_str = "Zielwert: >= 70 (Relative Stärke)"
                        st.metric(label="🚀 Gesamtwertung", value=f"{row_data.get('Master-Score', 'N/A')} | {richtwert_str}", delta=row_data.get("Ampel", ""), delta_color="off")
                        st.markdown(f"**🧬 Ticker-DNA:** {row_data.get('DNA', 'N/A')} (ATR: {row_data.get('ATR%', 0.0):.2f}%)")
                        sort_score = row_data.get("Sort_Score", 0)
                        guideline_scan = get_action_guideline(sym_u_scan, sort_score, row_data.get("DNA", ""))
                        if "🛑" in guideline_scan or "⚠️" in guideline_scan:
                            st.warning(f"**🧭 Handlungsanweisung:** {guideline_scan}")
                        else:
                            st.info(f"**🧭 Handlungsanweisung:** {guideline_scan}")
                        is_setup_b_scan = "EMA200" in str(row_data.get("Säulen-Details", ""))
                        if is_setup_b_scan and sort_score >= 60: rec_text = "🔵 Starkes Trend-Setup (Pullback im Bullenmarkt)"
                        elif sort_score >= 75: rec_text = "🚀 Starkes Setup (Kaufzone)"
                        elif sort_score >= 60: rec_text = "🟡 Auf der Watchlist beobachten (Reifendes Setup)"
                        elif sort_score <= 35: rec_text = "🟣 Bärischer Trend / Short-Kandidat"
                        else: rec_text = "⚪ Neutral / Kein klares Setup"
                        st.markdown(f"**Empfehlung:** {rec_text}")
                        st.markdown("---")
                        rec_t2_scan = get_asset_strategy_recommendation(sym)
                        with st.container(border=True):
                            st.markdown(f"**🧬 Strategie-DNA & Empfehlung**")
                            st.markdown(f"**{rec_t2_scan['label']}**")
                            st.markdown(f"🎯 **Konto:** {rec_t2_scan['konto_typ']} | ⏱️ **TF:** {rec_t2_scan['timeframe']}")
                            st.markdown(f"**Profil:** `{rec_t2_scan['profil']}`")
                            st.caption(f"_{rec_t2_scan['hinweis']}_")
                        st.markdown("""<style>[data-testid="stProgress"] { margin-top: -10px !important; margin-bottom: 35px !important; } [data-testid="stProgress"] > div > div > div, [data-testid="stProgress"] > div > div { height: 28px !important; border-radius: 10px !important; }</style>""", unsafe_allow_html=True)
                        c_bars, c_empty = st.columns(2)
                        with c_bars:
                            is_setup_b = "Trend-Kauf" in str(row_data.get("Ampel", ""))
                            max_saeulen = 35 if is_setup_b else 45
                            max_crv = 20 if is_setup_b else 30
                            
                            st.markdown(f"**🏛️ Indikatoren: {pts_saeulen} / {max_saeulen} Pkt.**")
                            st.progress(min(pts_saeulen / float(max_saeulen), 1.0))
                            st.info(f"Details: {row_data.get('Säulen-Details', 'N/A')}")
                            st.write("")
                            st.markdown(f"**⚖️ CRV-Bonus: {pts_crv} / {max_crv} Pkt.** ({row_data.get('CRV Rating', 'N/A')})")
                            st.progress(min(pts_crv / float(max_crv), 1.0))
                            
                            if is_setup_b:
                                st.markdown(f"**📈 Rel. Stärke: {pts_rs} / 30 Pkt.** (Ratio: {row_data.get('Rel. Stärke', 'N/A')})")
                                st.progress(min(pts_rs / 30.0, 1.0))
                            else:
                                st.markdown(f"**📈 Rel. Stärke: 0 / 0 Pkt.** (⚪ N/A – Rebound-Setup)")
                                st.progress(0.0)
                                st.caption("ℹ️ Bei antizyklischen Rebounds (Setup A) ist eine schwache relative Stärke mathematisch normal und wird nicht bewertet.")
                                
                            st.markdown(f"**🛡️ Signal & Plateau: {pts_signal} / 15 Pkt.** ({row_data.get('Plateau', 'N/A')})")
                            st.progress(min(pts_signal / 15.0, 1.0))
                            mc_ratio_val = float(row_data.get("MC_Ratio", 0.0))
                            st.markdown(f"**🎲 Monte-Carlo Stresstest:** {row_data.get('Monte-Carlo', 'N/A')}")
                            
            col_btn1, col_btn2 = st.columns(2)
            fav_cands = st.session_state.scanner_favorite_tickers
            
            with col_btn1:
                if st.button("💾 In Swing-Watchlist speichern", use_container_width=True):
                    if fav_cands:
                        added = 0
                        sel_rows = disp_df[disp_df["Ticker"].isin(fav_cands)]
                        for _, row in sel_rows.iterrows():
                            if not any(t["symbol"] == row["Ticker"] for t in st.session_state.config["screener_tickers"]):
                                st.session_state.config["screener_tickers"].append({"symbol": row["Ticker"], "name": row["Name"], "sector": row["Kategorie"]})
                                added += 1
                        if added > 0: save_config(st.session_state.config); st.success(f"✅ {added} Ticker in der Watchlist gespeichert!")
                        else: st.info("ℹ️ Ticker waren bereits in der Liste.")
            with col_btn2:
                if st.button("📤 An Kader-Optimizer senden (Strategie-Labor)", type="primary", use_container_width=True):
                    if fav_cands:
                        st.session_state["transfer_candidates"] = list(set(st.session_state.get("transfer_candidates", []) + fav_cands))
                        st.toast(f"✅ {len(fav_cands)} Kandidaten für den Optimizer vorgemerkt!", icon="📤")
                    else:
                        st.info("ℹ️ Bitte wähle zuerst Favoriten (📌 Speichern) aus.")
    st.markdown("---")
    st.header("📌 Deine gespeicherte Shortterm Watchlist")
    render_search_bar("screener_tickers", is_tab1=False)
    render_management_panel("screener_tickers", show_sectors=False)

    t_list_2 = [t["symbol"] for t in st.session_state.config["screener_tickers"]]
    if t_list_2:
        with st.spinner("Lade Shortterm-Daten..."):
            try:
                tf = st.session_state.config["tab2_settings"].get("tf", "1d")
                period = "1y" if tf == "1d" else "5y"
                b_df2 = fetch_market_data(t_list_2, period, tf)
                res_t2, tb_data2 = {}, []
                t_b2 = st.session_state.config["tab2_settings"].get("rsi_buy", 30.0)
                t_s2 = st.session_state.config["tab2_settings"].get("rsi_sell", 70.0)
                for t_dict in st.session_state.config["screener_tickers"]:
                    sym = t_dict["symbol"]
                    df_t = extract_ticker_df(b_df2, sym, len(t_list_2))
                    
                    if not df_t.empty and "Close" in df_t:
                        calc = calc_rsi_and_targets(df_t, t_b2, t_s2, strategy_mode="5_saeulen_core", ticker=sym)
                        if calc:
                            r, p_b, p_s, plot, details = calc

                            esg_cfg = st.session_state.config.get("esg_blacklist", {})
                            if esg_cfg.get("aktiv", False) and sym in esg_cfg.get("tickers", []):
                                details["ampel"] = "🚫 ESG-Sperre"

                            res_t2[sym] = (plot, t_b2, t_s2, t_dict["name"], t_dict.get("sector", "Standard"))
                            
                            c_p_raw = plot['Close'].iloc[-1]
                            c_p, warn_icon = validate_price_sanity(c_p_raw, plot)
                            
                            sl, tp, crv_rating = calculate_sl_tp_crv(plot, c_p, p_s, "tab2")
                            mc_ratio, mc_label = run_monte_carlo_test(c_p, sl, tp)
                            fx_rate = get_fx_rate(get_currency_symbol(sym))
                            pos_size, inv_cap, max_r_eur, fee_rt, _ = calculate_position_size(c_p, sl, tp, st.session_state.config, fx_rate)
                            pos_size_str = f"{int(pos_size)} Stk." if float(pos_size).is_integer() else f"{pos_size:.4f} Stk."

                            rs_ratio = calc_relative_strength(sym, plot)
                            m_score_val, m_score_str, m_score_breakdown = calculate_master_score(details, crv_rating, rs_ratio, r, t_b2)

                            if m_score_val >= 70:
                                ampel_display = "🟢 Long"
                            elif m_score_val <= 35:
                                ampel_display = "🟣 Short"
                            else:
                                ampel_display = "⚪ Neutral"
                                
                            if esg_cfg.get("aktiv", False) and sym in esg_cfg.get("tickers", []):
                                ampel_display = "🚫 ESG-Sperre"

                            tb_data2.append({
                                "Sektor": t_dict.get("sector", "Standard"), "Ticker": sym, "Name": t_dict["name"],
                                "DNA": details.get("dna", "⚪ N/A"), "ATR%": details.get("atr_pct", 0.0), 
                                "Kurs": f"{format_dynamic_price(c_p, sym)} {warn_icon}".strip(), "RSI": f"{r:.2f}", "Z-Score": f"{details.get('z_score', 0):.2f}",
                                "Säulen-Details": details["breakdown"], "Kauf-Zielpreis": format_dynamic_price(p_b, sym), 
                                "Verkauf-Zielpreis": format_dynamic_price(p_s, sym), "Stop Loss (SL)": format_dynamic_price(sl, sym), 
                                "Take Profit (TP)": format_dynamic_price(tp, sym), "CRV Rating": crv_rating, 
                                "Ampel": ampel_display, "Plateau": details.get("plateau", "⚪ N/A"),
                                "Monte-Carlo": mc_label, "Stückzahl": pos_size_str, "Investition": f"{inv_cap:,.2f} €",
                                "Master-Score": m_score_str, "Score-Details": m_score_breakdown, "Rel. Stärke": f"{rs_ratio:.2f}" if rs_ratio else "N/A",
                                "ATR": details.get("atr", 0.0)
                            })
                if tb_data2:
                    st.subheader("📊 Live-Auswertung (Shortterm)")
                    df_res2 = pd.DataFrame(tb_data2)
                    st.session_state.watchlist_results = df_res2
                    sel_sec2 = st.selectbox("📂 Nach Sektor filtern:", ["Alle"] + sorted(list(df_res2["Sektor"].unique())), key="sec_filter_t2")
                    f_res2 = df_res2 if sel_sec2 == "Alle" else df_res2[df_res2["Sektor"] == sel_sec2]
                    def highlight_ampel_t2(val):
                        val_str = str(val)
                        if "ESG-Sperre" in val_str: return "background-color: rgba(239, 68, 68, 0.15); color: #EF4444; text-decoration: line-through;"
                        if "🟢 Long" in val_str: return "background-color: rgba(16, 185, 129, 0.15); color: #10B981; font-weight: bold"
                        if "🟣 Short" in val_str: return "background-color: rgba(168, 85, 247, 0.15); color: #C084FC; font-weight: bold"
                        if "⚪ Neutral" in val_str: return "background-color: transparent; color: #94A3B8;"
                        return ""
                    f_res2_disp = f_res2.copy()
                    if "active_order_ticker" not in st.session_state: st.session_state.active_order_ticker = None
                    if "watchlist_info_tickers" not in st.session_state: st.session_state.watchlist_info_tickers = []
                    f_res2_disp.drop(columns=["🛒 Order", "🔍 Info"], inplace=True, errors='ignore')
                    f_res2_disp.insert(0, "🛒 Order", f_res2_disp["Ticker"] == st.session_state.active_order_ticker)
                    f_res2_disp.insert(1, "🔍 Info", f_res2_disp["Ticker"].isin(st.session_state.watchlist_info_tickers))
                    display_cols_w = ["🛒 Order", "🔍 Info", "Ticker", "Name", "Sektor", "DNA", "Kurs", "Master-Score", "RSI", "Ampel"]
                    edited_w = st.data_editor(
                        f_res2_disp[display_cols_w].style.map(highlight_ampel_t2, subset=["Ampel"]), 
                        use_container_width=True, hide_index=True,
                        disabled=["Ticker", "Name", "Sektor", "DNA", "Kurs", "Master-Score", "RSI", "Ampel"],
                        column_config={
                            "🛒 Order": st.column_config.CheckboxColumn("🛒 Order", default=False),
                            "🔍 Info": st.column_config.CheckboxColumn("🔍 Info", default=False)
                        },
                        key="watchlist_tab2_editor"
                    )
                    
                    # Info-Box (Multi-Select fähig)
                    new_infos_w = edited_w[edited_w["🔍 Info"] == True]["Ticker"].tolist()
                    if set(new_infos_w) != set(st.session_state.watchlist_info_tickers):
                        st.session_state.watchlist_info_tickers = new_infos_w

                    # Sidebar Broker-Order (Exklusivitäts-Logik mit Toast)
                    current_orders_w = edited_w[edited_w["🛒 Order"] == True]["Ticker"].tolist()
                    selected_ticker_w = None
                    if len(current_orders_w) > 0:
                        new_ones = [t for t in current_orders_w if t != st.session_state.active_order_ticker]
                        if new_ones: selected_ticker_w = new_ones[0]
                        elif len(current_orders_w) == 1 and st.session_state.active_order_ticker != current_orders_w[0]: selected_ticker_w = current_orders_w[0]
                    
                    if selected_ticker_w:
                        if st.session_state.get("active_futures_order"):
                            old_asset = st.session_state.active_futures_order
                            st.session_state.active_futures_order = None
                            st.toast(f"⚠️ Aktive Order für {old_asset} verworfen – {selected_ticker_w} in den Order-Desk geladen!", icon="🔄")
                        elif st.session_state.get("active_order_ticker"):
                            old_asset = st.session_state.active_order_ticker
                            st.toast(f"⚠️ Vorherige Order für {old_asset} durch {selected_ticker_w} ersetzt!", icon="🔄")
                        else:
                            st.toast(f"🛒 Order-Desk geladen für: {selected_ticker_w}", icon="✅")
                        st.session_state.active_order_ticker = selected_ticker_w
                        st.rerun()
                    elif len(current_orders_w) == 0 and st.session_state.active_order_ticker in f_res2_disp["Ticker"].values:
                        st.session_state.active_order_ticker = None
                        st.toast("Order-Desk geleert.", icon="ℹ️")
                        st.rerun()
                        
                    for sym in st.session_state.watchlist_info_tickers:
                        if sym in f_res2_disp["Ticker"].values:
                            w_row = f_res2_disp[f_res2_disp["Ticker"] == sym].iloc[0]
                            
                            breakdown_str = w_row.get('Score-Details', '')
                            parts = breakdown_str.split()
                            pts_saeulen = int(parts[0].split(":")[1]) if len(parts) > 0 else 0
                            pts_crv = int(parts[1].split(":")[1]) if len(parts) > 1 else 0
                            pts_rs = int(parts[2].split(":")[1]) if len(parts) > 2 else 0
                            pts_signal = int(parts[3].split(":")[1]) if len(parts) > 3 else 0
                            
                            with st.container(border=True):
                                st.markdown(f"### 🔍 Maximale Tiefe: **{w_row['Ticker']}** ({w_row['Name']}) | Sektor: {w_row.get('Sektor', 'N/A')}")
                                sym_u_watch = str(sym).upper().strip()
                                if sym_u_watch == "NQ=F":
                                    richtwert_str = "Ziel-Korridor: 60–65 (Deckel: Werte >= 70 meiden)"
                                elif sym_u_watch in ["CL=F", "MCL"]:
                                    richtwert_str = "Ziel-Korridor: 65–70"
                                elif sym_u_watch in ["USDJPY=X", "GBPUSD=X"]:
                                    richtwert_str = "Ziel-Korridor: 60–70"
                                elif sym_u_watch == "EURUSD=X":
                                    richtwert_str = "Ziel-Korridor: 65–75"
                                elif any(ext in sym_u_watch for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]):
                                    richtwert_str = "Ziel-Korridor: 65–80"
                                elif "=F" in sym_u_watch or any(ext in sym_u_watch for ext in ["=X", "DX-Y"]):
                                    richtwert_str = "Ziel-Korridor: 60–70"
                                else:
                                    richtwert_str = "Zielwert: >= 70 (Relative Stärke)"
                                st.metric(label="🚀 Gesamtwertung", value=f"{w_row.get('Master-Score', 'N/A')} | {richtwert_str}", delta=w_row.get("Ampel", ""), delta_color="off")
                                st.markdown(f"**🧬 Ticker-DNA:** {w_row.get('DNA', 'N/A')} (ATR: {w_row.get('ATR%', 0.0):.2f}%)")
                                score_str = str(w_row.get("Master-Score", "0"))
                                score_val = 0
                                for word in score_str.split():
                                    if '/' in word:
                                        try: score_val = int(word.split('/')[0])
                                        except: pass
                                guideline_watch = get_action_guideline(sym_u_watch, score_val, w_row.get("DNA", ""))
                                if "🛑" in guideline_watch or "⚠️" in guideline_watch:
                                    st.warning(f"**🧭 Handlungsanweisung:** {guideline_watch}")
                                else:
                                    st.info(f"**🧭 Handlungsanweisung:** {guideline_watch}")
                                
                                is_setup_b_watch = "EMA200" in str(w_row.get("Säulen-Details", ""))
                                if is_setup_b_watch and score_val >= 60: rec_text = "🔵 Starkes Trend-Setup (Pullback im Bullenmarkt)"
                                elif score_val >= 75: rec_text = "🚀 Starkes Setup (Kaufzone)"
                                elif score_val >= 60: rec_text = "🟡 Auf der Watchlist beobachten (Reifendes Setup)"
                                elif score_val <= 35: rec_text = "🟣 Bärischer Trend / Short-Kandidat"
                                else: rec_text = "⚪ Neutral / Kein klares Setup"
                                st.markdown(f"**Empfehlung:** {rec_text}")
                                st.markdown("---")
                                rec_t2_watch = get_asset_strategy_recommendation(sym)
                                with st.container(border=True):
                                    st.markdown(f"**🧬 Strategie-DNA & Empfehlung**")
                                    st.markdown(f"**{rec_t2_watch['label']}**")
                                    st.markdown(f"🎯 **Konto:** {rec_t2_watch['konto_typ']} | ⏱️ **TF:** {rec_t2_watch['timeframe']}")
                                    st.markdown(f"**Profil:** `{rec_t2_watch['profil']}`")
                                    st.caption(f"_{rec_t2_watch['hinweis']}_")
                                st.markdown("""<style>[data-testid="stProgress"] { margin-top: -10px !important; margin-bottom: 35px !important; } [data-testid="stProgress"] > div > div > div, [data-testid="stProgress"] > div > div { height: 28px !important; border-radius: 10px !important; }</style>""", unsafe_allow_html=True)
                                c_w_bars, c_w_extra = st.columns(2)
                                
                                with c_w_bars:
                                    is_setup_b = "Trend-Kauf" in str(w_row.get("Ampel", ""))
                                    max_saeulen = 35 if is_setup_b else 45
                                    max_crv = 20 if is_setup_b else 30
                                    
                                    st.markdown(f"**🏛️ Indikatoren: {pts_saeulen} / {max_saeulen} Pkt.**")
                                    st.progress(min(pts_saeulen / float(max_saeulen), 1.0))
                                    st.info(f"Details: {w_row.get('Säulen-Details', 'N/A')}")
                                    st.write("")
                                    st.markdown(f"**⚖️ CRV-Bonus: {pts_crv} / {max_crv} Pkt.** ({w_row.get('CRV Rating', 'N/A')})")
                                    st.progress(min(pts_crv / float(max_crv), 1.0))
                                    
                                    if is_setup_b:
                                        st.markdown(f"**📈 Rel. Stärke: {pts_rs} / 30 Pkt.** (Ratio: {w_row.get('Rel. Stärke', 'N/A')})")
                                        st.progress(min(pts_rs / 30.0, 1.0))
                                    else:
                                        st.markdown(f"**📈 Rel. Stärke: 0 / 0 Pkt.** (⚪ N/A – Rebound-Setup)")
                                        st.progress(0.0)
                                        st.caption("ℹ️ Bei antizyklischen Rebounds (Setup A) ist eine schwache relative Stärke mathematisch normal und wird nicht bewertet.")
                                        
                                    st.markdown(f"**🛡️ Signal & Plateau: {pts_signal} / 15 Pkt.** ({w_row.get('Plateau', 'N/A')})")
                                    st.progress(min(pts_signal / 15.0, 1.0))
                                    mc_ratio_w = float(str(w_row.get('Monte-Carlo', '0')).split('(')[-1].replace('%)', '')) if '(' in str(w_row.get('Monte-Carlo', '')) else 0.0
                                    st.markdown(f"**🎲 Monte-Carlo Stresstest:** {w_row.get('Monte-Carlo', 'N/A')}")
                                    st.progress(min(mc_ratio_w / 100.0, 1.0))
                                
                                with c_w_extra:
                                    c_sym = get_currency_symbol(sym)
                                    fx_info = get_fx_rate(c_sym)
                                    
                                    def fmt_c(val_str):
                                        if val_str == 'N/A': return 'N/A'
                                        try:
                                            val = float(val_str)
                                            return f"{val:.2f} {c_sym} (≈ {val * fx_info:.2f} €)" if c_sym not in ["€", "EUR"] else f"{val:.2f} €"
                                        except:
                                            return f"{val_str} {c_sym}"

                                    st.markdown("### 🎯 Detail-Kennzahlen")
                                    einstieg_clean = str(w_row.get('Kurs', 'N/A')).split()[0]
                                    st.markdown(f"- **📍 Einstieg:** {fmt_c(einstieg_clean)}")
                                    st.markdown(f"- **📉 RSI:** {w_row.get('RSI', 'N/A')}")
                                    st.markdown(f"- **📊 Z-Score:** {w_row.get('Z-Score', 'N/A')}")
                                    st.markdown(f"- **🎯 RSI-Extrempreis Tief (RSI 30):** {fmt_c(w_row.get('Kauf-Zielpreis', 'N/A'))}")
                                    st.markdown(f"- **🎯 RSI-Extrempreis Hoch (RSI 70):** {fmt_c(w_row.get('Verkauf-Zielpreis', 'N/A'))}")
                                    st.markdown(f"- **🛡️ Stop Loss (SL):** {fmt_c(w_row.get('Stop Loss (SL)', 'N/A'))}")
                                    st.markdown(f"- **💸 Take Profit (TP):** {fmt_c(w_row.get('Take Profit (TP)', 'N/A'))}")
            except Exception as e: st.error(f"Fehler: {e}")
#endregion

#region TAB 3 UI
tab_futures = tab_dict.get("prop", DummyTabContext())
with tab_futures:
    if "prop" not in tab_dict: raise StopIteration
    st.header("🎯 Prop-Firm Multi-Asset Desk (Intraday & Swing)")
    
    # --- 1. HEADER & PROP-FIRM RADAR ---
    acc_opts_t3_main = {acc["name"]: acc_id for acc_id, acc in st.session_state.config.get("lab_accounts", {}).items()}
    if not acc_opts_t3_main: acc_opts_t3_main = {"Standard Portfolio": "default"}
    def_acc_id_t3_main = st.session_state.get("active_lab_account", list(acc_opts_t3_main.values())[0])

    sel_acc_data = st.session_state.config.get("lab_accounts", {}).get(def_acc_id_t3_main, {})
    acc_name_t3 = sel_acc_data.get("name", "Unbekannt")
    prof_name_t3 = sel_acc_data.get("exit_profile", "prop_guard")
    broker_t3 = sel_acc_data.get("broker_profile", "Unbekannt")
    prof_disp_t3 = get_profile_display_name(prof_name_t3)

    st.caption(f"🏦 **Aktives Konto:** {acc_name_t3} &nbsp;|&nbsp; 🎯 **Profil:** {prof_disp_t3} &nbsp;|&nbsp; 💼 **Broker:** {broker_t3} *(Zentral gesteuert über 'Ziel-Konto' in der linken Seitenleiste)*")

    acc_size = float(sel_acc_data.get("account_size", 50000))
    
    _eod_kws_t3 = ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")
    is_eod_futures_t3 = (prof_name_t3 == "eod_futures") or any(kw in str(acc_name_t3).lower() for kw in _eod_kws_t3)
    risk_gear_t3 = sel_acc_data.get("risk_gear", "EVAL_TURBO")
    
    if is_eod_futures_t3:
        default_dl, default_mdd, default_tgt = 0.0, acc_size * 0.03, acc_size * 0.06
    elif prof_name_t3 == "apex_lock":
        default_dl, default_mdd, default_tgt = acc_size * 0.025, acc_size * 0.05, acc_size * 0.06
    elif prof_name_t3 == "ftmo_swing":
        default_dl, default_mdd, default_tgt = acc_size * 0.05, acc_size * 0.10, acc_size * 0.10
    else:
        default_dl, default_mdd, default_tgt = acc_size * 0.05, acc_size * 0.10, acc_size * 0.10
        
    _dl_t3_raw = sel_acc_data.get("daily_loss")
    _mdd_t3_raw = sel_acc_data.get("trail_dd")
    _tgt_t3_raw = sel_acc_data.get("target")
    dl = float(_dl_t3_raw) if _dl_t3_raw is not None else default_dl
    mdd = float(_mdd_t3_raw) if (_mdd_t3_raw is not None and float(_mdd_t3_raw) > 0) else default_mdd
    tgt = float(_tgt_t3_raw) if (_tgt_t3_raw is not None and float(_tgt_t3_raw) > 0) else default_tgt

    c_m1, c_m2, c_m3, c_m4 = st.columns(4)
    c_m1.metric("Konto-Größe", f"${acc_size:,.0f}")
    if dl <= 0:
        c_m2.metric("Tagesverlust-Puffer", "$0 (EOD-Regel)")
    else:
        c_m2.metric("Tagesverlust-Puffer", f"${dl:,.0f}")
    c_m3.metric("Max Trailing Drawdown", f"${mdd:,.0f}")
    c_m4.metric("Profit-Target Progress", f"${tgt:,.0f}")

    st.markdown("---")
    active_signals = load_active_signal_inbox()
    cme_list = ["MNQ", "MES", "MYM", "M2K", "MCL", "MGC", "SIL", "QG", "MHG", "M6E", "NQ", "ES", "YM", "RTY", "CL", "GC", "SI", "NG", "HG", "6E"]
    
    prop_signals = []
    for sig in active_signals:
        s_sym = str(sig.get("symbol", "")).upper().strip()
        is_fut_fx = s_sym.endswith("=F") or s_sym.endswith("=X") or "DX-Y" in s_sym or s_sym in cme_list
        if is_fut_fx:
            prop_signals.append(sig)

    if not prop_signals:
        st.caption("⚪ Keine neuen Prop-Desk-Signale (Futures/Forex) in den letzten 4 Stunden.")
    else:
        prop_signals = sorted(prop_signals, key=lambda x: float(x.get("score", 0)), reverse=True)
        with st.container(border=True):
            st.markdown("#### ⚡ Aktive Co-Pilot Signale (Futures & Forex)")
            unique_prop_syms = list(set([s.get("symbol") for s in prop_signals if s.get("symbol")]))
            live_prices_prop = {}
            if unique_prop_syms:
                try:
                    df_live_prop = fetch_market_data(unique_prop_syms, "5d", "1d")
                    for sym in unique_prop_syms:
                        live_p = None
                        if isinstance(df_live_prop.columns, pd.MultiIndex):
                            if sym in df_live_prop.columns.get_level_values(0):
                                live_p = float(df_live_prop[sym]["Close"].dropna().iloc[-1])
                            elif sym in df_live_prop.columns.get_level_values(1):
                                live_p = float(df_live_prop.xs(sym, level=1, axis=1)["Close"].dropna().iloc[-1])
                        elif "Close" in df_live_prop.columns:
                            live_p = float(df_live_prop["Close"].dropna().iloc[-1])
                        if live_p is not None:
                            live_prices_prop[sym] = live_p
                except Exception:
                    pass

            for idx, sig in enumerate(prop_signals):
                try:
                    ts_val = sig.get("timestamp", "")
                    if isinstance(ts_val, (int, float)):
                        entry_ts = float(ts_val)
                    else:
                        ts_str = str(ts_val).replace("Z", "+00:00")
                        sig_ts = datetime.datetime.fromisoformat(ts_str)
                        entry_ts = sig_ts.timestamp()
                    age_min = int((datetime.datetime.now(datetime.timezone.utc).timestamp() - entry_ts) / 60)
                except (ValueError, TypeError, AttributeError, Exception):
                    age_min = 0

                is_short = sig.get("direction", "").upper() == "SHORT"
                dir_badge = "🟣 SHORT" if is_short else "🟢 LONG"
                
                c_sig1, c_sig2, c_sig3 = st.columns([3, 4, 3])
                
                with c_sig1:
                    st.markdown(f"**{sig.get('symbol', 'N/A')}** | {dir_badge} | Timeframe: `{sig.get('timeframe', 'N/A')}`")
                    st.markdown(f"*{sig.get('setup', 'N/A')}* | Master-Score: **{sig.get('score', 0)}/100**")
                    st.caption(f"⏱️ vor {age_min} Min.")
                    
                with c_sig2:
                    st.markdown(f"**Trigger:** {sig.get('current_price', 'N/A')} | **Max. Limit:** {sig.get('max_limit_price', 'N/A')}")
                    st.markdown(f"**Stop-Loss:** {sig.get('sl_price', 'N/A')} | **Take-Profit (+1.0 R):** {sig.get('tp_price', 'N/A')}")
                    
                with c_sig3:
                    acc_list = sig.get('accounts', [])
                    consumed_list = sig.get('_consumed_accounts', [])
                    
                    routing_recs = sig.get('routing_recommendations', [])
                    if routing_recs:
                        badges = []
                        for rec in routing_recs:
                            acc_name = rec.get("name", "Unbekannt")
                            a_type = str(rec.get("type", "")).upper()
                            a_prof = rec.get("profile", "")
                            is_consumed = any(str(acc_name).lower() in str(c).lower() or str(c).lower() in str(acc_name).lower() for c in consumed_list)
                            bg_col = "#10B981" if is_consumed else "#F59E0B"
                            icon = "✅" if is_consumed else "⏳"
                            badges.append(f"<span style='background-color:{bg_col}; color:white; padding:2px 6px; border-radius:4px; font-size:0.8em; margin-right:4px; display:inline-block; margin-bottom:4px;'>{icon} [{a_type}] {acc_name} - {a_prof}</span>")
                        st.markdown(f"<div style='margin-bottom:8px;'>{''.join(badges)}</div>", unsafe_allow_html=True)
                    elif acc_list:
                        badges = []
                        for acc in acc_list:
                            is_consumed = any(acc.lower() in c.lower() or c.lower() in acc.lower() for c in consumed_list)
                            if is_consumed:
                                badges.append(f"<span style='background-color:#10B981; color:white; padding:2px 6px; border-radius:4px; font-size:0.8em; margin-right:4px;'>✅ {acc}</span>")
                            else:
                                badges.append(f"<span style='background-color:#F59E0B; color:white; padding:2px 6px; border-radius:4px; font-size:0.8em; margin-right:4px;'>⏳ {acc}</span>")
                        st.markdown(f"<div style='margin-bottom:8px;'>{''.join(badges)}</div>", unsafe_allow_html=True)
                        
                    c_btn_load, c_btn_dismiss = st.columns([4, 1])
                    with c_btn_load:
                        sym = sig.get('symbol', '')
                        live_price = live_prices_prop.get(sym)
                        try:
                            max_lim = float(sig.get('max_limit_price', 0))
                        except (ValueError, TypeError):
                            max_lim = 0.0
                            
                        limit_destroyed = False
                        if live_price and max_lim > 0:
                            if is_short and live_price < max_lim: limit_destroyed = True
                            elif not is_short and live_price > max_lim: limit_destroyed = True
                            
                        if limit_destroyed:
                            st.button("🚫 Invalidiert (Limit überschritten)", key=f"btn_inbox_load_{sig.get('id', idx)}", use_container_width=True, disabled=True)
                        else:
                            if st.button("🎯 In Order-Desk laden", key=f"btn_inbox_load_{sig.get('id', idx)}", use_container_width=True):
                                st.session_state["inbox_order_payload"] = sig
                                st.session_state["active_futures_order"] = sig.get("symbol")
                                st.session_state["active_order_ticker"] = None
                                st.toast(f"🎯 Signal {sig.get('symbol')} ({sig.get('direction', '')}) in Order-Desk übertragen!", icon="⚡")
                                st.rerun()
                    with c_btn_dismiss:
                        if st.button("✕", key=f"btn_inbox_dismiss_{sig.get('id', idx)}", help="Signal ignorieren/ausblenden", use_container_width=True):
                            sig_id = sig.get('id')
                            if sig_id:
                                try:
                                    state_file = get_user_file("alert_state.json")
                                    if os.path.exists(state_file):
                                        with open(state_file, "r", encoding="utf-8") as f:
                                            alert_state = json.load(f)
                                    else:
                                        alert_state = {}
                                    
                                    dismissed = alert_state.get("dismissed_signals", [])
                                    if sig_id not in dismissed:
                                        dismissed.append(sig_id)
                                    
                                    alert_state["dismissed_signals"] = dismissed
                                    with open(state_file, "w", encoding="utf-8") as f:
                                        json.dump(alert_state, f, indent=4)
                                        
                                    if st.session_state.get("inbox_order_payload", {}).get("id") == sig_id:
                                        st.session_state["inbox_order_payload"] = None
                                        
                                except Exception:
                                    pass
                            st.rerun()
                        
                st.markdown("---")
    
    # --- 2. ELITE-UNIVERSUM & WATCHLIST-MANAGER ---
    render_dynamic_settings(
        "Futures & Forex Parameter", "tab3_settings", 
        [{"label": "Timeframe Futures & Rohstoffe:", "key": "tf_futures", "options": ["1h", "4h", "15m", "1d"], "type": "radio", "default": "1h"},
         {"label": "Timeframe Forex Majors:", "key": "tf_forex", "options": ["4h", "1h", "1d"], "type": "radio", "default": "4h"}, 
         {"label": "RSI Short Entry", "key": "rsi_short_entry", "default": 70.0, "type": "number"}, 
         {"label": "RSI Long Entry", "key": "rsi_long_entry", "default": 30.0, "type": "number"}], 
        expanded=False, reset_label="🔄 Tab 3 Einstellungen zurücksetzen", defaults_to_reset={"tf_futures": "1h", "tf_forex": "4h", "rsi_short_entry": 70.0, "rsi_long_entry": 30.0}
    )

    st.subheader("🌐 Elite-Universum (Kader-Verwaltung)")
    
    # Vollständiges 20-Ticker Universum laden, falls unvollständig
    full_elite_tickers = [
        {"symbol": "NQ=F", "name": "Nasdaq 100", "asset_class": "Futures", "contract": "MNQ"},
        {"symbol": "ES=F", "name": "S&P 500", "asset_class": "Futures", "contract": "MES"},
        {"symbol": "YM=F", "name": "Dow Jones", "asset_class": "Futures", "contract": "MYM"},
        {"symbol": "RTY=F", "name": "Russell 2000", "asset_class": "Futures", "contract": "M2K", "active": False},
        {"symbol": "6E=F", "name": "Micro Euro FX", "asset_class": "Futures", "contract": "M6E"},
        {"symbol": "GC=F", "name": "Gold", "asset_class": "Rohstoffe", "contract": "MGC"},
        {"symbol": "SI=F", "name": "Silber", "asset_class": "Rohstoffe", "contract": "SIL", "active": False},
        {"symbol": "CL=F", "name": "Crude Oil", "asset_class": "Rohstoffe", "contract": "MCL"},
        {"symbol": "NG=F", "name": "Erdgas", "asset_class": "Rohstoffe", "contract": "QG"},
        {"symbol": "HG=F", "name": "Kupfer", "asset_class": "Rohstoffe", "contract": "MHG"},
        {"symbol": "EURUSD=X", "name": "EUR/USD", "asset_class": "Forex", "contract": "Lot"},
        {"symbol": "GBPUSD=X", "name": "GBP/USD", "asset_class": "Forex", "contract": "Lot"},
        {"symbol": "USDJPY=X", "name": "USD/JPY", "asset_class": "Forex", "contract": "Lot"},
        {"symbol": "AUDUSD=X", "name": "AUD/USD", "asset_class": "Forex", "contract": "Lot"},
        {"symbol": "USDCAD=X", "name": "USD/CAD", "asset_class": "Forex", "contract": "Lot"},
        {"symbol": "USDCHF=X", "name": "USD/CHF", "asset_class": "Forex", "contract": "Lot"},
        {"symbol": "EURJPY=X", "name": "EUR/JPY", "asset_class": "Forex", "contract": "Lot"},
        {"symbol": "DX-Y.NYB", "name": "US Dollar Index", "asset_class": "Forex", "contract": "Lot"},
       ]
    # Harte Krypto-Säuberung aus Tab 3 (Altlasten bereinigen)
    cleaned_futures = []
    for t in st.session_state.config.get("futures_tickers", []):
        sym_u = str(t.get("symbol", "")).upper()
        is_crypto_sym = any(ext in sym_u for ext in ["-USD", "-EUR", "-USDT"]) or any(ext in sym_u for ext in ["BTC", "ETH", "SOL"]) or t.get("asset_class", "") == "Krypto"
        if not is_crypto_sym:
            cleaned_futures.append(t)
    
    if len(cleaned_futures) != len(st.session_state.config.get("futures_tickers", [])):
        st.session_state.config["futures_tickers"] = cleaned_futures
        save_config(st.session_state.config)
    
    if not st.session_state.config.get("futures_tickers") or len(st.session_state.config.get("futures_tickers", [])) < 15:
        # Füge fehlende Attribute zu existierenden hinzu und ergänze neue
        st.session_state.config["futures_tickers"] = full_elite_tickers
        save_config(st.session_state.config)
    
    for t in st.session_state.config["futures_tickers"]:
        if "active" not in t: t["active"] = True

    st.markdown("**⚡ Schnell-Kader (Presets):**")
    c_btn1, c_btn2, c_btn3 = st.columns(3)
    if c_btn1.button("🇺🇸 US-Indizes & Metalle", use_container_width=True):
        for t in st.session_state.config["futures_tickers"]: t["active"] = (t["asset_class"] in ["Futures", "Rohstoffe"])
        save_config(st.session_state.config); st.rerun()
    if c_btn2.button("💱 Forex & Makro", use_container_width=True):
        for t in st.session_state.config["futures_tickers"]: t["active"] = (t["asset_class"] == "Forex")
        save_config(st.session_state.config); st.rerun()
    if c_btn3.button("🌐 Alle aktivieren", use_container_width=True):
        for t in st.session_state.config["futures_tickers"]: t["active"] = True
        save_config(st.session_state.config); st.rerun()

    with st.expander("✏️ Ticker-Tabelle bearbeiten", expanded=False):
        c_s_1, c_s_2 = st.columns([3, 1])
        with c_s_1:
            sq_t3 = st.text_input("Yahoo-Suche oder Ticker eingeben (z.B. GC=F):", key="search_t3_acc")
        sug_t3 = []
        if sq_t3 and len(sq_t3.strip()) >= 2:
            try:
                headers = {"User-Agent": "Mozilla/5.0"}
                resp = requests.get(f"https://query2.finance.yahoo.com/v1/finance/search?q={sq_t3.strip()}&quotesCount=5", headers=headers, timeout=3)
                if resp.status_code == 200:
                    for q in resp.json().get("quotes", []):
                        if "symbol" in q: sug_t3.append(f"{q['symbol']} - {q.get('longname', q.get('shortname', ''))}")
            except: pass
            
        chosen_t3 = None
        if sug_t3:
            chosen_t3_raw = st.selectbox("Treffer:", sug_t3, key="sel_t3_acc")
            chosen_t3 = chosen_t3_raw.split(" - ")[0]
            chosen_name = chosen_t3_raw.split(" - ")[1] if " - " in chosen_t3_raw else chosen_t3
            
        with c_s_2:
            st.write(""); st.write("")
            if st.button("➕ Hinzufügen", use_container_width=True, key="add_t3_btn") and chosen_t3:
                if not any(t["symbol"] == chosen_t3 for t in st.session_state.config["futures_tickers"]):
                    a_cls = "Forex" if (chosen_t3.endswith("=X") or chosen_t3 in ["DX-Y", "DX-Y.NYB"]) else ("Krypto" if "BTC" in chosen_t3 else "Futures")
                    c_typ = "Lot" if a_cls == "Forex" else ("BTC" if a_cls == "Krypto" else "Micro")
                    st.session_state.config["futures_tickers"].append({"symbol": chosen_t3, "name": chosen_name, "asset_class": a_cls, "contract": c_typ, "active": True})
                    save_config(st.session_state.config)
                    st.rerun()

        st.markdown("---")
        df_f = pd.DataFrame([{"Aktiv": t["active"], "Löschen": False, "Ticker": t["symbol"], "Name": t["name"], "Klasse": t["asset_class"], "Kontraktart": t["contract"]} for t in st.session_state.config["futures_tickers"]])
        if not df_f.empty:
            edited_f = st.data_editor(df_f, hide_index=True, use_container_width=True, disabled=["Ticker"], column_config={"Klasse": st.column_config.SelectboxColumn(options=["Futures", "Rohstoffe", "Forex"]), "Kontraktart": st.column_config.SelectboxColumn(options=["MNQ", "MES", "MYM", "M2K", "M6E", "MGC", "MCL", "MHG", "QG", "SIL", "Micro", "Lot", "Custom"])})
            
            c_act1, c_act2 = st.columns(2)
            with c_act1:
                if st.button("💾 Änderungen speichern", type="primary", use_container_width=True):
                    new_f = []
                    for _, r in edited_f.iterrows():
                        if not r["Löschen"]:
                            new_f.append({"symbol": r["Ticker"], "name": r["Name"], "asset_class": r["Klasse"], "contract": r["Kontraktart"], "active": r["Aktiv"]})
                    st.session_state.config["futures_tickers"] = new_f
                    save_config(st.session_state.config); st.success("Gespeichert!"); st.rerun()
            with c_act2:
                if st.button("🗑️ Ausgewählte (Löschen) entfernen", use_container_width=True):
                    to_delete = edited_f[edited_f["Löschen"] == True]["Ticker"].tolist()
                    if to_delete:
                        st.session_state.config["futures_tickers"] = [t for t in st.session_state.config["futures_tickers"] if t["symbol"] not in to_delete]
                        save_config(st.session_state.config)
                        st.rerun()

    st.markdown("---")

    # --- BLOCK D (OBEN): 🔍 Prop-Desk Screener ---
    def render_resono_waechter(row_data, sel_acc_name, is_apex_lock, free_cash_pf, start_cap_pf, has_open_pos):
        try:
            sym = str(row_data.get('Ticker', '')).strip()
            sym_u = sym.upper()
            a_class = row_data.get('Klasse', 'Futures')
            
            raw_cp_str = str(row_data.get('Kurs', '0')).split()[0]
            raw_cp = float(row_data.get('_raw_cp', raw_cp_str))
            raw_sl = float(row_data.get('_raw_sl', row_data.get('Stop Loss', 0)))
            risk_pts = abs(raw_cp - raw_sl)
            
            is_fx_sym = sym_u.endswith("=X") or "DX-Y" in sym_u or a_class == "Forex"
            if is_fx_sym:
                a_class = "Forex"
                actual_asset_class = "Forex"
                c_name = "Lot"
                pt_val = 100000.0
            else:
                c_name = "Kontrakt"
                if sym_u in ["NQ=F", "MNQ"]: c_name = "MNQ"
                elif sym_u in ["ES=F", "MES"]: c_name = "MES"
                elif sym_u in ["YM=F", "MYM"]: c_name = "MYM"
                elif sym_u in ["CL=F", "MCL"]: c_name = "MCL"
                elif sym_u in ["GC=F", "MGC"]: c_name = "MGC"
                elif sym_u in ["6E=F", "M6E", "6E", "M6E=F"]: c_name = "M6E"
                actual_asset_class = a_class
                pt_val = get_point_value(sym_u, c_name)

            is_sandbox_w = (sel_acc_name == "[Manuell / Sandbox-Demo]")
            acc_tax_w = "private" if is_sandbox_w else "prop_firm"
            acc_prof_w = "sandbox" if is_sandbox_w else "prop_guard"
            priv_risk_pct_w = 1.0
            acc_cfg_w = {}
            if not is_sandbox_w:
                for _, a_d in st.session_state.config.get("lab_accounts", {}).items():
                    if a_d.get("name") == sel_acc_name:
                        acc_cfg_w = a_d
                        acc_tax_w = a_d.get("tax_category", "prop_firm")
                        acc_prof_w = a_d.get("exit_profile", "prop_guard")
                        priv_risk_pct_w = float(a_d.get("risk_pct", 1.0))
                        break
            _eod_kws_w = ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")
            _acc_meta_w = f"{sel_acc_name} {acc_cfg_w.get('account_type', '')} {acc_cfg_w.get('broker_profile', '')}".lower()
            is_eod_futures_w = (not is_sandbox_w) and ((acc_prof_w == "eod_futures") or any(kw in _acc_meta_w for kw in _eod_kws_w))
            is_private_w = is_sandbox_w or (acc_tax_w == "private")
            if is_eod_futures_w or "apex" in str(sel_acc_name).lower() or "ftmo" in str(sel_acc_name).lower() or acc_prof_w in ["apex_lock", "ftmo_swing", "eod_futures"]:
                is_private_w = False
        
            risk_gear_w = acc_cfg_w.get("risk_gear", "EVAL_TURBO") if not is_sandbox_w else "EVAL_TURBO"
            if is_eod_futures_w:
                _acc_u_w = str(sel_acc_name).upper()
                if risk_gear_w == "FUNDED_SHIELD" or "FUNDED" in _acc_u_w or "PA" in _acc_u_w:
                    acc_type = "funded_eod"
                else:
                    acc_type = "eod_futures"
            elif actual_asset_class == "Forex" or "FTMO" in str(sel_acc_name).upper():
                acc_type = 'ftmo'
            elif is_apex_lock and "PA" in str(sel_acc_name).upper():
                acc_type = 'funded_pa'
            else:
                acc_type = 'evaluation'
        
            today_str_w = datetime.datetime.now().strftime("%d/%m/%Y")
            df_j_all_w = load_trade_journal()
            df_j_acc_w = df_j_all_w[df_j_all_w['account_name'] == sel_acc_name] if not df_j_all_w.empty else pd.DataFrame()
            df_closed_w = df_j_acc_w[df_j_acc_w['status'] == 'CLOSED'] if not df_j_acc_w.empty else pd.DataFrame()
            df_closed_today_w = df_closed_w[df_closed_w['exit_date'].astype(str).str.contains(today_str_w, na=False)] if not df_closed_w.empty else pd.DataFrame()
            today_realized_pnl_w = float(df_closed_today_w['pnl_eur'].sum()) if not df_closed_today_w.empty else 0.0
            
            fx_usd_eur_w = get_fx_rate("$", "EUR")
            open_pnl_w = 0.0
            open_pos_count_w = 0
            open_symbols_w = []
            if has_open_pos and not df_j_acc_w.empty:
                df_open_w = df_j_acc_w[df_j_acc_w['status'] == 'OPEN']
                open_pos_count_w = len(df_open_w)
                for _op_sw in df_open_w['symbol'].dropna().tolist():
                    _norm_sw = normalize_futures_micro_symbol(_op_sw) or str(_op_sw).upper().strip()
                    if _norm_sw and _norm_sw not in open_symbols_w:
                        open_symbols_w.append(_norm_sw)
                for _, r_op in df_open_w.iterrows():
                    op_sym = str(r_op['symbol']).strip()
                    op_ep = float(r_op['entry_price'])
                    op_qty = float(r_op['position_size'])
                    op_dir = 1 if str(r_op['direction']).title() == 'Long' else -1
                    op_pv = float(r_op.get('point_value', 1.0)) if pd.notna(r_op.get('point_value')) else 1.0
                    
                    op_cp = raw_cp if op_sym == sym else op_ep
                    
                    raw_diff = (op_cp - op_ep) * op_dir
                    if op_sym.endswith("=X") or "DX-Y" in op_sym:
                        eff_diff = get_effective_forex_risk_pts(op_sym, raw_diff, op_cp, fx_usd_eur_w)
                        open_pnl_w += eff_diff * op_qty * op_pv
                    else:
                        open_pnl_w += raw_diff * op_qty * op_pv

            daily_pnl_w = float(today_realized_pnl_w + open_pnl_w)
            base_cap_w = float(start_cap_pf) if float(start_cap_pf) > 0 else 50000.0
            if is_eod_futures_w:
                daily_loss_limit_w = 0.0
                daily_buffer_w = 0.0
                _mdd_raw_w = acc_cfg_w.get("trail_dd")
                max_trailing_dd_w = float(_mdd_raw_w) if (_mdd_raw_w is not None and float(_mdd_raw_w) > 0) else (base_cap_w * 0.03)
            else:
                daily_loss_limit_w = base_cap_w * 0.025 if (is_apex_lock or "apex" in str(sel_acc_name).lower()) else base_cap_w * 0.05
                daily_buffer_w = daily_loss_limit_w + daily_pnl_w
                max_trailing_dd_w = None
            account_dict = {
                "account_size": base_cap_w,
                "current_balance": float(free_cash_pf) if float(free_cash_pf) > 0 else base_cap_w,
                "high_watermark": max(float(free_cash_pf), base_cap_w),
                "has_open_position": (open_pos_count_w >= 2) if is_eod_futures_w else has_open_pos,
                "account_type": acc_type,
                "daily_loss_limit": daily_loss_limit_w,
                "daily_pnl": daily_pnl_w,
                "daily_buffer": daily_buffer_w
            }
            if is_eod_futures_w:
                account_dict.update({
                    "max_trailing_dd": max_trailing_dd_w,
                    "risk_gear": risk_gear_w,
                    "open_positions_count": open_pos_count_w,
                    "open_symbols": open_symbols_w
                })
            
            if sym_u in ["CL=F", "MCL"]: sig_sym = "MCL"
            elif sym_u in ["NQ=F", "MNQ"]: sig_sym = "MNQ"
            elif sym_u in ["GC=F", "MGC"]: sig_sym = "MGC"
            elif sym_u in ["6E=F", "M6E", "6E", "M6E=F"]: sig_sym = "M6E"
            else: sig_sym = sym if c_name in ["Kontrakt", "Lot", "Lots"] else c_name
            
            eff_risk_pts_w = get_effective_forex_risk_pts(sym, risk_pts, raw_cp, fx_usd_eur_w) if actual_asset_class == "Forex" else risk_pts
            signal_dict = {
                "ticker": sig_sym,
                "asset_class": actual_asset_class,
                "stop_loss_distance": eff_risk_pts_w,
                "point_value": pt_val,
                "score": float(row_data.get("Sort_Score", 0))
            }
            
            if is_private_w:
                cap_disp_w = float(free_cash_pf) if float(free_cash_pf) > 0 else base_cap_w
                priv_budget_w = cap_disp_w * (priv_risk_pct_w / 100.0)
                loss_unit_w = eff_risk_pts_w * pt_val
                dyn_sz_w = (priv_budget_w / loss_unit_w) if loss_unit_w > 0 else 0.0
                if actual_asset_class == "Forex":
                    freigabe_str = f"{round(max(0.01, dyn_sz_w), 2):.2f} Lot"
                else:
                    freigabe_str = f"{max(1, int(dyn_sz_w))} {c_name}"
                buf = cap_disp_w
                puffer_label = "Verfügbares Kontokapital"
                puffer_val_str = f"{buf:,.2f} €"
                z_color = "#94A3B8"
                z_label = "⚪ Privat (Bypass)"
                code = "PRIVATE_BYPASS"
                reason = "Privates Portfolio aktiv. Risikofilter neutralisiert – Sizing nach Kontoregeln."
            elif actual_asset_class == "Forex":
                res_data = resono.evaluate_ftmo_risk(account_dict, signal_dict)
                buf_usd = res_data.get("effective_buffer", res_data.get("daily_buffer_usd"))
                buf = float(buf_usd) if buf_usd is not None else float(daily_buffer_w)
                puffer_label = "Effektiver Puffer (FTMO)"
                puffer_val_str = f"${buf:,.2f}"
                max_lots_val = float(res_data.get("max_lots", 0.0))
                freigabe_str = f"{max_lots_val:.2f} Lot"
                zone = str(res_data.get("zone", "GREEN"))
                code = str(res_data.get("status_code", ""))
                reason = res_data.get("ui_reason", "")
            else:
                res_data = resono.evaluate_account_risk(account_dict, signal_dict)
                buf = float(res_data.get("risk_buffer_usd", res_data.get("buffer_to_ko", 0.0)))
                puffer_label = "Puffer (Trailing)"
                puffer_val_str = f"${buf:,.2f}"
                max_c_val = int(res_data.get("max_contracts", 0))
                freigabe_str = f"{max_c_val} {c_name}"
                zone = str(res_data.get("zone", "GREEN"))
                code = str(res_data.get("status_code", ""))
                reason = res_data.get("ui_reason", "")
                
            if not is_private_w:
                if code in ["SNIPER_REHAB", "RED_SNIPER"]:
                    z_color = "#EF4444"
                    z_label = "🎯 Rot / Sniper-Reha"
                elif "RED" in zone or "MUTED" in code or "RED" in code:
                    z_color = "#EF4444"
                    z_label = "🔴 Rot / Stumm"
                elif "YELLOW" in zone:
                    z_color = "#F59E0B"
                    z_label = "🟡 Gelb"
                else:
                    z_color = "#10B981"
                    z_label = "🟢 Grün"
            
            icon_b64 = ""
            icon_path = os.path.join(BASE_DIR, "assets", "resono_icon.png")
            if os.path.exists(icon_path):
                try:
                    with open(icon_path, "rb") as f: icon_b64 = base64.b64encode(f.read()).decode()
                except: pass
                
            word_b64 = ""
            word_path = os.path.join(BASE_DIR, "assets", "resono_wording.png")
            if os.path.exists(word_path):
                try:
                    with open(word_path, "rb") as f: word_b64 = base64.b64encode(f.read()).decode()
                except: pass

            cur_norm_sym_w = normalize_futures_micro_symbol(sym_u) or sym_u
            eod_collision_w = is_eod_futures_w and (open_pos_count_w >= 2 or cur_norm_sym_w in open_symbols_w)
            html_veto = ""
            if has_open_pos:
                if is_private_w:
                    html_veto = """
<div style="margin-top: 10px; background: rgba(59, 130, 246, 0.15); border: 1px solid #3B82F6; padding: 10px; border-radius: 6px;">
    <strong style="color: #60A5FA;">ℹ️ Portfolio-Hinweis:</strong> <span style="color: #DBEAFE;">Konto hält bereits eine offene Position (Im Privatdepot sind parallele Positionen zulässig).</span>
</div>
"""
                elif is_eod_futures_w:
                    if eod_collision_w:
                        _eod_veto_msg = (
                            f"Konto hält bereits {open_pos_count_w}/2 offene Positionen. Kein weiteres Exposure erlaubt."
                            if open_pos_count_w >= 2
                            else f"Symbol {cur_norm_sym_w} ist bereits im Konto offen. Kein doppeltes Exposure im selben Markt erlaubt."
                        )
                        html_veto = f"""
<div style="margin-top: 10px; background: rgba(239, 68, 68, 0.15); border: 1px solid #EF4444; padding: 10px; border-radius: 6px;">
    <strong style="color: #EF4444;">🚨 Kollisions-Veto aktiv:</strong> <span style="color: #FCA5A5;">{_eod_veto_msg}</span>
</div>
"""
                else:
                    html_veto = """
<div style="margin-top: 10px; background: rgba(239, 68, 68, 0.15); border: 1px solid #EF4444; padding: 10px; border-radius: 6px;">
    <strong style="color: #EF4444;">🚨 Kollisions-Veto aktiv:</strong> <span style="color: #FCA5A5;">Konto besitzt bereits eine offene Position. Kein paralleles Exposure erlaubt.</span>
</div>
"""

            html_left = f"""
<div style="display: flex; align-items: center; margin-bottom: 15px;">
    <img src="data:image/png;base64,{icon_b64}" style="height: 28px; margin-right: 10px;" onerror="this.style.display='none'">
    <h4 style="margin: 0; color: #F59E0B;">RESONO — Cluster-Risikofilter & Phasen-Resonanz</h4>
</div>
<div style="display: flex; flex-direction: column; gap: 10px; margin-bottom: 15px;">
    <div style="background: #131822; padding: 12px 16px; border-radius: 6px; border-left: 4px solid {z_color}; width: 100%;">
        <span style="color: #94A3B8; font-size: 0.85em;">Risikozone</span><br>
        <strong style="color: #ECE8E1; font-size: 1.1em;">{z_label} ({code})</strong>
    </div>
    <div style="background: #131822; padding: 12px 16px; border-radius: 6px; border-left: 4px solid #3B82F6; width: 100%;">
        <span style="color: #94A3B8; font-size: 0.85em;">{puffer_label}</span><br>
        <strong style="color: #ECE8E1; font-size: 1.1em;">{puffer_val_str}</strong>
    </div>
    <div style="background: #131822; padding: 12px 16px; border-radius: 6px; border-left: 4px solid #8B5CF6; width: 100%;">
        <span style="color: #94A3B8; font-size: 0.85em;">Freigabe</span><br>
        <strong style="color: #ECE8E1; font-size: 1.1em;">{freigabe_str}</strong>
    </div>
</div>
<div style="background: rgba(0,0,0,0.4); padding: 12px 16px; border-radius: 4px; border-left: 2px solid #64748B;">
    <span style="color: #CBD5E1;"><strong>Anweisung:</strong> {reason}</span>
</div>
{html_veto}
"""
            html_right = f"""
<div style="display: flex; flex-direction: column; justify-content: center; align-items: center; height: 100%; padding: 10px 0;">
    <img src="data:image/png;base64,{icon_b64}" style="width: 150px; margin-bottom: 15px;" onerror="this.style.display='none'">
    <img src="data:image/png;base64,{word_b64}" style="width: 200px;" onerror="this.style.display='none'">
</div>
"""

            with st.container(border=True):
                col_left, col_right = st.columns([0.72, 0.28], vertical_alignment="center")
                with col_left:
                    st.markdown(html_left, unsafe_allow_html=True)
                with col_right:
                    st.markdown(html_right, unsafe_allow_html=True)
        except Exception as e:
            st.warning(f"🛡 RESONO-Wächter konnte nicht geladen werden. Fehler: {e}")
    st.subheader("🔍 Prop-Desk Screener")
    if "futures_scan_results" not in st.session_state: 
        st.session_state.futures_scan_results = None
    active_elite_t3 = [t for t in st.session_state.config.get("futures_tickers", []) if t.get("active", True)]
    c_ql1, c_ql2 = st.columns([3, 1])
    with c_ql1:
        ql_opts_t3 = {f"{t['symbol']} – {t['name']} ({t.get('asset_class', 'Futures')})": t for t in active_elite_t3}
        sel_ql_label = st.selectbox("🎯 Ticker direkt in Order-Desk laden", list(ql_opts_t3.keys()) if ql_opts_t3 else ["Keine aktiven Ticker"], key="t3_direct_load_sel")
    with c_ql2:
        st.write("")
        st.write("")
        if st.button("Laden", key="t3_direct_load_btn", use_container_width=True, disabled=not bool(ql_opts_t3)):
            t_dict_ql = ql_opts_t3[sel_ql_label]
            sym_ql = str(t_dict_ql["symbol"]).strip()
            sym_ql_u = sym_ql.upper()
            t_name_ql = t_dict_ql["name"]
            if sym_ql_u.endswith("=X") or "DX-Y" in sym_ql_u:
                a_class_ql = "Forex"
                c_type_ql = "Lot"
            else:
                a_class_ql = t_dict_ql.get("asset_class", "Futures")
                c_type_ql = t_dict_ql.get("contract", "Micro")
            cfg_ql = st.session_state.config.get("tab3_settings", {})
            rsi_long_ql = float(cfg_ql.get("rsi_long_entry", cfg_ql.get("rsi_buy", cfg_ql.get("rsi_kauf", 30.0))))
            rsi_short_ql = float(cfg_ql.get("rsi_short_entry", cfg_ql.get("rsi_sell", cfg_ql.get("rsi_verkauf", 70.0))))
            is_fx_ql = (a_class_ql == "Forex") or sym_ql.endswith("=X") or ("DX-Y" in sym_ql)
            tf_ql = cfg_ql.get("tf_forex", "4h") if is_fx_ql else cfg_ql.get("tf_futures", cfg_ql.get("tf", "1h"))
            period_ql = "60d" if tf_ql == "15m" else ("720d" if tf_ql in ["1h", "4h"] else "1y")
            fetch_tf_ql = "1h" if tf_ql in ["1h", "4h"] else tf_ql
            with st.spinner(f"Lade Live-Daten für {sym_ql} in den Order-Desk..."):
                try:
                    df_raw_ql = fetch_market_data([sym_ql], period_ql, fetch_tf_ql)
                    df_ql = extract_ticker_df(df_raw_ql, sym_ql, 1)
                    
                    if tf_ql == "4h" and not df_ql.empty and "Close" in df_ql:
                        agg_d = {'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last'}
                        if 'Volume' in df_ql.columns: agg_d['Volume'] = 'sum'
                        df_ql = df_ql.resample('4h').agg(agg_d).dropna(subset=['Close'])
                        
                    if not df_ql.empty and "Close" in df_ql:
                        df_ql = df_ql.dropna(subset=["Close"])
                        calc_ql = calc_rsi_and_targets(df_ql, rsi_long_ql, rsi_short_ql, ticker=sym_ql)
                        if calc_ql:
                            r_ql, p_b_ql, p_s_ql, plot_ql, details_ql = calc_ql
                            c_p_ql = float(plot_ql['Close'].iloc[-1])
                            ema200_ql, ema20_ql = float(plot_ql['EMA_200'].iloc[-1]), float(plot_ql['EMA_20'].iloc[-1])
                            z_score_ql = details_ql.get("z_score", 0)
                            kc_upper_ql = float(plot_ql.get("KC_upper", plot_ql["EMA_20"]).iloc[-1])
                            
                            signal_ql, is_short_ql = "⚪ Neutral", False
                            if c_p_ql > ema200_ql and (38 <= r_ql <= 52) and (abs(c_p_ql - ema20_ql)/ema20_ql <= 0.015): signal_ql = "🟢 ⚡ Long (Trend)"
                            elif r_ql <= rsi_long_ql or z_score_ql <= -2.0: signal_ql = "🟢 🔄 Long (Reversal)"
                            elif c_p_ql < ema200_ql and (48 <= r_ql <= 62) and (abs(c_p_ql - ema20_ql)/ema20_ql <= 0.015): signal_ql, is_short_ql = "🟣 ⚡ Short (Trend)", True
                            elif r_ql >= rsi_short_ql or z_score_ql >= 2.0 or c_p_ql >= kc_upper_ql: signal_ql, is_short_ql = "🟣 🔄 Short (Reversal)", True
                            
                            sl_ql, tp_ql, _ = calculate_sl_tp_crv(plot_ql, c_p_ql, p_s_ql if not is_short_ql else p_b_ql, "tab3")
                            if not is_short_ql:
                                sl_ql = float(plot_ql["Low"].tail(24).min()) if "Low" in plot_ql.columns else c_p_ql * 0.98
                                if sl_ql >= c_p_ql: sl_ql = c_p_ql * 0.98
                                tp_ql = float(plot_ql["High"].tail(24).max()) if "High" in plot_ql.columns else c_p_ql * 1.02
                        else:
                            plot_ql = df_ql.copy()
                            c_p_ql = float(plot_ql['Close'].iloc[-1])
                            r_ql = 50.0
                            signal_ql, is_short_ql = "⚪ Neutral", False
                            sl_ql = float(plot_ql["Low"].tail(24).min()) if "Low" in plot_ql.columns else c_p_ql * 0.98
                            if sl_ql >= c_p_ql: sl_ql = c_p_ql * 0.98
                            tp_ql = float(plot_ql["High"].tail(24).max()) if "High" in plot_ql.columns else c_p_ql * 1.02
                            details_ql = {"pts_saeulen": 0, "pts_signal": 0, "setup_type": "A", "asset_class": "FUTURES" if "=F" in sym_ql else "FOREX", "vol_missing": True, "ampel": signal_ql, "breakdown": "N/A"}
                            
                        risk_pts_ql = abs(c_p_ql - sl_ql)
                        tick_val_ql = 100000.0 if a_class_ql == "Forex" else get_point_value(sym_ql, c_type_ql)
                        eff_risk_pts_ql = (risk_pts_ql / 100.0) if (a_class_ql == "Forex" and "JPY" in sym_ql_u) else risk_pts_ql
                        if is_eod_futures_t3 or dl <= 0:
                            max_risk_amt_ql = acc_size * (0.0025 if risk_gear_t3 == "FUNDED_SHIELD" else 0.0035)
                        else:
                            max_risk_amt_ql = dl * (0.05 if a_class_ql == "Forex" else 0.10)
                        raw_qty_ql = max_risk_amt_ql / (eff_risk_pts_ql * tick_val_ql) if eff_risk_pts_ql > 0 else 0
                        
                        if a_class_ql in ["Futures", "Rohstoffe"]:
                            qty_ql = int(raw_qty_ql)
                            size_str_ql = f"{qty_ql} {c_type_ql}" if qty_ql >= 1 else f"⚠️ SL zu weit ({c_type_ql})"
                            actual_risk_ql = qty_ql * eff_risk_pts_ql * tick_val_ql
                        else:
                            qty_ql = round(raw_qty_ql, 2) if a_class_ql == "Forex" else round(raw_qty_ql, 4)
                            size_str_ql = f"{qty_ql:.2f} {c_type_ql}" if (a_class_ql == "Forex" and qty_ql > 0) else (f"{qty_ql} {c_type_ql}" if qty_ql > 0 else f"⚠️ SL zu weit ({c_type_ql})")
                            actual_risk_ql = qty_ql * eff_risk_pts_ql * tick_val_ql
                            
                        trades_dl_ql = int(dl / actual_risk_ql) if actual_risk_ql > 0 else 0
                        trades_mdd_ql = int(mdd / actual_risk_ql) if actual_risk_ql > 0 else 0
                        crv_val_ql = (abs(tp_ql - c_p_ql) / risk_pts_ql) if risk_pts_ql > 0 else 0
                        tab3_crv_ql = f"🟢 Top CRV (1:{crv_val_ql:.1f})" if crv_val_ql >= 2.0 else (f"🟡 Passabel (1:{crv_val_ql:.1f})" if crv_val_ql >= 1.5 else f"🔴 Unattraktiv (1:{crv_val_ql:.1f})")
                        rs_ratio_ql = calc_relative_strength(sym_ql, plot_ql)
                        details_ql["ampel"] = signal_ql
                        details_ql["setup_type"] = "B" if "Trend" in signal_ql else "A"
                        sort_score_ql, m_score_str_ql, m_score_bd_ql = calculate_master_score(details_ql, tab3_crv_ql, rs_ratio_ql, r_ql, rsi_long_ql, direction="Short" if is_short_ql else "Long", is_multi_asset=True)
                        
                        if sym_ql.endswith("=X"):
                            pips_ql = risk_pts_ql * 100 if "JPY" in sym_ql else risk_pts_ql * 10000
                            abstand_str_ql = f"{pips_ql:.1f} Pips"
                        else:
                            abstand_str_ql = f"{risk_pts_ql:.4f} Pkt." if risk_pts_ql < 1.0 else f"{risk_pts_ql:.2f} Pkt."
                            
                        ema200_val_ql = float(plot_ql['EMA_200'].iloc[-1]) if 'EMA_200' in plot_ql.columns else c_p_ql
                        ema200_ok_ql = c_p_ql > ema200_val_ql
                        atr_pct_ql = float(details_ql.get("atr_pct", 0.0))
                        ql_row = {
                            "Ticker": sym_ql, "Name": t_name_ql, "Klasse": a_class_ql, "Signal": signal_ql, "Kurs": format_dynamic_price(c_p_ql, sym_ql),
                            "RSI": f"{r_ql:.2f}", "Stop Loss": format_dynamic_price(sl_ql, sym_ql), "Take Profit": format_dynamic_price(tp_ql, sym_ql), "Abstand": abstand_str_ql,
                            "Risiko ($)": f"${actual_risk_ql:.2f}" if actual_risk_ql > 0 else "N/A",
                            "Empf. Größe": size_str_ql,
                            "_raw_cp": c_p_ql, "_raw_sl": sl_ql, "_raw_tp": tp_ql, "_raw_qty": qty_ql,
                            "_raw_is_short": is_short_ql, "_raw_name": t_name_ql, "_actual_risk": actual_risk_ql,
                            "_corr_group": "Other", "_crv": crv_val_ql, "Sort_Score": sort_score_ql,
                            "Master-Score": m_score_str_ql, "Score-Details": m_score_bd_ql,
                            "Säulen-Details": details_ql.get("breakdown", "N/A"),
                            "Stresstest": f"Tagespuffer: {trades_dl_ql} Fehltrades | Max: {trades_mdd_ql}",
                            "_ema200_ok": ema200_ok_ql, "_atr_pct": atr_pct_ql
                        }
                        if not st.session_state.get("futures_scan_results") or not isinstance(st.session_state.futures_scan_results, dict):
                            st.session_state.futures_scan_results = {"tb_data": [ql_row], "res_t3": {sym_ql: (plot_ql, rsi_long_ql, rsi_short_ql, t_name_ql, a_class_ql)}}
                        else:
                            existing_tb = [r for r in st.session_state.futures_scan_results.get("tb_data", []) if r.get("Ticker") != sym_ql]
                            existing_tb.append(ql_row)
                            st.session_state.futures_scan_results["tb_data"] = existing_tb
                            st.session_state.futures_scan_results.setdefault("res_t3", {})[sym_ql] = (plot_ql, rsi_long_ql, rsi_short_ql, t_name_ql, a_class_ql)
                        if "futures_info_tickers" not in st.session_state:
                            st.session_state.futures_info_tickers = []
                        if sym_ql not in st.session_state.futures_info_tickers:
                            st.session_state.futures_info_tickers.append(sym_ql)
                        st.session_state.pop("t3_data_editor", None)
                        st.session_state.active_order_ticker = None
                        st.session_state.active_futures_order = sym_ql
                        st.toast(f"🛒 {sym_ql} direkt in den Prop-Order-Desk geladen!", icon="🎯")
                        st.rerun()
                    else:
                        st.error(f"Keine Kursdaten für {sym_ql} empfangen.")
                except Exception as e:
                    st.error(f"Fehler beim Direkt-Laden von {sym_ql}: {e}")

    active_f_sym = st.session_state.get("active_futures_order")
    if active_f_sym and st.session_state.get("futures_scan_results"):
        tb_all_od = st.session_state.futures_scan_results.get("tb_data", [])
        od_matches = [r for r in tb_all_od if r.get("Ticker") == active_f_sym]
        if od_matches:
            od_row = od_matches[0]
            od_sym_u = str(active_f_sym).upper().strip()
            if od_sym_u == "NQ=F":
                od_richtwert = "Ziel-Korridor: 60–65 (Deckel: Werte >= 70 meiden)"
            elif od_sym_u in ["CL=F", "MCL"]:
                od_richtwert = "Ziel-Korridor: 65–70"
            elif od_sym_u in ["USDJPY=X", "GBPUSD=X"]:
                od_richtwert = "Ziel-Korridor: 60–70"
            elif od_sym_u == "EURUSD=X":
                od_richtwert = "Ziel-Korridor: 65–75"
            elif any(ext in od_sym_u for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]) or od_row.get("Klasse") == "Krypto":
                od_richtwert = "Ziel-Korridor: 65–80"
            elif "=F" in od_sym_u or any(ext in od_sym_u for ext in ["=X", "DX-Y"]) or od_row.get("Klasse") in ["Futures", "Rohstoffe", "Forex"]:
                od_richtwert = "Ziel-Korridor: 60–70"
            else:
                od_richtwert = "Zielwert: >= 70 (Relative Stärke)"

            od_score = od_row.get("Sort_Score", 0)
            od_guideline = get_action_guideline(od_sym_u, od_score, od_row.get("Klasse", ""))
            od_bd_parts = str(od_row.get("Score-Details", "")).split()
            od_pts_saeulen = int(od_bd_parts[0].split(":")[1]) if len(od_bd_parts) > 0 and ":" in od_bd_parts[0] else 0
            od_pts_crv = int(od_bd_parts[1].split(":")[1]) if len(od_bd_parts) > 1 and ":" in od_bd_parts[1] else 0
            od_pts_rs = int(od_bd_parts[2].split(":")[1]) if len(od_bd_parts) > 2 and ":" in od_bd_parts[2] else 0
            od_pts_sig = int(od_bd_parts[3].split(":")[1]) if len(od_bd_parts) > 3 and ":" in od_bd_parts[3] else 0

            res_t3_dict = st.session_state.futures_scan_results.get("res_t3", {})
            od_macro_str = "🟢 Bullisch (über EMA 200)" if od_row.get("_ema200_ok", True) else "🔴 Unter EMA 200 (Trend-Filter beachten)"
            od_atr_pct = float(od_row.get("_atr_pct", 0.0))
            if active_f_sym in res_t3_dict:
                try:
                    od_plot = res_t3_dict[active_f_sym][0]
                    if "EMA_200" in od_plot.columns and "Close" in od_plot.columns:
                        od_c_last = float(od_plot["Close"].iloc[-1])
                        od_e200_last = float(od_plot["EMA_200"].iloc[-1])
                        od_macro_str = "🟢 Intakt (Kurs > EMA 200)" if od_c_last > od_e200_last else "🔴 Unter EMA 200"
                    if "ATR" in od_plot.columns and "Close" in od_plot.columns and float(od_plot["Close"].iloc[-1]) > 0:
                        od_atr_pct = (float(od_plot["ATR"].iloc[-1]) / float(od_plot["Close"].iloc[-1])) * 100.0
                except Exception:
                    pass

            with st.container(border=True):
                st.markdown(f"### 🎯 On-Demand Detail-Analyse: **{od_row['Ticker']}** ({od_row['Name']}) | {od_row.get('Klasse', 'N/A')}")
                acc_opts_t3_od = {acc["name"]: acc_name for acc_name, acc in st.session_state.config.get("lab_accounts", {}).items()}
                if not acc_opts_t3_od: acc_opts_t3_od = {"Standard Portfolio": "default"}
                def_acc_id_t3_od = st.session_state.get("active_lab_account", list(acc_opts_t3_od.values())[0])
                def_acc_name_t3_od = next((n for n, idx in acc_opts_t3_od.items() if idx == def_acc_id_t3_od), list(acc_opts_t3_od.keys())[0])
                konto_options_pf_od = list(acc_opts_t3_od.keys()) + ["[Manuell / Sandbox-Demo]"]
                if def_acc_name_t3_od not in konto_options_pf_od: def_acc_name_t3_od = konto_options_pf_od[0]
                
                sel_pf_acc_id_od = acc_opts_t3_od.get(def_acc_name_t3_od, "default")
                sel_pf_acc_data_od = st.session_state.config.get("lab_accounts", {}).get(sel_pf_acc_id_od, {})
                is_apex_lock_od = sel_pf_acc_data_od.get("exit_profile") == "apex_lock"
                start_cap_pf_od = float(sel_pf_acc_data_od.get("account_size", 50000.0))
                
                df_j_all_od = load_trade_journal()
                df_j_acc_od = df_j_all_od[df_j_all_od['account_name'] == def_acc_name_t3_od] if not df_j_all_od.empty else pd.DataFrame()
                has_open_pos_od = False
                if not df_j_acc_od.empty and 'OPEN' in df_j_acc_od['status'].values: has_open_pos_od = True
                
                df_j_closed_pf_od = df_j_acc_od[df_j_acc_od['status'] == 'CLOSED'] if not df_j_acc_od.empty else pd.DataFrame()
                deposits_pf_od = df_j_closed_pf_od[df_j_closed_pf_od['setup_type'] == 'DEPOSIT']['pnl_eur'].sum() if not df_j_closed_pf_od.empty else 0.0
                withdrawals_pf_od = abs(df_j_closed_pf_od[df_j_closed_pf_od['setup_type'] == 'WITHDRAWAL']['pnl_eur'].sum()) if not df_j_closed_pf_od.empty else 0.0
                effective_base_pf_od = start_cap_pf_od + deposits_pf_od - withdrawals_pf_od
                realized_pnl_pf_od = df_j_closed_pf_od[~df_j_closed_pf_od['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL'])]['pnl_eur'].sum() if not df_j_closed_pf_od.empty else 0.0
                bound_capital_pf_od = df_j_acc_od[df_j_acc_od['status'] == 'OPEN']['invest_eur'].sum() if not df_j_acc_od.empty else 0.0
                free_cash_pf_od = max(0.0, effective_base_pf_od + realized_pnl_pf_od - bound_capital_pf_od)
                
                if od_row.get('Kurs') and od_row.get('Kurs') != 'N/A' and float(od_row.get('_raw_cp', 0)) > 0:
                    render_resono_waechter(od_row, def_acc_name_t3_od, is_apex_lock_od, free_cash_pf_od, start_cap_pf_od, has_open_pos_od)
                st.metric(label="🚀 Gesamtwertung", value=f"{od_row.get('Master-Score', 'N/A')} | {od_richtwert}", delta=od_row.get("Signal", ""), delta_color="off")
                if "🛑" in od_guideline or "⚠️" in od_guideline:
                    st.warning(f"**🧭 Handlungsanweisung:** {od_guideline}")
                else:
                    st.info(f"**🧭 Handlungsanweisung:** {od_guideline}")

                if od_sym_u in ["CL=F", "MCL", "EURUSD=X"] or any(ext in od_sym_u for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]) or od_row.get("Klasse") == "Krypto":
                    od_min_score_threshold = 65
                elif "=F" in od_sym_u or any(ext in od_sym_u for ext in ["=X", "DX-Y"]) or od_row.get("Klasse") in ["Futures", "Rohstoffe", "Forex"]:
                    od_min_score_threshold = 60
                else:
                    od_min_score_threshold = 70

                if od_score >= od_min_score_threshold:
                    od_typ_info = "Setup B (Trend-Pullback)" if "Trend" in str(od_row.get('Signal', '')) else "Setup A (Reversal/Extremum)"
                    od_dir_info = "Short" if "Short" in str(od_row.get('Signal', '')) else "Long"
                    st.markdown(f"**Typ:** {od_typ_info} ({od_dir_info}) | **Kurs:** {od_row.get('Kurs', 'N/A')} | **SL:** {od_row.get('Stop Loss', 'N/A')} | **TP:** {od_row.get('Take Profit', 'N/A')} | **Abstand:** {od_row.get('Abstand', 'N/A')}")
                if st.button("➕ Zur Prop-Watchlist hinzufügen", key=f"add_prop_wl_od_{active_f_sym}"):
                    if "prop_watchlist" not in st.session_state.config: st.session_state.config["prop_watchlist"] = []
                    if not any(t["symbol"] == active_f_sym for t in st.session_state.config["prop_watchlist"]):
                        st.session_state.config["prop_watchlist"].append({"symbol": active_f_sym, "name": od_row.get('Name', active_f_sym), "asset_class": od_row.get('Klasse', 'Futures')})
                        save_config(st.session_state.config)
                        st.toast(f"✅ {active_f_sym} zur Prop-Watchlist hinzugefügt!")
                    else:
                        st.info("Ticker ist bereits in der Prop-Watchlist.")
                st.markdown(f"**🌍 Makro-Status (EMA 200):** {od_macro_str} | **📊 RSI:** {od_row.get('RSI', 'N/A')} | **⚡ ATR:** {od_atr_pct:.2f}% | **⚖️ CRV:** {float(od_row.get('_crv', 0.0)):.2f}")
                st.caption(f"🏛️ **Indikatoren-Aufschlüsselung:** {od_row.get('Säulen-Details', 'N/A')} | **Score-Split:** Säulen:{od_pts_saeulen} CRV:{od_pts_crv} RS:{od_pts_rs} Sig:{od_pts_sig} | **🛡️ Stresstest:** {od_row.get('Stresstest', 'N/A')}")
    c_s1, c_s2 = st.columns([1, 2])
    with c_s1: scan_all_t3 = st.checkbox("🌐 Alle Ticker scannen (Ignoriert Presets)", value=False)
    
    if st.button("🚀 Screener ausführen", type="primary", key="run_t3", use_container_width=True):
        target_list = st.session_state.config["futures_tickers"]
        if not scan_all_t3: target_list = [t for t in target_list if t.get("active", True)]
        
        t_list = [t["symbol"] for t in target_list]
        if t_list:
            with st.spinner("Analysiere Märkte & berechne Stresstests..."):
                cfg = st.session_state.config.get("tab3_settings", {})
                try:
                    tf_fut = cfg.get("tf_futures", cfg.get("tf", "1h"))
                    tf_fx = cfg.get("tf_forex", "4h")
                    
                    rsi_long_eval = float(cfg.get("rsi_long_entry", cfg.get("rsi_buy", cfg.get("rsi_kauf", 30.0))))
                    rsi_short_eval = float(cfg.get("rsi_short_entry", cfg.get("rsi_sell", cfg.get("rsi_verkauf", 70.0))))
                    
                    def _resolve_period_tf(tf_val):
                        if tf_val == "15m": return "60d", "15m"
                        elif tf_val in ["1h", "4h"]: return "720d", "1h"
                        else: return "1y", tf_val

                    p_fut, f_fut = _resolve_period_tf(tf_fut)
                    p_fx, f_fx = _resolve_period_tf(tf_fx)
                    
                    if (p_fut, f_fut) == (p_fx, f_fx):
                        b_df = fetch_market_data(t_list, p_fut, f_fut)
                        if isinstance(b_df.columns, pd.MultiIndex) and len(t_list) == 1: 
                            b_df.columns = b_df.columns.get_level_values(0)
                        b_df_fut, b_df_fx = b_df, b_df
                        len_fut, len_fx = len(t_list), len(t_list)
                    else:
                        fut_list = [t["symbol"] for t in target_list if not (t.get("asset_class") == "Forex" or t["symbol"].endswith("=X") or "DX-Y" in t["symbol"])]
                        fx_list = [t["symbol"] for t in target_list if (t.get("asset_class") == "Forex" or t["symbol"].endswith("=X") or "DX-Y" in t["symbol"])]
                        b_df_fut = fetch_market_data(fut_list, p_fut, f_fut) if fut_list else pd.DataFrame()
                        if isinstance(b_df_fut.columns, pd.MultiIndex) and len(fut_list) == 1:
                            b_df_fut.columns = b_df_fut.columns.get_level_values(0)
                        b_df_fx = fetch_market_data(fx_list, p_fx, f_fx) if fx_list else pd.DataFrame()
                        if isinstance(b_df_fx.columns, pd.MultiIndex) and len(fx_list) == 1:
                            b_df_fx.columns = b_df_fx.columns.get_level_values(0)
                        len_fut, len_fx = len(fut_list), len(fx_list)
                    
                    tb_data, res_t3 = [], {}
                    
                    for t_dict in target_list:
                        sym = str(t_dict["symbol"]).strip()
                        sym_u = sym.upper()
                        t_name = t_dict["name"]
                        if sym_u.endswith("=X") or "DX-Y" in sym_u:
                            a_class = "Forex"
                            c_type = "Lot"
                        else:
                            a_class = t_dict.get("asset_class", "Futures")
                            c_type = t_dict.get("contract", "Micro")
                        is_fx_item = (a_class == "Forex")
                        item_tf = tf_fx if is_fx_item else tf_fut
                        src_df = b_df_fx if is_fx_item else b_df_fut
                        src_len = len_fx if is_fx_item else len_fut
                        
                        df_t = extract_ticker_df(src_df, sym, src_len)
                        
                        if item_tf == "4h" and not df_t.empty and "Close" in df_t:
                            agg_dict = {'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last'}
                            if 'Volume' in df_t.columns:
                                agg_dict['Volume'] = 'sum'
                            df_t = df_t.resample('4h').agg(agg_dict).dropna(subset=['Close'])
                        
                        if not df_t.empty and "Close" in df_t:
                            calc = calc_rsi_and_targets(df_t, rsi_long_eval, rsi_short_eval)
                            if calc:
                                r, p_b, p_s, plot, details = calc
                                c_p = plot['Close'].iloc[-1]
                                ema200, ema20 = plot['EMA_200'].iloc[-1], plot['EMA_20'].iloc[-1]
                                z_score = details.get("z_score", 0)
                                kc_upper = plot.get("KC_upper", plot["EMA_20"]).iloc[-1]
                                
                                signal, is_short = "⚪ Neutral", False
                                if c_p > ema200 and (38 <= r <= 52) and (abs(c_p - ema20)/ema20 <= 0.015): signal = "🟢 ⚡ Long (Trend)"
                                elif r <= rsi_long_eval or z_score <= -2.0: signal = "🟢 🔄 Long (Reversal)"
                                elif c_p < ema200 and (48 <= r <= 62) and (abs(c_p - ema20)/ema20 <= 0.015): signal, is_short = "🟣 ⚡ Short (Trend)", True
                                elif r >= rsi_short_eval or z_score >= 2.0 or c_p >= kc_upper: signal, is_short = "🟣 🔄 Short (Reversal)", True
                                    
                                sl, tp, crv_rating = calculate_sl_tp_crv(plot, c_p, p_s if not is_short else p_b, "tab3")
                                
                                if not is_short:
                                    sl = plot["Low"].tail(24).min() if "Low" in plot.columns else c_p * 0.98
                                    if sl >= c_p: sl = c_p * 0.98
                                    tp = plot["High"].tail(24).max() if "High" in plot.columns else c_p * 1.02
                                
                                risk_pts = abs(c_p - sl)
                                if a_class == "Forex":
                                    tick_val = 100000.0
                                else:
                                    tick_val = get_point_value(sym, c_type)
                                
                                eff_risk_pts = (risk_pts / 100.0) if (a_class == "Forex" and "JPY" in sym_u) else risk_pts
                                max_risk_amt = dl * (0.05 if a_class == "Forex" else 0.10)
                                raw_qty = max_risk_amt / (eff_risk_pts * tick_val) if eff_risk_pts > 0 else 0
                                
                                size_str = ""
                                actual_risk = 0.0
                                trades_dl, trades_mdd = 0, 0
                                
                                if a_class in ["Futures", "Rohstoffe"]:
                                    qty = int(raw_qty)
                                    if qty < 1: size_str = "⚠️ SL zu weit für Risikolimit"
                                    else:
                                        size_str = f"{qty} {c_type}"
                                        actual_risk = qty * eff_risk_pts * tick_val
                                elif a_class == "Forex" or a_class == "Krypto":
                                    qty = round(raw_qty, 2) if a_class == "Forex" else round(raw_qty, 4)
                                    if qty <= 0: size_str = "⚠️ SL zu weit für Risikolimit"
                                    else:
                                        size_str = f"{qty:.2f} {c_type}" if a_class == "Forex" else f"{qty} {c_type}"
                                        actual_risk = qty * eff_risk_pts * tick_val
                                        
                                if actual_risk > 0:
                                    trades_dl = int(dl / actual_risk)
                                    trades_mdd = int(mdd / actual_risk)
                                
                                corr_group = "Other"
                                if a_class == "Futures": corr_group = "US-Indizes"
                                elif a_class == "Forex" and "USD" in sym: corr_group = "USD-Wetten"
                                elif a_class == "Rohstoffe": corr_group = "Rohstoffe"
                                elif a_class == "Krypto": corr_group = "Krypto"
                                crv_val = (abs(tp - c_p)/risk_pts) if risk_pts > 0 else 0
                                
                                if crv_val >= 2.0: tab3_crv_rating = f"🟢 Top CRV (1:{crv_val:.1f})"
                                elif crv_val >= 1.5: tab3_crv_rating = f"🟡 Passabel (1:{crv_val:.1f})"
                                else: tab3_crv_rating = f"🔴 Unattraktiv (1:{crv_val:.1f})"

                                rs_ratio = calc_relative_strength(sym, plot)
                                details["ampel"] = signal
                                details["setup_type"] = "B" if "Trend" in signal else "A"
                                sort_score, m_score_str, m_score_breakdown = calculate_master_score(details, tab3_crv_rating, rs_ratio, r, rsi_long_eval, direction="Short" if is_short else "Long", is_multi_asset=True)

                                if sym.endswith("=X"):
                                    if "JPY" in sym:
                                        pips = risk_pts * 100
                                    else:
                                        pips = risk_pts * 10000
                                    abstand_str = f"{pips:.1f} Pips"
                                else:
                                    if risk_pts < 1.0:
                                        abstand_str = f"{risk_pts:.4f} Pkt."
                                    else:
                                        abstand_str = f"{risk_pts:.2f} Pkt."

                                tb_data.append({
                                    "Ticker": sym, "Name": t_name, "Klasse": a_class, "Signal": signal, "Kurs": format_dynamic_price(c_p, sym), 
                                    "RSI": f"{r:.2f}", "Stop Loss": format_dynamic_price(sl, sym), "Take Profit": format_dynamic_price(tp, sym), "Abstand": abstand_str,
                                    "Risiko ($)": f"${actual_risk:.2f}" if actual_risk > 0 else "N/A",
                                    "Empf. Größe": size_str,
                                    "_raw_cp": c_p, "_raw_sl": sl, "_raw_tp": tp, "_raw_qty": qty if 'qty' in locals() else 0, 
                                    "_raw_is_short": is_short, "_raw_name": t_name, "_actual_risk": actual_risk,
                                    "_corr_group": corr_group, "_crv": crv_val, "Sort_Score": sort_score,
                                    "Master-Score": m_score_str, "Score-Details": m_score_breakdown,
                                    "Säulen-Details": details.get("breakdown", "N/A"),
                                    "Stresstest": f"Tagespuffer: {trades_dl} Fehltrades | Max: {trades_mdd}"
                                })
                                res_t3[sym] = (plot, rsi_long_eval, rsi_short_eval, t_name, a_class)
                    
                    if tb_data:
                        st.session_state.futures_scan_results = {"tb_data": tb_data, "res_t3": res_t3}
                    else:
                        st.session_state.futures_scan_results = None
                        st.info("Aktuell keine gültigen Einstiegssignale gefunden.")
                except Exception as e: st.error(f"Fehler bei der Prop-Analyse: {e}")

    if st.session_state.get("futures_scan_results"):
        tb_data = st.session_state.futures_scan_results["tb_data"]
        res_t3 = st.session_state.futures_scan_results["res_t3"]
        df_res = pd.DataFrame(tb_data)
        
        valid_signals = df_res[~df_res["Signal"].str.contains("Neutral") & ~df_res["Empf. Größe"].str.contains("⚠️️")]
        
        if not valid_signals.empty:
            df_sorted = valid_signals.sort_values(by="Sort_Score", ascending=False).copy()
            
            st.markdown("### 🏆 Overall Top 3 (Klassenübergreifend)")
            top3 = df_sorted.head(3)
            cols_ov = st.columns(3)
            medals = ["🥇 1. Platz", "🥈 2. Platz", "🥉 3. Platz"]
            for i, (_, row) in enumerate(top3.iterrows()):
                with cols_ov[i]:
                    st.metric(label=f"{medals[i]}: {row['Ticker']} ({row['Klasse']})", value=row['Master-Score'], delta=row['Signal'], delta_color="off")
                    
            st.markdown("### 🏅 Top-Pick pro Asset-Klasse")
            classes = ["Futures", "Rohstoffe", "Forex"]
            cols_cl = st.columns(3)
            for i, cls in enumerate(classes):
                cls_df = df_sorted[df_sorted["Klasse"] == cls]
                with cols_cl[i]:
                    if not cls_df.empty:
                        best = cls_df.iloc[0]
                        st.metric(label=f"{cls}: {best['Ticker']}", value=best['Master-Score'], delta=best['Signal'], delta_color="off")
                    else:
                        st.metric(label=f"{cls}", value="-", delta="Kein Setup", delta_color="off")
            st.markdown("---")
            if bool(False): 
                pass
            
            st.markdown("---")

            if "active_futures_order" not in st.session_state: st.session_state.active_futures_order = None
            if "futures_info_tickers" not in st.session_state: st.session_state.futures_info_tickers = []
            
            df_sorted.drop(columns=["🛒 Order", "🔍 Info", "Favorit"], inplace=True, errors='ignore')
            df_sorted.insert(0, "🛒 Order", df_sorted["Ticker"] == st.session_state.active_futures_order)
            df_sorted.insert(1, "🔍 Info", df_sorted["Ticker"].isin(st.session_state.futures_info_tickers))
            if "prop_favorite_tickers" not in st.session_state: st.session_state.prop_favorite_tickers = []
            df_sorted.insert(2, "Favorit", df_sorted["Ticker"].isin(st.session_state.prop_favorite_tickers))
            
            def color_t3_new(row):
                s = str(row["Signal"])
                if "Neutral" in s: return [""] * len(row)
                if "⚡ Long" in s: return ["background-color: #cce5ff; color: #004085; font-weight: bold"] * len(row)
                if "🔄 Long" in s: return ["background-color: #d1ecf1; color: #0c5460; font-weight: bold"] * len(row)
                if "⚡ Short" in s: return ["background-color: rgba(168, 85, 247, 0.15); color: #C084FC; font-weight: bold"] * len(row)
                if "🔄 Short" in s: return ["background-color: rgba(168, 85, 247, 0.15); color: #C084FC; font-weight: bold"] * len(row)
                if "Blockiert" in s: return ["background-color: #f8d7da; color: #721c24; font-weight: bold"] * len(row)
                return [""] * len(row)

            df_sorted["CRV"] = df_sorted["_crv"].apply(lambda x: f"{x:.2f}")
            disp_cols_display = ["Favorit", "🛒 Order", "🔍 Info", "Klasse", "Ticker", "Name", "Master-Score", "Signal", "Kurs", "RSI", "CRV", "Risiko ($)", "Empf. Größe"]

            edited_t3 = st.data_editor(
                df_sorted[disp_cols_display].style.apply(color_t3_new, axis=1), 
                hide_index=True, use_container_width=True,
                disabled=["Klasse", "Ticker", "Name", "Master-Score", "Signal", "Kurs", "RSI", "CRV", "Risiko ($)", "Empf. Größe"],
                column_config={
                    "Favorit": st.column_config.CheckboxColumn("📌 Speichern", default=False),
                    "🛒 Order": st.column_config.CheckboxColumn("🛒 Order", default=False),
                    "🔍 Info": st.column_config.CheckboxColumn("🔍 Info", default=False)
                },
                key="t3_data_editor"
            )
            new_infos_t3 = edited_t3[edited_t3["🔍 Info"] == True]["Ticker"].tolist()
            if set(new_infos_t3) != set(st.session_state.futures_info_tickers):
                st.session_state.futures_info_tickers = new_infos_t3

            current_orders_t3 = edited_t3[edited_t3["🛒 Order"] == True]["Ticker"].tolist()
            
            new_selection = None
            if current_orders_t3:
                candidates = [t for t in current_orders_t3 if t != st.session_state.get("active_futures_order")]
                if candidates:
                    new_selection = candidates[-1]
                elif len(current_orders_t3) == 1 and current_orders_t3[0] != st.session_state.get("active_futures_order"):
                    new_selection = current_orders_t3[0]

            if new_selection and new_selection != st.session_state.get("active_futures_order"):
                st.session_state.active_order_ticker = None
                st.session_state.active_futures_order = new_selection
                st.session_state.pop("t3_data_editor", None)
                st.toast(f"🛒 Order-Desk geladen für: {new_selection}", icon="✅")
                st.rerun()
            elif not current_orders_t3 and st.session_state.get("active_futures_order") in df_sorted["Ticker"].values:
                st.session_state.active_futures_order = None
                st.session_state.pop("t3_data_editor", None)
                st.toast("Order-Desk geleert.", icon="ℹ️")
                st.rerun()
            new_favs_t3 = edited_t3[edited_t3["Favorit"] == True]["Ticker"].tolist()
            view_tickers_t3 = df_sorted["Ticker"].tolist()
            current_favs_t3 = set(st.session_state.prop_favorite_tickers)
            for t in view_tickers_t3:
                if t in new_favs_t3: current_favs_t3.add(t)
                else: current_favs_t3.discard(t)
            st.session_state.prop_favorite_tickers = list(current_favs_t3)
            
            if st.button("💾 In Prop-Watchlist speichern", use_container_width=True):
                if st.session_state.prop_favorite_tickers:
                    if "prop_watchlist" not in st.session_state.config: st.session_state.config["prop_watchlist"] = []
                    added = 0
                    for sym in st.session_state.prop_favorite_tickers:
                        if not any(t["symbol"] == sym for t in st.session_state.config["prop_watchlist"]):
                            r_data = df_sorted[df_sorted["Ticker"] == sym].iloc[0]
                            st.session_state.config["prop_watchlist"].append({"symbol": sym, "name": r_data["Name"], "asset_class": r_data["Klasse"]})
                            added += 1
                    if added > 0:
                        save_config(st.session_state.config)
                        st.success(f"✅ {added} Ticker in der Prop-Watchlist gespeichert!")
                    else:
                        st.info("ℹ️ Ticker waren bereits in der Liste.")

            for sym in st.session_state.futures_info_tickers:
                if sym in df_sorted["Ticker"].values:
                    row_data = df_sorted[df_sorted["Ticker"] == sym].iloc[0]
                    breakdown_str = row_data.get('Score-Details', '')
                    parts = breakdown_str.split()
                    pts_saeulen = int(parts[0].split(":")[1]) if len(parts) > 0 else 0
                    pts_crv = int(parts[1].split(":")[1]) if len(parts) > 1 else 0
                    pts_rs = int(parts[2].split(":")[1]) if len(parts) > 2 else 0
                    pts_signal = int(parts[3].split(":")[1]) if len(parts) > 3 else 0
                    
                    with st.container(border=True):
                        st.markdown(f"### 🔍 Detail-Analyse: **{row_data['Ticker']}** ({row_data['Name']}) | {row_data['Klasse']}")
                        acc_opts_t3_info = {acc["name"]: acc_name for acc_name, acc in st.session_state.config.get("lab_accounts", {}).items()}
                        if not acc_opts_t3_info: acc_opts_t3_info = {"Standard Portfolio": "default"}
                        def_acc_id_t3_info = st.session_state.get("active_lab_account", list(acc_opts_t3_info.values())[0])
                        def_acc_name_t3_info = next((n for n, idx in acc_opts_t3_info.items() if idx == def_acc_id_t3_info), list(acc_opts_t3_info.keys())[0])
                        konto_options_pf_info = list(acc_opts_t3_info.keys()) + ["[Manuell / Sandbox-Demo]"]
                        if def_acc_name_t3_info not in konto_options_pf_info: def_acc_name_t3_info = konto_options_pf_info[0]
                        
                        sel_pf_acc_id_info = acc_opts_t3_info.get(def_acc_name_t3_info, "default")
                        sel_pf_acc_data_info = st.session_state.config.get("lab_accounts", {}).get(sel_pf_acc_id_info, {})
                        is_apex_lock_info = sel_pf_acc_data_info.get("exit_profile") == "apex_lock"
                        start_cap_pf_info = float(sel_pf_acc_data_info.get("account_size", 50000.0))
                        
                        df_j_all_info = load_trade_journal()
                        df_j_acc_info = df_j_all_info[df_j_all_info['account_name'] == def_acc_name_t3_info] if not df_j_all_info.empty else pd.DataFrame()
                        has_open_pos_info = False
                        if not df_j_acc_info.empty and 'OPEN' in df_j_acc_info['status'].values: has_open_pos_info = True
                        
                        df_j_closed_pf_info = df_j_acc_info[df_j_acc_info['status'] == 'CLOSED'] if not df_j_acc_info.empty else pd.DataFrame()
                        deposits_pf_info = df_j_closed_pf_info[df_j_closed_pf_info['setup_type'] == 'DEPOSIT']['pnl_eur'].sum() if not df_j_closed_pf_info.empty else 0.0
                        withdrawals_pf_info = abs(df_j_closed_pf_info[df_j_closed_pf_info['setup_type'] == 'WITHDRAWAL']['pnl_eur'].sum()) if not df_j_closed_pf_info.empty else 0.0
                        effective_base_pf_info = start_cap_pf_info + deposits_pf_info - withdrawals_pf_info
                        realized_pnl_pf_info = df_j_closed_pf_info[~df_j_closed_pf_info['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL'])]['pnl_eur'].sum() if not df_j_closed_pf_info.empty else 0.0
                        bound_capital_pf_info = df_j_acc_info[df_j_acc_info['status'] == 'OPEN']['invest_eur'].sum() if not df_j_acc_info.empty else 0.0
                        free_cash_pf_info = max(0.0, effective_base_pf_info + realized_pnl_pf_info - bound_capital_pf_info)
                        
                        render_resono_waechter(row_data, def_acc_name_t3_info, is_apex_lock_info, free_cash_pf_info, start_cap_pf_info, has_open_pos_info)
                        sym_u_t3 = str(sym).upper().strip()
                        if sym_u_t3 == "NQ=F":
                            richtwert_str = "Ziel-Korridor: 60–65 (Deckel: Werte >= 70 meiden)"
                        elif sym_u_t3 in ["CL=F", "MCL"]:
                            richtwert_str = "Ziel-Korridor: 65–70"
                        elif sym_u_t3 in ["USDJPY=X", "GBPUSD=X"]:
                            richtwert_str = "Ziel-Korridor: 60–70"
                        elif sym_u_t3 == "EURUSD=X":
                            richtwert_str = "Ziel-Korridor: 65–75"
                        elif any(ext in sym_u_t3 for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]) or row_data.get("Klasse") == "Krypto":
                            richtwert_str = "Ziel-Korridor: 65–80"
                        elif "=F" in sym_u_t3 or any(ext in sym_u_t3 for ext in ["=X", "DX-Y"]) or row_data.get("Klasse") in ["Futures", "Rohstoffe", "Forex"]:
                            richtwert_str = "Ziel-Korridor: 60–70"
                        else:
                            richtwert_str = "Zielwert: >= 70 (Relative Stärke)"
                        st.metric(label="🚀 Gesamtwertung", value=f"{row_data.get('Master-Score', 'N/A')} | {richtwert_str}", delta=row_data.get("Signal", ""), delta_color="off")
                        guideline_t3 = get_action_guideline(sym_u_t3, row_data.get("Sort_Score", 0), row_data.get("Klasse", ""))
                        if "🛑" in guideline_t3 or "⚠️" in guideline_t3:
                            st.warning(f"**🧭 Handlungsanweisung:** {guideline_t3}")
                        else:
                            st.info(f"**🧭 Handlungsanweisung:** {guideline_t3}")
                        
                        if sym_u_t3 in ["CL=F", "MCL", "EURUSD=X"] or any(ext in sym_u_t3 for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR"]) or row_data.get("Klasse") == "Krypto":
                            t3_min_score_threshold = 65
                        elif "=F" in sym_u_t3 or any(ext in sym_u_t3 for ext in ["=X", "DX-Y"]) or row_data.get("Klasse") in ["Futures", "Rohstoffe", "Forex"]:
                            t3_min_score_threshold = 60
                        else:
                            t3_min_score_threshold = 70

                        if row_data.get("Sort_Score", 0) >= t3_min_score_threshold:
                            typ_info = "Setup B (Trend-Pullback)" if "Trend" in row_data['Signal'] else "Setup A (Reversal/Extremum)"
                            dir_info = "Short" if "Short" in row_data['Signal'] else "Long"
                            st.markdown(f"**Typ:** {typ_info} ({dir_info}) | **Kurs:** {row_data['Kurs']} | **SL:** {row_data['Stop Loss']} | **TP:** {row_data['Take Profit']}")
                        if st.button("➕ Zur Prop-Watchlist hinzufügen", key=f"add_prop_wl_info_{sym}"):
                            if "prop_watchlist" not in st.session_state.config: st.session_state.config["prop_watchlist"] = []
                            if not any(t["symbol"] == sym for t in st.session_state.config["prop_watchlist"]):
                                st.session_state.config["prop_watchlist"].append({"symbol": sym, "name": row_data.get('Name', sym), "asset_class": row_data.get('Klasse', 'Futures')})
                                save_config(st.session_state.config)
                                st.toast(f"✅ {sym} zur Prop-Watchlist hinzugefügt!")
                            else:
                                st.info("Ticker ist bereits in der Prop-Watchlist.")
                        rec_t3 = get_asset_strategy_recommendation(sym)
                        with st.container(border=True):
                            st.markdown(f"**🧬 Strategie-DNA & Empfehlung**")
                            st.markdown(f"**{rec_t3['label']}**")
                            st.markdown(f"🎯 **Konto:** {rec_t3['konto_typ']} | ⏱️ **TF:** {rec_t3['timeframe']}")
                            st.markdown(f"**Profil:** `{rec_t3['profil']}`")
                            st.caption(f"_{rec_t3['hinweis']}_")
                        st.markdown("""<style>[data-testid="stProgress"] { margin-top: -10px !important; margin-bottom: 25px !important; } [data-testid="stProgress"] > div > div > div, [data-testid="stProgress"] > div > div { height: 28px !important; border-radius: 10px !important; }</style>""", unsafe_allow_html=True)
                        
                        c_inf1, c_inf2 = st.columns(2)
                        with c_inf1:
                            is_setup_b = "Trend" in str(row_data.get("Signal", ""))
                            max_saeulen = 35 if is_setup_b else 45
                            max_crv = 20 if is_setup_b else 30
                            
                            st.markdown(f"**🏛️ Indikatoren: {pts_saeulen} / {max_saeulen} Pkt.**")
                            st.progress(min(pts_saeulen / float(max_saeulen), 1.0))
                            st.info(f"Details: {row_data.get('Säulen-Details', 'N/A')}")
                            
                            st.markdown(f"**⚖️ CRV-Bonus: {pts_crv} / {max_crv} Pkt.**")
                            st.progress(min(pts_crv / float(max_crv), 1.0))
                            if is_setup_b:
                                st.markdown(f"**📈 Rel. Stärke: {pts_rs} / 30 Pkt.**")
                                st.progress(min(pts_rs / 30.0, 1.0))
                            else:
                                st.markdown(f"**📈 Rel. Stärke: 0 / 0 Pkt.** (⚪ N/A)")
                                st.progress(0.0)
                            
                            st.markdown(f"**🛡️ Signal & Trend: {pts_signal} / 15 Pkt.**")
                            st.progress(min(pts_signal / 15.0, 1.0))
                            
                        with c_inf2:
                                st.markdown("**🛡️ Prop-Firm Stresstest**")
                                st.info(row_data['Stresstest'])
                                st.write("")
                                crv_val = row_data['_crv']
                                st.markdown(f"**⚖️ CRV (absolut): {crv_val:.2f}**")
                                st.markdown(f"**📊 RSI:** {row_data['RSI']}")

        else:
            st.info("Aktuell keine gültigen Einstiegssignale gefunden.")
    st.markdown("---")

    # --- BLOCK E (UNTEN): 📌 Meine Prop-Watchlist ---
    st.subheader("📌 Meine Prop-Watchlist")
    if "prop_watchlist" not in st.session_state.config: st.session_state.config["prop_watchlist"] = []
    
    c_search_pw, c_btn_pw = st.columns([3, 1])
    with c_search_pw:
        sq_pw = st.text_input("Name, Stichwort oder Ticker eingeben:", key="prop_wl_search_query")
    sug_pw = []
    if sq_pw and len(sq_pw.strip()) >= 2:
        try:
            headers = {"User-Agent": "Mozilla/5.0"}
            resp = requests.get(f"https://query2.finance.yahoo.com/v1/finance/search?q={sq_pw.strip()}&quotesCount=5", headers=headers, timeout=3)
            if resp.status_code == 200:
                for q in resp.json().get("quotes", []):
                    if "symbol" in q: sug_pw.append(f"{q['symbol']} - {q.get('longname', q.get('shortname', ''))}")
        except: pass
        
    chosen_pw = None
    if sug_pw:
        chosen_pw_raw = st.selectbox("Treffer:", sug_pw, key="prop_wl_search_select")
        chosen_pw = chosen_pw_raw.split(" - ")[0]
        chosen_name_pw = chosen_pw_raw.split(" - ")[1] if " - " in chosen_pw_raw else chosen_pw
        
    with c_btn_pw:
        st.write(""); st.write("")
        if st.button("➕ Hinzufügen", use_container_width=True, key="prop_wl_btn_confirm_add"):
                if chosen_pw and not any(t["symbol"] == chosen_pw for t in st.session_state.config["prop_watchlist"]):
                    a_cls = "Forex" if (chosen_pw.endswith("=X") or chosen_pw in ["DX-Y", "DX-Y.NYB"]) else ("Krypto" if "BTC" in chosen_pw else "Futures")
                    st.session_state.config["prop_watchlist"].append({"symbol": chosen_pw, "name": chosen_name_pw, "asset_class": a_cls})
                    save_config(st.session_state.config)
                    st.toast(f"Ticker {chosen_pw} zu Prop-Watchlist hinzugefügt", icon="✅")
                    st.rerun()

    render_management_panel("prop_watchlist", show_sectors=False)

    pw_list = [t["symbol"] for t in st.session_state.config["prop_watchlist"]]
    if pw_list:
        with st.spinner("Lade Prop-Watchlist..."):
            try:
                cfg_pw = st.session_state.config.get("tab3_settings", {})
                tf_fut_pw = cfg_pw.get("tf_futures", cfg_pw.get("tf", "1h"))
                tf_fx_pw = cfg_pw.get("tf_forex", "4h")
                
                rsi_long_pw = float(cfg_pw.get("rsi_long_entry", cfg_pw.get("rsi_buy", cfg_pw.get("rsi_kauf", 30.0))))
                rsi_short_pw = float(cfg_pw.get("rsi_short_entry", cfg_pw.get("rsi_sell", cfg_pw.get("rsi_verkauf", 70.0))))
                
                def _res_per_tf(tf_val):
                    if tf_val == "15m": return "60d", "15m"
                    elif tf_val in ["1h", "4h"]: return "720d", "1h"
                    else: return "1y", tf_val

                p_fut_pw, f_fut_pw = _res_per_tf(tf_fut_pw)
                p_fx_pw, f_fx_pw = _res_per_tf(tf_fx_pw)
                
                fut_list_pw = [t["symbol"] for t in st.session_state.config["prop_watchlist"] if not (t.get("asset_class") == "Forex" or t["symbol"].endswith("=X") or "DX-Y" in t["symbol"])]
                fx_list_pw = [t["symbol"] for t in st.session_state.config["prop_watchlist"] if (t.get("asset_class") == "Forex" or t["symbol"].endswith("=X") or "DX-Y" in t["symbol"])]
                
                b_df_fut_pw = fetch_market_data(fut_list_pw, p_fut_pw, f_fut_pw) if fut_list_pw else pd.DataFrame()
                
                b_df_fx_pw = fetch_market_data(fx_list_pw, p_fx_pw, f_fx_pw) if fx_list_pw else pd.DataFrame()
                
                tb_data_pw = []
                res_pw = {}
                
                for t_dict in st.session_state.config["prop_watchlist"]:
                    sym = str(t_dict["symbol"]).strip()
                    sym_u = sym.upper()
                    t_name = t_dict.get("name", sym)
                    if sym_u.endswith("=X") or "DX-Y" in sym_u:
                        a_class = "Forex"
                        c_type = "Lot"
                        pt_val = 100000.0
                    else:
                        a_class = t_dict.get("asset_class", "Futures")
                        if a_class not in ["Futures", "Forex", "Rohstoffe", "Krypto"]:
                            a_class = "Krypto" if "BTC" in sym_u else "Futures"
                        c_type = "BTC" if a_class == "Krypto" else t_dict.get("contract", "Micro")
                        pt_val = get_point_value(sym, c_type)
                    
                    is_fx_item = (a_class == "Forex")
                    item_tf = tf_fx_pw if is_fx_item else tf_fut_pw
                    src_df = b_df_fx_pw if is_fx_item else b_df_fut_pw
                    src_len = len(fx_list_pw) if is_fx_item else len(fut_list_pw)
                    
                    df_t = pd.DataFrame()
                    if src_len == 1:
                        df_t = src_df.copy()
                        if isinstance(df_t.columns, pd.MultiIndex):
                            if sym in df_t.columns.get_level_values(0):
                                df_t = df_t[sym].copy()
                            elif sym in df_t.columns.get_level_values(1):
                                df_t = df_t.xs(sym, level=1, axis=1).copy()
                            elif 'Close' in df_t.columns.get_level_values(0):
                                df_t.columns = df_t.columns.get_level_values(0)
                            elif 'Close' in df_t.columns.get_level_values(1):
                                df_t.columns = df_t.columns.get_level_values(1)
                    else:
                        if isinstance(src_df.columns, pd.MultiIndex):
                            if sym in src_df.columns.get_level_values(0):
                                df_t = src_df[sym].copy()
                            elif sym in src_df.columns.get_level_values(1):
                                df_t = src_df.xs(sym, level=1, axis=1).copy()
                        else:
                            df_t = src_df.copy()
                    if item_tf == "4h" and not df_t.empty and "Close" in df_t:
                        agg_d = {'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last'}
                        if 'Volume' in df_t.columns: agg_d['Volume'] = 'sum'
                        df_t = df_t.resample('4h').agg(agg_d).dropna(subset=['Close'])
                        
                    if not df_t.empty and "Close" in df_t:
                        calc = calc_rsi_and_targets(df_t, rsi_long_pw, rsi_short_pw, ticker=sym)
                        if calc:
                            r, p_b, p_s, plot, details = calc
                            c_p = plot['Close'].iloc[-1]
                            ema200, ema20 = plot['EMA_200'].iloc[-1], plot['EMA_20'].iloc[-1]
                            z_score = details.get("z_score", 0)
                            kc_upper = plot.get("KC_upper", plot["EMA_20"]).iloc[-1]
                            
                            signal, is_short = "⚪ Neutral", False
                            if c_p > ema200 and (38 <= r <= 52) and (abs(c_p - ema20)/ema20 <= 0.015): signal = "🟢 ⚡ Long (Trend)"
                            elif r <= rsi_long_pw or z_score <= -2.0: signal = "🟢 🔄 Long (Reversal)"
                            elif c_p < ema200 and (48 <= r <= 62) and (abs(c_p - ema20)/ema20 <= 0.015): signal, is_short = "🟣 ⚡ Short (Trend)", True
                            elif r >= rsi_short_pw or z_score >= 2.0 or c_p >= kc_upper: signal, is_short = "🟣 🔄 Short (Reversal)", True
                                
                            sl, tp, crv_rating = calculate_sl_tp_crv(plot, c_p, p_s if not is_short else p_b, "tab3")
                            if not is_short:
                                sl = plot["Low"].tail(24).min() if "Low" in plot.columns else c_p * 0.98
                                if sl >= c_p: sl = c_p * 0.98
                                tp = plot["High"].tail(24).max() if "High" in plot.columns else c_p * 1.02
                                
                            risk_pts = abs(c_p - sl)
                            tick_val = pt_val
                            eff_risk_pts = (risk_pts / 100.0) if (a_class == "Forex" and "JPY" in sym_u) else risk_pts
                            if is_eod_futures_t3 or dl <= 0:
                                max_risk_amt = acc_size * (0.0025 if risk_gear_t3 == "FUNDED_SHIELD" else 0.0035)
                            else:
                                max_risk_amt = dl * (0.05 if a_class == "Forex" else 0.10)
                            raw_qty = max_risk_amt / (eff_risk_pts * tick_val) if eff_risk_pts > 0 else 0
                            
                            if a_class in ["Futures", "Rohstoffe"]:
                                qty = int(raw_qty)
                                size_str = f"{qty} {c_type}" if qty >= 1 else "⚠️ SL zu weit"
                                actual_risk = qty * eff_risk_pts * tick_val
                            else:
                                qty = round(raw_qty, 2) if a_class == "Forex" else round(raw_qty, 4)
                                size_str = f"{qty:.2f} {c_type}" if (a_class == "Forex" and qty > 0) else (f"{qty} {c_type}" if qty > 0 else "⚠️ SL zu weit")
                                actual_risk = qty * eff_risk_pts * tick_val
                                
                            trades_dl = int(dl / actual_risk) if actual_risk > 0 else 0
                            trades_mdd = int(mdd / actual_risk) if actual_risk > 0 else 0
                            crv_val = (abs(tp - c_p)/risk_pts) if risk_pts > 0 else 0
                            
                            if crv_val >= 2.0: t_crv = f"🟢 Top CRV (1:{crv_val:.1f})"
                            elif crv_val >= 1.5: t_crv = f"🟡 Passabel (1:{crv_val:.1f})"
                            else: t_crv = f"🔴 Unattraktiv (1:{crv_val:.1f})"

                            rs_ratio = calc_relative_strength(sym, plot)
                            details["ampel"] = signal
                            details["setup_type"] = "B" if "Trend" in signal else "A"
                            sort_score, m_score_str, m_score_bd = calculate_master_score(details, t_crv, rs_ratio, r, rsi_long_pw, direction="Short" if is_short else "Long", is_multi_asset=True)

                            if sym.endswith("=X"): pips = risk_pts * 100 if "JPY" in sym else risk_pts * 10000; abstand_str = f"{pips:.1f} Pips"
                            else: abstand_str = f"{risk_pts:.4f} Pkt." if risk_pts < 1.0 else f"{risk_pts:.2f} Pkt."

                            tb_data_pw.append({
                                "Klasse": a_class, "Ticker": sym, "Name": t_name, "Master-Score": m_score_str,
                                "Signal": signal, "Kurs": format_dynamic_price(c_p, sym), "RSI": f"{r:.2f}", "CRV": f"{crv_val:.2f}",
                                "Risiko ($)": f"${actual_risk:.2f}" if actual_risk > 0 else "N/A", "Empf. Größe": size_str,
                                "Stop Loss": format_dynamic_price(sl, sym), "Take Profit": format_dynamic_price(tp, sym), "Abstand": abstand_str,
                                "Score-Details": m_score_bd, "Säulen-Details": details.get("breakdown", "N/A"),
                                "Stresstest": f"Tagespuffer: {trades_dl} Fehltrades | Max: {trades_mdd}",
                                "_raw_cp": c_p, "_raw_sl": sl, "_raw_tp": tp, "_raw_qty": qty, 
                                "_raw_is_short": is_short, "_raw_name": t_name, "_actual_risk": actual_risk,
                                "_crv": crv_val, "Sort_Score": sort_score, "_corr_group": "Watchlist",
                                "_ema200_ok": c_p > ema200, "_atr_pct": details.get("atr_pct", 0.0)
                            })
                            res_pw[sym] = (plot, rsi_long_pw, rsi_short_pw, t_name, a_class)
            except Exception as e:
                st.error(f"Fehler bei Prop-Watchlist: {e}")
            
            if tb_data_pw:
                st.subheader("📊 Live-Auswertung (Prop-Watchlist)")
                df_pw_res = pd.DataFrame(tb_data_pw).sort_values(by="Sort_Score", ascending=False)
                st.session_state.prop_watchlist_results = df_pw_res
                
                if "active_futures_order" not in st.session_state: st.session_state.active_futures_order = None
                if "prop_wl_info_tickers" not in st.session_state: st.session_state.prop_wl_info_tickers = []
                
                df_pw_res.drop(columns=["🛒 Order", "🔍 Info"], inplace=True, errors='ignore')
                df_pw_res.insert(0, "🛒 Order", df_pw_res["Ticker"] == st.session_state.active_futures_order)
                df_pw_res.insert(1, "🔍 Info", df_pw_res["Ticker"].isin(st.session_state.prop_wl_info_tickers))
                
                def color_pw(row):
                    s = str(row["Signal"])
                    if "Neutral" in s: return [""] * len(row)
                    if "⚡ Long" in s: return ["background-color: #cce5ff; color: #004085; font-weight: bold"] * len(row)
                    if "🔄 Long" in s: return ["background-color: #d1ecf1; color: #0c5460; font-weight: bold"] * len(row)
                    if "⚡ Short" in s: return ["background-color: rgba(168, 85, 247, 0.15); color: #C084FC; font-weight: bold"] * len(row)
                    if "🔄 Short" in s: return ["background-color: rgba(168, 85, 247, 0.15); color: #C084FC; font-weight: bold"] * len(row)
                    if "Blockiert" in s: return ["background-color: #f8d7da; color: #721c24; font-weight: bold"] * len(row)
                    return [""] * len(row)

                disp_cols_pw = ["🛒 Order", "🔍 Info", "Klasse", "Ticker", "Name", "Master-Score", "Signal", "Kurs", "RSI", "CRV", "Risiko ($)", "Empf. Größe"]
                
                edited_pw_res = st.data_editor(
                    df_pw_res[disp_cols_pw].style.apply(color_pw, axis=1), 
                    hide_index=True, use_container_width=True,
                    disabled=["Klasse", "Ticker", "Name", "Master-Score", "Signal", "Kurs", "RSI", "CRV", "Risiko ($)", "Empf. Größe"],
                    column_config={
                        "🛒 Order": st.column_config.CheckboxColumn("🛒 Order", default=False),
                        "🔍 Info": st.column_config.CheckboxColumn("🔍 Info", default=False)
                    },
                    key="pw_data_editor"
                )
                
                new_infos_pw = edited_pw_res[edited_pw_res["🔍 Info"] == True]["Ticker"].tolist()
                if set(new_infos_pw) != set(st.session_state.prop_wl_info_tickers):
                    st.session_state.prop_wl_info_tickers = new_infos_pw

                current_orders_pw = edited_pw_res[edited_pw_res["🛒 Order"] == True]["Ticker"].tolist()
                
                new_selection_pw = None
                if current_orders_pw:
                    candidates_pw = [t for t in current_orders_pw if t != st.session_state.get("active_futures_order")]
                    if candidates_pw:
                        new_selection_pw = candidates_pw[-1]
                    elif len(current_orders_pw) == 1 and current_orders_pw[0] != st.session_state.get("active_futures_order"):
                        new_selection_pw = current_orders_pw[0]

                if new_selection_pw and new_selection_pw != st.session_state.get("active_futures_order"):
                    st.session_state.active_order_ticker = None
                    st.session_state.active_futures_order = new_selection_pw
                    st.session_state.pop("pw_data_editor", None)
                    st.toast(f"🛒 Order-Desk geladen für: {new_selection_pw}", icon="✅")
                    st.rerun()
                elif not current_orders_pw and st.session_state.get("active_futures_order") in df_pw_res["Ticker"].values:
                    st.session_state.active_futures_order = None
                    st.session_state.pop("pw_data_editor", None)
                    st.toast("Order-Desk geleert.", icon="ℹ️")
                    st.rerun()

                for sym in st.session_state.prop_wl_info_tickers:
                    if sym in df_pw_res["Ticker"].values:
                        pw_r = df_pw_res[df_pw_res["Ticker"] == sym].iloc[0]
                        bd_str = pw_r.get('Score-Details', '')
                        pts = bd_str.split()
                        pts_saeulen = int(pts[0].split(":")[1]) if len(pts) > 0 and ":" in pts[0] else 0
                        pts_crv = int(pts[1].split(":")[1]) if len(pts) > 1 and ":" in pts[1] else 0
                        pts_rs = int(pts[2].split(":")[1]) if len(pts) > 2 and ":" in pts[2] else 0
                        pts_signal = int(pts[3].split(":")[1]) if len(pts) > 3 and ":" in pts[3] else 0
                        
                        with st.container(border=True):
                            st.markdown(f"### 🔍 Detail-Analyse: **{pw_r['Ticker']}** ({pw_r['Name']}) | {pw_r['Klasse']}")
                            acc_opts_t3_pw = {acc["name"]: acc_name for acc_name, acc in st.session_state.config.get("lab_accounts", {}).items()}
                            if not acc_opts_t3_pw: acc_opts_t3_pw = {"Standard Portfolio": "default"}
                            def_acc_id_t3_pw = st.session_state.get("active_lab_account", list(acc_opts_t3_pw.values())[0])
                            def_acc_name_t3_pw = next((n for n, idx in acc_opts_t3_pw.items() if idx == def_acc_id_t3_pw), list(acc_opts_t3_pw.keys())[0])
                            konto_options_pf_pw = list(acc_opts_t3_pw.keys()) + ["[Manuell / Sandbox-Demo]"]
                            if def_acc_name_t3_pw not in konto_options_pf_pw: def_acc_name_t3_pw = konto_options_pf_pw[0]
                            
                            sel_pf_acc_id_pw = acc_opts_t3_pw.get(def_acc_name_t3_pw, "default")
                            sel_pf_acc_data_pw = st.session_state.config.get("lab_accounts", {}).get(sel_pf_acc_id_pw, {})
                            is_apex_lock_pw = sel_pf_acc_data_pw.get("exit_profile") == "apex_lock"
                            start_cap_pf_pw = float(sel_pf_acc_data_pw.get("account_size", 50000.0))
                            
                            df_j_all_pw = load_trade_journal()
                            df_j_acc_pw = df_j_all_pw[df_j_all_pw['account_name'] == def_acc_name_t3_pw] if not df_j_all_pw.empty else pd.DataFrame()
                            has_open_pos_pw = False
                            if not df_j_acc_pw.empty and 'OPEN' in df_j_acc_pw['status'].values: has_open_pos_pw = True
                            
                            df_j_closed_pf_pw = df_j_acc_pw[df_j_acc_pw['status'] == 'CLOSED'] if not df_j_acc_pw.empty else pd.DataFrame()
                            deposits_pf_pw = df_j_closed_pf_pw[df_j_closed_pf_pw['setup_type'] == 'DEPOSIT']['pnl_eur'].sum() if not df_j_closed_pf_pw.empty else 0.0
                            withdrawals_pf_pw = abs(df_j_closed_pf_pw[df_j_closed_pf_pw['setup_type'] == 'WITHDRAWAL']['pnl_eur'].sum()) if not df_j_closed_pf_pw.empty else 0.0
                            effective_base_pf_pw = start_cap_pf_pw + deposits_pf_pw - withdrawals_pf_pw
                            realized_pnl_pf_pw = df_j_closed_pf_pw[~df_j_closed_pf_pw['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL'])]['pnl_eur'].sum() if not df_j_closed_pf_pw.empty else 0.0
                            bound_capital_pf_pw = df_j_acc_pw[df_j_acc_pw['status'] == 'OPEN']['invest_eur'].sum() if not df_j_acc_pw.empty else 0.0
                            free_cash_pf_pw = max(0.0, effective_base_pf_pw + realized_pnl_pf_pw - bound_capital_pf_pw)
                            
                            if pw_r.get('Kurs') and pw_r.get('Kurs') != 'N/A' and float(pw_r.get('_raw_cp', 0)) > 0:
                                render_resono_waechter(pw_r, def_acc_name_t3_pw, is_apex_lock_pw, free_cash_pf_pw, start_cap_pf_pw, has_open_pos_pw)
                            sym_u_pw = str(sym).upper().strip()
                            if sym_u_pw == "NQ=F": r_str = "Ziel-Korridor: 60–65 (Deckel: Werte >= 70 meiden)"
                            elif sym_u_pw in ["CL=F", "MCL"]: r_str = "Ziel-Korridor: 65–70"
                            elif sym_u_pw in ["USDJPY=X", "GBPUSD=X"]: r_str = "Ziel-Korridor: 60–70"
                            elif sym_u_pw == "EURUSD=X": r_str = "Ziel-Korridor: 65–75"
                            elif any(ext in sym_u_pw for ext in ["-USD", "-EUR", "-GBP", "BTC", "ETH", "SOL"]) or pw_r.get("Klasse") == "Krypto": r_str = "Ziel-Korridor: 65–80"
                            elif "=F" in sym_u_pw or any(ext in sym_u_pw for ext in ["=X", "DX-Y"]) or pw_r.get("Klasse") in ["Futures", "Rohstoffe", "Forex"]: r_str = "Ziel-Korridor: 60–70"
                            else: r_str = "Zielwert: >= 70 (Relative Stärke)"
                            
                            st.metric(label="🚀 Gesamtwertung", value=f"{pw_r.get('Master-Score', 'N/A')} | {r_str}", delta=pw_r.get("Signal", ""), delta_color="off")
                            gl_pw = get_action_guideline(sym_u_pw, pw_r.get("Sort_Score", 0), pw_r.get("Klasse", ""))
                            if "🛑" in gl_pw or "⚠️" in gl_pw: st.warning(f"**🧭 Handlungsanweisung:** {gl_pw}")
                            else: st.info(f"**🧭 Handlungsanweisung:** {gl_pw}")
                            
                            t_min = 65 if sym_u_pw in ["CL=F", "MCL", "EURUSD=X"] or any(ext in sym_u_pw for ext in ["-USD", "-EUR", "-GBP", "BTC", "ETH", "SOL"]) or pw_r.get("Klasse") == "Krypto" else (60 if "=F" in sym_u_pw or any(ext in sym_u_pw for ext in ["=X", "DX-Y"]) or pw_r.get("Klasse") in ["Futures", "Rohstoffe", "Forex"] else 70)
                            if pw_r.get("Sort_Score", 0) >= t_min:
                                typ_i = "Setup B (Trend-Pullback)" if "Trend" in pw_r['Signal'] else "Setup A (Reversal/Extremum)"
                                dir_i = "Short" if "Short" in pw_r['Signal'] else "Long"
                                st.markdown(f"**Typ:** {typ_i} ({dir_i}) | **Kurs:** {pw_r['Kurs']} | **SL:** {pw_r['Stop Loss']} | **TP:** {pw_r['Take Profit']}")
                            
                            rec_pw = get_asset_strategy_recommendation(sym)
                            with st.container(border=True):
                                st.markdown(f"**🧬 Strategie-DNA & Empfehlung**")
                                st.markdown(f"**{rec_pw['label']}**")
                                st.markdown(f"🎯 **Konto:** {rec_pw['konto_typ']} | ⏱️ **TF:** {rec_pw['timeframe']}\n**Profil:** `{rec_pw['profil']}`")
                            
                            st.markdown("""<style>[data-testid="stProgress"] { margin-top: -10px !important; margin-bottom: 25px !important; } [data-testid="stProgress"] > div > div > div, [data-testid="stProgress"] > div > div { height: 28px !important; border-radius: 10px !important; }</style>""", unsafe_allow_html=True)
                            c_pw1, c_pw2 = st.columns(2)
                            with c_pw1:
                                is_sb = "Trend" in str(pw_r.get("Signal", ""))
                                ms, mc = (35, 20) if is_sb else (45, 30)
                                st.markdown(f"**🏛 Indikatoren: {pts_saeulen} / {ms} Pkt.**")
                                st.progress(min(pts_saeulen / float(ms), 1.0))
                                st.info(f"Details: {pw_r.get('Säulen-Details', 'N/A')}")
                                st.markdown(f"**⚖️ CRV-Bonus: {pts_crv} / {mc} Pkt.**")
                                st.progress(min(pts_crv / float(mc), 1.0))
                                if is_sb:
                                    st.markdown(f"**📈 Rel. Stärke: {pts_rs} / 30 Pkt.**")
                                    st.progress(min(pts_rs / 30.0, 1.0))
                                else:
                                    st.markdown(f"**📈 Rel. Stärke: 0 / 0 Pkt.** (⚪ N/A)")
                                    st.progress(0.0)
                                st.markdown(f"**🛡️ Signal & Trend: {pts_signal} / 15 Pkt.**")
                                st.progress(min(pts_signal / 15.0, 1.0))
                            with c_pw2:
                                st.markdown("**🛡️ Prop-Firm Stresstest**")
                                st.info(pw_r['Stresstest'])
                                st.markdown(f"**⚖️ CRV (absolut): {float(pw_r['_crv']):.2f}**\n**📊 RSI:** {pw_r['RSI']}")
#endregion

#region TAB 4 UI
with tab_dict["lab"]:
    tab_lab_ops, tab_lab_strat = st.tabs(["🏦 Live-Desk & Journal", "🧪 Strategie-Labor & Optimizer"])
    
    _acc_toast = st.session_state.pop("account_created_toast", None)
    if _acc_toast:
        st.toast(_acc_toast, icon="✅")
    
    if "lab_accounts" not in st.session_state.config or not st.session_state.config["lab_accounts"]:
        st.session_state.config["lab_accounts"] = {
            "default": {
                "id": "default", "name": "Standard Portfolio", "account_size": 10000.0, "risk_pct": 1.0, 
                "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Fusion (0.10% / 0.05%)", 
                "min_score": 70, "years": 5, "tickers": [], "last_backtest": None,
                "broker_account_id": "", "execution_mode": "CO_PILOT"
            }
        }
        save_config(st.session_state.config)
        
    accounts = st.session_state.config["lab_accounts"]
    acc_opts = {acc["name"]: acc_id for acc_id, acc in accounts.items()}
    
    if "active_lab_account" not in st.session_state or st.session_state.active_lab_account not in accounts:
        st.session_state.active_lab_account = list(accounts.keys())[0]
        
    active_acc = accounts[st.session_state.active_lab_account]
    cur_mode = active_acc.get("execution_mode", "CO_PILOT")
    is_private_swing_acc = (
        active_acc.get("tax_category", "private") == "private"
        and active_acc.get("exit_profile", "") not in ["apex_lock", "ftmo_swing", "eod_futures"]
    )
    if st.session_state.get("role") != "admin":
        if cur_mode == "LIVE_AUTO":
            cur_mode = "CO_PILOT"
        elif cur_mode == "SEMI_AUTO" and not is_private_swing_acc:
            cur_mode = "CO_PILOT"
    if active_acc.get("exit_profile") == "eod_futures" and cur_mode == "LIVE_AUTO":
        cur_mode = "SEMI_AUTO"
        
    if cur_mode == "LIVE_AUTO":
        glow_color, glow_shadow = "#EF4444", "0 0 16px rgba(239, 68, 68, 0.8), 0 0 32px rgba(239, 68, 68, 0.4)"
        status_text = "🔴 LIVE DESK [SCHARF — VOLLAUTOMATIK]"
    elif cur_mode == "SEMI_AUTO":
        glow_color, glow_shadow = "#F59E0B", "0 0 14px rgba(245, 158, 11, 0.75)"
        status_text = "🟡 LIVE DESK [SEMI-AUTO — TELEGRAM-FREIGABE]"
    elif cur_mode == "CO_PILOT":
        glow_color, glow_shadow = "#3B82F6", "0 0 14px rgba(59, 130, 246, 0.7)"
        status_text = "🔵 CO-PILOT [MANUELLE AUSFÜHRUNG]"
    else:
        glow_color, glow_shadow = "#8B5CF6", "0 0 14px rgba(139, 92, 246, 0.7)"
        status_text = "🧪 LABOR [SANDBOX — QUEUE PHYSISCH GESPERRT]"
        
    st.markdown(f"""
    <style>
        .ambiente-leiste {{
            position: fixed;
            top: 0;
            left: 0;
            width: 100vw;
            height: 3px;
            background-color: {glow_color};
            box-shadow: {glow_shadow};
            z-index: 99999;
        }}
    </style>
    <div class="ambiente-leiste"></div>
    """, unsafe_allow_html=True)
    
    # --- KPIs & Journal Data laden (Vorab-Berechnung für das aktive Konto) ---
    df_j = load_trade_journal()
    df_acc = df_j[df_j['account_name'] == active_acc['name']] if not df_j.empty else pd.DataFrame()
    
    df_closed = df_acc[df_acc['status'] == 'CLOSED'] if not df_acc.empty else pd.DataFrame()
    df_open = df_acc[df_acc['status'] == 'OPEN'] if not df_acc.empty else pd.DataFrame()
    
    df_closed_trading = df_closed[~df_closed['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL'])] if not df_closed.empty else pd.DataFrame()
    realized_pnl = df_closed_trading['pnl_eur'].sum() if not df_closed_trading.empty else 0.0
    floating_pnl = 0.0
    open_trades_data = []
    
    _micro_yf_map = {
        "MNQ": "NQ=F", "MES": "ES=F", "MYM": "YM=F", "M2K": "RTY=F",
        "MCL": "CL=F", "MGC": "GC=F", "SIL": "SI=F", "M6E": "6E=F"
    }

    def _map_micro_to_yf(raw_sym):
        s_clean = str(raw_sym).strip()
        s_key = s_clean.upper().split()[0] if s_clean else ""
        return _micro_yf_map.get(s_key, s_clean)
    
    if not df_open.empty:
        open_symbols = df_open['symbol'].unique().tolist()
        yf_open_symbols = list(dict.fromkeys(_map_micro_to_yf(s) for s in open_symbols))
        try:
            df_prices = fetch_market_data(yf_open_symbols, "5d", "1d")
            for idx, row in df_open.iterrows():
                sym = row['symbol']
                yf_sym = _map_micro_to_yf(sym)
                ep = float(row['entry_price'])
                fx = float(row.get('fx_rate', 1.0))
                qty = float(row['position_size'])
                dir_m = 1 if row['direction'] == 'Long' else -1
                
                cur_p = ep
                if isinstance(df_prices.columns, pd.MultiIndex):
                    if yf_sym in df_prices.columns.get_level_values(0):
                        cur_p = float(df_prices[yf_sym]["Close"].dropna().iloc[-1])
                    elif yf_sym in df_prices.columns.get_level_values(1):
                        cur_p = float(df_prices.xs(yf_sym, level=1, axis=1)["Close"].dropna().iloc[-1])
                elif "Close" in df_prices and not df_prices["Close"].dropna().empty:
                    cur_p = float(df_prices["Close"].dropna().iloc[-1])
                    
                point_val = float(row.get('point_value', 1.0)) if pd.notna(row.get('point_value')) else 1.0
                sym_u = str(sym).upper().strip()
                if any(sym_u.startswith(pair) for pair in ["USDJPY", "USDCAD", "USDCHF"]):
                    tr_raw_pnl = ((cur_p - ep) / cur_p) * qty * point_val * dir_m if cur_p > 0 else 0.0
                elif sym_u.startswith("EURJPY"):
                    tr_raw_pnl = (((cur_p - ep) / cur_p) / fx) * qty * point_val * dir_m if (cur_p > 0 and fx > 0) else 0.0
                else:
                    tr_raw_pnl = (cur_p - ep) * qty * point_val * dir_m
                tr_pnl = tr_raw_pnl * fx
                est_fees = float(row.get('est_fees_eur', 0.0) if pd.notna(row.get('est_fees_eur')) else 0.0)
                net_tr_pnl = tr_pnl - est_fees
                net_tr_raw_pnl = tr_raw_pnl - (est_fees / fx if fx > 0 else 0.0)
                floating_pnl += net_tr_pnl
                
                sec = "Standard"
                for tag, t_data in st.session_state.config.get("scan_universes", {}).items():
                    if any(x["symbol"] == sym for x in t_data.get("tickers", [])):
                        sec = tag; break
                date_str = str(row['entry_date'])
                try: 
                    entry_dt = datetime.datetime.strptime(date_str, "%d/%m/%Y %H:%M")
                except ValueError:
                    try: entry_dt = datetime.datetime.strptime(date_str, "%Y-%m-%d %H:%M")
                    except ValueError: entry_dt = datetime.datetime.now()
                    
                delta_t = datetime.datetime.now() - entry_dt
                t_sec = int(delta_t.total_seconds())
                d_days = max(0, t_sec // 86400)
                d_hours = max(0, (t_sec % 86400) // 3600)
                
                if d_days == 0:
                    days_str = f"{d_hours} Std."
                elif d_days == 1:
                    days_str = f"1 Tag, {d_hours} Std."
                else:
                    days_str = f"{d_days} Tage, {d_hours} Std."
                    
                c_type = str(row.get('contract_type', ''))
                if c_type == 'nan': c_type = ''
                
                inv_eur = float(row.get('invest_eur', 0.0))
                if inv_eur <= 0: inv_eur = ep * qty * (float(row.get('point_value', 1.0)) if pd.notna(row.get('point_value')) else 1.0) * fx
                net_pnl_pct = (net_tr_pnl / inv_eur) * 100 if inv_eur > 0 else 0.0
                
                open_trades_data.append({
                    "symbol": sym, "sector": sec, "entry": ep, "current": cur_p, 
                    "pnl_eur": net_tr_pnl, "pnl_raw": net_tr_raw_pnl, "pnl_pct": net_pnl_pct,
                    "days": days_str, "fx": fx, "curr": row['currency'],
                    "qty": qty, "contract_type": c_type, "base_currency": str(row.get('base_currency', 'EUR'))
                })
        except Exception:
                    pass

    total_pnl = realized_pnl + floating_pnl
    start_cap = float(active_acc.get("account_size", 10000.0))
    total_deposits = df_acc[df_acc['setup_type'] == 'DEPOSIT']['pnl_eur'].sum() if not df_acc.empty else 0.0
    total_withdrawals = abs(df_acc[df_acc['setup_type'] == 'WITHDRAWAL']['pnl_eur'].sum()) if not df_acc.empty else 0.0
    effective_base_cap = start_cap + total_deposits - total_withdrawals
    current_cap = effective_base_cap + total_pnl
    # ==========================================
    # SUB-TAB 1: LIVE-DESK & JOURNAL
    # ==========================================
    with tab_lab_ops:
        
        st.header("🏦 Operativer Konten- & Portfolio-Desk")
        
        # --- COCKPIT-MODUS-BANNER ---
        cur_mode = active_acc.get("execution_mode", "CO_PILOT")
        is_private_swing_banner = (
            active_acc.get("tax_category", "private") == "private"
            and active_acc.get("exit_profile", "") not in ["apex_lock", "ftmo_swing", "eod_futures"]
        )
        if st.session_state.get("role") != "admin" and (
            cur_mode == "LIVE_AUTO" or (cur_mode == "SEMI_AUTO" and not is_private_swing_banner)
        ):
            cur_mode = "CO_PILOT"
            active_acc["execution_mode"] = "CO_PILOT"
            st.session_state.config["lab_accounts"][st.session_state.active_lab_account]["execution_mode"] = "CO_PILOT"
            save_config(st.session_state.config)
        if active_acc.get("exit_profile") == "eod_futures" and cur_mode == "LIVE_AUTO":
            cur_mode = "SEMI_AUTO"
            active_acc["execution_mode"] = "SEMI_AUTO"
            st.session_state.config["lab_accounts"][st.session_state.active_lab_account]["execution_mode"] = "SEMI_AUTO"
            save_config(st.session_state.config)
            
        if cur_mode == "LIVE_AUTO":
            bg_col, border_col = "rgba(239, 68, 68, 0.15)", "#EF4444"
            mode_text = "🔴 LIVE DESK — SCHARF (VOLLAUTOMATIK)"
            glow_color, glow_shadow = "#EF4444", "0 0 16px rgba(239, 68, 68, 0.8), 0 0 32px rgba(239, 68, 68, 0.4)"
        elif cur_mode == "SEMI_AUTO":
            bg_col, border_col = "rgba(245, 158, 11, 0.15)", "#F59E0B"
            if active_acc.get("tax_category", "private") == "private":
                mode_text = "🟡 SWING SEMI-AUTO — TELEGRAM 2-STUFEN-FREIGABE (FILL-QUITTUNG)"
            else:
                mode_text = "🟡 SEMI-AUTO — TELEGRAM-FREIGABE (1-KLICK)"
            glow_color, glow_shadow = "#F59E0B", "0 0 14px rgba(245, 158, 11, 0.75)"
        elif cur_mode == "CO_PILOT":
            bg_col, border_col = "rgba(59, 130, 246, 0.15)", "#3B82F6"
            mode_text = "🔵 CO-PILOT — MANUELLE AUSFÜHRUNG"
            glow_color, glow_shadow = "#3B82F6", "0 0 14px rgba(59, 130, 246, 0.7)"
        else:
            bg_col, border_col = "rgba(139, 92, 246, 0.15)", "#8B5CF6"
            mode_text = "🧪 LABOR — TESTKONTO (QUEUE PHYSISCH GESPERRT)"
            glow_color, glow_shadow = "#8B5CF6", "0 0 14px rgba(139, 92, 246, 0.7)"

        st.markdown(f'''
        <style>
            .ambiente-leiste {{
                position: fixed;
                top: 0; left: 0; width: 100vw; height: 3px;
                background-color: {glow_color};
                box-shadow: {glow_shadow};
                z-index: 99999;
            }}
        </style>
        <div class="ambiente-leiste"></div>
        ''', unsafe_allow_html=True)
        
        logo_html = ""
        if cur_mode == "LIVE_AUTO":
            logo_path_exec = os.path.join(BASE_DIR, "assets", "executor_logo.png")
            if not os.path.exists(logo_path_exec): logo_path_exec = os.path.join(BASE_DIR, "assets", "aegis_icon2.png")
            if os.path.exists(logo_path_exec):
                try:
                    with open(logo_path_exec, "rb") as f:
                        exec_b64 = base64.b64encode(f.read()).decode()
                    logo_html = f'<img src="data:image/png;base64,{exec_b64}" style="max-height: 180px; width: 100%; object-fit: contain; filter: drop-shadow(0px 0px 20px rgba(239,68,68,0.5));">'
                except: pass
                
        c_banner, c_logo = st.columns([2.5, 1], vertical_alignment="center")
        
        with c_banner:
            st.markdown(f'''
            <div style="background-color: {bg_col}; border: 2px solid {border_col}; border-radius: 8px; padding: 18px 24px; margin-bottom: 20px;">
                <span style="color: {border_col}; font-size: 1.45rem; font-weight: 800; letter-spacing: 0.5px;">{mode_text}</span>
            </div>
            ''', unsafe_allow_html=True)
            
        with c_logo:
            if logo_html:
                st.markdown(f'<div style="display: flex; justify-content: flex-end; align-items: center; padding-right: 15px; margin-bottom: 20px;">{logo_html}</div>', unsafe_allow_html=True)
        
        current_active_idx = list(acc_opts.values()).index(st.session_state.active_lab_account) if st.session_state.active_lab_account in acc_opts.values() else 0
        
        sel_global_acc_name = st.selectbox(
            "🏦 Aktives Konto (Global):", 
            list(acc_opts.keys()), 
            index=current_active_idx
        )
        
        if acc_opts[sel_global_acc_name] != st.session_state.active_lab_account:
            new_id = acc_opts[sel_global_acc_name]
            st.session_state.active_lab_account = new_id
            st.session_state["_last_synced_lab_account"] = new_id
            st.session_state["_pending_sidebar_account"] = sel_global_acc_name
            st.rerun()

        # --- 1. LIVE JOURNAL (OFFENE TRADES) ---
        st.header("📓 Live-Performance & Trade-Journal")
        
        acc_filter_opts = ["Alle Konten"] + list(acc_opts.keys())
        sel_j_acc = st.selectbox("Journal filtern nach Konto:", acc_filter_opts, index=0)
        
        df_journal_filtered = df_j.copy()
        if not df_journal_filtered.empty and sel_j_acc != "Alle Konten":
            df_journal_filtered = df_journal_filtered[df_journal_filtered['account_name'] == sel_j_acc]
            
        df_open_list = df_journal_filtered[df_journal_filtered['status'] == 'OPEN'] if not df_journal_filtered.empty else pd.DataFrame()
        if not df_open_list.empty:
            st.subheader("🟢 Offene Trades verwalten")
            
            if "so_nonce_dict" not in st.session_state:
                st.session_state.so_nonce_dict = {}
                
            for idx, row in df_open_list.iterrows():
                with st.container(border=True):
                    orig_id_str = str(row['id']).strip()
                    has_runner_split = not df_j[df_j['id'].astype(str).str.startswith(f"{orig_id_str}_SO", na=False) & (df_j['status'] == 'CLOSED')].empty
                    
                    col1, col2, col3, col4 = st.columns([2, 1, 1, 2])
                    with col1:
                        entry_d_str = str(row['entry_date'])
                        try: 
                            entry_dt = datetime.datetime.strptime(entry_d_str, "%d/%m/%Y %H:%M")
                            delta_c = datetime.datetime.now() - entry_dt
                            t_sec_c = int(delta_c.total_seconds())
                            c_days = max(0, t_sec_c // 86400)
                            c_hours = max(0, (t_sec_c % 86400) // 3600)
                            if c_days == 0:
                                curr_days_str = f"{c_hours} Std."
                            elif c_days == 1:
                                curr_days_str = f"1 Tag, {c_hours} Std."
                            else:
                                curr_days_str = f"{c_days} Tage, {c_hours} Std."
                        except Exception: 
                            try: 
                                entry_dt = datetime.datetime.strptime(entry_d_str, "%Y-%m-%d %H:%M")
                                delta_c = datetime.datetime.now() - entry_dt
                                t_sec_c = int(delta_c.total_seconds())
                                c_days = max(0, t_sec_c // 86400)
                                c_hours = max(0, (t_sec_c % 86400) // 3600)
                                if c_days == 0:
                                    curr_days_str = f"{c_hours} Std."
                                elif c_days == 1:
                                    curr_days_str = f"1 Tag, {c_hours} Std."
                                else:
                                    curr_days_str = f"{c_days} Tage, {c_hours} Std."
                            except Exception: 
                                curr_days_str = "0 Std."
                                
                        plan_days = int(float(row.get('atr_days', 0) if pd.notna(row.get('atr_days')) else 0))
                        
                        dir_label = "⬆️ LONG" if row['direction'] == 'Long' else "⬇️ SHORT"
                        st.write(f"**{row['symbol']} ({row['name']})** | `{dir_label}`")
                        if has_runner_split:
                            st.info("⚖️ RUNNER AKTIV: Teilverkauf bereits verbucht | Restposition läuft risikofrei auf Net-BE")
                        st.caption(f"📅 **Eröffnet:** {entry_d_str} | ⏳ **Dauer:** {curr_days_str} (Geplant: {plan_days} Tage) | 🏦 **Konto:** {row['account_name']}")
                        
                        fx = float(row.get('fx_rate', 1.0))
                        curr = row['currency']
                        ep = float(row['entry_price'])
                        
                        cur_p = ep
                        found = False
                        if sel_j_acc == active_acc['name'] or sel_j_acc == "Alle Konten":
                            for t in open_trades_data:
                                if t["symbol"] == row['symbol']:
                                    cur_p = t["current"]
                                    found = True
                                    break
                        if not found:
                            try:
                                yf_sym_card = _map_micro_to_yf(row['symbol'])
                                df_p = fetch_market_data([yf_sym_card], "5d", "1d")
                                if not df_p.empty:
                                    if isinstance(df_p.columns, pd.MultiIndex):
                                        if yf_sym_card in df_p.columns.get_level_values(0):
                                            cur_p = float(df_p[yf_sym_card]["Close"].dropna().iloc[-1])
                                        elif yf_sym_card in df_p.columns.get_level_values(1):
                                            cur_p = float(df_p.xs(yf_sym_card, level=1, axis=1)["Close"].dropna().iloc[-1])
                                        elif "Close" in df_p.columns.get_level_values(0):
                                            cur_p = float(df_p["Close"].dropna().iloc[-1].iloc[0])
                                    elif "Close" in df_p.columns:
                                        cur_p = float(df_p["Close"].dropna().iloc[-1])
                            except Exception:
                                cur_p = ep

                        cur_p_eur = cur_p * fx
                        pnl_temp = (cur_p - ep) / ep * 100 if row['direction'] == 'Long' else (ep - cur_p) / ep * 100
                        
                        sym_u = str(row['symbol']).upper().strip()
                        cme_roots = {"MNQ", "MES", "MYM", "M2K", "MCL", "MGC", "SIL", "QG", "MHG", "M6E", "NQ", "ES", "YM", "RTY", "CL", "GC", "SI", "NG", "HG", "6E"}
                        clean_sym_j = sym_u.split()[0].replace("=F", "").strip()
                        is_euro_fx_fut = clean_sym_j in {"6E", "M6E"}
                        is_forex = sym_u.endswith('=X') or ('DX-Y' in sym_u)
                        is_crypto = any(ext in sym_u for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL", "NEAR", "KAS"])
                        is_future = ("=F" in sym_u) or (sym_u.split()[0] in cme_roots)
                        fmt = ".5f" if is_euro_fx_fut else (".4f" if is_forex else (".4f" if (is_crypto and ep < 10.0) else ".2f"))
                        dir_m = 1 if row['direction'] == 'Long' else -1
                        point_val = float(row.get('point_value', 1.0)) if pd.notna(row.get('point_value')) else 1.0
                        qty = float(row['position_size'])
                        if any(sym_u.startswith(pair) for pair in ["USDJPY", "USDCAD", "USDCHF"]):
                            raw_pnl = ((cur_p - ep) / cur_p) * qty * point_val * dir_m if cur_p > 0 else 0.0
                        elif sym_u.startswith("EURJPY"):
                            raw_pnl = (((cur_p - ep) / cur_p) / fx) * qty * point_val * dir_m if (cur_p > 0 and fx > 0) else 0.0
                        else:
                            raw_pnl = (cur_p - ep) * qty * point_val * dir_m
                        net_pnl_eur = (raw_pnl * fx) - float(row.get('est_fees_eur', 0.0) if pd.notna(row.get('est_fees_eur')) else 0.0)
                        
                        icon = "🟢" if net_pnl_eur >= 0.0 else "🔴"
                        
                        inv_eur = float(row.get('invest_eur', 0.0))
                        if inv_eur <= 0:
                            inv_eur = ep * qty * point_val * fx
                        net_pnl_pct = (net_pnl_eur / inv_eur) * 100 if inv_eur > 0 else 0.0

                        open_risk_eur = float(row.get("planned_risk_eur", 0.0))
                        current_r = (net_pnl_eur / open_risk_eur) if open_risk_eur > 0 else 0.0

                        if is_future or is_forex:
                            pct_label = f"RoM: {net_pnl_pct:+.2f}% (Margin)"
                        else:
                            pct_label = f"Netto: {net_pnl_pct:+.2f}%"

                        if curr not in ["€", "EUR"]:
                            net_pnl_raw = net_pnl_eur / fx if fx > 0 else net_pnl_eur
                            pnl_disp = f"PnL: {icon} {net_pnl_raw:+.2f} {curr} (≈ {net_pnl_eur:+.2f} € | {pct_label} | {current_r:+.2f} R)"
                        else:
                            pnl_disp = f"PnL: {icon} {net_pnl_eur:+.2f} € ({pct_label} | {current_r:+.2f} R)"
                        
                        st.markdown(f"**Kurs:** {cur_p:{fmt}} {curr} (≈ {cur_p_eur:.2f} € | Kurs: {pnl_temp:+.2f}%) | {pnl_disp}")
                        st.caption(f"Entry: {ep:{fmt}} {curr} (≈ {ep * fx:.2f} €) | Inv: {row['invest_eur']:.2f} €")
                        
                    with col2:
                        sl_raw = row.get('sl_price', 0.0)
                        sl = float(sl_raw) if (pd.notna(sl_raw) and str(sl_raw).strip() != '') else 0.0
                        tp_raw = row.get('tp_price', 0.0)
                        tp = float(tp_raw) if (pd.notna(tp_raw) and str(tp_raw).strip() != '') else 0.0
                        if tp < 0.0:
                            tp = 0.0
                        c_sl_raw = row.get('current_sl', sl)
                        current_sl = float(c_sl_raw) if (pd.notna(c_sl_raw) and str(c_sl_raw).strip() != '') else sl
                        
                        st.write(f"Initial-SL: {sl:{fmt}} {curr} (≈ {sl * fx:.2f} €)")
                        if current_sl != sl:
                            st.markdown(f"🛡️ **Aktueller SL:** `{current_sl:{fmt}} {curr}`")
                        exit_mode_val_tmp = str(row.get('exit_mode', ''))
                        if not exit_mode_val_tmp or exit_mode_val_tmp == 'nan':
                            acc_prof_tmp = "prop_guard"
                            for a_id, a_data in st.session_state.config.get("lab_accounts", {}).items():
                                if a_data.get("name") == row['account_name']:
                                    acc_prof_tmp = a_data.get("exit_profile", "prop_guard")
                                    break
                            if acc_prof_tmp in ["apex_lock", "eod_futures"]: exit_mode_val_tmp = "TARGET_LOCKED"
                            elif acc_prof_tmp in ["prop_guard", "defensive_swing", "apex_commodity_scale", "commodity_scale"]: exit_mode_val_tmp = "PROP_DEFENSIVE"
                            else: exit_mode_val_tmp = "HOME_RUN_TREND" if "Trend" in str(row.get("setup_type", "")) else "ALPHA_CASHFLOW"
                            
                        if has_runner_split or tp <= 0.0:
                            if has_runner_split:
                                st.write("TP: ⚪ Kein TP (Runner auf Trailing-Stop)")
                                tp = 0.0
                            elif exit_mode_val_tmp == "HOME_RUN_TREND":
                                st.write("TP: ⚪ Kein TP (Home-Run Runner)")
                            else:
                                st.write("TP: ⚪ Kein fester TP (Trailing-Stop Chandelier)")
                        else:
                            st.write(f"TP: {tp:{fmt}} {curr} (≈ {tp * fx:.2f} €)")
                        
                        trade_dir_col2 = resolve_trade_direction(row.get('direction'), row.get('setup_type', ''), ep, sl)
                        is_long_col2 = (trade_dir_col2 == 'Long')
                        sl_condition_col2 = (ep > 0.0) and (sl > 0.0) and ((ep > sl) if is_long_col2 else (ep < sl))

                        if sl_condition_col2:
                            if tp > 0.0:
                                atr_days_raw = row.get('atr_days', 10.0)
                                try:
                                    atr_days_val = float(atr_days_raw) if pd.notna(atr_days_raw) else 10.0
                                except (TypeError, ValueError):
                                    atr_days_val = 10.0
                                atr_proxy = abs(tp - ep) / max(1.0, atr_days_val)
                            else:
                                atr_proxy = abs(ep - sl) * 0.5
                                
                            exit_mode_val = str(row.get('exit_mode', ''))
                            if not exit_mode_val or exit_mode_val == 'nan':
                                acc_prof = "prop_guard"
                                for a_id, a_data in st.session_state.config.get("lab_accounts", {}).items():
                                    if a_data["name"] == row['account_name']:
                                        acc_prof = a_data.get("exit_profile", "prop_guard")
                                        break
                                if acc_prof in ["apex_lock", "eod_futures"]: exit_mode_val = "TARGET_LOCKED"
                                elif acc_prof in ["prop_guard", "defensive_swing", "apex_commodity_scale", "commodity_scale"]: exit_mode_val = "PROP_DEFENSIVE"
                                else: exit_mode_val = "HOME_RUN_TREND" if "Trend" in str(row.get("setup_type", "")) else "ALPHA_CASHFLOW"

                            sym_str = str(row['symbol']).upper()
                            is_crypto_asset = any(sym_str.endswith(ext) for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF"])
                            
                            # Net-BE Berechnung für den Single-Button (Spalte 2)
                            qty_col2 = float(row['position_size'])
                            point_val_col2 = float(row.get('point_value', 1.0)) if pd.notna(row.get('point_value')) else 1.0
                            orig_fees_col2 = float(row.get('est_fees_eur', 0.0) if pd.notna(row.get('est_fees_eur')) else 0.0)
                            denom_col2 = qty_col2 * point_val_col2 * fx
                            fee_offset_col2 = (orig_fees_col2 / denom_col2) if denom_col2 > 0 else 0.0
                            
                            if "=X" in sym_u:
                                fx_pair_col2 = sym_u.replace("=X", "")
                                if fx_pair_col2 in ["USDJPY", "USDCAD", "USDCHF"]:
                                    fee_offset_col2 *= float(cur_p)
                                elif fx_pair_col2 == "EURJPY":
                                    fee_offset_col2 *= (float(cur_p) * fx)

                            raw_net_be_col2 = (ep + fee_offset_col2) if is_long_col2 else (ep - fee_offset_col2)
                            be_decimals_col2 = 5 if (is_euro_fx_fut or (is_forex and "JPY" not in sym_u)) else (3 if is_forex else (4 if is_crypto else 2))
                            net_be_price_col2 = round(raw_net_be_col2, be_decimals_col2)

                            # Trailing-Stop Kalkulation basiert weiterhin auf dem Original-Einstieg/SL!
                            rec_sl, sl_status = calculate_trailing_stop(cur_p, ep, sl, tp, atr_proxy, exit_mode=exit_mode_val, is_crypto=is_crypto_asset, direction=trade_dir_col2, net_be_price=net_be_price_col2)
                            rec_sl = round(float(rec_sl), be_decimals_col2)
                            st.write("")
                            is_improved = (rec_sl > current_sl + 1e-9) if is_long_col2 else (rec_sl < current_sl - 1e-9)
                            if is_improved:
                                st.success(f"🎯 **Empf. Trail-SL: {rec_sl:{fmt}} {curr}**\n\n{sl_status}")
                                if st.button("🎯 SL übernehmen", key=f"btn_apply_sl_{row['id']}_{idx}", use_container_width=True):
                                    full_journal = load_trade_journal()
                                    t_idx = full_journal[full_journal['id'] == row['id']].index[0]
                                    
                                    full_journal.at[t_idx, 'current_sl'] = rec_sl
                                    
                                    t_entry = float(full_journal.at[t_idx, 'entry_price'])
                                    t_sl_init = float(full_journal.at[t_idx, 'sl_price']) if pd.notna(full_journal.at[t_idx, 'sl_price']) else sl
                                    t_is_long = (resolve_trade_direction(full_journal.at[t_idx, 'direction'], full_journal.at[t_idx, 'setup_type'], t_entry, t_sl_init) == 'Long')
                                    dist = (t_entry - rec_sl) if t_is_long else (rec_sl - t_entry)
                                    
                                    t_sym_u = str(full_journal.at[t_idx, 'symbol']).upper()
                                    t_fx_raw = full_journal.at[t_idx, 'fx_rate']
                                    t_fx = float(t_fx_raw) if pd.notna(t_fx_raw) and float(t_fx_raw) > 0 else 1.0
                                    
                                    if t_sym_u.endswith("=X") or "DX-Y" in t_sym_u:
                                        dist = get_effective_forex_risk_pts(t_sym_u, dist, rec_sl, t_fx)
                                        
                                    t_qty = float(full_journal.at[t_idx, 'position_size'])
                                    t_pv_raw = full_journal.at[t_idx, 'point_value']
                                    t_pv = float(t_pv_raw) if pd.notna(t_pv_raw) else 1.0
                                    
                                    new_risk = dist * t_qty * t_pv * t_fx
                                    if new_risk <= 0.0:
                                        new_risk = 0.0
                                        
                                    is_risk_free = False
                                    if t_is_long and rec_sl >= (net_be_price_col2 - 1e-9) and t_entry > 0: is_risk_free = True
                                    if (not t_is_long) and rec_sl <= (net_be_price_col2 + 1e-9) and t_entry > 0: is_risk_free = True
                                    
                                    if is_risk_free:
                                        full_journal.at[t_idx, 'current_risk_eur'] = 0.00
                                    else:
                                        full_journal.at[t_idx, 'current_risk_eur'] = new_risk
                                        
                                    save_trade_journal(full_journal)
                                    st.toast(f"✅ Stop-Loss für {row['symbol']} auf {rec_sl:{fmt}} nachgezogen!", icon="🎯")
                                    st.rerun()
                            else:
                                c_val_col2 = row.get('current_risk_eur')
                                current_risk_col2 = float(c_val_col2) if pd.notna(c_val_col2) else float(row.get('planned_risk_eur', 0.0))
                                
                                qty_col2 = float(row['position_size'])
                                min_lot_col2 = 1.0 if is_future else (0.0001 if is_crypto else 0.01)
                                
                                if is_future:
                                    sim_sold_col2 = int(round(qty_col2 * 0.5))
                                    sim_rest_col2 = int(round(qty_col2)) - sim_sold_col2
                                elif is_forex:
                                    sim_sold_col2 = round(qty_col2 * 0.5, 2)
                                    sim_rest_col2 = round(qty_col2 - sim_sold_col2, 2)
                                else:
                                    sim_sold_col2 = round(qty_col2 * 0.5, 4) if is_crypto else round(qty_col2 * 0.5, 2)
                                    sim_rest_col2 = round(qty_col2 - sim_sold_col2, 4) if is_crypto else round(qty_col2 - sim_sold_col2, 2)
                                    
                                can_split = (sim_sold_col2 >= min_lot_col2) and (sim_rest_col2 >= min_lot_col2)

                                if has_runner_split:
                                    st.markdown("🛡️ **Status:** Net-BE gesichert (Trailing-Schutz aktiv ab +1.5 R)")
                                elif exit_mode_val == "TARGET_LOCKED":
                                    st.markdown(f"🎯 **Plan:** Vollexit bei TP ({tp:{fmt}} {curr}) | Stop auf Net-BE ab +1.0 R")
                                elif exit_mode_val in ["PROP_DEFENSIVE", "DEFENSIVE_EMERGENCY"]:
                                    if can_split:
                                        if current_r >= 1.0:
                                            st.markdown("⚡ **Signal:** +1.0 R erreicht → 50 % Scale-Out fällig!")
                                        else:
                                            st.markdown("🎯 **Plan:** 50 % Scale-Out ab +1.0 R (danach Net-BE)")
                                    else:
                                        if current_risk_col2 <= 0.0:
                                            st.markdown("🛡️ **Status:** Net-BE gesichert (Trailing-Schutz aktiv ab +1.5 R)")
                                        elif current_r >= 1.0:
                                            st.markdown("⚡ **Signal:** +1.0 R erreicht → Stop auf Net-BE nachziehen (Einzellot)!")
                                        else:
                                            st.markdown("🎯 **Plan:** Stop auf Net-BE ab +1.0 R (Einzellot / kein Split)")
                                else:
                                    if (current_sl == sl or current_sl <= 0.0) and current_risk_col2 > 0:
                                        st.markdown("🛡️ **Status:** Initial-Schutz (Kapitalerhalt)")
                                    elif current_risk_col2 <= 0.0:
                                        st.markdown("🛡️ **Status:** Net-BE gesichert (Freier Trendlauf, Trailing aktiv ab +1.5 R)")
                                    else:
                                        st.markdown("🎯 **Status:** Freier Trendlauf (Trailing aktiv ab +1.5 R)")
                                
                    with col3:
                        p_val = row.get('planned_risk_eur')
                        p_risk = float(p_val) if pd.notna(p_val) else 0.0
                        c_val = row.get('current_risk_eur')
                        c_risk = float(c_val) if pd.notna(c_val) else p_risk

                        if has_runner_split:
                            st.write(f"Initial-Risk (Runner): {p_risk:.2f} €")
                            st.markdown(f"**1 R (Runner-Basis) = {p_risk:.2f} €**")
                        else:
                            st.write(f"Initial-Risk: {p_risk:.2f} €")
                            st.markdown(f"**1 R = {p_risk:.2f} €**")
                        
                        if c_risk < p_risk:
                            if c_risk <= 0.0:
                                st.markdown("🛡️ **Aktuelles Risk: 0.00 € (Risk-Free)**")
                            else:
                                st.markdown(f"🛡️ **Aktuelles Risk: {c_risk:.2f} €**")
                        st.write(f"Score: {row['master_score']}")
                        
                    with col4:
                        reason_opts = ["🎯 Take Profit erreicht", "🛑 Stop Loss gegriffen", "🛑 Trailing-Stop gegriffen", "⏳ Time-Stop ausgelöst", "✋ Manueller Exit"]
                        if tp <= 0.0:
                            reason_opts = ["🛑 Trailing-Stop gegriffen", "🛑 Stop Loss gegriffen", "⏳ Time-Stop ausgelöst", "✋ Manueller Exit"]
                        is_long_col4 = is_long_col2
                        def_idx = len(reason_opts) - 1 # Manueller Exit
                        
                        if tp > 0.0:
                            if (cur_p >= tp if is_long_col4 else cur_p <= tp): def_idx = 0
                            elif (current_sl > sl if is_long_col4 else current_sl < sl) and (cur_p <= current_sl if is_long_col4 else cur_p >= current_sl): def_idx = 2
                            elif sl > 0.0 and (cur_p <= current_sl if is_long_col4 else cur_p >= current_sl): def_idx = 1
                        else:
                            if (current_sl > sl if is_long_col4 else current_sl < sl) and (cur_p <= current_sl if is_long_col4 else cur_p >= current_sl): def_idx = 0
                            elif sl > 0.0 and (cur_p <= current_sl if is_long_col4 else cur_p >= current_sl): def_idx = 1
                            
                        close_reason = st.selectbox("Grund:", reason_opts, index=def_idx, key=f"rsn_{row['id']}")
                        
                        def_price = ep
                        if "Take Profit" in close_reason: def_price = tp
                        elif "Stop Loss" in close_reason or "Trailing" in close_reason: def_price = current_sl
                        elif "Manueller Exit" in close_reason or "Time-Stop" in close_reason: def_price = cur_p if cur_p > 0.0 else ep
                        
                        c_ex1, c_ex2 = st.columns([2, 1])
                        with c_ex1:
                            step_val = 0.00005 if is_euro_fx_fut else (0.0001 if is_forex else 0.01)
                            fmt_str = "%.5f" if is_euro_fx_fut else ("%.4f" if is_forex else "%.2f")
                            exit_p_input = st.number_input("Aktueller / Exit-Kurs:", value=float(def_price), step=step_val, format=fmt_str, key=f"ex_{row['id']}_{idx}")
                                
                        with c_ex2:
                            curr_opts = [curr, "€"] if curr not in ["€", "EUR"] else ["€"]
                            exit_curr = st.selectbox("In:", curr_opts, key=f"ex_c_{row['id']}_{idx}")
                            
                        c_btn1, c_btn2, c_btn3 = st.columns(3)
                        
                        with c_btn1:
                            if st.button("Schließen", key=f"btn_{row['id']}_{idx}", use_container_width=True):
                                full_journal = load_trade_journal()
                                target_idx = full_journal[full_journal['id'] == row['id']].index[0]
                                
                                final_exit_price = exit_p_input
                                if exit_curr == "€" and curr not in ["€", "EUR"]:
                                    final_exit_price = exit_p_input / fx
                                    
                                full_journal['exit_date'] = full_journal['exit_date'].astype(object)
                                full_journal['exit_reason'] = full_journal['exit_reason'].astype(object)
                                
                                full_journal.at[target_idx, 'exit_price'] = final_exit_price
                                full_journal.at[target_idx, 'exit_date'] = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
                                full_journal.at[target_idx, 'exit_reason'] = close_reason
                                full_journal.at[target_idx, 'status'] = 'CLOSED'
                                
                                qty = float(row['position_size'])
                                point_val = float(row.get('point_value', 1.0)) if pd.notna(row.get('point_value')) else 1.0
                                dir_m = 1 if row['direction'] == 'Long' else -1
                                
                                sym_u = str(row['symbol']).upper().strip()
                                if any(sym_u.startswith(pair) for pair in ["USDJPY", "USDCAD", "USDCHF"]):
                                    raw_pnl = ((final_exit_price - ep) / final_exit_price) * qty * point_val * dir_m if final_exit_price > 0 else 0.0
                                elif sym_u.startswith("EURJPY"):
                                    raw_pnl = (((final_exit_price - ep) / final_exit_price) / fx) * qty * point_val * dir_m if (final_exit_price > 0 and fx > 0) else 0.0
                                else:
                                    raw_pnl = (final_exit_price - ep) * qty * point_val * dir_m
                                    
                                pnl = raw_pnl * fx
                                est_fees = float(row.get('est_fees_eur', 0.0) if pd.notna(row.get('est_fees_eur')) else 0.0)
                                pnl -= est_fees
                                pnl_pct = ((final_exit_price / ep) - 1) * 100 * dir_m
                                risk_eur = float(row['planned_risk_eur'])
                                r_mult = (pnl / risk_eur) if risk_eur > 0 else 0.0
                                
                                full_journal.at[target_idx, 'pnl_eur'] = pnl
                                full_journal.at[target_idx, 'pnl_pct'] = pnl_pct
                                full_journal.at[target_idx, 'r_multiple'] = r_mult
                                
                                save_trade_journal(full_journal)
                                st.success("Trade geschlossen!")
                                st.rerun()

                        with c_btn2:
                            qty = float(row['position_size'])
                            
                            # 1. Modus des Zielkontos ermitteln
                            account_exec_mode = "CO_PILOT"
                            is_prop_scaleout_acc = False
                            _prop_scaleout_kws = ("ftmo", "apex", "eod_futures", "mffu", "tradeify")
                            for _, a_data in st.session_state.config.get("lab_accounts", {}).items():
                                if a_data.get("name") == row['account_name']:
                                    account_exec_mode = a_data.get("execution_mode", "CO_PILOT")
                                    _so_tax = str(a_data.get("tax_category", "")).strip().lower()
                                    _so_prof = str(a_data.get("exit_profile", "")).strip().lower()
                                    _so_probe = f"{a_data.get('name', '')} {a_data.get('broker_profile', '')}".lower()
                                    is_prop_scaleout_acc = (
                                        _so_tax == "prop_firm"
                                        or _so_prof in ["apex_lock", "eod_futures", "ftmo_swing"]
                                        or any(kw in _so_probe for kw in _prop_scaleout_kws)
                                    )
                                    break
                            use_daemon_scaleout = (account_exec_mode in ["LIVE_AUTO", "SEMI_AUTO"]) and is_prop_scaleout_acc
                            
                            def is_order_in_flight(orig_id: str) -> bool:
                                pending_d = os.getenv("INVARIX_PENDING_DIR") or os.path.join(BASE_DIR, "signals", "01_pending")
                                proc_d = os.getenv("INVARIX_PROCESSING_DIR") or os.path.join(BASE_DIR, "signals", "02_processing")
                                for d in [pending_d, proc_d]:
                                    if os.path.exists(d):
                                        for f in os.listdir(d):
                                            if f.endswith(".json"):
                                                if f.startswith(f"{orig_id}_") or f"_{orig_id}_" in f or f"_{orig_id}." in f:
                                                    return True
                                return False

                            in_flight = is_order_in_flight(str(row['id']))

                            # Poka-Yoke Mengen-Sperre Vorabberechnung
                            raw_em_so = str(row.get('exit_mode', '')).strip()
                            if not raw_em_so or raw_em_so.lower() == 'nan':
                                acc_prof_so = "prop_guard"
                                for _, a_d_so in st.session_state.config.get("lab_accounts", {}).items():
                                    if a_d_so.get("name") == row['account_name']:
                                        acc_prof_so = a_d_so.get("exit_profile", "prop_guard")
                                        break
                                if acc_prof_so in ["apex_lock", "eod_futures"]: raw_em_so = "TARGET_LOCKED"
                                elif acc_prof_so in ["prop_guard", "defensive_swing", "apex_commodity_scale", "commodity_scale"]: raw_em_so = "PROP_DEFENSIVE"
                                else: raw_em_so = "HOME_RUN_TREND" if "Trend" in str(row.get("setup_type", "")) else "ALPHA_CASHFLOW"

                            def_split_idx = 0 if (raw_em_so in ["PROP_DEFENSIVE", "TARGET_LOCKED", "DEFENSIVE_EMERGENCY"] or is_crypto) else 1
                            split_opts = {"50% (Prop / Defensiv)": 0.50, "30% (Alpha Cashflow)": 0.30}
                            def_quote = list(split_opts.values())[def_split_idx]

                            min_lot = 1.0 if is_future else (0.0001 if is_crypto else 0.01)
                            
                            sim_sold = round(qty * def_quote, 4 if is_crypto else (2 if is_forex else 0))
                            if is_future: sim_sold = int(sim_sold)
                            sim_rest = round(qty - sim_sold, 4 if is_crypto else (2 if is_forex else 0))
                            if is_future: sim_rest = int(sim_rest)

                            poka_yoke_locked = (sim_sold < min_lot or sim_rest < min_lot)

                            can_split = not poka_yoke_locked

                            popover_help = None
                            
                            # Defensive Null-Abfestigung (Fallback für leere oder alte Journaleinträge)
                            if pd.isna(raw_em_so) or raw_em_so is None or str(raw_em_so).strip().lower() == 'nan':
                                raw_em_so = ""
                            else:
                                raw_em_so = str(raw_em_so).strip()
                                
                            # 3-stufige Prioritäten-Hierarchie für den Button c_btn2
                            if has_runner_split:
                                # PRIORITÄT 0 (Bereits geteilter Runner)
                                so_disabled = True
                                popover_lbl = "⚪ Runner aktiv (Bereits geteilt)"
                                popover_help = "Für diese Position wurde der Teilverkauf bereits verbucht. Die Restposition läuft risikofrei auf Net-BE / Trailing-Stop und kann regulär über 'Schließen' beendet werden."
                            elif raw_em_so.upper() == "TARGET_LOCKED":
                                # PRIORITÄT 1a (Target-Lock Veto)
                                so_disabled = True
                                popover_lbl = "⚪ Target-Lock (Kein Split)"
                                popover_help = "Dieses Setup zielt auf das feste Kursziel (Take Profit). Ein Teilverkauf ist im Regelwerk nicht vorgesehen. Die Stop-Absicherung auf Net-BE erfolgt über Spalte 2."
                            elif raw_em_so.upper() == "HOME_RUN_TREND":
                                # PRIORITÄT 1b (Home-Run Veto)
                                so_disabled = True
                                popover_lbl = "⚪ Home-Run (Kein Split)"
                                popover_help = "Dieses Setup läuft als ungeteilter Home-Run Runner. Ein Teilverkauf ist im Regelwerk nicht vorgesehen. Die risikofreie Absicherung erfolgt rein über den Stop-Loss."
                            elif not can_split:
                                # PRIORITÄT 2 (Mengenschutz für unteilbare Einzellots)
                                so_disabled = True
                                popover_lbl = "⚪ Einzellot (kein Split)"
                                popover_help = "Position kann nicht weiter aufgeteilt werden (Mindestmenge unterschritten). Die Stop-Absicherung auf Net-BE erfolgt ab +1.0 R über den Button '🎯 SL übernehmen' in Spalte 2."
                            else:
                                # PRIORITÄT 3 (Standard-Freigabe für teilbare Positionen inkl. Order-Blocker)
                                so_disabled = in_flight
                                if in_flight:
                                    popover_lbl = "⏳ Order in Ausführung..."
                                elif use_daemon_scaleout:
                                    popover_lbl = "⚖️ Scale-Out"
                                else:
                                    popover_lbl = "⚖️ Co-Pilot Scale-Out"

                            so_nonce = st.session_state.so_nonce_dict.get(orig_id_str, 0)

                            with st.popover(popover_lbl, disabled=so_disabled, help=popover_help, use_container_width=True, key=f"pop_so_{orig_id_str}_{so_nonce}"):
                                if use_daemon_scaleout:
                                    st.markdown("**⚖️ Teilverkauf & Runner auf Net-BE**")
                                else:
                                    st.markdown("**⚖️ Co-Pilot Scale-Out & Net-BE**")
                                    
                                sel_split_lbl = st.selectbox(
                                    "Split-Quote:",
                                    list(split_opts.keys()),
                                    index=def_split_idx,
                                    key=f"so_q_{row['id']}_{idx}"
                                )
                                
                                split_quote_dyn = split_opts[sel_split_lbl]
                                if is_future:
                                    sold_qty_dyn = int(round(qty * split_quote_dyn))
                                    rest_qty_dyn = int(round(qty)) - sold_qty_dyn
                                elif is_forex:
                                    sold_qty_dyn = round(qty * split_quote_dyn, 2)
                                    rest_qty_dyn = round(qty - sold_qty_dyn, 2)
                                else:
                                    sold_qty_dyn = round(qty * split_quote_dyn, 4) if is_crypto else round(qty * split_quote_dyn, 2)
                                    rest_qty_dyn = round(qty - sold_qty_dyn, 4) if is_crypto else round(qty - sold_qty_dyn, 2)
                                    
                                # Dynamische Net-BE Berechnung für das UI
                                point_val_dyn = float(row.get('point_value', 1.0)) if pd.notna(row.get('point_value')) else 1.0
                                orig_fees_dyn = float(row.get('est_fees_eur', 0.0) if pd.notna(row.get('est_fees_eur')) else 0.0)
                                keep_fees_dyn = max(0.0, orig_fees_dyn * (1.0 - (sold_qty_dyn / qty))) if qty > 0 else 0.0
                                
                                is_long_dyn = (str(row['direction']).strip().upper() == 'LONG')
                                denom_dyn = rest_qty_dyn * point_val_dyn * fx
                                fee_offset_dyn = (keep_fees_dyn / denom_dyn) if denom_dyn > 0 else 0.0
                                
                                so_live_default = float(cur_p) if float(cur_p) > 0.0 else float(ep)
                                
                                if "=X" in sym_u:
                                    fx_pair_dyn = sym_u.replace("=X", "")
                                    if fx_pair_dyn in ["USDJPY", "USDCAD", "USDCHF"]:
                                        fee_offset_dyn *= float(so_live_default)
                                    elif fx_pair_dyn == "EURJPY":
                                        fee_offset_dyn *= (float(so_live_default) * fx)

                                raw_net_be_dyn = (ep + fee_offset_dyn) if is_long_dyn else (ep - fee_offset_dyn)
                                be_decimals_dyn = 5 if (is_euro_fx_fut or (is_forex and "JPY" not in sym_u)) else (3 if is_forex else (4 if is_crypto else 2))
                                net_be_price_dyn = round(raw_net_be_dyn, be_decimals_dyn)

                                if is_long_dyn:
                                    new_runner_sl_dyn = max(current_sl, net_be_price_dyn) if current_sl > 0 else net_be_price_dyn
                                else:
                                    new_runner_sl_dyn = min(current_sl, net_be_price_dyn) if current_sl > 0 else net_be_price_dyn

                                if is_future: asset_unit = "Kontrakte"
                                elif is_forex: asset_unit = "Lots"
                                elif is_crypto: asset_unit = "Coins"
                                else: asset_unit = "Stück (Aktien)"

                                if not use_daemon_scaleout:
                                    qty_fmt_sold = f"{sold_qty_dyn:g}" if is_future else (f"{sold_qty_dyn:.4f}" if is_crypto else f"{sold_qty_dyn:.2f}")
                                    qty_fmt_rest = f"{rest_qty_dyn:g}" if is_future else (f"{rest_qty_dyn:.4f}" if is_crypto else f"{rest_qty_dyn:.2f}")
                                    
                                    st.info(
                                        "**Handlungsanweisung für deinen Broker (Reihenfolge beachten!):**\n"
                                        f"1. Im Broker schließen: **{qty_fmt_sold}** {asset_unit} (Gewinn sichern)\n"
                                        f"2. Stop-Order im Broker auf **{qty_fmt_rest}** {asset_unit} anpassen & nachziehen auf: **{new_runner_sl_dyn:{fmt}}** {curr} (Net-Break-Even)"
                                    )
                                
                                so_exit_price = st.number_input(
                                    f"Exit-Kurs Tranche 1 ({curr}):",
                                    value=so_live_default,
                                    step=step_val,
                                    format=fmt_str,
                                    key=f"so_p_{row['id']}_{idx}"
                                )
                                
                                btn_label = "⚡ Twin-Split ausführen" if use_daemon_scaleout else "✅ Im Broker ausgeführt & Journal teilen"
                                
                                if st.button(btn_label, key=f"btn_so_exec_{row['id']}_{idx}", type="primary", use_container_width=True):
                                    st.session_state.so_nonce_dict[orig_id_str] = so_nonce + 1
                                    split_quote = split_opts[sel_split_lbl]
                                    original_id = str(row['id']).strip()
                                    
                                    if is_future:
                                        sold_qty = int(round(qty * split_quote))
                                        rest_qty = int(round(qty)) - sold_qty
                                    elif is_forex:
                                        sold_qty = round(qty * split_quote, 2)
                                        rest_qty = round(qty - sold_qty, 2)
                                    else:
                                        sold_qty = round(qty * split_quote, 4) if is_crypto else round(qty * split_quote, 2)
                                        rest_qty = round(qty - sold_qty, 4) if is_crypto else round(qty - sold_qty, 2)
                                        
                                    if sold_qty < min_lot or rest_qty < min_lot:
                                        st.error(f"Berechnete Teilmengen (Verkauf: {sold_qty}, Rest: {rest_qty}) unterschreiten das Minimum ({min_lot}).")
                                        st.stop()

                                    # Net-BE Berechnung für Runner (Tranche 2)
                                    point_val = float(row.get('point_value', 1.0)) if pd.notna(row.get('point_value')) else 1.0
                                    orig_fees = float(row.get('est_fees_eur', 0.0) if pd.notna(row.get('est_fees_eur')) else 0.0)
                                    keep_fees = max(0.0, orig_fees * (1.0 - (sold_qty / qty))) if qty > 0 else 0.0
                                    
                                    is_long_so = (str(row['direction']).strip().upper() == 'LONG')
                                    denom_so = rest_qty * point_val * fx
                                    fee_offset_so = (keep_fees / denom_so) if denom_so > 0 else 0.0
                                    
                                    if "=X" in sym_u:
                                        fx_pair_so = sym_u.replace("=X", "")
                                        if fx_pair_so in ["USDJPY", "USDCAD", "USDCHF"]:
                                            fee_offset_so *= float(so_exit_price)
                                        elif fx_pair_so == "EURJPY":
                                            fee_offset_so *= (float(so_exit_price) * fx)

                                    raw_net_be = (ep + fee_offset_so) if is_long_so else (ep - fee_offset_so)
                                    be_decimals = 5 if (is_euro_fx_fut or (is_forex and "JPY" not in sym_u)) else (3 if is_forex else (4 if is_crypto else 2))
                                    net_be_price = round(raw_net_be, be_decimals)

                                    if is_long_so:
                                        new_runner_sl = max(current_sl, net_be_price) if current_sl > 0 else net_be_price
                                    else:
                                        new_runner_sl = min(current_sl, net_be_price) if current_sl > 0 else net_be_price

                                    # 1. Alert-State aktualisieren
                                    state_file_so = get_user_file("alert_state.json")
                                    with file_lock(state_file_so):
                                        a_state_so = {}
                                        if os.path.exists(state_file_so):
                                            try:
                                                with open(state_file_so, "r", encoding="utf-8") as f_st:
                                                    a_state_so = json.load(f_st)
                                            except Exception:
                                                pass
                                        a_state_so[f"{original_id}_be"] = True
                                        a_state_so[f"{original_id}_trail"] = True
                                        st_dir = os.path.dirname(os.path.abspath(state_file_so))
                                        fd_s, tmp_s = tempfile.mkstemp(prefix=".tmp_state_", dir=st_dir, suffix=".json")
                                        try:
                                            with os.fdopen(fd_s, "w", encoding="utf-8") as f_st_out:
                                                json.dump(a_state_so, f_st_out, indent=4)
                                                f_st_out.flush()
                                                os.fsync(f_st_out.fileno())
                                            os.replace(tmp_s, state_file_so)
                                        except Exception:
                                            if os.path.exists(tmp_s):
                                                try: os.remove(tmp_s)
                                                except OSError: pass
                                                
                                    if use_daemon_scaleout:
                                        # 2. Spooler-Queue: Atomares Compound-Signal
                                        pending_dir_so = os.getenv("INVARIX_PENDING_DIR") or os.path.join(BASE_DIR, "signals", "01_pending")
                                        os.makedirs(pending_dir_so, exist_ok=True)

                                        broker_acc_so = "AUTO_ROUTED"
                                        acc_type_so = "ftmo" if is_forex else "apex"
                                        _eod_kws_so = ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")
                                        for a_k, a_v in st.session_state.config.get("lab_accounts", {}).items():
                                            if a_v.get("name") == row['account_name']:
                                                broker_acc_so = a_v.get("broker_account_id") or a_v.get("broker_account") or "AUTO_ROUTED"
                                                raw_at = str(a_v.get("account_type", "")).lower()
                                                raw_bp = str(a_v.get("broker_profile", "")).lower()
                                                raw_nm = str(a_v.get("name", "")).lower()
                                                raw_ep = str(a_v.get("exit_profile", "")).strip().lower()
                                                if raw_ep == "eod_futures" or any(kw in f"{raw_at} {raw_nm} {raw_bp}" for kw in _eod_kws_so):
                                                    acc_type_so = "eod_futures"
                                                elif "ftmo" in raw_at or "ftmo" in raw_bp or is_forex: acc_type_so = "ftmo"
                                                elif "apex" in raw_at or "apex" in raw_bp or is_future: acc_type_so = "apex"
                                                break

                                        ts_ms = int(time.time() * 1000)
                                        ts_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                                        uname_so = st.session_state.get("username", "admin")

                                        payload_scaleout = {
                                            "action": "SCALE_OUT_AND_PROTECT",
                                            "trade_id": original_id,
                                            "symbol": str(row['symbol']).strip(),
                                            "instrument": str(row['symbol']).strip(),
                                            "close_qty": sold_qty,
                                            "runner_qty": rest_qty,
                                            "exit_price": float(so_exit_price),
                                            "new_sl": float(new_runner_sl),
                                            "account_id": broker_acc_so,
                                            "account_name": str(row['account_name']).strip(),
                                            "account_type": acc_type_so,
                                            "username": uname_so,
                                            "timestamp": ts_iso
                                        }

                                        f_sig_path = os.path.join(pending_dir_so, f"sig_{ts_ms}_scaleout_{original_id}.json")
                                        fd_p, tmp_p = tempfile.mkstemp(prefix=".tmp_sig_", dir=pending_dir_so, suffix=".json")
                                        try:
                                            with os.fdopen(fd_p, "w", encoding="utf-8") as f_p:
                                                json.dump(payload_scaleout, f_p, indent=4)
                                                f_p.flush()
                                                os.fsync(f_p.fileno())
                                            os.replace(tmp_p, f_sig_path)
                                        except Exception:
                                            if os.path.exists(tmp_p):
                                                try: os.remove(tmp_p)
                                                except OSError: pass

                                        st.toast("⚖️ Scale-Out Signal an Executor übermittelt. Ausführung läuft...", icon="✅")
                                        st.rerun()
                                    else:
                                        # 2. Lokale UI-Aufteilung für CO_PILOT
                                        full_journal = load_trade_journal()
                                        
                                        # Max SO-Nummer finden
                                        import re
                                        max_so = 0
                                        for _, j_row in full_journal.iterrows():
                                            j_id = str(j_row.get("id", ""))
                                            if j_id.startswith(f"{original_id}_SO"):
                                                match = re.search(r'_SO(\d+)$', j_id)
                                                if match:
                                                    max_so = max(max_so, int(match.group(1)))
                                        next_so = max_so + 1
                                        
                                        target_idx = full_journal[full_journal['id'] == original_id].index[0]
                                        t_row = full_journal.loc[target_idx].copy()
                                        
                                        ratio_sold = sold_qty / qty
                                        orig_inv = float(t_row.get('invest_eur', 0.0) if pd.notna(t_row.get('invest_eur')) else 0.0)
                                        orig_risk = float(t_row.get('planned_risk_eur', 0.0) if pd.notna(t_row.get('planned_risk_eur')) else 0.0)
                                        
                                        sold_inv = round(orig_inv * ratio_sold, 2)
                                        sold_risk = round(orig_risk * ratio_sold, 2)
                                        sold_fees = round(orig_fees * ratio_sold, 2)
                                        
                                        keep_inv = round(max(0.0, orig_inv - sold_inv), 2)
                                        keep_risk = round(max(0.0, orig_risk - sold_risk), 2)
                                        keep_fees_final = round(max(0.0, orig_fees - sold_fees), 2)
                                        
                                        # PnL Berechnung Tranche 1
                                        if any(sym_u.startswith(pair) for pair in ["USDJPY", "USDCAD", "USDCHF"]):
                                            raw_pnl_so = ((so_exit_price - ep) / so_exit_price) * sold_qty * point_val * dir_m if so_exit_price > 0 else 0.0
                                        elif sym_u.startswith("EURJPY"):
                                            raw_pnl_so = (((so_exit_price - ep) / so_exit_price) / fx) * sold_qty * point_val * dir_m if (so_exit_price > 0 and fx > 0) else 0.0
                                        else:
                                            raw_pnl_so = (so_exit_price - ep) * sold_qty * point_val * dir_m
                                            
                                        pnl_so_eur = round((raw_pnl_so * fx) - sold_fees, 2)
                                        pnl_so_pct = round(((so_exit_price / ep) - 1.0) * 100.0 * dir_m, 2) if ep > 0 else 0.0
                                        r_mult_so = round(pnl_so_eur / sold_risk, 2) if sold_risk > 0 else 0.0
                                        
                                        # Tranche 1 (CLOSED)
                                        tranche_1 = t_row.copy()
                                        tranche_1['id'] = f"{original_id}_SO{next_so}"
                                        tranche_1['status'] = 'CLOSED'
                                        tranche_1['position_size'] = sold_qty
                                        tranche_1['invest_eur'] = sold_inv
                                        tranche_1['planned_risk_eur'] = sold_risk
                                        tranche_1['current_risk_eur'] = 0.0
                                        tranche_1['est_fees_eur'] = sold_fees
                                        tranche_1['exit_price'] = float(so_exit_price)
                                        tranche_1['exit_date'] = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
                                        tranche_1['exit_reason'] = f"Scale-Out ({int(round(split_quote * 100))}%)"
                                        tranche_1['pnl_eur'] = pnl_so_eur
                                        tranche_1['pnl_pct'] = pnl_so_pct
                                        tranche_1['r_multiple'] = r_mult_so
                                        
                                        # Runner (OPEN)
                                        full_journal.at[target_idx, 'position_size'] = rest_qty
                                        full_journal.at[target_idx, 'invest_eur'] = keep_inv
                                        full_journal.at[target_idx, 'planned_risk_eur'] = keep_risk
                                        full_journal.at[target_idx, 'est_fees_eur'] = keep_fees_final
                                        full_journal.at[target_idx, 'current_sl'] = new_runner_sl
                                        full_journal.at[target_idx, 'tp_price'] = 0.0
                                        
                                        is_risk_free = False
                                        if is_long_so and new_runner_sl >= ep and ep > 0.0: is_risk_free = True
                                        if not is_long_so and new_runner_sl <= ep and ep > 0.0: is_risk_free = True
                                        
                                        if is_risk_free:
                                            full_journal.at[target_idx, 'current_risk_eur'] = 0.00
                                        else:
                                            eff_diff_runner = abs(ep - new_runner_sl)
                                            if "=X" in sym_u:
                                                eff_diff_runner = get_effective_forex_risk_pts(sym_u.replace("=X", ""), eff_diff_runner, new_runner_sl, fx)
                                            new_raw_risk = eff_diff_runner * rest_qty * point_val * fx
                                            full_journal.at[target_idx, 'current_risk_eur'] = round(new_raw_risk, 2)
                                            
                                        full_journal = pd.concat([full_journal, pd.DataFrame([tranche_1])], ignore_index=True)
                                        save_trade_journal(full_journal)
                                        
                                        st.toast("✅ Co-Pilot Scale-Out verbucht: Tranche 1 geschlossen, Runner auf Net-BE!", icon="✅")
                                        st.rerun()

                        with c_btn3:
                            with st.popover("🗑️ Löschen", use_container_width=True):
                                st.markdown("⚠️ **Trade restlos löschen?**")
                                if st.button("✅ Ja, endgültig löschen", key=f"btn_del_yes_{row['id']}_{idx}", type="primary", use_container_width=True):
                                    full_journal = load_trade_journal()
                                    full_journal = full_journal[full_journal['id'] != row['id']]
                                    save_trade_journal(full_journal)
                                    st.success("Trade restlos gelöscht!")
                                    st.rerun()

        st.markdown("---")
        
        # --- 2. KONTO-ÜBERSICHT & LIVE-PORTFOLIO ---
        st.subheader("🏦 Konto-Übersicht & Live-Portfolio")
        
        c_acc1, c_acc2, c_acc3 = st.columns([2, 1, 1])
        with c_acc1:
            st.info(f"**Aktives Konto:** {active_acc['name']}")
                
        with c_acc2:
            st.write(""); st.write("")
            if st.button("➕ Neues Konto", use_container_width=True):
                new_id = str(uuid.uuid4())[:8]
                new_name = f"Konto {len(accounts)+1}"
                accounts[new_id] = {
                    "id": new_id, "name": new_name, "account_size": 10000.0, "risk_pct": 1.0, 
                    "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Fusion (0.10% / 0.05%)", 
                    "min_score": 70, "years": 5, "tickers": [], "last_backtest": None, "tax_category": "private",
                    "broker_account_id": "", "execution_mode": "CO_PILOT"
                }
                st.session_state.active_lab_account = new_id
                save_config(st.session_state.config)
                st.session_state["account_created_toast"] = f"✅ Neues Konto '{new_name}' erfolgreich angelegt und aktiviert!"
                st.rerun()
        with c_acc3:
            st.write(""); st.write("")
            if len(accounts) > 1:
                if "acc_del_nonce" not in st.session_state: st.session_state.acc_del_nonce = 0
                with st.popover("🗑️ Konto löschen", use_container_width=True, key=f"pop_del_acc_{st.session_state.active_lab_account}_{st.session_state.acc_del_nonce}"):
                    st.error(f"⚠️ Konto **{active_acc['name']}** wirklich unwiderruflich löschen?\n\nEinstellungen und Kader-Zuordnungen dieses Kontos gehen verloren.")
                    confirm_check = st.checkbox(f"Ja, ich möchte das Konto '{active_acc['name']}' unwiderruflich löschen.", key=f"chk_del_confirm_{active_acc['id']}")
                    if st.button("💥 Ja, Konto endgültig löschen", type="primary", use_container_width=True, disabled=not confirm_check, key=f"btn_del_acc_confirm_{active_acc['id']}"):
                        deleted_name = active_acc['name']
                        del accounts[st.session_state.active_lab_account]
                        st.session_state.acc_del_nonce += 1
                        st.session_state.active_lab_account = list(accounts.keys())[0]
                        save_config(st.session_state.config)
                        st.toast(f"🗑️ Konto '{deleted_name}' erfolgreich gelöscht!", icon="✅")
                        st.rerun()

        bound_capital = float(pd.to_numeric(df_open['invest_eur'], errors='coerce').sum()) if not df_open.empty else 0.0
        bound_capital = max(0.0, bound_capital)
        free_liquidity = max(0.0, current_cap - bound_capital)
        
        pct_free = (free_liquidity / current_cap * 100) if current_cap > 0 else 0.0
        pct_bound = (bound_capital / current_cap * 100) if current_cap > 0 else 0.0

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Basis-Kapital", f"{effective_base_cap:,.2f} €", delta=f"{total_deposits - total_withdrawals:+,.2f} € Netto-Zufluss" if (total_deposits or total_withdrawals) else None)
        m2.metric("Aktueller Kontostand", f"{current_cap:,.2f} €", f"{floating_pnl:+.2f} € offen", delta_color="normal")
        m3.metric("Gesamt PnL (Netto)", f"{total_pnl:,.2f} €", f"{(total_pnl/effective_base_cap)*100:+.2f} %" if effective_base_cap > 0 else "0.00 %")
        m4.metric("Offene Trades", f"{len(open_trades_data)} / 3", delta=f"{bound_capital:,.2f} € gebunden", delta_color="off")
        
        st.caption(f"💶 **Freie Liquidität:** {free_liquidity:,.2f} € ({pct_free:.1f}%) &nbsp; | &nbsp; 🔒 **Gebundenes Kapital (Margin/Kaufwert):** {bound_capital:,.2f} € ({pct_bound:.1f}%)")

        with st.expander("💸 Kapital-Zufluss / Entnahme buchen (Privateinlage / Entnahme)", expanded=False):
            with st.form("form_cash_flow", border=False):
                c_cf1, c_cf2, c_cf3 = st.columns([1, 1, 2])
                with c_cf1:
                    cf_type = st.selectbox("Buchungsart", ["Einzahlung (Privateinlage / Reinvestment)", "Auszahlung (Privatentnahme)"])
                with c_cf2:
                    cf_amount = st.number_input("Betrag (€)", min_value=10.0, step=100.0, value=500.0, format="%.2f")
                with c_cf3:
                    cf_notes = st.text_input("Verwendungszweck / Mittelherkunft", placeholder="z. B. Reinvestment aus Apex Payout März 2026")
                    
                cf_submit = st.form_submit_button("💾 Buchung unwiderruflich erfassen", use_container_width=True)
                if cf_submit:
                    df_j_cf = load_trade_journal()
                    is_deposit = "Einzahlung" in cf_type
                    signed_amount = float(cf_amount) if is_deposit else -float(cf_amount)
                    
                    new_cf_entry = {
                        'id': str(uuid.uuid4())[:8],
                        'account_name': active_acc['name'],
                        'entry_date': datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
                        'exit_date': datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
                        'symbol': 'CASH',
                        'name': 'Kapitalzuführung' if is_deposit else 'Kapitalentnahme',
                        'direction': 'DEPOSIT' if is_deposit else 'WITHDRAWAL',
                        'signal_price': 1.0,
                        'entry_price': 1.0,
                        'currency': '€',
                        'fx_rate': 1.0,
                        'position_size': abs(signed_amount),
                        'contract_type': '',
                        'point_value': 1.0,
                        'base_currency': 'EUR',
                        'invest_eur': abs(signed_amount) if is_deposit else 0.0,
                        'sl_price': 0.0,
                        'current_sl': 0.0,
                        'tp_price': 0.0,
                        'planned_risk_eur': 0.0,
                        'current_risk_eur': 0.0,
                        'est_fees_eur': 0.0,
                        'master_score': 0,
                        'setup_type': 'DEPOSIT' if is_deposit else 'WITHDRAWAL',
                        'mc_robustness': 'N/A',
                        'atr_days': 0,
                        'exit_mode': 'CASH_FLOW',
                        'status': 'CLOSED',
                        'exit_price': 1.0,
                        'pnl_eur': signed_amount,
                        'pnl_pct': 0.0,
                        'r_multiple': 0.0,
                        'exit_reason': 'Kapitalfluss',
                        'notes': cf_notes if cf_notes else ('Privateinlage' if is_deposit else 'Privatentnahme'),
                        'strategy_version': 'v1.0.0',
                        'execution_type': 'MANUAL_CASH'
                    }
                    df_j_cf = pd.concat([df_j_cf, pd.DataFrame([new_cf_entry])], ignore_index=True)
                    save_trade_journal(df_j_cf)
                    st.toast(f"✅ {cf_type.split()[0]} von {cf_amount:,.2f} € erfasst!", icon="💸")
                    st.rerun()

        with st.expander(f"⚙️ Kontodaten bearbeiten: {active_acc['name']}", expanded=False):
            # Formular durch Container ersetzt für sofortigen Rerun (Live-State Bindung)
            with st.container():
                tax_key = f"tax_in_{active_acc['id']}"
                cat_map = {"prop_firm": "🏢 Fremdkapital / Prop-Challenge", "private": "👤 Privates Vermögensdepot"}
                cat_rev_map = {v: k for k, v in cat_map.items()}
                
                if tax_key in st.session_state:
                    live_tax_cat = cat_rev_map.get(st.session_state[tax_key], active_acc.get("tax_category", "private"))
                else:
                    live_tax_cat = active_acc.get("tax_category", "private")

                c_s1, c_s2, c_s3, c_s4 = st.columns(4)
                with c_s1: new_name = st.text_input("Kontoname", value=active_acc.get("name", ""), key=f"name_{active_acc['id']}")
                with c_s2: new_cap = st.number_input("Startkapital (€)", value=float(active_acc.get("account_size", 10000.0)), step=1000.0, key=f"cap_{active_acc['id']}")
                with c_s3: 
                    new_risk_gear = active_acc.get("risk_gear", "EVAL_TURBO")
                    if live_tax_cat == "prop_firm":
                        prof_key = f"prof_{active_acc['id']}"
                        live_prof_raw = st.session_state.get(prof_key, "")
                        if "EOD-Futures" in live_prof_raw:
                            live_prof = "eod_futures"
                        elif "Apex" in live_prof_raw:
                            live_prof = "apex_lock"
                        elif "FTMO" in live_prof_raw:
                            live_prof = "ftmo_swing"
                        else:
                            live_prof = active_acc.get("exit_profile", "")
                        
                        if live_prof == "eod_futures":
                            gear_opts = ["EVAL_TURBO", "FUNDED_SHIELD"]
                            cur_gear = new_risk_gear if new_risk_gear in gear_opts else "EVAL_TURBO"
                            new_risk_gear = st.selectbox("Risiko-Gang (RESONO)", gear_opts, index=gear_opts.index(cur_gear), key=f"gear_{active_acc['id']}")
                            st.info("🛡️ EOD-Regel: daily_loss = 0 $ — RESONO steuert den EOD-Drawdown-Puffer proportional (0,35 % im EVAL_TURBO bzw. 0,25 % im FUNDED_SHIELD)")
                        elif live_prof == "apex_lock":
                            st.info("🛡️ Risiko: Max. 125,00 $ (10 % Tages-Deckel) — gesichert über RESONO")
                        elif live_prof == "ftmo_swing":
                            st.info("🛡️ Risiko: Max. 5 % Tages-Deckel — gesichert über RESONO")
                        else:
                            st.info("🛡️ Risiko: 10 % bzw. 5 % Tages-Deckel — autonom gesichert über RESONO")
                        new_risk = float(active_acc.get("risk_pct", 1.0))
                    else:
                        new_risk = st.number_input("Risiko pro Trade (%)", value=float(active_acc.get("risk_pct", 1.0)), step=0.1, key=f"risk_{active_acc['id']}")
                with c_s4: 
                    broker_options = [
                        "MFFU / Tradovate (Futures Insti-Rate)",
                        "FTMO / MetaTrader 5 (Forex Raw Spread)",
                        "Interactive Brokers / Flatex (Aktien Flat)",
                        "Bybit / Krypto-Börse (0.06% / 0.02%)",
                        "Bitpanda Fusion (0.10% / 0.05%)",
                        "Bitpanda Retail (1.49% Spread)"
                    ]
                    current_broker = active_acc.get("broker_profile", "Bitpanda Fusion (0.10% / 0.05%)")
                    
                    if current_broker in ["Apex / CME Futures (Insti-Rate)", "Apex / Tradovate (Futures Insti-Rate)"]: current_broker = "MFFU / Tradovate (Futures Insti-Rate)"
                    elif current_broker == "FTMO / Forex (Raw Spread)": current_broker = "FTMO / MetaTrader 5 (Forex Raw Spread)"
                    elif current_broker == "Aktien Broker (1.00 € Flat)": current_broker = "Interactive Brokers / Flatex (Aktien Flat)"
                    
                    if current_broker not in broker_options:
                        if "Fusion" in current_broker: current_broker = "Bitpanda Fusion (0.10% / 0.05%)"
                        elif "Retail" in current_broker: current_broker = "Bitpanda Retail (1.49% Spread)"
                        elif "Apex" in current_broker: current_broker = "MFFU / Tradovate (Futures Insti-Rate)"
                        elif "FTMO" in current_broker: current_broker = "FTMO / MetaTrader 5 (Forex Raw Spread)"
                        elif "Flat" in current_broker or "Interactive" in current_broker: current_broker = "Interactive Brokers / Flatex (Aktien Flat)"
                        elif "Bybit" in current_broker: current_broker = "Bybit / Krypto-Börse (0.06% / 0.02%)"
                        else: current_broker = "Bitpanda Fusion (0.10% / 0.05%)"
                    new_broker = st.selectbox("Broker-Profil", broker_options, index=broker_options.index(current_broker), key=f"broker_{active_acc['id']}")

                c_s5, c_s6, c_s7, c_s8 = st.columns(4)
                with c_s5: new_years = st.slider("Backtest-Jahre", min_value=1, max_value=6, value=int(active_acc.get("years", 5)), key=f"years_{active_acc['id']}")
                with c_s6: 
                    # Umstellung auf Live-State Variable (live_tax_cat) statt statischem State
                    tk_list = active_acc.get("tickers", [])
                    tk_str = " ".join(tk_list).upper()
                    if "NQ=F" in tk_str or "MNQ" in tk_str: def_score = 60
                    elif "CL=F" in tk_str or "MCL" in tk_str: def_score = 65 if live_tax_cat == "prop_firm" else 70
                    elif "EURUSD=X" in tk_str: def_score = 70
                    elif "=X" in tk_str or "DX-Y" in tk_str: def_score = 60
                    else: def_score = 70
                    
                    saved_score = int(active_acc.get("min_score", def_score))
                    if saved_score < 50: saved_score = 50
                    new_score = st.slider("Min. Score", min_value=50, max_value=80, value=saved_score, step=5, key=f"score_{active_acc['id']}")
                    
                with c_s7: new_comp = st.selectbox("Zinseszins", ["active", "inactive"], index=["active", "inactive"].index(active_acc.get("compounding", "inactive")), key=f"comp_{active_acc['id']}")
                
                prop_profiles = {
                    "EOD-Futures Prop-Desk (MFFU / Tradeify)": "eod_futures",
                    "Forex Swing-Runner (FTMO)": "ftmo_swing"
                }
                private_profiles = {
                    "Home-Run Trend (Maximal-Alpha)": "private_alpha",
                    "Rohstoff-Runner (Privat-Alpha)": "commodity_alpha",
                    "Scale-Out Defensiv (Rohstoff-Swing)": "commodity_scale",
                    "Defensiv-Swing (Teilgewinn ab +1.0 R)": "defensive_swing"
                }
                cur_prof = active_acc.get("exit_profile", "prop_guard")
                if cur_prof == "prop_guard": cur_prof = "defensive_swing"
                elif cur_prof == "apex_commodity_scale": cur_prof = "commodity_scale"
                elif cur_prof == "apex_lock": cur_prof = "eod_futures"
                
                available_profiles = prop_profiles if live_tax_cat == "prop_firm" else private_profiles
                labels = list(available_profiles.keys())
                default_label = labels[0]
                for lbl, key_val in available_profiles.items():
                    if key_val == cur_prof:
                        default_label = lbl
                        break
                        
                with c_s8:
                    selected_label = st.selectbox("Exit-Profil", labels, index=labels.index(default_label) if default_label in labels else 0, key=f"prof_{active_acc['id']}")
                    chosen_exit_profile = available_profiles[selected_label]
                
                c_s9, c_s10, c_s11, c_s12 = st.columns(4)
                with c_s9:
                    new_cat_label = st.selectbox("Konto-Kategorie (Zweck)", list(cat_map.values()), index=list(cat_map.keys()).index(live_tax_cat), key=tax_key)
                    new_tax_cat_val = cat_rev_map[new_cat_label]
                with c_s10:
                    def_dir = "both" if chosen_exit_profile in ["prop_guard", "defensive_swing", "apex_lock", "eod_futures"] else "long"
                    new_direction = st.selectbox("Handelsrichtung", ["both", "long", "short"], index=["both", "long", "short"].index(active_acc.get("direction", def_dir)), key=f"dir_{active_acc['id']}")
                with c_s11:
                    new_broker_id = st.text_input("Broker-ID / Kontonummer", value=active_acc.get("broker_account_id", ""), placeholder="DEMO9530978", help="Leer lassen für automatische Erkennung AUTO_ROUTED", key=f"brk_id_{active_acc['id']}")
                with c_s12:
                    live_prof_exec_raw = str(st.session_state.get(f"prof_{active_acc['id']}", ""))
                    if "EOD-Futures" in live_prof_exec_raw:
                        eff_exit_profile = "eod_futures"
                    else:
                        eff_exit_profile = chosen_exit_profile or active_acc.get("exit_profile", "")

                    is_eod_exec_lock = (eff_exit_profile == "eod_futures")
                    exec_key = f"exec_{active_acc['id']}"

                    if st.session_state.get("role") == "admin":
                        if is_eod_exec_lock:
                            exec_opts = ["SEMI_AUTO", "CO_PILOT", "EXPERIMENT"]
                        else:
                            exec_opts = ["LIVE_AUTO", "SEMI_AUTO", "CO_PILOT", "EXPERIMENT"]
                    else:
                        if live_tax_cat == "private" and eff_exit_profile not in ["apex_lock", "ftmo_swing", "eod_futures"]:
                            exec_opts = ["SEMI_AUTO", "CO_PILOT", "EXPERIMENT"]
                        else:
                            exec_opts = ["CO_PILOT", "EXPERIMENT"]

                    cur_exec = active_acc.get("execution_mode", "CO_PILOT")
                    if is_eod_exec_lock and st.session_state.get("role") == "admin":
                        if cur_exec == "LIVE_AUTO":
                            cur_exec = "SEMI_AUTO"
                        if st.session_state.get(exec_key) == "LIVE_AUTO":
                            st.session_state[exec_key] = "SEMI_AUTO"

                    if exec_key in st.session_state and st.session_state[exec_key] not in exec_opts:
                        st.session_state[exec_key] = "SEMI_AUTO" if (is_eod_exec_lock and st.session_state.get("role") == "admin") else "CO_PILOT"

                    if cur_exec not in exec_opts:
                        cur_exec = "CO_PILOT"

                    new_exec_mode = st.selectbox("Ausführungs-Modus", exec_opts, index=exec_opts.index(cur_exec), key=exec_key)
                    if is_eod_exec_lock and st.session_state.get("role") == "admin":
                        st.caption("🔒 EOD-Futures: LIVE_AUTO gesperrt (nur SEMI_AUTO / CO_PILOT)")
                    if new_exec_mode == "SEMI_AUTO" and live_tax_cat == "private":
                        st.caption("📲 Swing SEMI-AUTO: Setups kommen per Swing-Bot auf Telegram (2-Stufen-Freigabe mit Fill-Kurs-Eingabe).")
                        _pf_path_exec = get_user_file("user_profile.json")
                        _tg_chat_id_exec = ""
                        if os.path.exists(_pf_path_exec):
                            try:
                                with open(_pf_path_exec, "r", encoding="utf-8") as _f_pf_exec:
                                    _tg_chat_id_exec = str(json.load(_f_pf_exec).get("telegram_chat_id", "")).strip()
                            except Exception:
                                _tg_chat_id_exec = ""
                        if not _tg_chat_id_exec or _tg_chat_id_exec.lower() == "none":
                            st.warning("⚠️ Bitte hinterlege zuerst deine Telegram Chat-ID in der linken Seitenleiste und starte den Swing-Bot mit /start.")

                if st.button("💾 Kontodaten speichern", use_container_width=True, key=f"btn_save_acc_{active_acc['id']}"):
                    if st.session_state.get("role") != "admin":
                        is_private_swing_save = (
                            new_tax_cat_val == "private"
                            and chosen_exit_profile not in ["apex_lock", "ftmo_swing", "eod_futures"]
                        )
                        if new_exec_mode == "LIVE_AUTO":
                            new_exec_mode = "CO_PILOT"
                        elif new_exec_mode == "SEMI_AUTO" and not is_private_swing_save:
                            new_exec_mode = "CO_PILOT"
                    if chosen_exit_profile == "eod_futures" and new_exec_mode == "LIVE_AUTO":
                        new_exec_mode = "SEMI_AUTO"
                    prev_exit_profile = active_acc.get("exit_profile")
                    prev_account_size = float(active_acc.get("account_size", 0.0))
                    prev_trail_dd_raw = active_acc.get("trail_dd")
                    try:
                        prev_trail_dd = float(prev_trail_dd_raw) if prev_trail_dd_raw is not None else 0.0
                    except (TypeError, ValueError):
                        prev_trail_dd = 0.0
                    active_acc.update({
                        "name": new_name, 
                        "account_size": new_cap, 
                        "risk_pct": new_risk, 
                        "broker_profile": new_broker, 
                        "years": new_years, 
                        "min_score": new_score, 
                        "compounding": new_comp, 
                        "exit_profile": chosen_exit_profile, 
                        "direction": new_direction,
                        "tax_category": new_tax_cat_val,
                        "broker_account_id": str(new_broker_id).strip(),
                        "execution_mode": new_exec_mode,
                        "mode": active_acc.get("mode", "walk_forward"), 
                        "trailing_stop": active_acc.get("trailing_stop", "active")
                    })
                    if chosen_exit_profile == "eod_futures":
                        active_acc["risk_gear"] = new_risk_gear
                        active_acc["daily_loss"] = 0.0
                        same_cap = abs(float(new_cap) - prev_account_size) < 1e-6
                        if not (prev_exit_profile == "eod_futures" and same_cap and prev_trail_dd > 0.0):
                            active_acc["trail_dd"] = round(float(new_cap) * 0.03, 2)
                    st.session_state.config["lab_accounts"][active_acc["id"]] = active_acc
                    st.session_state.active_lab_account = active_acc["id"]
                    save_config(st.session_state.config)
                    st.success("Gespeichert!")
                    st.rerun()
            is_eod_prof = (active_acc.get("exit_profile") == "eod_futures")
            dl_default = 0.0 if is_eod_prof else (start_cap * 0.05)
            mdd_default = (start_cap * 0.03) if is_eod_prof else (start_cap * 0.10)
            dl_limit = float(active_acc.get("daily_loss") if active_acc.get("daily_loss") is not None else dl_default)
            mdd_limit = float(active_acc.get("trail_dd") if active_acc.get("trail_dd") is not None else mdd_default)
            
            # PnL von heute für Daily Loss berechnen
            today_str = datetime.datetime.now().strftime("%d/%m/%Y")
            df_closed_today = df_closed_trading[df_closed_trading['exit_date'].astype(str).str.contains(today_str, na=False)] if not df_closed_trading.empty else pd.DataFrame()
            today_realized_pnl = df_closed_today['pnl_eur'].sum() if not df_closed_today.empty else 0.0
            daily_pnl = today_realized_pnl + floating_pnl
            
            st.markdown("### 🛡️ Prop-Firm Live-Monitoring")
            c_prop1, c_prop2 = st.columns(2)
            if is_eod_prof or dl_limit <= 0:
                c_prop1.metric("Daily PnL vs Limit", f"{daily_pnl:,.2f} €", "Kein Intraday-Limit (EOD-Regel)", delta_color="off")
            else:
                c_prop1.metric("Daily PnL vs Limit", f"{daily_pnl:,.2f} €", f"Limit: -{dl_limit:,.2f} €", delta_color="normal" if daily_pnl >= -dl_limit else "inverse")
            
            peak_equity = active_acc.get("peak_equity", start_cap)
            if current_cap > peak_equity: 
                peak_equity = current_cap
                active_acc["peak_equity"] = peak_equity
                save_config(st.session_state.config)
                
            current_drawdown = peak_equity - current_cap
            c_prop2.metric("Trailing Drawdown (Aktuell)", f"-{current_drawdown:,.2f} €", f"Max DD Erlaubt: {mdd_limit:,.2f} €", delta_color="normal" if current_drawdown <= mdd_limit else "inverse")
            st.markdown("---")

        kader_tickers = active_acc.get("tickers", [])
        if kader_tickers:
            st.markdown(f"**📋 Zugewiesener Konto-Kader ({len(kader_tickers)} Ticker):** " + " · ".join(kader_tickers))
            if st.button("🔍 Live-Check: Meinen Konto-Kader auf Signale prüfen", type="primary", use_container_width=True):
                with st.spinner("Prüfe aktuelle Setup-Bedingungen für den Kader..."):
                    try:
                        cfg_t2 = st.session_state.config.get("tab2_settings", {})
                        t_b_check = cfg_t2.get("rsi_buy", 30.0)
                        t_s_check = cfg_t2.get("rsi_sell", 70.0)
                        
                        b_df_check = fetch_market_data(kader_tickers, "1y", "1d")
                        if isinstance(b_df_check.columns, pd.MultiIndex) and len(kader_tickers) == 1: 
                            b_df_check.columns = b_df_check.columns.get_level_values(0)
                            
                        check_res = []
                        for sym in kader_tickers:
                            try:
                                df_t = pd.DataFrame()
                                if isinstance(b_df_check.columns, pd.MultiIndex):
                                    if sym in b_df_check.columns.get_level_values(0):
                                        df_t = b_df_check[sym].copy()
                                    elif sym in b_df_check.columns.get_level_values(1):
                                        df_t = b_df_check.xs(sym, level=1, axis=1).copy()
                                else:
                                    df_t = b_df_check.copy()
                                    
                                if not df_t.empty and "Close" in df_t.columns:
                                    calc = calc_rsi_and_targets(df_t, t_b_check, t_s_check, strategy_mode="5_saeulen_core", ticker=sym)
                                    if calc:
                                        r, p_b, p_s, plot, details = calc
                                        
                                        if 'Close' in plot.columns and not plot['Close'].dropna().empty:
                                            c_p = plot['Close'].iloc[-1]
                                            rs_ratio = calc_relative_strength(sym, plot)
                                            sl, tp, crv_rating = calculate_sl_tp_crv(plot, c_p, p_s, "tab2")
                                            m_score_val, m_score_str, _ = calculate_master_score(details, crv_rating, rs_ratio, r, t_b_check)
                                            
                                            has_ema200 = 'EMA_200' in plot.columns and not plot['EMA_200'].dropna().empty
                                            e200_val = plot['EMA_200'].iloc[-1] if has_ema200 else c_p
                                            
                                            if m_score_val >= 70 or "Long" in details["ampel"] or "Kauf" in details["ampel"] or "Trend-Kauf" in details["ampel"]:
                                                diag = "🟢 Kaufzone"
                                            elif c_p < e200_val or "Blockiert" in details["ampel"] or "blockiert" in details["ampel"]:
                                                diag = "🔴 Trend blockiert (unter EMA 200)"
                                            else:
                                                diag = "🟡 Neutral"
                                                
                                            check_res.append({
                                                "Ticker": sym, "Kurs": format_dynamic_price(c_p, sym), "RSI": f"{r:.2f}",
                                                "Ampel": details["ampel"], "Master-Score": m_score_val,
                                                "Diagnose": diag, "Laden": False
                                            })
                                        else:
                                            check_res.append({"Ticker": sym, "Kurs": "N/A", "RSI": "N/A", "Ampel": "⚪ Keine Daten", "Master-Score": 0, "Diagnose": "⚪ Keine Daten", "Laden": False})
                                    else:
                                        check_res.append({"Ticker": sym, "Kurs": "N/A", "RSI": "N/A", "Ampel": "⚪ Keine Daten", "Master-Score": 0, "Diagnose": "⚪ Keine Daten", "Laden": False})
                                else:
                                    check_res.append({"Ticker": sym, "Kurs": "N/A", "RSI": "N/A", "Ampel": "⚪ Keine Daten", "Master-Score": 0, "Diagnose": "⚪ Keine Daten", "Laden": False})
                            except Exception as e:
                                check_res.append({"Ticker": sym, "Kurs": "N/A", "RSI": "N/A", "Ampel": "⚪ Fehler", "Master-Score": 0, "Diagnose": "⚪ Fehler", "Laden": False})

                        if check_res:
                            df_check = pd.DataFrame(check_res).sort_values(by="Master-Score", ascending=False)
                            st.markdown("#### 📡 Status-Report (Konto-Kader)")
                            
                            def color_check(row):
                                sig = str(row["Diagnose"])
                                if "Fehler" in sig or "Keine Daten" in sig: return ["color: #6c757d; font-style: italic"] * len(row)
                                if "Zombie" in sig or "blockiert" in sig: return ["background-color: #f8d7da; color: #721c24"] * len(row)
                                if "Kaufzone" in sig: return ["background-color: #d4edda; color: #155724; font-weight: bold"] * len(row)
                                return [""] * len(row)
                            
                            ed_check = st.data_editor(
                                df_check.style.apply(color_check, axis=1), 
                                hide_index=True, use_container_width=True,
                                disabled=["Ticker", "Kurs", "RSI", "Ampel", "Master-Score", "Diagnose"],
                                column_config={"Laden": st.column_config.CheckboxColumn("🛒 In Desk", default=False)},
                                key="kader_check_editor"
                            )
                            
                            load_syms = ed_check[ed_check["Laden"] == True]["Ticker"].tolist()
                            if load_syms:
                                st.session_state.active_order_ticker = load_syms[0]
                                st.toast(f"🛒 {load_syms[0]} in den Order-Desk geladen! (Wechsle in die Seitenleiste)", icon="✅")
                        else:
                            st.info("Konnte keine Ticker-Daten abrufen.")
                    except Exception as e:
                        st.error(f"Fehler beim Live-Check: {e}")
        else:
            st.info("ℹ️ **Leerer Kader:** Füge im 'Strategie-Labor' Ticker hinzu, um den Konto-Check und Optimizer zu nutzen.")
            
        st.caption("💡 Ticker hinzufügen oder entfernen: Wechsle oben auf den Reiter '🧪 Strategie-Labor & Optimizer'.")
        st.markdown("---")

        st.markdown("### 🎛️ Live-Portfolio (Aktuell gehandelt)")
        slots = st.columns(3)
        open_sectors = []
        for i in range(3):
            with slots[i]:
                with st.container(border=True):
                    if i < len(open_trades_data):
                        tr = open_trades_data[i]
                        open_sectors.append(tr["sector"])
                        st.markdown(f"**{tr['symbol']}**")
                        st.caption(f"📂 {tr['sector']}")
                        icon = "🟢" if tr["pnl_eur"] >= 0 else "🔴"
                        
                        # Dynamische Währungsanzeige (USD vs EUR)
                        if tr.get('base_currency', 'EUR') == 'USD' or tr['curr'] == 'USD':
                            raw_val = tr.get('pnl_raw', tr['pnl_eur'] / tr['fx'] if tr['fx'] > 0 else tr['pnl_eur'])
                            st.markdown(f"**PnL (Netto):** {icon} **${raw_val:,.2f}**")
                            st.markdown(f"<span style='font-size:0.8em;'>💶 ≈ {tr['pnl_eur']:,.2f} € ({tr['pnl_pct']:+.2f}%)</span>", unsafe_allow_html=True)
                        else:
                            st.markdown(f"**PnL (Netto):** {icon} **{tr['pnl_eur']:,.2f} €** ({tr['pnl_pct']:+.2f}%)")
                        
                        qty_disp = f"{tr.get('qty', 0):g} {tr.get('contract_type', '')}".strip() if tr.get('contract_type', '') else f"{tr.get('qty', 0):.2f} Stk."
                        st.write(f"Size: {qty_disp}")
                        
                        st.write(f"Entry: {tr['entry']:.2f} {tr['curr']} | Cur: {tr['current']:.2f} {tr['curr']}")
                        st.caption(f"⏱️ Gehalten: {tr['days']}")
                    else:
                        st.markdown("### ⚪ Slot frei für neues Setup")
                        st.caption("Bereit für Order")
                        st.write("")
                        st.write("")
                        st.write("")
                        
        sec_counts = {}
        for s in open_sectors: sec_counts[s] = sec_counts.get(s, 0) + 1
        sec_warnings = []
        for s, c in sec_counts.items():
            if c >= 2: sec_warnings.append(f"⚠️ {s} {c}/2 belegt – maximal 2 pro Branche erlaubt!")
            else: sec_warnings.append(f"✅ {s} ({c}/2)")
        if sec_warnings: st.info(" | ".join(sec_warnings))
        else: st.success("✅ Alle Sektoren frei (max. 2 pro Branche erlaubt).")

        st.markdown("---")

        # --- 3. MANUELL NACHTRAGEN ---
        with st.expander("➕ Trade manuell nachtragen (Historischer Snapshot)", expanded=st.session_state.get('keep_man_trade_open', False)):
            if st.session_state.get('clear_man_search', False):
                st.session_state['search_man_acc'] = ""
                if 'sel_man_acc' in st.session_state:
                    st.session_state['sel_man_acc'] = None
                st.session_state['clear_man_search'] = False
                
            sq_man = st.text_input("Yahoo-Suche oder Ticker (für manuellen Trade):", key="search_man_acc")
            sug_man = []
            if sq_man and len(sq_man.strip()) >= 2:
                try:
                    headers = {"User-Agent": "Mozilla/5.0"}
                    resp = requests.get(f"https://query2.finance.yahoo.com/v1/finance/search?q={sq_man.strip()}&quotesCount=5", headers=headers, timeout=3)
                    if resp.status_code == 200:
                        for q in resp.json().get("quotes", []):
                            if "symbol" in q: sug_man.append(f"{q['symbol']} - {q.get('longname', q.get('shortname', ''))}")
                except: pass
            chosen_man_raw = st.selectbox("Treffer:", sug_man, key="sel_man_acc") if sug_man else None
            
            with st.form("manual_trade_form"):
                man_acc = st.selectbox("Ziel-Konto", list(acc_opts.keys()), index=current_active_idx, key="man_acc_sel")
                
                col_m1, col_m2, col_m3 = st.columns(3)
                with col_m1:
                    man_date = st.date_input("Kaufdatum", value=datetime.date.today(), format="DD/MM/YYYY")
                    man_time = st.time_input("Uhrzeit (ca.)", value=datetime.time(15, 30))
                    man_dir = st.selectbox("Richtung", ["Long", "Short"])
                with col_m2:
                    man_price = st.number_input("Tatsächlicher Kaufkurs", min_value=0.0, step=0.01)
                    input_mode = st.radio("Eingabe via:", ["Stückzahl", "Investitionsbetrag (€)"])
                with col_m3:
                    man_size_input = st.number_input("Stückzahl", min_value=0.0, step=0.1, format="%.4f")
                    man_invest_input = st.number_input("Investitionsbetrag (€)", min_value=0.0, step=10.0, format="%.2f")
                    
                if st.form_submit_button("💾 Trade nachtragen & simulieren", use_container_width=True):
                    if chosen_man_raw:
                        man_ticker = chosen_man_raw.split(" - ")[0]
                        man_name = chosen_man_raw.split(" - ")[1] if " - " in chosen_man_raw else man_ticker
                        
                        fallback_toast_msg = None
                        
                        if man_price <= 0.0:
                            import datetime as dt
                            end_dt = man_date + dt.timedelta(days=5)
                            try:
                                df_h_fallback = yf.download(man_ticker, start=man_date, end=end_dt, progress=False)
                                if isinstance(df_h_fallback.columns, pd.MultiIndex):
                                    df_h_fallback.columns = df_h_fallback.columns.get_level_values(0)
                                man_price = float(df_h_fallback["Close"].dropna().iloc[0])
                                fallback_toast_msg = f"ℹ️ Kaufkurs 0.00: Historischer Schlusskurs von {man_price:.2f} verwendet."
                            except Exception:
                                st.error("Konnte historischen Kurs nicht abrufen.")
                                st.stop()

                        fx_m = get_fx_rate(get_currency_symbol(man_ticker))
                        
                        if input_mode == "Investitionsbetrag (€)":
                            man_size = round(man_invest_input / (man_price * fx_m), 4) if (man_price * fx_m) > 0 else 0
                        else:
                            man_size = man_size_input
                            
                        if man_size <= 0:
                            st.warning("⚠️ Bitte eine gültige Stückzahl oder einen Investitionsbetrag größer als 0 € eingeben.")
                            st.stop()
                            
                        if fallback_toast_msg:
                            st.toast(fallback_toast_msg, icon="📈")
                            
                        if man_size > 0:
                            with st.spinner("Lade Historie & berechne Setup..."):
                                try:
                                    df_h = yf.download(man_ticker, period="2y", interval="1d", progress=False)
                                    if isinstance(df_h.columns, pd.MultiIndex):
                                        df_h.columns = df_h.columns.get_level_values(0)
                                    
                                    df_slice = df_h.loc[:pd.to_datetime(man_date)]
                                    if not df_slice.empty:
                                        calc = calc_rsi_and_targets(df_slice, 30, 70, strategy_mode="5_saeulen_core", ticker=man_ticker)
                                        if calc:
                                            r, p_b, p_s, plot_h, details_h = calc
                                            sl_m, tp_m, crv_m = calculate_sl_tp_crv(plot_h, man_price, p_s, "tab2")
                                            atr_m = plot_h["ATR"].iloc[-1] if "ATR" in plot_h.columns else 0
                                            
                                            is_setup_b = "Trend" in str(details_h.get("ampel", ""))
                                            if is_setup_b:
                                                exp_days = 15
                                            else:
                                                exp_days = (abs(tp_m - man_price) / atr_m) if atr_m > 0 else 10
                                                exp_days = max(3.0, round(exp_days, 1))
                                                
                                            rs_ratio = calc_relative_strength(man_ticker, plot_h)
                                            m_score, m_str, m_breakdown = calculate_master_score(details_h, crv_m, rs_ratio, r, 30, direction=man_dir)
                                            
                                            dt_str = datetime.datetime.combine(man_date, man_time).strftime("%d/%m/%Y %H:%M")
                                            inv_eur = man_price * man_size * fx_m
                                            risk_eur = abs(man_price - sl_m) * man_size * fx_m
                                            
                                            # Gebuehren Engine
                                            acc_broker_m = st.session_state.config.get("lab_accounts", {}).get(acc_opts[man_acc], {}).get("broker_profile", "Bitpanda Fusion (0.10% / 0.05%)")
                                            est_fees = 0.0
                                            if "Bitpanda Standard" in acc_broker_m or "Retail" in acc_broker_m or "1.49%" in acc_broker_m: est_fees = max(2.00, inv_eur * 2 * 0.0199)
                                            elif "Bitpanda Fusion" in acc_broker_m or "0.10%" in acc_broker_m: est_fees = inv_eur * 2 * 0.0010
                                            elif "Krypto Börse" in acc_broker_m or "0.25%" in acc_broker_m: est_fees = inv_eur * 2 * 0.0025
                                            elif "Bybit" in acc_broker_m or "0.06%" in acc_broker_m: est_fees = inv_eur * 2 * 0.0006
                                            elif "Apex" in acc_broker_m or "Tradovate" in acc_broker_m: est_fees = inv_eur * 2 * (0.00005 + 0.0001)
                                            elif "FTMO" in acc_broker_m or "MetaTrader" in acc_broker_m: est_fees = inv_eur * 2 * (0.00003 + 0.00002)
                                            elif "Aktien Broker" in acc_broker_m or "Interactive" in acc_broker_m or "Flatex" in acc_broker_m or "Flat" in acc_broker_m: est_fees = 2.00
                                            
                                            acc_prof_m = st.session_state.config.get("lab_accounts", {}).get(acc_opts[man_acc], {}).get("exit_profile", "prop_guard")
                                            if acc_prof_m in ["apex_lock", "prop_guard", "defensive_swing", "apex_commodity_scale", "commodity_scale"]:
                                                determined_exit_mode = "TARGET_LOCKED" if acc_prof_m == "apex_lock" else "PROP_DEFENSIVE"
                                            else:
                                                determined_exit_mode = "HOME_RUN_TREND" if is_setup_b else "ALPHA_CASHFLOW"

                                            new_man_trade = {
                                                'id': str(uuid.uuid4())[:8], 'account_name': man_acc,
                                                'entry_date': dt_str, 'exit_date': "", 'symbol': man_ticker,
                                                'name': man_name, 'direction': man_dir,
                                                'signal_price': man_price, 'entry_price': man_price, 'currency': get_currency_symbol(man_ticker),
                                                'fx_rate': fx_m, 'position_size': man_size, 'contract_type': '', 'point_value': 1.0, 'base_currency': 'EUR',
                                                'invest_eur': inv_eur,
                                                'sl_price': sl_m, 'current_sl': sl_m, 'tp_price': tp_m, 'planned_risk_eur': risk_eur,
                                                'current_risk_eur': risk_eur, 'est_fees_eur': est_fees, 'master_score': m_score,
                                                'setup_type': details_h.get("ampel", "Manuell"),
                                                'mc_robustness': "N/A", 'atr_days': exp_days,
                                                'exit_mode': determined_exit_mode,
                                                'status': 'OPEN', 'exit_price': None, 'pnl_eur': None, 'pnl_pct': None,
                                                'r_multiple': None, 'exit_reason': "", 'notes': "Historischer Nachtrag",
                                                'strategy_version': 'v1.0.0', 'execution_type': 'HISTORICAL_MANUAL'
                                            }
                                            df_j_temp = load_trade_journal()
                                            df_j_temp = pd.concat([df_j_temp, pd.DataFrame([new_man_trade])], ignore_index=True)
                                            save_trade_journal(df_j_temp)
                                            st.session_state['clear_man_search'] = True
                                            st.session_state['keep_man_trade_open'] = True
                                            
                                            # Einziger, exklusiver Erfolgs-Hinweis (Original-Logik)
                                            st.success(f"✅ Trade für {man_name} am {man_date} rekonstruiert und eingeloggt!")
                                            st.rerun()
                                except Exception as e:
                                    st.error(f"Fehler bei Rekonstruktion: {e}")

        # --- 4. HISTORIE ---
        df_closed_list = df_journal_filtered[df_journal_filtered['status'] == 'CLOSED'] if not df_journal_filtered.empty else pd.DataFrame()
        if not df_closed_list.empty:
            st.markdown("---")
            st.subheader("📚 Historie & Performance (Geschlossene Trades)")
            
            csv_export_data = df_journal_filtered.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="📥 Mein Trade-Journal herunterladen (CSV-Export)",
                data=csv_export_data,
                file_name=f"trade_journal_{st.session_state.username}.csv",
                mime="text/csv",
                use_container_width=True
            )
            st.write("")
            
            df_closed_trades_only = df_closed_list[~df_closed_list['symbol'].isin(['CASH', 'PAYOUT', 'CHALLENGE_FEE']) & ~df_closed_list['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL', 'PAYOUT', 'CHALLENGE_FEE'])]
            total_pnl_all = df_closed_trades_only['pnl_eur'].sum() if not df_closed_trades_only.empty else 0.0
            win_count_all = len(df_closed_trades_only[df_closed_trades_only['pnl_eur'] > 0]) if not df_closed_trades_only.empty else 0
            win_rate_all = (win_count_all / len(df_closed_trades_only) * 100) if len(df_closed_trades_only) > 0 else 0.0
            avg_r_all = df_closed_trades_only['r_multiple'].mean() if not df_closed_trades_only.empty else 0.0
            if pd.isna(avg_r_all): avg_r_all = 0.0
            
            c_k1, c_k2, c_k3 = st.columns(3)
            c_k1.metric("Realisierter PnL (€)", f"{total_pnl_all:,.2f} €", delta=f"{total_pnl_all:,.2f} €", delta_color="normal" if total_pnl_all != 0 else "off")
            c_k2.metric("Winrate (%)", f"{win_rate_all:.1f} %")
            c_k3.metric("Ø R-Multiple", f"{avg_r_all:.2f} R")
            st.write("")
            
            def calc_hd(row):
                try:
                    try: e_dt = datetime.datetime.strptime(str(row['entry_date']), "%d/%m/%Y %H:%M")
                    except: e_dt = datetime.datetime.strptime(str(row['entry_date']), "%Y-%m-%d %H:%M")
                    try: x_dt = datetime.datetime.strptime(str(row['exit_date']), "%d/%m/%Y %H:%M")
                    except: x_dt = datetime.datetime.strptime(str(row['exit_date']), "%Y-%m-%d %H:%M")
                    delta = x_dt - e_dt
                    if delta.days <= 0: return "Intraday"
                    return f"{delta.days} Tage, {delta.seconds // 3600} Std."
                except: return "Unbekannt"

            df_closed_list['Haltedauer'] = df_closed_list.apply(calc_hd, axis=1)

            display_cols = ['account_name', 'entry_date', 'exit_date', 'Haltedauer', 'symbol', 'name', 'direction', 'position_size', 'invest_eur', 'exit_reason', 'pnl_eur', 'pnl_pct', 'r_multiple']
            df_disp = df_closed_list[display_cols].copy()
            df_disp.rename(columns={
                'account_name': 'Konto',
                'entry_date': 'Entry-Datum',
                'exit_date': 'Exit-Datum',
                'symbol': 'Ticker',
                'name': 'Name',
                'direction': 'Richtung',
                'position_size': 'Größe',
                'invest_eur': 'Investition (€)',
                'exit_reason': 'Exit-Grund',
                'pnl_eur': 'PnL (€)',
                'pnl_pct': 'PnL (%)',
                'r_multiple': 'R-Multiple'
            }, inplace=True)
            
            df_disp['Investition (€)'] = df_disp['Investition (€)'].apply(lambda x: f"{x:,.2f} €" if pd.notna(x) else "0.00 €")
            df_disp['Größe'] = df_disp['Größe'].apply(lambda x: f"{int(x)} Stk." if isinstance(x, (int, float)) and x % 1 == 0 else (f"{x:.4f}" if pd.notna(x) else "0"))
            
            df_disp['PnL (€)'] = df_disp['PnL (€)'].apply(lambda x: f"{x:.2f} €")
            df_disp['PnL (%)'] = df_disp['PnL (%)'].apply(lambda x: f"{x:.2f} %")
            df_disp['R-Multiple'] = df_disp['R-Multiple'].apply(lambda x: f"{x:.2f} R")
            
            def highlight_pnl(row):
                val = row['PnL (€)']
                if val.startswith('-'): return ['background-color: #f8d7da; color: #721c24'] * len(row)
                elif val != '0.00 €': return ['background-color: #d4edda; color: #155724'] * len(row)
                return [''] * len(row)
                
            st.dataframe(df_disp.style.apply(highlight_pnl, axis=1), use_container_width=True, hide_index=True, height=400)
            
            st.markdown("---")
            detail_opts = [f"{r['symbol']} ({r['exit_date']})" for _, r in df_closed_list.iterrows()]
            sel_detail = st.selectbox("🔍 Trade-Details einblenden:", ["- Auswählen -"] + detail_opts)
            if sel_detail != "- Auswählen -":
                dt_str = sel_detail.split(" (")[1].replace(")", "")
                sym_str = sel_detail.split(" (")[0]
                tr_row = df_closed_list[(df_closed_list['symbol'] == sym_str) & (df_closed_list['exit_date'] == dt_str)].iloc[0]
                with st.container(border=True):
                    st.markdown(f"### 🔍 Details: {tr_row['symbol']} ({tr_row['name']})")
                    st.caption(f"📅 **Entry:** {tr_row.get('entry_date', 'N/A')} &nbsp; | &nbsp; 🏁 **Exit:** {tr_row.get('exit_date', 'N/A')} &nbsp; | &nbsp; ⏳ **Haltedauer:** {tr_row.get('Haltedauer', 'N/A')}")
                    st.markdown("#### 🎯 Ergebnis")
                    c_d1, c_d2, c_d3, c_d4 = st.columns(4)
                    c_d1.metric("Kaufkurs (Einstieg)", f"{float(tr_row['entry_price']):.4f}")
                    c_d2.metric("Exit-Kurs", f"{float(tr_row['exit_price']):.4f}")
                    
                    net_pnl_eur = float(tr_row['pnl_eur'])
                    net_pnl_pct = float(tr_row.get('pnl_pct', 0.0))
                    icon = "🟢" if net_pnl_eur >= 0 else "🔴"
                    
                    is_usd_asset = str(tr_row.get('base_currency', 'EUR')) == 'USD' or str(tr_row.get('currency', 'EUR')) == 'USD'
                    if is_usd_asset:
                        fx_val = float(tr_row.get('fx_rate', 1.0))
                        net_pnl_raw = net_pnl_eur / fx_val if fx_val > 0 else net_pnl_eur
                        c_d3.metric("Realisierter Netto-PnL", f"${net_pnl_raw:,.2f}", f"≈ {net_pnl_eur:,.2f} € ({net_pnl_pct:+.2f}%)", delta_color="normal" if net_pnl_eur >= 0 else "inverse")
                    else:
                        c_d3.metric("Realisierter Netto-PnL (€)", f"{net_pnl_eur:,.2f} €", f"{net_pnl_pct:+.2f}%", delta_color="normal" if net_pnl_eur >= 0 else "inverse")
                        
                    c_d4.metric("Erzieltes R-Multiple", f"{float(tr_row['r_multiple']):.2f} R")
                    
                    st.markdown("#### 📏 Plan vs. Realität")
                    
                    c_dx1, c_dx2 = st.columns(2)
                    sz = float(tr_row['position_size']) if pd.notna(tr_row.get('position_size')) else 0
                    sz_str = f"{int(sz)}" if sz.is_integer() else f"{sz:.4f}"
                    c_dx1.metric("Positionsgröße", sz_str)
                    
                    inv_e = float(tr_row['invest_eur']) if pd.notna(tr_row.get('invest_eur')) else 0
                    c_dx2.metric("Investiertes Kapital (€)", f"{inv_e:,.2f} €")

                    c_d5, c_d6, c_d7, c_d8, c_d9 = st.columns(5)
                    c_dt1, c_dt2 = st.columns(2)
                    c_dt1.write(f"⏱️ **Entry-Zeitpunkt:** `{tr_row.get('entry_date', 'N/A')}`")
                    c_dt2.write(f"⏱️ **Exit-Zeitpunkt:** `{tr_row.get('exit_date', 'N/A')}`")
                    st.write("")
                    sig_p_val = float(tr_row.get('signal_price', tr_row['entry_price'])) if pd.notna(tr_row.get('signal_price')) else float(tr_row['entry_price'])
                    diff_slip = float(tr_row['entry_price']) - sig_p_val
                    if str(tr_row.get('direction', 'Long')) == "Short":
                        diff_slip = -diff_slip
                    c_d5.metric("Signal-Kurs (Soll)", f"{sig_p_val:.4f}", f"{diff_slip:+.4f}", delta_color="inverse" if diff_slip != 0 else "off")
                    c_d6.metric("Ursprünglicher Stop Loss", f"{float(tr_row['sl_price']):.4f}")
                    c_d7.metric("Ursprünglicher Take Profit", f"{float(tr_row['tp_price']):.4f}")
                    c_d8.metric("Geplantes Risiko (€)", f"{float(tr_row['planned_risk_eur']):.2f} €")
                    c_d9.metric("Angefallene Gebühren (€)", f"{float(tr_row.get('est_fees_eur', 0)):.2f} €")
                    
                    st.markdown("#### 📝 Text-Analyse")
                    st.write(f"**Setup-Typ:** {tr_row.get('setup_type', 'N/A')} (Master-Score: {tr_row.get('master_score', 'N/A')})")
                    
                    brutto_pnl = float(tr_row['pnl_eur']) + float(tr_row.get('est_fees_eur', 0))
                    kosten_pct = (float(tr_row.get('est_fees_eur', 0)) / brutto_pnl * 100) if brutto_pnl > 0 else 0.0
                    st.write(f"**Kosten-Check:** Die Gebührenbelastung betrug {kosten_pct:.1f}% des Bruttoertrags.")
                    
                    exit_rsn = str(tr_row.get('exit_reason', 'Unbekannt'))
                    if "Take Profit" in exit_rsn: disziplin = "🎯 Take Profit diszipliniert erreicht."
                    elif "Stop Loss" in exit_rsn: disziplin = "🛡️ Stop Loss griff planmäßig zum Kapitalschutz."
                    elif "Time-Stop" in exit_rsn: disziplin = "⏳ Time-Stop: Trade nach Ablauf der Zeitspanne ohne Momentum beendet."
                    else: disziplin = f"✋ {exit_rsn}"
                    st.write(f"**Disziplin-Urteil:** {disziplin}")
                    
                    st.write(f"**Notizen:** {tr_row.get('notes', 'Keine')}")
                    
        elif df_journal_filtered.empty:
            st.info("Noch keine Trades im Journal gespeichert.")

    # --- 5. STEUER- & JAHRESABSCHLUSS-EXPORT ---
        st.markdown("---")
        with st.expander("🏛️ Steuer- & Jahresabschluss-Export", expanded=False):
            df_closed_tax = df_j[df_j['status'] == 'CLOSED'].copy()
            if df_closed_tax.empty:
                st.info("Keine abgeschlossenen Trades für den Steuer-Export vorhanden.")
            else:
                def extract_year(d):
                    try: return datetime.datetime.strptime(str(d), "%d/%m/%Y %H:%M").year
                    except: 
                        try: return datetime.datetime.strptime(str(d), "%Y-%m-%d %H:%M").year
                        except: return None
                df_closed_tax['year'] = df_closed_tax['exit_date'].apply(extract_year)
                available_years = sorted([int(y) for y in df_closed_tax['year'].dropna().unique()], reverse=True)
                if not available_years: available_years = [datetime.datetime.now().year]
                
                c_tax1, c_tax2, c_tax3 = st.columns(3)
                with c_tax1:
                    tax_year = st.selectbox("Steuerjahr", available_years)
                with c_tax2:
                    default_jur = st.session_state.config.get("global_settings", {}).get("tax_jurisdiction", "DE")
                    idx_jur = 0 if default_jur == "DE" else 1
                    tax_jur = st.selectbox("Steuer-Domizil", ["Deutschland (§ 20 / Gewerbe)", "Schweiz (Vermögenssteuer / Payouts)"], index=idx_jur)
                with c_tax3:
                    tax_acc = st.selectbox("Konto auswerten", ["Alle Konten"] + list(acc_opts.keys()))
                
                if st.button("📊 Steuer-Report generieren", type="primary", use_container_width=True):
                    df_report, t_mets = calc_tax_report(df_j, tax_year, tax_jur, tax_acc, st.session_state.config.get("lab_accounts", {}))
                    if df_report.empty:
                        st.warning(f"Keine relevanten Buchungen für {tax_year} in der gewählten Konfiguration gefunden.")
                    else:
                        st.markdown(f"### 📈 Zusammenfassung (Steuerjahr {tax_year})")
                        mt1, mt2, mt3, mt4 = st.columns(4)
                        if t_mets.get("is_prop", False) and tax_acc != "Alle Konten": # Reines Prop-Firm Konto
                            mt1.metric("Summe Payouts", f"{t_mets['payouts']:,.2f} €")
                            mt2.metric("Challenge-Gebühren", f"-{t_mets['challenge_fees']:,.2f} €")
                            mt3.metric("Netto / Gewerbeertrag", f"{(t_mets['payouts'] - t_mets['challenge_fees']):,.2f} €")
                        else:
                            mt1.metric("Brutto-Gewinne", f"{t_mets['brutto_gewinn']:,.2f} €")
                            mt2.metric("Brutto-Verluste", f"-{t_mets['brutto_verlust']:,.2f} €")
                            mt3.metric("Transaktionskosten", f"-{t_mets['fees']:,.2f} €")
                            mt4.metric("Reingewinn (Netto)", f"{t_mets['netto']:,.2f} €")
                            
                        if tax_jur == "Deutschland (§ 20 / Gewerbe)" and t_mets["brutto_verlust"] > 20000:
                            st.info("ℹ️ **Rechtlicher Hinweis (JStG 2024):** Brutto-Verluste aus Termingeschäften übersteigen 20.000 €. Gemäß Jahressteuergesetz 2024 ist die vormalige Verlustverrechnungsbeschränkung (§ 20 Abs. 6 Satz 5 EStG a.F.) aufgehoben. Verluste sind uneingeschränkt steuerlich verrechenbar.")
                        if "Schweiz" in tax_jur:
                            st.info("ℹ️ **Steuer- & Deklarationshinweis Schweiz (Selbständiger Nebenerwerb / KS 36 ESTV):** Aktives Intraday-/Swing-Trading sowie Fremdkapital-Payouts erfüllen in der Praxis die Kriterien des gewerbsmässigen Wertschriftenhandels. Reingewinne unterliegen der ordentlichen Einkommenssteuer (Bund/Kanton/Gemeinde) und der AHV/IV/EO-Beitragspflicht. Sämtliche Verluste, Transaktionskosten und Challenge-Gebühren sind geschäftsmässig begründeter Aufwand und steuerlich voll abzugsfähig. Der Stichtagswert per 31.12. ist für die kantonale Vermögenssteuer massgebend.")    
                        st.markdown("**Steuerrelevante Buchungszeilen**")
                        st.dataframe(df_report[['id', 'account_name', 'exit_date', 'symbol', 'direction', 'setup_type', 'pnl_eur', 'est_fees_eur']], hide_index=True, use_container_width=True)
                        
                        csv_data = df_report.to_csv(index=False).encode('utf-8')
                        st.download_button("📥 Steuer-Export als CSV herunterladen", data=csv_data, file_name=f"steuer_export_{tax_year}.csv", mime="text/csv", use_container_width=True)

                        # --- 6. ADMIN MASTER-ANALYSE ---
        if st.session_state.role == "admin":
            st.markdown("---")
            with st.expander("🔬 Master-Analyse (Kollektive Trade-Logs)", expanded=False):
                st.info("🛡️ **Admin-Bereich:** Anonymisierte Aggregation aller Mandanten-Journale.")
                if st.button("📊 Kollektive Daten auswerten", type="primary", use_container_width=True):
                    all_closed = []
                    mandant_idx = 1
                    try:
                        for user_folder in os.listdir(USERS_DIR):
                            uf_path = os.path.join(USERS_DIR, user_folder)
                            if os.path.isdir(uf_path):
                                user_dfs = []
                                j_path = os.path.join(uf_path, "trade_journal.csv")
                                nc_j_path = os.path.join(uf_path, "netcup_trade_journal.csv")
                                for src_path in (j_path, nc_j_path):
                                    if os.path.exists(src_path):
                                        try:
                                            df_part = pd.read_csv(src_path)
                                            if not df_part.empty:
                                                user_dfs.append(df_part)
                                        except Exception:
                                            pass
                                if user_dfs:
                                    df_user = pd.concat(user_dfs, ignore_index=True)
                                    if 'id' in df_user.columns:
                                        df_user = df_user.drop_duplicates(subset=['id'], keep='last')
                                    if 'status' in df_user.columns:
                                        df_c = df_user[df_user['status'] == 'CLOSED'].copy()
                                        if not df_c.empty:
                                            df_c['pnl_eur'] = pd.to_numeric(df_c['pnl_eur'], errors='coerce').fillna(0.0)
                                            if 'r_multiple' in df_c.columns:
                                                df_c['r_multiple'] = pd.to_numeric(df_c['r_multiple'], errors='coerce')
                                            df_c['Mandant'] = f"Mandant {mandant_idx}"
                                            all_closed.append(df_c)
                                            mandant_idx += 1
                        
                        if all_closed:
                            df_master = pd.concat(all_closed, ignore_index=True)
                            
                            # Globale Metriken
                            total_trades = len(df_master)
                            wins = len(df_master[df_master['pnl_eur'] > 0])
                            winrate = (wins / total_trades) * 100 if total_trades > 0 else 0
                            gross_profit = df_master[df_master['pnl_eur'] > 0]['pnl_eur'].sum()
                            gross_loss = abs(df_master[df_master['pnl_eur'] <= 0]['pnl_eur'].sum())
                            pf = gross_profit / gross_loss if gross_loss > 0 else float('nan')
                            net_pnl = df_master['pnl_eur'].sum()
                            avg_r = df_master['r_multiple'].mean()
                            
                            st.markdown("### 🌍 Globale Performance-Metriken")
                            c_m1, c_m2, c_m3, c_m4 = st.columns(4)
                            c_m1.metric("Aggregierte Trades", total_trades)
                            c_m2.metric("Globale Winrate", f"{winrate:.1f} %")
                            c_m3.metric("Globaler Profit Factor", f"{pf:.2f}")
                            c_m4.metric("Ø R-Multiple", f"{avg_r:.2f} R")
                            st.metric("Netto PnL (Alle Mandanten)", f"{net_pnl:,.2f} €")
                            
                            # Setup Split
                            st.markdown("### 🧬 Analyse nach Setup-Typ")
                            df_master['Base_Setup'] = df_master['setup_type'].astype(str).apply(lambda x: 'Setup B (Trend)' if 'Trend' in x else 'Setup A (Reversal)')
                            
                            setup_stats = []
                            for setup_name, group in df_master.groupby('Base_Setup'):
                                s_total = len(group)
                                s_wins = len(group[group['pnl_eur'] > 0])
                                s_winrate = (s_wins / s_total) * 100 if s_total > 0 else 0
                                s_g_profit = group[group['pnl_eur'] > 0]['pnl_eur'].sum()
                                s_g_loss = abs(group[group['pnl_eur'] <= 0]['pnl_eur'].sum())
                                s_pf = s_g_profit / s_g_loss if s_g_loss > 0 else float('nan')
                                s_net = group['pnl_eur'].sum()
                                s_r = group['r_multiple'].mean()
                                
                                setup_stats.append({
                                    "Setup-Typ": setup_name, "Trades": s_total, "Winrate": f"{s_winrate:.1f}%", 
                                    "Profit Factor": f"{s_pf:.2f}", "Ø R-Multiple": f"{s_r:.2f} R", "Netto PnL": f"{s_net:,.2f} €"
                                })
                            
                            st.dataframe(pd.DataFrame(setup_stats), use_container_width=True, hide_index=True)
                            
                        else:
                            st.info("Keine geschlossenen Trades bei den Mandanten gefunden.")
                    except Exception as e:
                        st.error(f"Fehler bei der Aggregation: {e}")
            with st.expander("👥 Mandanten- & Benutzerverwaltung (Admin)", expanded=False):
                st.info("🛠️ **Verwaltung:** Benutzer sperren, Passwörter zurücksetzen oder Konten restlos löschen.")
                
                # 1. Mandanten-Übersichtstabelle
                user_list = []
                all_users = []
                for user_folder in os.listdir(USERS_DIR):
                    uf_path = os.path.join(USERS_DIR, user_folder)
                    if os.path.isdir(uf_path):
                        all_users.append(user_folder)
                        pf_path = os.path.join(uf_path, "user_profile.json")
                        u_role, u_chat, u_tos, u_active = "user", "", "Ausstehend", True
                        
                        if os.path.exists(pf_path):
                            with open(pf_path, "r", encoding="utf-8") as f:
                                p_data = json.load(f)
                                u_role = p_data.get("role", "user")
                                u_chat = p_data.get("telegram_chat_id", "")
                                u_tos = str(p_data.get("tos_accepted_at", "Ausstehend"))
                                u_active = p_data.get("is_active", True)
                                u_perms = p_data.get("permissions", {"can_swing": True, "can_prop": False, "can_fleet": False})
                        
                        u_chat_clean = str(u_chat).strip() if u_chat is not None else ""
                        if len(u_chat_clean) >= 4:
                            u_chat_display = f"Verknüpft (***{u_chat_clean[-4:]})"
                        else:
                            u_chat_display = "Nicht hinterlegt"

                        if u_role == "admin" or user_folder == "admin":
                            eff_perms = {"can_swing": True, "can_prop": True, "can_fleet": True}
                        else:
                            eff_perms = u_perms
                        
                        p_icons = []
                        if eff_perms.get("can_swing", False): p_icons.append("⚡ Swing")
                        if eff_perms.get("can_prop", False): p_icons.append("🎯 Prop")
                        if eff_perms.get("can_fleet", False): p_icons.append("🚀 Flotte")
                        p_str = " · ".join(p_icons) if p_icons else "⛔ Keine Tabs"

                        user_list.append({
                            "Benutzer": user_folder,
                            "Rolle": u_role,
                            "Status": "🟢 Aktiv" if u_active else "🔴 Gesperrt",
                            "Telegram Chat-ID": u_chat_display,
                            "TOS Akzeptiert": u_tos if u_tos != "None" else "Ausstehend",
                            "Befugnisse": p_str
                        })
                
                st.dataframe(pd.DataFrame(user_list), use_container_width=True, hide_index=True)
                st.markdown("---")
                
                # 2. 1-Klick Aktionen
                c_adm1, c_adm2 = st.columns([1, 2])
                with c_adm1:
                    target_user = st.selectbox("Nutzer auswählen:", sorted(all_users))
                
                with c_adm2:
                    if target_user:
                        is_admin_user = (target_user == "admin")
                        t_lock, t_perms, t_pw, t_del = st.tabs(["🔒 Status", "🛡️ Befugnisse", "🔑 Passwort", "🗑️ Löschen"])
                        
                        # Befugnisse (Permissions)
                        with t_perms:
                            if is_admin_user or (st.session_state.role == "admin" and target_user == st.session_state.username):
                                st.info("ℹ️ Der primäre Admin-Account besitzt immer volle Systembefugnisse (Swing, Prop-Desk, Flotten-Cockpit) und kann nicht eingeschränkt werden.")
                            else:
                                target_pf = os.path.join(USERS_DIR, target_user, "user_profile.json")
                                t_perms_data = {"can_swing": True, "can_prop": False, "can_fleet": False}
                                if os.path.exists(target_pf):
                                    with open(target_pf, "r", encoding="utf-8") as f:
                                        p_data = json.load(f)
                                        t_perms_data = p_data.get("permissions", t_perms_data)
                                
                                c_sw = st.checkbox("⚡ Swing-Scanner freischalten", value=t_perms_data.get("can_swing", True), key=f"perm_sw_{target_user}")
                                c_pr = st.checkbox("🎯 Prop-Desk freischalten", value=t_perms_data.get("can_prop", False), key=f"perm_pr_{target_user}")
                                c_fl = st.checkbox("🚀 Flotten-Cockpit freischalten", value=t_perms_data.get("can_fleet", False), key=f"perm_fl_{target_user}")
                                
                                if st.button("💾 Befugnisse speichern", use_container_width=True, key=f"btn_perms_{target_user}"):
                                    if os.path.exists(target_pf):
                                        with open(target_pf, "r", encoding="utf-8") as f:
                                            p_data = json.load(f)
                                        p_data["permissions"] = {"can_swing": c_sw, "can_prop": c_pr, "can_fleet": c_fl}
                                        with open(target_pf, "w", encoding="utf-8") as f:
                                            json.dump(p_data, f, indent=4)
                                        st.success(f"Befugnisse für {target_user} wurden aktualisiert!")
                                        st.rerun()

                        # Sperren / Entsperren
                        with t_lock:
                            if is_admin_user:
                                st.warning("Der Admin-Account kann nicht gesperrt werden.")
                            else:
                                target_pf = os.path.join(USERS_DIR, target_user, "user_profile.json")
                                t_active = True
                                if os.path.exists(target_pf):
                                    with open(target_pf, "r", encoding="utf-8") as f: 
                                        t_active = json.load(f).get("is_active", True)
                                
                                new_status = not t_active
                                btn_txt = "🔴 Zugang temporär sperren" if t_active else "🟢 Zugang wieder entsperren"
                                if st.button(btn_txt, use_container_width=True):
                                    if os.path.exists(target_pf):
                                        with open(target_pf, "r", encoding="utf-8") as f: p_data = json.load(f)
                                        p_data["is_active"] = new_status
                                        with open(target_pf, "w", encoding="utf-8") as f: json.dump(p_data, f, indent=4)
                                        st.success(f"Status von {target_user} wurde aktualisiert!")
                                        st.rerun()
                                        
                        # Passwort Reset
                        with t_pw:
                            new_adm_pw = st.text_input("Neues Passwort setzen:", type="password", key=f"pw_{target_user}")
                            if st.button("💾 Passwort überschreiben", use_container_width=True) and new_adm_pw:
                                if len(new_adm_pw) < 6:
                                    st.error("Mindestens 6 Zeichen erforderlich.")
                                else:
                                    with open(AUTH_FILE, "r", encoding="utf-8") as f: creds = json.load(f)
                                    creds[target_user] = hash_password(new_adm_pw)
                                    with open(AUTH_FILE, "w", encoding="utf-8") as f: json.dump(creds, f, indent=4)
                                    st.success(f"Passwort für {target_user} erfolgreich aktualisiert!")
                                    
                        # Restlos Löschen
                        with t_del:
                            if is_admin_user:
                                st.error("Der primäre Admin-Account darf nicht gelöscht werden.")
                            else:
                                st.warning(f"⚠️ Warnung: Dies löscht den Nutzer **{target_user}** und ALLE seine Daten (Trades, Einstellungen) unwiderruflich!")
                                del_confirm = st.checkbox(f"Ja, ich möchte {target_user} endgültig löschen.")
                                if st.button("🗑️ Konto restlos löschen", type="primary", use_container_width=True, disabled=not del_confirm):
                                    with open(AUTH_FILE, "r", encoding="utf-8") as f: creds = json.load(f)
                                    if target_user in creds: 
                                        del creds[target_user]
                                        with open(AUTH_FILE, "w", encoding="utf-8") as f: json.dump(creds, f, indent=4)
                                    
                                    tgt_dir = os.path.join(USERS_DIR, target_user)
                                    if os.path.exists(tgt_dir): 
                                        shutil.rmtree(tgt_dir)
                                        
                                    st.success(f"Benutzer {target_user} wurde restlos aus dem System getilgt.")
                                    st.rerun()

    # ==========================================
    # SUB-TAB 2: STRATEGIE-LABOR & OPTIMIZER
    # ==========================================
    with tab_lab_strat:
        c_strat_acc, _ = st.columns([1, 2])
        with c_strat_acc:
            st.info(f"**Aktives Konto (Strategie-Labor):** {active_acc['name']}")
        st.markdown("---")
        
        st.subheader("📋 Ticker-Verwaltung")
        
        c_search, c_btn = st.columns([3, 1])
        with c_search:
            sq_lab = st.text_input("Yahoo-Suche oder Freitext (Ticker hinzufügen):", key="search_lab_acc")
        suggestions_lab = []
        if sq_lab and len(sq_lab.strip()) >= 2:
            try:
                headers = {"User-Agent": "Mozilla/5.0"}
                resp = requests.get(f"https://query2.finance.yahoo.com/v1/finance/search?q={sq_lab.strip()}&quotesCount=5", headers=headers, timeout=3)
                if resp.status_code == 200:
                    for q in resp.json().get("quotes", []):
                        if "symbol" in q: suggestions_lab.append(f"{q['symbol']} - {q.get('longname', q.get('shortname', ''))}")
            except: pass
            
        chosen_lab = None
        if suggestions_lab:
            chosen_lab_raw = st.selectbox("Treffer:", suggestions_lab, key="sel_lab_acc")
            chosen_lab = chosen_lab_raw.split(" - ")[0]
            
        with c_btn:
            st.write(""); st.write("")
            if st.button("➕ Hinzufügen", use_container_width=True) and chosen_lab:
                if chosen_lab not in active_acc.get("tickers", []):
                    active_acc.setdefault("tickers", []).append(chosen_lab)
                    save_config(st.session_state.config); st.rerun()

        st.markdown("**⚡ Schnell-Import & Verwaltung**")
        i1, i2, i3, i4, i5 = st.columns(5)
        curr_tickers = active_acc.get("tickers", [])
        def add_with_sector_limit(current_tickers, new_tickers):
            sec_counts = {}
            for t in current_tickers:
                sec = "Standard"
                for tag_name, tag_data in st.session_state.config.get("scan_universes", {}).items():
                    if any(x["symbol"] == t for x in tag_data.get("tickers", [])): sec = tag_name; break
                sec_counts[sec] = sec_counts.get(sec, 0) + 1
            added, skipped = [], []
            for t in new_tickers:
                if t in current_tickers or t in added: continue
                sec = "Standard"
                for tag_name, tag_data in st.session_state.config.get("scan_universes", {}).items():
                    if any(x["symbol"] == t for x in tag_data.get("tickers", [])): sec = tag_name; break
                if sec_counts.get(sec, 0) < 2:
                    added.append(t)
                    sec_counts[sec] = sec_counts.get(sec, 0) + 1
                else: skipped.append(t)
            return added, skipped

        with i1:
            if st.button("📥 Aus Longterm-Watchlist importieren", use_container_width=True):
                new_t = [t["symbol"] for t in st.session_state.config.get("tickers", [])]
                added, skipped = add_with_sector_limit(curr_tickers, new_t)
                active_acc["tickers"] = curr_tickers + added
                if skipped: st.toast(f"⚠️ Übersprungen wegen Sektor-Limit (max. 2): {', '.join(skipped)}", icon="⚠️")
                if added: st.toast(f"✅ {len(added)} Ticker übernommen!", icon="📥")
                save_config(st.session_state.config); st.rerun()
        with i2:
            if st.button("📥 Aus Swing-Watchlist importieren", use_container_width=True):
                new_t = [t["symbol"] for t in st.session_state.config.get("screener_tickers", [])]
                added, skipped = add_with_sector_limit(curr_tickers, new_t)
                active_acc["tickers"] = curr_tickers + added
                if skipped: st.toast(f"⚠️ Übersprungen wegen Sektor-Limit (max. 2): {', '.join(skipped)}", icon="⚠️")
                if added: st.toast(f"✅ {len(added)} Ticker übernommen!", icon="📥")
                save_config(st.session_state.config); st.rerun()
        with i3:
            if st.button("📥 Aus aktuellem Swing-Scanner", use_container_width=True):
                if "scanner_results" in st.session_state and not st.session_state.scanner_results.empty:
                    new_t = st.session_state.scanner_results["Ticker"].tolist()
                    added, skipped = add_with_sector_limit(curr_tickers, new_t)
                    active_acc["tickers"] = curr_tickers + added
                    if skipped: st.toast(f"⚠️️ Übersprungen wegen Sektor-Limit (max. 2): {', '.join(skipped)}", icon="⚠️")
                    if added: st.toast(f"✅ {len(added)} Ticker übernommen!", icon="📥")
                    save_config(st.session_state.config); st.rerun()
                else: st.toast("Keine Scanner-Ergebnisse vorhanden.")
        with i4:
            if st.button("📥 Aus Prop-Kader importieren", use_container_width=True):
                new_t = [t["symbol"] for t in st.session_state.config.get("futures_tickers", []) if t.get("active", True)]
                added, skipped = add_with_sector_limit(curr_tickers, new_t)
                active_acc["tickers"] = curr_tickers + added
                if skipped: st.toast(f"⚠️ Übersprungen wegen Sektor-Limit (max. 2): {', '.join(skipped)}", icon="⚠️")
                if added: st.toast(f"✅ {len(added)} Ticker übernommen!", icon="📥")
                save_config(st.session_state.config); st.rerun()
        with i5:
            if st.button("🗑️ Alle Ticker leeren", use_container_width=True):
                active_acc["tickers"] = []
                save_config(st.session_state.config); st.rerun()
                
        if curr_tickers:
            sec_map_all = {}
            for tag_name, tag_data in st.session_state.config.get("scan_universes", {}).items():
                for x in tag_data.get("tickers", []):
                    if x["symbol"] not in sec_map_all: sec_map_all[x["symbol"]] = tag_name
            for t_fut in st.session_state.config.get("futures_tickers", []):
                if t_fut["symbol"] not in sec_map_all: sec_map_all[t_fut["symbol"]] = t_fut.get("asset_class", "Futures")
            
            df_t_list = []
            for t in curr_tickers:
                t_name = t
                for tag_name, tag_data in st.session_state.config.get("scan_universes", {}).items():
                    for x in tag_data.get("tickers", []):
                        if x["symbol"] == t:
                            t_name = x.get("name", t)
                            break
                if t_name == t:
                    for t_fut in st.session_state.config.get("futures_tickers", []):
                        if t_fut["symbol"] == t:
                            t_name = t_fut.get("name", t)
                            break
                df_t_list.append({"Löschen": False, "Ticker": t, "Name": t_name, "Sektor": sec_map_all.get(t, "Standard")})
                
            df_tk = pd.DataFrame(df_t_list)
            edited_tk = st.data_editor(df_tk, hide_index=True, use_container_width=True, disabled=["Ticker", "Name", "Sektor"], key=f"tk_ed_{active_acc['id']}")
            
            if st.button("🗑️ Ausgewählte Ticker löschen", type="primary"):
                to_delete = edited_tk[edited_tk["Löschen"] == True]["Ticker"].tolist()
                if to_delete:
                    active_acc["tickers"] = [t for t in curr_tickers if t not in to_delete]
                    save_config(st.session_state.config)
                    st.rerun()
        else:
            st.info("Keine Ticker für dieses Konto hinterlegt.")

        st.markdown("---")
        with st.expander("🎯 Basket-Pool Optimizer (Portfolio-Optimierung)", expanded=False):
            c_opt1, c_opt2 = st.columns([2, 1])
            with c_opt1:
                opt_source = st.selectbox("Datenbasis:", ["Aktuelle Konto-Ticker", "Ausgewählte Tags / Universen", "🔄 Kader-Challenge (Stammkader + Transfer-Kandidaten)"], key=f"opt_src_{active_acc['id']}")
                opt_tags = []
                scan_all_opt = False
                if opt_source == "Ausgewählte Tags / Universen":
                    scan_all_opt = st.checkbox("🌐 Alle Universen / Tags durchsuchen", value=False, key=f"opt_all_{active_acc['id']}")
                    if not scan_all_opt:
                        opt_tags = st.multiselect("Tags / Universen wählen:", list(st.session_state.config.get("scan_universes", {}).keys()), key=f"opt_tags_{active_acc['id']}")
            with c_opt2:
                current_kader_size = len(active_acc.get("tickers", []))
                if opt_source == "🔄 Kader-Challenge (Stammkader + Transfer-Kandidaten)":
                    if current_kader_size >= 10:
                        target_size = current_kader_size
                        st.info(f"🔒 Zielgröße fixiert auf {target_size} (One-In, One-Out)")
                    else:
                        target_size = st.slider("Aufbau-Zielgröße", min_value=max(2, current_kader_size + 1), max_value=20, value=max(10, current_kader_size + 1), key=f"opt_sz_{active_acc['id']}")
                        st.info(f"🏗️ Kader im Aufbau (aktuell {current_kader_size}). One-In, One-Out greift ab 10 Tickern.")
                else:
                    target_size = st.slider("Ziel-Poolgröße", min_value=2, max_value=20, value=max(5, current_kader_size), key=f"opt_sz_{active_acc['id']}")
            
            acc_prof_opt = active_acc.get("exit_profile", "prop_guard")
            acc_broker_opt = active_acc.get("broker_profile", "Fusion (0.10% / 0.05%)")
            st.info(f"ℹ️ **Aktive Kontoparameter:** Exit-Profil: `{acc_prof_opt}` | Broker: `{acc_broker_opt}`\n\n*(Matrix-Regel: Bei Krypto-Assets überschreibt die Krypto-DNA automatisch das Konto-Exit-Profil für weitere Stops!)*")
            transfer_cands = st.session_state.get("transfer_candidates", [])
            if transfer_cands:
                st.info(f"📌 **Vorgemerkte Transfer-Kandidaten aus Tab 2:** {', '.join(transfer_cands)}")
            else:
                st.caption("ℹ️ Keine Transfer-Kandidaten aus Tab 2 vorgemerkt.")            
            is_crypto_involved = False
            if opt_source == "Ausgewählte Tags / Universen":
                target_tags_check = list(st.session_state.config.get("scan_universes", {}).keys()) if scan_all_opt else opt_tags
                for tag in target_tags_check:
                    if "KRYPTO" in tag.upper() or "CRYPTO" in tag.upper():
                        is_crypto_involved = True
            else:
                check_list = active_acc.get("tickers", []) + st.session_state.get("transfer_candidates", [])
                if any(any(ext in str(t).upper() for ext in ["-USD", "-EUR", "-GBP", "-USDT", "-CHF", "BTC", "ETH", "SOL"]) for t in check_list):
                    is_crypto_involved = True
                    
            if is_crypto_involved and acc_prof_opt in ["commodity_scale", "apex_commodity_scale", "apex_lock", "prop_guard"]:
                st.warning("⚠️ **Hinweis:** Krypto-Assets sollten im Profil Home-Run Trend (private_alpha) optimiert werden, da enge Prop-Stops bei Krypto oft zu Whipsaw-Verlusten führen.")

            if st.button("🚀 Optimalen Basket berechnen", type="primary", use_container_width=True, key=f"opt_btn_{active_acc['id']}"):
                cand_tickers = []
                if opt_source == "Aktuelle Konto-Ticker":
                    cand_tickers = active_acc.get("tickers", [])
                elif opt_source == "🔄 Kader-Challenge (Stammkader + Transfer-Kandidaten)":
                    cand_tickers = list(set(active_acc.get("tickers", []) + st.session_state.get("transfer_candidates", [])))
                    st.session_state[f"opt_baseline_{active_acc['id']}"] = active_acc.get("tickers", [])
                else:
                    target_tags = list(st.session_state.config.get("scan_universes", {}).keys()) if scan_all_opt else opt_tags
                    for tag in target_tags:
                        for t in st.session_state.config.get("scan_universes", {}).get(tag, {}).get("tickers", []):
                            if t["symbol"] not in cand_tickers: cand_tickers.append(t["symbol"])
                
                if len(cand_tickers) < 2:
                    st.warning("⚠️ Die gewählte Datenbasis enthält zu wenige Ticker (Minimum: 2).")
                else:
                    progress_bar = st.progress(0)
                    status_text = st.empty()
                    
                    def opt_progress(current, total, msg=""):
                        pct = min(current / float(total), 1.0) if total > 0 else 0
                        progress_bar.progress(pct)
                        status_text.text(msg)
                    
                    with st.spinner("Berechnung läuft..."):
                        if "Apex" in acc_broker_opt or "CME" in acc_broker_opt: f_rate, s_rate = 0.00005, 0.0001
                        elif "FTMO" in acc_broker_opt or "Forex" in acc_broker_opt: f_rate, s_rate = 0.00003, 0.00002
                        elif "Bybit" in acc_broker_opt: f_rate, s_rate = 0.0006, 0.0002
                        elif "Fusion" in acc_broker_opt: f_rate, s_rate = 0.001, 0.0005
                        elif "Retail" in acc_broker_opt: f_rate, s_rate = 0.0149, 0.0015
                        elif "Aktien Broker" in acc_broker_opt or "Flat" in acc_broker_opt: f_rate, s_rate = 0.0005, 0.0005
                        else: f_rate, s_rate = 0.001, 0.0005
                        
                        sec_map_opt = {}
                        for tag_name, tag_data in st.session_state.config.get("scan_universes", {}).items():
                            for x in tag_data.get("tickers", []):
                                if x["symbol"] not in sec_map_opt: sec_map_opt[x["symbol"]] = tag_name
                                
                        try:
                            res = bte.optimize_basket_pool(
                                candidate_tickers=cand_tickers,
                                sector_map=sec_map_opt,
                                target_size=target_size,
                                years=active_acc.get("years", 5),
                                fee_rate=f_rate,
                                slippage=s_rate,
                                min_score=active_acc.get("min_score", 70),
                                account_size=active_acc.get("account_size", 10000.0),
                                risk_pct=active_acc.get("risk_pct", 1.0),
                                compounding=active_acc.get("compounding", "inactive"),
                                trailing_stop_mode=active_acc.get("trailing_stop", "active"),
                                mode=active_acc.get("mode", "walk_forward"),
                                exit_profile=acc_prof_opt,
                                progress_callback=opt_progress
                            )
                            st.session_state[f"opt_res_{active_acc['id']}"] = res
                            progress_bar.empty()
                            status_text.empty()
                        except Exception as e:
                            st.error(f"Fehler bei der Optimierung: {e}")

            opt_res_key = f"opt_res_{active_acc['id']}"
            if opt_res_key in st.session_state:
                res = st.session_state[opt_res_key]
                if "error" in res:
                    st.error(res["error"])
                else:
                    if res.get("warning_msg"):
                        st.warning(res["warning_msg"])
                    st.success("✅ Basket erfolgreich optimiert!")
                    skipped_tickers = res.get("skipped_tickers", {})
                    if skipped_tickers:
                        with st.expander(f"ℹ️ Nicht berücksichtigte Ticker ({len(skipped_tickers)})", expanded=False):
                            for s_sym, s_reason in skipped_tickers.items():
                                st.write(f"- **{s_sym}:** {s_reason}")
                    mets = res["metrics"]
                    st.markdown("### 📊 Erwartete Performance des Baskets")
                    mo1, mo2, mo3, mo4 = st.columns(4)
                    mo1.metric("Winrate", f"{mets.get('Winrate (%)', 0):.2f} %")
                    mo2.metric("Profit Factor", f"{mets.get('Profit Factor', 0):.2f}")
                    mo3.metric("Max Drawdown", f"{mets.get('Max Drawdown (€)', 0):.2f} €")
                    mo4.metric("Net PnL", f"{mets.get('Total Net PnL', 0):.2f} €")
                    
                    st.markdown("### 🧺 Zusammensetzung")
                    sec_map_disp = {}
                    for tag_name, tag_data in st.session_state.config.get("scan_universes", {}).items():
                        for x in tag_data.get("tickers", []):
                            if x["symbol"] not in sec_map_disp: sec_map_disp[x["symbol"]] = tag_name
                            
                    tk_disp = [{"Ticker": t, "Sektor": sec_map_disp.get(t, "Standard")} for t in res["best_basket"]]
                    st.dataframe(pd.DataFrame(tk_disp), use_container_width=True, hide_index=True)
                    if opt_source == "🔄 Kader-Challenge (Stammkader + Transfer-Kandidaten)":
                        baseline_kader = st.session_state.get(f"opt_baseline_{active_acc['id']}", [])
                        best_basket = res["best_basket"]
                        out_tickers = [t for t in baseline_kader if t not in best_basket]
                        in_tickers = [t for t in best_basket if t not in baseline_kader]
                        
                        st.markdown("### 🔄 Transfer-Empfehlung (One-In, One-Out)")
                        if not out_tickers and not in_tickers:
                            st.success("✅ **Kein Tausch nötig:** Dein bestehender Kader performt stabiler als die Neuzugänge!")
                        else:
                            st.info(f"💡 **Tausch-Empfehlung:** Ersetze **{', '.join(out_tickers)}** durch **{', '.join(in_tickers)}**.")
                    
                    if st.button("📥 Diesen Basket ins Konto übernehmen", type="primary", use_container_width=True, key=f"take_opt_{active_acc['id']}"):
                        active_acc["tickers"] = res["best_basket"]
                        save_config(st.session_state.config)
                        del st.session_state[opt_res_key]
                        st.toast("✅ Basket übernommen!")
                        st.rerun()

        with st.expander("🔬 Portfolio-Backtest & Validierung", expanded=False):
            acc_tax_lab = active_acc.get("tax_category", "private")
            if acc_tax_lab == "prop_firm":
                st.info("🏢 **Modus: Fremdkapital / Prop-Regulativ** (Intraday-Zwang & strikte Session-Filter aktiv)")
            else:
                st.info("👤 **Modus: Privates Vermögensdepot** (Overnight-Swings & dynamisches Trailing aktiv)")

            if st.button(f"▶️ Backtest für '{active_acc['name']}' ausführen", type="primary", use_container_width=True):
                if not active_acc.get("tickers"):
                    st.warning("⚠️ Bitte wähle zuerst Ticker aus!")
                else:
                    with st.spinner(f"Führe Portfolio-Backtest für {len(active_acc['tickers'])} Ticker aus..."):
                        try:
                            # --- 1. Intervall & Zeitraum ermitteln ---
                            has_intraday_assets = False
                            for tk in active_acc["tickers"]:
                                tk_u = str(tk).upper()
                                if "=F" in tk_u or "=X" in tk_u or any(x in tk_u for x in ["NQ", "CL", "GC", "ES", "YM", "RTY", "6E"]):
                                    has_intraday_assets = True
                                    break
                            
                            sim_interval = "1h" if has_intraday_assets else "1d"
                            sim_years = min(int(active_acc.get("years", 5)), 2) if has_intraday_assets else int(active_acc.get("years", 5))

                            # --- 2. Gebühren ermitteln ---
                            if "Apex" in active_acc["broker_profile"] or "Tradovate" in active_acc["broker_profile"] or "CME" in active_acc["broker_profile"]: f_rate, s_rate = 0.00005, 0.0001
                            elif "FTMO" in active_acc["broker_profile"] or "MetaTrader" in active_acc["broker_profile"] or "Forex" in active_acc["broker_profile"]: f_rate, s_rate = 0.00003, 0.00002
                            elif "Bybit" in active_acc["broker_profile"]: f_rate, s_rate = 0.0006, 0.0002
                            elif "Fusion" in active_acc["broker_profile"]: f_rate, s_rate = 0.001, 0.0005
                            elif "Retail" in active_acc["broker_profile"]: f_rate, s_rate = 0.0149, 0.0015
                            elif "Interactive" in active_acc["broker_profile"] or "Aktien Broker" in active_acc["broker_profile"] or "Flat" in active_acc["broker_profile"]: f_rate, s_rate = 0.0005, 0.0005
                            else: f_rate, s_rate = 0.001, 0.0005
                            
                            sec_map = {}
                            for t in active_acc["tickers"]:
                                sec = "Standard"
                                for tag, t_data in st.session_state.config.get("scan_universes", {}).items():
                                    if any(x["symbol"] == t for x in t_data.get("tickers", [])):
                                        sec = tag; break
                                if sec == "Standard":
                                    for t_fut in st.session_state.config.get("futures_tickers", []):
                                        if t_fut["symbol"] == t:
                                            sec = t_fut.get("asset_class", "Futures"); break
                                sec_map[t] = sec
                                
                            # --- 2.5 Poka-Yoke Gebühren-Schutzschild & Limits für Futures ---
                            has_futures = False
                            for tk in active_acc["tickers"]:
                                tk_u = str(tk).upper()
                                if "=F" in tk_u or any(x in tk_u for x in ["NQ", "CL", "GC", "ES", "YM", "RTY", "6E"]):
                                    has_futures = True
                                    break
                            
                            acc_tax_lab = active_acc.get("tax_category", "private")
                            
                            if has_futures:
                                f_rate, s_rate = 0.00005, 0.0001
                                m_cap = 2
                                if active_acc.get("exit_profile") in ("eod_futures", "EOD-Futures Prop-Desk (MFFU / Tradeify)"):
                                    d_loss = 0.0
                                elif acc_tax_lab == "prop_firm":
                                    bt_cap = float(active_acc.get("account_size", 50000.0))
                                    d_loss = float(active_acc.get("daily_loss") if active_acc.get("daily_loss") is not None else (bt_cap * 0.025))
                                else:
                                    d_loss = None
                            else:
                                m_cap = None
                                d_loss = None

                            # --- 3. Exit-Profil Mapping & Richtung ermitteln ---
                            stored_prof = active_acc.get("exit_profile", "")
                            profile_mapping = {
                                "Target-Lock Intraday (Apex)": "apex_lock",
                                "EOD-Futures Prop-Desk (MFFU / Tradeify)": "eod_futures",
                                "Home-Run Trend (Maximal-Alpha)": "private_alpha",
                                "Scale-Out Defensiv (Rohstoff-Swing)": "commodity_scale",
                                "Rohstoff-Runner (Privat-Alpha)": "commodity_alpha",
                                "Prop-Guard (Defensiv)": "prop_guard",
                                "Defensiv-Swing (Teilgewinn ab +1.0 R)": "defensive_swing",
                                "Forex Swing-Runner (FTMO)": "ftmo_swing"
                            }
                            
                            valid_internal_keys = ["apex_lock", "eod_futures", "private_alpha", "commodity_scale", "commodity_alpha", "prop_guard", "defensive_swing", "ftmo_swing"]
                            
                            if stored_prof in valid_internal_keys:
                                acc_exit_prof = stored_prof
                            elif stored_prof in profile_mapping:
                                acc_exit_prof = profile_mapping[stored_prof]
                            else:
                                acc_exit_prof = "prop_guard" if acc_tax_lab == "prop_firm" else "private_alpha"
                                
                            acc_direction = active_acc.get("direction", "both" if acc_exit_prof in ["prop_guard", "defensive_swing", "apex_lock", "eod_futures", "commodity_scale"] else "long")
                            bt_exit_profile = "apex_lock" if acc_exit_prof == "eod_futures" else acc_exit_prof
                                
                            # --- 4. Bereinigter Aufruf ---
                            trades = bte.run_portfolio_backtest(
                                active_acc["tickers"], sec_map, sim_years, f_rate, s_rate, 
                                active_acc.get("min_score", 60), active_acc["account_size"], active_acc["risk_pct"], 
                                active_acc.get("compounding", "inactive"), active_acc.get("trailing_stop", "active"), active_acc.get("mode", "walk_forward"),
                                exit_profile=bt_exit_profile, allowed_direction=acc_direction, interval=sim_interval,
                                max_contracts_cap=m_cap, daily_loss=d_loss
                            )
                            
                            if trades and len(trades) > 0:
                                metrics = bte.calculate_metrics(trades)
                            else:
                                metrics = {"Total Trades": 0, "Winrate (%)": 0.0, "Profit Factor": 0.0, "Total Net PnL": 0.0, "Max Drawdown (€)": 0.0, "Ø R-Multiple": 0.0}
                            active_acc["last_backtest"] = {
                                "timestamp": datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
                                "metrics": metrics,
                                "trades": trades
                            }
                            save_config(st.session_state.config)
                            st.success("✅ Backtest erfolgreich beendet und archiviert!")
                            st.rerun()
                        except Exception as e:
                            st.error(f"Fehler beim Backtest: {e}")

            if active_acc.get("last_backtest"):
                res = active_acc["last_backtest"]
                st.info(f"📅 Letzter Backtest: {res['timestamp']}")
                
                trades = res.get("trades", [])
                df_trades = pd.DataFrame(trades)
                
                if not df_trades.empty:
                    metrics_all = res["metrics"]
                    
                    is_trades = df_trades[~df_trades["is_oos"]].to_dict('records') if "is_oos" in df_trades else trades
                    oos_trades = df_trades[df_trades["is_oos"]].to_dict('records') if "is_oos" in df_trades else []
                    
                    empty_metrics = {"Total Trades": 0, "Winrate (%)": 0.0, "Profit Factor": 0.0, "Total Net PnL": 0.0, "Max Drawdown (€)": 0.0, "Ø R-Multiple": 0.0}
                    metrics_is = bte.calculate_metrics(is_trades) if (is_trades and len(is_trades) > 0) else empty_metrics
                    metrics_oos = bte.calculate_metrics(oos_trades) if (oos_trades and len(oos_trades) > 0) else empty_metrics
                    
                    st.markdown("### 1. Gesamtergebnisse (Gesamtzeitraum)")
                    m1_b, m2_b, m3_b, m4_b = st.columns(4)
                    m1_b.metric("Total Trades", f"{metrics_all.get('Total Trades', 0)}", "Gesamt (IS + OOS)", delta_color="off")
                    m2_b.metric("Winrate", f"{metrics_all.get('Winrate (%)', 0):.2f} %")
                    m3_b.metric("Profit Factor", f"{metrics_all.get('Profit Factor', 0):.2f}")
                    m4_b.metric("Net PnL", f"{metrics_all.get('Total Net PnL', 0):.2f} €")
                    
                    c_ex1, c_ex2 = st.columns(2)
                    c_ex1.metric("Max Drawdown", f"{metrics_all.get('Max Drawdown (€)', 0):.2f} €")
                    c_ex2.metric("Ø R-Multiple", f"{metrics_all.get('Ø R-Multiple', 0):.2f} R")

                    st.markdown("### 2. In-Sample vs. Out-of-Sample (Vergleich)")
                    c_is, c_oos = st.columns(2)
                    with c_is:
                        st.markdown("**🔬 In-Sample (Training)**")
                        st.write(f"- Trades: {metrics_is.get('Total Trades', 0)}")
                        st.write(f"- Winrate: {metrics_is.get('Winrate (%)', 0):.2f} %")
                        st.write(f"- Profit Factor: {metrics_is.get('Profit Factor', 0):.2f}")
                        st.write(f"- Net PnL: {metrics_is.get('Total Net PnL', 0):.2f} €")
                    with c_oos:
                        st.markdown("**🚀 Out-of-Sample (Validierung)**")
                        st.write(f"- Trades: {metrics_oos.get('Total Trades', 0)}")
                        st.write(f"- Winrate: {metrics_oos.get('Winrate (%)', 0):.2f} %")
                        st.write(f"- Profit Factor: {metrics_oos.get('Profit Factor', 0):.2f}")
                        st.write(f"- Net PnL: {metrics_oos.get('Total Net PnL', 0):.2f} €")

                    st.markdown("### 3. Equity-Kurve & Drawdown (Gesamtverlauf)")
                    df_all_curve = df_trades.copy()
                    if not df_all_curve.empty:
                        df_all_curve['cum_pnl'] = df_all_curve['net_pnl'].cumsum()
                        df_all_curve['equity'] = active_acc["account_size"] + df_all_curve['cum_pnl']
                        df_all_curve['peak'] = df_all_curve['equity'].cummax()
                        df_all_curve['drawdown_pct'] = np.where(df_all_curve['peak'] != 0, ((df_all_curve['equity'] - df_all_curve['peak']) / df_all_curve['peak']) * 100, 0.0)
                        
                        fig_eq = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08, row_heights=[0.7, 0.3])
                        fig_eq.add_trace(go.Scatter(x=df_all_curve.index, y=df_all_curve['equity'], name="Equity (€)", line=dict(color='#2ca02c', width=2)), row=1, col=1)
                        
                        fig_eq.add_trace(go.Scatter(x=df_all_curve.index, y=df_all_curve['drawdown_pct'], name="Drawdown (%)", fill='tozeroy', fillcolor='rgba(214, 39, 40, 0.3)', line=dict(color='#d62728', width=1)), row=2, col=1)
                        
                        fig_eq.update_layout(height=500, margin=dict(l=20, r=20, t=30, b=20), hovermode="x unified", showlegend=False)
                        st.plotly_chart(fig_eq, use_container_width=True)
                    if "window" in df_trades and df_trades["window"].nunique() > 1:

                        st.markdown("### 4. Walk-Forward-Fenster (Übersicht)")
                        wf_data = []
                        for window in df_trades["window"].unique():
                            w_oos = df_trades[(df_trades["window"] == window) & (df_trades["is_oos"])]
                            if not w_oos.empty:
                                w_met = bte.calculate_metrics(w_oos.to_dict('records'))
                                wf_data.append({
                                    "Fenster": window, 
                                    "Trades": w_met.get('Total Trades', 0),
                                    "Winrate": f"{w_met.get('Winrate (%)', 0):.1f} %",
                                    "Profit Factor": f"{w_met.get('Profit Factor', 0):.2f}",
                                    "Net PnL": f"{w_met.get('Total Net PnL', 0):.2f} €"
                                })
                        if wf_data:
                            st.dataframe(pd.DataFrame(wf_data), use_container_width=True, hide_index=True)
                            
                    with st.expander("📝 Alle Trades anzeigen"):
                        st.dataframe(df_trades, use_container_width=True)
                else:
                    st.write("Keine Trades ausgelöst.")
            else:
                st.info("Noch kein Backtest für dieses Konto gespeichert.")
#endregion

#region TAB 5 UI (Flotten-Cockpit Basis)
tab_fleet = tab_dict.get("fleet", DummyTabContext())
with tab_fleet:
    if "fleet" not in tab_dict: raise StopIteration
    _fleet_fragment_dec = getattr(st, "fragment", None) or getattr(st, "experimental_fragment", None) or (lambda fn: fn)

    @_fleet_fragment_dec
    def _render_fleet_cockpit_fragment():
        snapshot_path = get_user_file("fleet_snapshot.json")
        snapshot_mode = "FALLBACK"
        snapshot_age_str = ""
        snapshot_stand_str = ""
        snapshot = {}
    
        # 1. Multi-Tenant Reader & Stale-Status (Kein pauschales Löschen)
        if os.path.exists(snapshot_path):
            try:
                if os.path.getsize(snapshot_path) == 0:
                    raise ValueError("Empty file")
                with open(snapshot_path, "r", encoding="utf-8") as f:
                    snapshot = json.load(f)
            
                if not isinstance(snapshot, dict):
                    raise ValueError("Invalid JSON structure")
                
                updated_at_str = snapshot.get("updated_at")
                if not updated_at_str:
                    raise ValueError("Missing updated_at timestamp")
                
                updated_at_str = str(updated_at_str).replace("Z", "+00:00")
                snap_time = datetime.datetime.fromisoformat(updated_at_str)
                if snap_time.tzinfo is None:
                    snap_time = snap_time.replace(tzinfo=datetime.timezone.utc)
                try:
                    snapshot_stand_str = snap_time.astimezone(zoneinfo.ZoneInfo("Europe/Berlin")).strftime("%H:%M:%S MEZ")
                except Exception:
                    snapshot_stand_str = snap_time.astimezone().strftime("%H:%M:%S Lokal")
            
                age_seconds = (datetime.datetime.now(datetime.timezone.utc) - snap_time).total_seconds()
            
                if age_seconds <= 120.0:
                    snapshot_mode = "LIVE"
                else:
                    snapshot_mode = "STALE"
                    if age_seconds < 3600:
                        snapshot_age_str = f"vor {int(age_seconds // 60)} Min."
                    else:
                        snapshot_age_str = f"vor {int(age_seconds // 3600)} Std. {int((age_seconds % 3600) // 60)} Min."
            except Exception:
                try:
                    os.remove(snapshot_path)
                except OSError:
                    pass
                snapshot_mode = "FALLBACK"
                snapshot = {}
            
        def _safe_float(val, default=0.0):
            try:
                if val is None or pd.isna(val):
                    return default
                return float(val)
            except (TypeError, ValueError):
                return default

        def _parse_optional_float(val):
            try:
                if val is None or pd.isna(val):
                    return None
                f_val = float(val)
                if pd.isna(f_val) or not np.isfinite(f_val):
                    return None
                return f_val
            except (TypeError, ValueError):
                return None

        # 2. Strikte Netcup-Hoheit (Prop-Desks) & Hybride Privatkonten
        fleet_accounts = {}
        used_snap_keys = set()
        snap_accs = dict(snapshot.get("accounts", {})) if (snapshot_mode in ["LIVE", "STALE"] and isinstance(snapshot.get("accounts"), dict)) else {}
        if snapshot_mode in ["LIVE", "STALE"] and isinstance(snapshot.get("darwinex"), dict) and "darwinex" not in snap_accs:
            dwx_root = snapshot.get("darwinex")
            if "account_id" in dwx_root:
                snap_accs["darwinex"] = dwx_root
            elif isinstance(dwx_root.get("accounts"), dict):
                dwx_sub = dwx_root["accounts"]
                if isinstance(dwx_sub.get("darwinex"), dict):
                    snap_accs["darwinex"] = dwx_sub["darwinex"]
                else:
                    for dk, dv in dwx_sub.items():
                        if isinstance(dv, dict) and (
                            "darwinex" in str(dk).lower()
                            or "darwinex" in str(dv.get("account_type", "")).lower()
                            or "darwinex" in str(dv.get("account_name", "")).lower()
                        ):
                            snap_accs["darwinex"] = dv
                            break

        if snapshot_mode in ["LIVE", "STALE"] and snap_accs:
            for s_k, s_a in snap_accs.items():
                if not isinstance(s_a, dict):
                    continue
                cls_probe = " ".join([
                    str(s_a.get("account_type", "")),
                    str(s_a.get("exit_profile", "")),
                    str(s_a.get("account_name", "")),
                    str(s_k)
                ]).lower()

                if any(kw in cls_probe for kw in ("eod_futures", "eod", "mffu", "tradeify")):
                    a_class = "eod_futures"
                    def_currency = "USD"
                elif "apex" in cls_probe:
                    a_class = "apex"
                    def_currency = "USD"
                elif "darwinex" in cls_probe:
                    a_class = "darwinex"
                    def_currency = "EUR"
                elif "ftmo" in cls_probe:
                    a_class = "ftmo"
                    def_currency = "EUR"
                else:
                    continue

                raw_cap = s_a.get("account_size")
                if _safe_float(raw_cap, 0.0) <= 0.0:
                    raw_cap = s_a.get("capital")
                start_cap = _safe_float(raw_cap, 50000.0)
                if start_cap <= 0.0:
                    start_cap = 50000.0

                if a_class == "eod_futures":
                    def_daily, def_trail = 0.0, start_cap * 0.03
                elif a_class == "apex":
                    def_daily, def_trail = start_cap * 0.025, start_cap * 0.05
                elif a_class == "darwinex":
                    def_daily, def_trail = 0.0, start_cap * 0.10
                else:
                    def_daily, def_trail = start_cap * 0.05, start_cap * 0.10

                raw_dl = s_a.get("daily_loss_limit")
                if raw_dl is None:
                    raw_dl = s_a.get("daily_loss")
                if raw_dl is not None:
                    dl_parsed = _safe_float(raw_dl, def_daily)
                    daily_loss = 0.0 if (a_class in ("eod_futures", "darwinex") and dl_parsed <= 0.0) else (dl_parsed if dl_parsed > 0.0 else def_daily)
                else:
                    daily_loss = def_daily

                raw_mdd = s_a.get("max_dd_limit")
                if _safe_float(raw_mdd, 0.0) <= 0.0:
                    raw_mdd = s_a.get("max_trailing_dd")
                if _safe_float(raw_mdd, 0.0) <= 0.0:
                    raw_mdd = s_a.get("trail_dd")
                trail_dd = _safe_float(raw_mdd, def_trail)
                if trail_dd <= 0.0:
                    trail_dd = def_trail

                currency = str(s_a.get("currency", "")).strip() or def_currency
                acc_name = str(s_a.get("account_name", "")).strip() or str(s_k)
                broker_acc_id = str(s_a.get("account_id", "")).strip()
                equity_val = _safe_float(s_a.get("equity"), start_cap)
                balance_val = _safe_float(s_a.get("balance"), equity_val)
                daily_pnl_val = _safe_float(s_a.get("daily_pnl"), 0.0)
                unrealized_opt = _parse_optional_float(s_a.get("unrealized_pnl")) if "unrealized_pnl" in s_a else None
                unrealized_pnl_val = unrealized_opt if unrealized_opt is not None else (equity_val - balance_val)
                realized_opt = _parse_optional_float(s_a.get("realized_daily_pnl")) if "realized_daily_pnl" in s_a else None
                realized_daily_pnl_val = realized_opt if realized_opt is not None else (daily_pnl_val - unrealized_pnl_val)
                daily_buf_val = _safe_float(s_a.get("daily_buffer"), daily_loss)
                max_dd_buf_val = _safe_float(s_a.get("max_dd_buffer"), trail_dd)
                hwm_val = _safe_float(s_a.get("high_watermark"), max(start_cap, equity_val))
                exec_mode_val = str(s_a.get("execution_mode", "")).strip() or "CO_PILOT"
                risk_gear_val = str(s_a.get("risk_gear", "")).strip() or "EVAL_TURBO"
                raw_fixed_risk = _safe_float(s_a.get("fixed_risk_pct"), 0.0)
                fixed_risk_pct_val = raw_fixed_risk if raw_fixed_risk > 0.0 else 0.50
                tks = s_a.get("tickers") if isinstance(s_a.get("tickers"), list) else (s_a.get("whitelist") if isinstance(s_a.get("whitelist"), list) else [])

                acc_id = f"snap_{s_k}"
                used_snap_keys.add(s_k)
                fleet_accounts[acc_id] = {
                    "id": acc_id,
                    "name": acc_name,
                    "broker_account_id": broker_acc_id,
                    "class": a_class,
                    "risk_gear": risk_gear_val,
                    "fixed_risk_pct": fixed_risk_pct_val,
                    "start_cap": start_cap,
                    "daily_loss": daily_loss,
                    "trail_dd": trail_dd,
                    "currency": currency,
                    "execution_mode": exec_mode_val,
                    "tickers": tks,
                    "equity": equity_val,
                    "balance": balance_val,
                    "daily_pnl": daily_pnl_val,
                    "realized_daily_pnl": realized_daily_pnl_val,
                    "unrealized_pnl": unrealized_pnl_val,
                    "daily_buffer": daily_buf_val,
                    "max_dd_buffer": max_dd_buf_val,
                    "high_watermark": hwm_val,
                    "snapshot_mode": snapshot_mode,
                    "broker_connected": bool(s_a.get("live_connected", False)),
                    "snap_data": s_a
                }

        # Private Depots & Swing-Konten (Hybrid-fähig: Snapshot-Match oder lokales Hetzner-Journal)
        config_accounts = st.session_state.config.get("lab_accounts", {})
        for acc_id, a_data in config_accounts.items():
            if str(a_data.get("tax_category", "")).lower() != "private":
                continue
            start_cap = _safe_float(a_data.get("account_size", a_data.get("capital")), 10000.0)
            fa_priv = {
                "id": acc_id,
                "name": a_data.get("name", "Unknown"),
                "broker_account_id": str(a_data.get("broker_account_id", "")).strip(),
                "class": "private",
                "risk_gear": a_data.get("risk_gear", "EVAL_TURBO"),
                "start_cap": start_cap,
                "daily_loss": 0.0,
                "trail_dd": 0.0,
                "currency": "EUR",
                "execution_mode": a_data.get("execution_mode", "CO_PILOT"),
                "tickers": a_data.get("tickers", []),
                "equity": start_cap,
                "balance": start_cap,
                "daily_pnl": 0.0,
                "realized_daily_pnl": 0.0,
                "unrealized_pnl": 0.0,
                "daily_buffer": 0.0,
                "max_dd_buffer": 0.0,
                "high_watermark": start_cap,
                "snapshot_mode": "FALLBACK",
                "broker_connected": False
            }

            if snapshot_mode in ["LIVE", "STALE"] and snap_accs:
                matched_priv_snap = None
                if fa_priv["broker_account_id"]:
                    for s_k, s_a in snap_accs.items():
                        if s_k not in used_snap_keys and isinstance(s_a, dict) and str(s_a.get("account_id", "")).strip().lower() == fa_priv["broker_account_id"].lower():
                            matched_priv_snap = (s_k, s_a)
                            break
                if not matched_priv_snap:
                    for s_k, s_a in snap_accs.items():
                        if s_k not in used_snap_keys and isinstance(s_a, dict) and str(s_a.get("account_name", "")).strip().lower() == fa_priv["name"].lower():
                            matched_priv_snap = (s_k, s_a)
                            break
                if matched_priv_snap:
                    s_k_p, s_a_p = matched_priv_snap
                    used_snap_keys.add(s_k_p)
                    fa_priv["snap_data"] = s_a_p
                    fa_priv["snapshot_mode"] = snapshot_mode
                    fa_priv["equity"] = _safe_float(s_a_p.get("equity"), fa_priv["equity"])
                    fa_priv["balance"] = _safe_float(s_a_p.get("balance"), fa_priv["equity"])
                    fa_priv["daily_pnl"] = _safe_float(s_a_p.get("daily_pnl"), 0.0)
                    priv_unrealized_opt = _parse_optional_float(s_a_p.get("unrealized_pnl")) if "unrealized_pnl" in s_a_p else None
                    fa_priv["unrealized_pnl"] = priv_unrealized_opt if priv_unrealized_opt is not None else (fa_priv["equity"] - fa_priv["balance"])
                    priv_realized_opt = _parse_optional_float(s_a_p.get("realized_daily_pnl")) if "realized_daily_pnl" in s_a_p else None
                    fa_priv["realized_daily_pnl"] = priv_realized_opt if priv_realized_opt is not None else (fa_priv["daily_pnl"] - fa_priv["unrealized_pnl"])
                    fa_priv["broker_connected"] = bool(s_a_p.get("live_connected", False))
                    if str(s_a_p.get("currency", "")).strip():
                        fa_priv["currency"] = str(s_a_p.get("currency", "")).strip()

            fleet_accounts[acc_id] = fa_priv

        fx_usd_eur = _safe_float(get_fx_rate("$", "EUR"), 1.0)
        fx_usd_eur = fx_usd_eur if fx_usd_eur > 0 else 1.0

        # 3. Offene Trades zuordnen (Prop-Desks primär aus Snapshot open_positions + Netcup-Journal Anreicherung; Privat aus lokalem Journal)
        open_trades_fleet = {acc_id: [] for acc_id in fleet_accounts}
        assigned_private_trades = {acc_id: [] for acc_id, fa in fleet_accounts.items() if fa["class"] == "private"}

        def _norm_id_str(val):
            if val is None:
                return ""
            try:
                if pd.isna(val):
                    return ""
            except (TypeError, ValueError):
                pass
            s = str(val).strip()
            if not s or s.lower() == "nan":
                return ""
            if s.endswith(".0"):
                try:
                    f_v = float(s)
                    if f_v.is_integer():
                        return str(int(f_v))
                except (TypeError, ValueError):
                    pass
            return s

        def _normalize_pos_dir(raw_d):
            s = str(raw_d or "").strip().upper()
            if s in ("LONG", "BUY", "0", "POSITION_TYPE_BUY"):
                return "Long"
            if s in ("SHORT", "SELL", "1", "POSITION_TYPE_SELL"):
                return "Short"
            return str(raw_d or "N/A").strip() or "N/A"

        def _first_valid_float(d, keys, default=0.0, require_positive=False):
            for k in keys:
                if k in d:
                    v = _parse_optional_float(d.get(k))
                    if v is not None and (not require_positive or v > 0.0):
                        return v
            return default

        def _norm_fleet_symbol(raw_sym):
            s = str(raw_sym or "").strip().upper()
            if not s or s == "NAN":
                return ""
            micro = normalize_futures_micro_symbol(s)
            if micro:
                return micro
            base = s.split()[0]
            base = base.replace("=F", "").replace("=X", "").replace("/", "").replace("_", "")
            if "." in base:
                prefix = base.split(".")[0]
                if len(prefix) == 6 and prefix.isalpha():
                    base = prefix
            micro2 = normalize_futures_micro_symbol(base)
            if micro2:
                return micro2
            if len(base) >= 5 and base[-1].isdigit():
                for root_cand in ("MNQ", "MCL", "MGC", "M6E", "MES", "MYM", "M2K", "NQ", "CL", "GC", "6E", "ES", "YM", "RTY"):
                    if base.startswith(root_cand) and len(base) > len(root_cand) and base[len(root_cand)] in "FGHJKMNQUVXZ":
                        rest_digits = base[len(root_cand) + 1:]
                        if rest_digits.isdigit():
                            m_cand = normalize_futures_micro_symbol(root_cand)
                            return m_cand if m_cand else root_cand
            fx_ccys = {"EUR", "USD", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD"}
            if len(base) > 6 and base[:6].isalpha():
                if base[:3] in fx_ccys and base[3:6] in fx_ccys:
                    return base[:6]
            return base

        def _calc_deterministic_risk_eur(raw_sym, pos_dir, entry_p, sl_p, qty, fx_rate_usd_eur):
            if sl_p <= 0.0 or entry_p <= 0.0 or qty <= 0.0:
                return 0.0
            if pos_dir == "Long":
                stop_dist = entry_p - sl_p
            elif pos_dir == "Short":
                stop_dist = sl_p - entry_p
            else:
                return 0.0
            if stop_dist <= 0.0:
                return 0.0
            sym_u = str(raw_sym or "").strip().upper()
            norm_sym = _norm_fleet_symbol(sym_u)
            micro_sym = normalize_futures_micro_symbol(sym_u) or normalize_futures_micro_symbol(norm_sym)
            eff_sym = micro_sym if micro_sym else norm_sym
            fx_ccys = {"EUR", "USD", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD"}
            is_forex_sym = (
                (not micro_sym)
                and (
                    sym_u.endswith("=X")
                    or "DX-Y" in sym_u
                    or (len(eff_sym) == 6 and eff_sym[:3] in fx_ccys and eff_sym[3:6] in fx_ccys)
                )
            )
            if is_forex_sym:
                eff_dist = _safe_float(get_effective_forex_risk_pts(eff_sym, stop_dist, sl_p, fx_rate_usd_eur), stop_dist)
                pv = _safe_float(get_point_value(eff_sym), 0.0)
                if pv <= 1.0:
                    pv = _safe_float(get_point_value(f"{eff_sym}=X"), 100000.0)
            else:
                eff_dist = stop_dist
                pv = _safe_float(get_point_value(eff_sym), 0.0)
                if pv <= 0.0:
                    pv = _safe_float(get_point_value(sym_u), 1.0)
            return max(0.0, round(eff_dist * qty * pv * fx_rate_usd_eur, 2))

        netcup_journal_path = get_user_file("netcup_trade_journal.csv")
        df_netcup_j = pd.DataFrame()
        if os.path.exists(netcup_journal_path):
            try:
                df_netcup_j = pd.read_csv(netcup_journal_path, encoding="utf-8-sig")
            except Exception:
                df_netcup_j = pd.DataFrame()

        netcup_darwinex_journal_path = get_user_file("netcup_darwinex_trade_journal.csv")
        df_darwinex_j = pd.DataFrame()
        if os.path.exists(netcup_darwinex_journal_path):
            try:
                df_darwinex_j = pd.read_csv(netcup_darwinex_journal_path, encoding="utf-8-sig")
            except Exception:
                df_darwinex_j = pd.DataFrame()

        nc_rows_by_id = {}
        nc_open_rows = []
        df_nc_open = pd.DataFrame()
        if not df_netcup_j.empty:
            has_id_col = "id" in df_netcup_j.columns
            has_status_col = "status" in df_netcup_j.columns
            if has_id_col:
                for r_idx, r in df_netcup_j.iterrows():
                    rid = _norm_id_str(r.get("id"))
                    if rid:
                        nc_rows_by_id[rid] = (("nc", r_idx), r.to_dict())
            if has_status_col:
                df_nc_open = df_netcup_j[df_netcup_j["status"].astype(str).str.upper() == "OPEN"]
                for r_idx, r in df_nc_open.iterrows():
                    r_dict = r.to_dict()
                    rid = _norm_id_str(r_dict.get("id")) if has_id_col else ""
                    if rid:
                        nc_rows_by_id[rid] = (("nc", r_idx), r_dict)
                    nc_open_rows.append((
                        ("nc", r_idx),
                        r_dict,
                        _norm_fleet_symbol(r_dict.get("symbol", "")),
                        str(r_dict.get("account_name", "")).strip().lower(),
                        _norm_id_str(r_dict.get("account_id", "")).lower(),
                        _normalize_pos_dir(r_dict.get("direction", "")),
                    ))

        df_dwx_open = pd.DataFrame()
        if not df_darwinex_j.empty:
            dwx_has_id_col = "id" in df_darwinex_j.columns
            dwx_has_status_col = "status" in df_darwinex_j.columns
            if dwx_has_id_col:
                for r_idx, r in df_darwinex_j.iterrows():
                    rid = _norm_id_str(r.get("id"))
                    if rid and rid not in nc_rows_by_id:
                        nc_rows_by_id[rid] = (("dwx", r_idx), r.to_dict())
            if dwx_has_status_col:
                df_dwx_open = df_darwinex_j[df_darwinex_j["status"].astype(str).str.upper() == "OPEN"]
                for r_idx, r in df_dwx_open.iterrows():
                    r_dict = r.to_dict()
                    rid = _norm_id_str(r_dict.get("id")) if dwx_has_id_col else ""
                    if rid and rid not in nc_rows_by_id:
                        nc_rows_by_id[rid] = (("dwx", r_idx), r_dict)
                    dwx_acc_id_l = (_norm_id_str(r_dict.get("broker_account_id")) or _norm_id_str(r_dict.get("account_id"))).lower()
                    nc_open_rows.append((
                        ("dwx", r_idx),
                        r_dict,
                        _norm_fleet_symbol(r_dict.get("symbol", "")),
                        str(r_dict.get("account_name", "")).strip().lower(),
                        dwx_acc_id_l,
                        _normalize_pos_dir(r_dict.get("direction", "")),
                    ))

        prop_ids = [aid for aid, fa in fleet_accounts.items() if fa["class"] in ["ftmo", "apex", "eod_futures", "darwinex"]]
        snap_pos_prop_ids = []
        fallback_prop_ids = []
        for acc_id in prop_ids:
            fa = fleet_accounts[acc_id]
            snap_d = fa.get("snap_data")
            if fa.get("snapshot_mode") in ["LIVE", "STALE"] and isinstance(snap_d, dict) and isinstance(snap_d.get("open_positions"), list):
                snap_pos_prop_ids.append(acc_id)
            else:
                fallback_prop_ids.append(acc_id)

        used_nc_indices = set()
        for acc_id in snap_pos_prop_ids:
            fa = fleet_accounts[acc_id]
            snap_open_pos = fa.get("snap_data", {}).get("open_positions", [])
            acc_name_l = fa["name"].strip().lower()
            broker_id_l = fa["broker_account_id"].strip().lower()
            for pos in snap_open_pos:
                if not isinstance(pos, dict):
                    continue
                pos_sym = str(pos.get("symbol") or pos.get("instrument") or "N/A").strip()
                pos_sym_norm = _norm_fleet_symbol(pos_sym)
                pos_dir = _normalize_pos_dir(pos.get("direction") or pos.get("side") or pos.get("type"))
                pos_qty = abs(_first_valid_float(pos, ("position_size", "qty", "volume", "quantity", "size"), 0.0, require_positive=False))
                pos_entry = _first_valid_float(pos, ("entry_price", "price_open", "avg_price", "open_price"), 0.0, require_positive=True)
                pos_sl = _first_valid_float(pos, ("current_sl", "sl", "sl_price", "stop_loss"), 0.0, require_positive=True)
                pos_live_price = _first_valid_float(pos, ("price_current", "current_price", "price", "market_price", "last_price"), 0.0, require_positive=True)

                pos_ids = []
                for id_k in ("id", "ticket", "position_id", "trade_id", "order_id", "broker_ticket", "position_ticket"):
                    pid = _norm_id_str(pos.get(id_k))
                    if pid and pid not in pos_ids:
                        pos_ids.append(pid)

                j_match = None
                j_match_idx = None
                for cand_pid in pos_ids:
                    if cand_pid in nc_rows_by_id:
                        j_match_idx, j_match = nc_rows_by_id[cand_pid]
                        break

                if j_match is None and nc_open_rows and pos_sym_norm:
                    fallback_cand = None
                    for r_idx, r_dict, r_sym_norm, r_acc_l, r_acc_id_l, r_dir in nc_open_rows:
                        if r_idx in used_nc_indices or r_sym_norm != pos_sym_norm:
                            continue
                        acc_matches = (
                            (acc_name_l and r_acc_l == acc_name_l)
                            or (broker_id_l and (r_acc_l == broker_id_l or r_acc_id_l == broker_id_l))
                            or (fa["class"] == "darwinex" and isinstance(r_idx, tuple) and r_idx[0] == "dwx")
                        )
                        if not acc_matches:
                            continue
                        if pos_dir in ("Long", "Short") and r_dir == pos_dir:
                            j_match_idx, j_match = r_idx, r_dict
                            break
                        if fallback_cand is None:
                            fallback_cand = (r_idx, r_dict)
                    if j_match is None and fallback_cand is not None:
                        j_match_idx, j_match = fallback_cand

                if j_match_idx is not None:
                    used_nc_indices.add(j_match_idx)

                if j_match is not None:
                    if pos_dir not in ("Long", "Short"):
                        pos_dir = _normalize_pos_dir(j_match.get("direction"))
                    if pos_entry <= 0.0:
                        j_ep = _parse_optional_float(j_match.get("entry_price"))
                        if j_ep is not None and j_ep > 0.0:
                            pos_entry = j_ep
                    if pos_qty <= 0.0:
                        j_qty = _parse_optional_float(j_match.get("position_size"))
                        if j_qty is not None and j_qty > 0.0:
                            pos_qty = abs(j_qty)
                    if pos_sl <= 0.0:
                        j_sl = _first_valid_float(j_match, ("current_sl", "sl_price"), 0.0, require_positive=True)
                        if j_sl > 0.0:
                            pos_sl = j_sl

                    j_cur_risk = _parse_optional_float(j_match.get("current_risk_eur"))
                    j_plan_risk = _parse_optional_float(j_match.get("planned_risk_eur"))
                    if j_cur_risk is not None:
                        cur_risk_eur = max(0.0, j_cur_risk)
                        plan_risk_eur = max(0.0, j_plan_risk) if j_plan_risk is not None else cur_risk_eur
                    elif j_plan_risk is not None and j_plan_risk > 0.0:
                        cur_risk_eur = j_plan_risk
                        plan_risk_eur = j_plan_risk
                    else:
                        cur_risk_eur = _calc_deterministic_risk_eur(pos_sym, pos_dir, pos_entry, pos_sl, pos_qty, fx_usd_eur)
                        plan_risk_eur = max(0.0, j_plan_risk) if j_plan_risk is not None else cur_risk_eur
                else:
                    cur_risk_eur = _calc_deterministic_risk_eur(pos_sym, pos_dir, pos_entry, pos_sl, pos_qty, fx_usd_eur)
                    plan_risk_eur = cur_risk_eur

                pos_init_sl = 0.0
                if j_match is not None:
                    pos_init_sl = _first_valid_float(j_match, ("sl_price", "initial_sl_price", "initial_sl"), 0.0, require_positive=True)
                if pos_init_sl <= 0.0:
                    pos_init_sl = pos_sl

                open_trades_fleet[acc_id].append({
                    "id": pos_ids[0] if pos_ids else (_norm_id_str(j_match.get("id")) if j_match is not None else ""),
                    "status": "OPEN",
                    "symbol": pos_sym,
                    "direction": pos_dir,
                    "position_size": pos_qty,
                    "entry_price": pos_entry,
                    "sl_price": pos_init_sl,
                    "current_sl": pos_sl,
                    "live_price": pos_live_price,
                    "current_risk_eur": cur_risk_eur,
                    "planned_risk_eur": plan_risk_eur
                })

        if not df_nc_open.empty and fallback_prop_ids:
            for _, r in df_nc_open.iterrows():
                j_acc = str(r.get("account_name", "")).strip()
                sym = str(r.get("symbol", "")).strip()
                sym_u = sym.upper()
                matched_acc_id = None

                for acc_id in fallback_prop_ids:
                    fa = fleet_accounts[acc_id]
                    if j_acc.lower() == fa["name"].lower() or (fa["broker_account_id"] and j_acc.lower() == fa["broker_account_id"].lower()):
                        matched_acc_id = acc_id
                        break

                if not matched_acc_id and j_acc.upper() in ["AUTO_ROUTED", "DEMO_SPOOLER", "AUTO"]:
                    for acc_id in fallback_prop_ids:
                        fa = fleet_accounts[acc_id]
                        tks_u = [str(t).upper().strip() for t in fa["tickers"]]
                        if sym_u in tks_u:
                            matched_acc_id = acc_id
                            break
                    if not matched_acc_id:
                        is_j_forex = sym_u.endswith("=X") or (len(sym_u) == 6 and sym_u.isalpha())
                        for acc_id in fallback_prop_ids:
                            fa = fleet_accounts[acc_id]
                            if is_j_forex and fa["class"] == "ftmo":
                                matched_acc_id = acc_id
                                break
                            elif not is_j_forex and fa["class"] in ["apex", "eod_futures"]:
                                matched_acc_id = acc_id
                                break

                if matched_acc_id:
                    row_dict = r.to_dict()
                    r_cur_risk = _parse_optional_float(row_dict.get("current_risk_eur"))
                    r_plan_risk = _parse_optional_float(row_dict.get("planned_risk_eur"))
                    if r_cur_risk is not None:
                        row_dict["current_risk_eur"] = max(0.0, r_cur_risk)
                    elif r_plan_risk is not None:
                        row_dict["current_risk_eur"] = max(0.0, r_plan_risk)
                    else:
                        row_dict["current_risk_eur"] = 0.0
                    row_dict["planned_risk_eur"] = max(0.0, r_plan_risk) if r_plan_risk is not None else row_dict["current_risk_eur"]
                    open_trades_fleet[matched_acc_id].append(row_dict)

        if not df_dwx_open.empty and fallback_prop_ids:
            dwx_fallback_ids = [aid for aid in fallback_prop_ids if fleet_accounts[aid]["class"] == "darwinex"]
            for _, r in df_dwx_open.iterrows():
                j_acc = str(r.get("account_name", "")).strip()
                j_acc_id = _norm_id_str(r.get("broker_account_id")) or _norm_id_str(r.get("account_id"))
                matched_acc_id = None

                for acc_id in dwx_fallback_ids:
                    fa = fleet_accounts[acc_id]
                    fa_name_l = fa["name"].strip().lower()
                    fa_bid_l = fa["broker_account_id"].strip().lower()
                    if (
                        (j_acc and j_acc.lower() == fa_name_l)
                        or (fa_bid_l and ((j_acc and j_acc.lower() == fa_bid_l) or (j_acc_id and j_acc_id.lower() == fa_bid_l)))
                    ):
                        matched_acc_id = acc_id
                        break

                if not matched_acc_id and dwx_fallback_ids:
                    matched_acc_id = dwx_fallback_ids[0]

                if matched_acc_id:
                    row_dict = r.to_dict()
                    row_sym = str(row_dict.get("symbol", "")).strip()
                    row_dir = _normalize_pos_dir(row_dict.get("direction", ""))
                    row_entry = _first_valid_float(row_dict, ("entry_price", "price_open", "avg_price", "open_price"), 0.0, require_positive=True)
                    row_sl = _first_valid_float(row_dict, ("current_sl", "sl_price", "sl", "stop_loss"), 0.0, require_positive=True)
                    row_qty = abs(_first_valid_float(row_dict, ("position_size", "qty", "volume", "quantity", "size"), 0.0, require_positive=False))
                    r_cur_risk = _parse_optional_float(row_dict.get("current_risk_eur"))
                    r_plan_risk = _parse_optional_float(row_dict.get("planned_risk_eur"))
                    if r_cur_risk is not None:
                        cur_risk_val = max(0.0, r_cur_risk)
                        plan_risk_val = max(0.0, r_plan_risk) if r_plan_risk is not None else cur_risk_val
                    elif r_plan_risk is not None and r_plan_risk > 0.0:
                        cur_risk_val = r_plan_risk
                        plan_risk_val = r_plan_risk
                    else:
                        cur_risk_val = _calc_deterministic_risk_eur(row_sym, row_dir, row_entry, row_sl, row_qty, fx_usd_eur)
                        plan_risk_val = max(0.0, r_plan_risk) if (r_plan_risk is not None and r_plan_risk > 0.0) else cur_risk_val
                    row_dict["current_risk_eur"] = float(cur_risk_val)
                    row_dict["planned_risk_eur"] = float(plan_risk_val)
                    open_trades_fleet[matched_acc_id].append(row_dict)

        df_j_local = load_trade_journal()
        if not df_j_local.empty and assigned_private_trades:
            for _, r in df_j_local.iterrows():
                j_acc = str(r.get("account_name", "")).strip()
                for acc_id in assigned_private_trades:
                    fa = fleet_accounts[acc_id]
                    if j_acc == fa["name"] or (fa["broker_account_id"] and j_acc == fa["broker_account_id"]):
                        assigned_private_trades[acc_id].append(r)
                        if str(r.get("status", "")).upper() == "OPEN":
                            open_trades_fleet[acc_id].append(r.to_dict())
                        break

        # 4. RESONO-Puffer-Parität, Freeze-Status & Flotten-Kennzahlen
        total_fleet_buffer_eur = 0.0
        daily_pnl_ftmo_eur = 0.0
        daily_pnl_darwinex_eur = 0.0
        daily_pnl_apex_usd = 0.0
        realized_pnl_ftmo_eur = 0.0
        unrealized_pnl_ftmo_eur = 0.0
        realized_pnl_darwinex_eur = 0.0
        unrealized_pnl_darwinex_eur = 0.0
        realized_pnl_futures_usd = 0.0
        unrealized_pnl_futures_usd = 0.0
        usd_cluster_open_count = 0
        total_active_risk_eur = 0.0

        for acc_id, fa in fleet_accounts.items():
            if fa["class"] == "private" and fa["snapshot_mode"] == "FALLBACK":
                df_my = pd.DataFrame(assigned_private_trades.get(acc_id, [])) if assigned_private_trades.get(acc_id) else pd.DataFrame(columns=df_j_local.columns)
                realized_pnl_eur, today_realized_pnl_eur, floating_pnl_eur = 0.0, 0.0, 0.0
                today_str = datetime.datetime.now().strftime("%d/%m/%Y")

                if not df_my.empty:
                    df_trading = df_my[~df_my['setup_type'].isin(['DEPOSIT', 'WITHDRAWAL', 'PAYOUT', 'CHALLENGE_FEE'])]
                    df_closed = df_trading[df_trading['status'] == 'CLOSED']
                    realized_pnl_eur = _safe_float(df_closed['pnl_eur'].sum(), 0.0) if not df_closed.empty else 0.0
                    df_today = df_closed[df_closed['exit_date'].astype(str).str.contains(today_str, na=False)]
                    today_realized_pnl_eur = _safe_float(df_today['pnl_eur'].sum(), 0.0) if not df_today.empty else 0.0

                    df_open = df_trading[df_trading['status'] == 'OPEN']
                    if not df_open.empty:
                        try:
                            df_prices = fetch_market_data(df_open['symbol'].unique().tolist(), "5d", "1d")
                            for _, r in df_open.iterrows():
                                sym = r['symbol']
                                ep = _safe_float(r['entry_price'], 0.0)
                                fx = _safe_float(r.get('fx_rate', 1.0), 1.0)
                                qty = _safe_float(r['position_size'], 0.0)
                                dir_m = 1 if r['direction'] == 'Long' else -1
                                cur_p = ep

                                if isinstance(df_prices.columns, pd.MultiIndex):
                                    if sym in df_prices.columns.get_level_values(0): cur_p = df_prices[sym]["Close"].dropna().iloc[-1]
                                    elif sym in df_prices.columns.get_level_values(1): cur_p = df_prices.xs(sym, level=1, axis=1)["Close"].dropna().iloc[-1]
                                elif "Close" in df_prices: cur_p = df_prices["Close"].dropna().iloc[-1]

                                pv = _safe_float(r.get('point_value', 1.0), 1.0)
                                sym_u = str(sym).upper().strip()

                                if any(sym_u.startswith(pair) for pair in ["USDJPY", "USDCAD", "USDCHF"]): raw_pnl = ((cur_p - ep) / cur_p) * qty * pv * dir_m if cur_p > 0 else 0.0
                                elif sym_u.startswith("EURJPY"): raw_pnl = (((cur_p - ep) / cur_p) / fx) * qty * pv * dir_m if (cur_p > 0 and fx > 0) else 0.0
                                else: raw_pnl = (cur_p - ep) * qty * pv * dir_m

                                floating_pnl_eur += (raw_pnl * fx) - _safe_float(r.get('est_fees_eur', 0.0), 0.0)
                        except Exception:
                            pass

                total_pnl_eur = realized_pnl_eur + floating_pnl_eur
                fa["equity"] = fa["start_cap"] + total_pnl_eur
                fa["realized_daily_pnl"] = today_realized_pnl_eur
                fa["unrealized_pnl"] = floating_pnl_eur
                fa["daily_pnl"] = today_realized_pnl_eur + floating_pnl_eur

            daily_ratio = max(0.0, fa["daily_buffer"] / fa["daily_loss"]) if fa["daily_loss"] > 0 else None
            dd_ratio = max(0.0, fa["max_dd_buffer"] / fa["trail_dd"]) if fa["trail_dd"] > 0 else 1.0
            if fa["class"] in ("eod_futures", "darwinex") or daily_ratio is None:
                fa["effective_ratio"] = dd_ratio
            else:
                fa["effective_ratio"] = min(daily_ratio, dd_ratio)

            if fa["class"] in ["apex", "eod_futures"]:
                hwm = fa["high_watermark"]
                raw_ko = hwm - fa["trail_dd"]
                lock_offset = (fa["start_cap"] * 0.001) if fa["class"] == "eod_futures" else 100.0
                lock_level = fa["start_cap"] + lock_offset
                is_frozen = (fa["trail_dd"] > 0 and raw_ko >= lock_level)
                ko_floor = lock_level if is_frozen else raw_ko
            else:
                is_frozen = False
                ko_floor = 0.0
            fa["is_frozen"] = is_frozen
            fa["ko_floor"] = ko_floor

            if fa["class"] in ["apex", "eod_futures"]:
                if fa["effective_ratio"] >= 0.60: fa["zone"] = "GREEN"
                elif fa["effective_ratio"] >= 0.32: fa["zone"] = "YELLOW"
                else: fa["zone"] = "RED"
            elif fa["class"] in ["ftmo", "darwinex"]:
                if fa["effective_ratio"] >= 0.60: fa["zone"] = "GREEN"
                elif fa["effective_ratio"] >= 0.30: fa["zone"] = "YELLOW"
                else: fa["zone"] = "RED"
            else:
                fa["zone"] = "PRIVATE"

            if fa["class"] in ["apex", "eod_futures", "ftmo", "darwinex"]:
                bottleneck_native = fa["max_dd_buffer"] if (fa["class"] in ("eod_futures", "darwinex") or fa["daily_loss"] <= 0) else min(fa["daily_buffer"], fa["max_dd_buffer"])
                if fa["currency"] == "USD":
                    total_fleet_buffer_eur += bottleneck_native * fx_usd_eur
                else:
                    total_fleet_buffer_eur += bottleneck_native

                if fa["class"] in ["apex", "eod_futures"]:
                    daily_pnl_apex_usd += fa["daily_pnl"]
                    realized_pnl_futures_usd += fa["realized_daily_pnl"]
                    unrealized_pnl_futures_usd += fa["unrealized_pnl"]
                elif fa["class"] == "ftmo":
                    ftmo_fx = fx_usd_eur if fa["currency"] == "USD" else 1.0
                    daily_pnl_ftmo_eur += fa["daily_pnl"] * ftmo_fx
                    realized_pnl_ftmo_eur += fa["realized_daily_pnl"] * ftmo_fx
                    unrealized_pnl_ftmo_eur += fa["unrealized_pnl"] * ftmo_fx
                elif fa["class"] == "darwinex":
                    dwx_fx = fx_usd_eur if fa["currency"] == "USD" else 1.0
                    daily_pnl_darwinex_eur += fa["daily_pnl"] * dwx_fx
                    realized_pnl_darwinex_eur += fa["realized_daily_pnl"] * dwx_fx
                    unrealized_pnl_darwinex_eur += fa["unrealized_pnl"] * dwx_fx

            detail_open_cnt = len(open_trades_fleet[acc_id])
            if fa["class"] in ["apex", "eod_futures", "ftmo", "darwinex"] and fa.get("snapshot_mode") in ["LIVE", "STALE"]:
                snap_d_cnt = fa.get("snap_data")
                snap_cnt_raw = 0
                if isinstance(snap_d_cnt, dict):
                    try:
                        _opc_val = snap_d_cnt.get("open_positions_count", 0)
                        snap_cnt_raw = max(0, int(float(_opc_val))) if (_opc_val is not None and not pd.isna(_opc_val)) else 0
                    except (TypeError, ValueError):
                        snap_cnt_raw = 0
                fa["snap_open_count"] = max(detail_open_cnt, snap_cnt_raw)
            else:
                fa["snap_open_count"] = detail_open_cnt

            _usd_fx_pairs = {"EURUSD", "GBPUSD", "USDJPY", "USDCAD", "USDCHF", "AUDUSD", "NZDUSD"}
            for t_open in open_trades_fleet[acc_id]:
                t_cur_risk = _parse_optional_float(t_open.get("current_risk_eur"))
                if t_cur_risk is not None:
                    total_active_risk_eur += max(0.0, t_cur_risk)
                else:
                    t_plan_risk = _parse_optional_float(t_open.get("planned_risk_eur"))
                    total_active_risk_eur += max(0.0, t_plan_risk) if t_plan_risk is not None else 0.0
                if fa["class"] in ["ftmo", "darwinex"] and _norm_fleet_symbol(t_open.get("symbol", "")) in _usd_fx_pairs:
                    usd_cluster_open_count += 1

            if fa["class"] == "darwinex" and fa["snap_open_count"] > detail_open_cnt:
                missing_dwx_cnt = fa["snap_open_count"] - detail_open_cnt
                dwx_pos_risk_native = fa["start_cap"] * (_safe_float(fa.get("fixed_risk_pct"), 0.50) / 100.0)
                dwx_pos_risk_eur = dwx_pos_risk_native * fx_usd_eur if fa.get("currency") == "USD" else dwx_pos_risk_native
                total_active_risk_eur += missing_dwx_cnt * max(0.0, dwx_pos_risk_eur)

        st.markdown("### 🚀 Multi-Account Flotten-Cockpit")
        kill_switch = snapshot.get("kill_switch_active", False) if snapshot_mode in ["LIVE", "STALE"] else False
        node_name = snapshot.get("node_name", "Unknown Node")
        exec_mode = snapshot.get("executor_mode", "UNKNOWN")
        upd_at = snapshot.get("updated_at", "")

        raw_node = str(node_name).strip()
        host_label = "Netcup Execution Host" if not raw_node or raw_node == "Unknown Node" else raw_node
        stand_disp = snapshot_stand_str if snapshot_stand_str else upd_at

        try:
            c_fleet_banner, c_fleet_refresh = st.columns([4, 1], vertical_alignment="center")
        except TypeError:
            c_fleet_banner, c_fleet_refresh = st.columns([4, 1])

        with c_fleet_banner:
            if snapshot_mode == "LIVE":
                st.success(f"🟢 **LIVE** · {host_label} · Stand: {stand_disp}")
            elif snapshot_mode == "STALE":
                st.warning(f"⚠️ **NICHT LIVE** ({snapshot_age_str}) · {host_label} · Stand: {stand_disp} — Daten eingefroren bis zum nächsten Sync")
            else:
                st.info("📁 **FALLBACK** · Noch kein Live-Snapshot vom Netcup-Host empfangen")

        with c_fleet_refresh:
            if st.button("🔄 Flotte aktualisieren", key="btn_refresh_fleet_tab5", use_container_width=True):
                st.toast("🔄 Flotten-Cockpit aktualisiert", icon="✅")

        if kill_switch:
            st.error(f"🚨 **LIVE-DAEMON AKTIV — NOTAUS EINGELEITET!**")

        c1, c2, c3, c4 = st.columns(4)

        prop_accs = [fa for fa in fleet_accounts.values() if fa["class"] in ["apex", "eod_futures", "ftmo", "darwinex"]]
        has_darwinex_acc = any(fa["class"] == "darwinex" for fa in prop_accs)
        red_count = sum(1 for fa in prop_accs if fa["zone"] == "RED")
        yellow_count = sum(1 for fa in prop_accs if fa["zone"] == "YELLOW")
        green_count = sum(1 for fa in prop_accs if fa["zone"] == "GREEN")
        disconnected_count = sum(
            1 for fa in prop_accs
            if fa.get("snapshot_mode") in ["LIVE", "STALE"] and not bool(fa.get("broker_connected", False))
        )

        if kill_switch:
            health_label = "🔴 NOTAUS AKTIV"
        elif red_count > 0:
            health_label = "🔴 VETO / ROTE ZONE"
        elif disconnected_count > 0:
            health_label = "🔌 BROKER GETRENNT"
        elif yellow_count > 0:
            health_label = "🟡 SCHONMODUS"
        elif len(prop_accs) > 0:
            health_label = "🟢 ALL SYSTEMS GO"
        else:
            health_label = "⚪ PRIVAT-MODUS"

        delta_health = f"{green_count} 🟢 | {yellow_count} 🟡 | {red_count} 🔴"
        if disconnected_count > 0:
            delta_health += f" | 🔌 {disconnected_count} Broker getrennt"
        if snapshot_mode == "STALE":
            delta_health += " | ⚠️ Stand nicht live"

        c1.metric("Flotten-Gesundheit", health_label, delta_health, delta_color="off")

        total_open_count = sum(max(len(open_trades_fleet[aid]), int(fa.get("snap_open_count", 0))) for aid, fa in fleet_accounts.items())
        ftmo_open = sum(max(len(open_trades_fleet[aid]), int(fa.get("snap_open_count", 0))) for aid, fa in fleet_accounts.items() if fa["class"] == "ftmo")
        darwinex_open = sum(max(len(open_trades_fleet[aid]), int(fa.get("snap_open_count", 0))) for aid, fa in fleet_accounts.items() if fa["class"] == "darwinex")
        apex_open = sum(max(len(open_trades_fleet[aid]), int(fa.get("snap_open_count", 0))) for aid, fa in fleet_accounts.items() if fa["class"] in ["apex", "eod_futures"])
        priv_open = sum(len(open_trades_fleet[aid]) for aid, fa in fleet_accounts.items() if fa["class"] == "private")
        usd_cluster_lbl = "🟡 USD-Cluster Belegt (1/1)" if usd_cluster_open_count >= 1 else "🟢 USD-Cluster Frei (0/1)"

        c2_delta = (
            f"FTMO: {ftmo_open} | Darwinex: {darwinex_open} | Futures: {apex_open} | Privat: {priv_open} | {usd_cluster_lbl}"
            if has_darwinex_acc
            else f"FTMO: {ftmo_open} | Futures: {apex_open} | Privat: {priv_open} | {usd_cluster_lbl}"
        )
        c2.metric("Offene Positionen", f"{total_open_count}", c2_delta, delta_color="off")

        util_pct = (total_active_risk_eur / total_fleet_buffer_eur * 100) if total_fleet_buffer_eur > 0 else 0.0
        c3.metric("Aktives Restrisiko (€)", f"{total_active_risk_eur:,.2f} €", f"Auslastung: {util_pct:.1f} % (von {total_fleet_buffer_eur:,.2f} €)", delta_color="inverse" if util_pct > 80 else "off")

        if has_darwinex_acc:
            total_eur_daily_pnl = daily_pnl_ftmo_eur + daily_pnl_darwinex_eur
            c4.metric(
                "Tages-PnL (Anbieter & Gesamt)",
                f"EUR Gesamt: {total_eur_daily_pnl:+,.2f} €",
                f"FTMO: {daily_pnl_ftmo_eur:+,.2f} € | Darwinex: {daily_pnl_darwinex_eur:+,.2f} € | MFFU: {daily_pnl_apex_usd:+,.2f} $",
                delta_color="off",
            )
            c4.caption(
                f"Realisiert: FTMO {realized_pnl_ftmo_eur:+,.2f} € | Darwinex {realized_pnl_darwinex_eur:+,.2f} € | MFFU {realized_pnl_futures_usd:+,.2f} $  \n"
                f"Offen / Buch: FTMO {unrealized_pnl_ftmo_eur:+,.2f} € | Darwinex {unrealized_pnl_darwinex_eur:+,.2f} € | MFFU {unrealized_pnl_futures_usd:+,.2f} $"
            )
        else:
            c4.metric(
                "Tages-PnL (Anbieter & Gesamt)",
                f"FTMO: {daily_pnl_ftmo_eur:+,.2f} €",
                f"MFFU: {daily_pnl_apex_usd:+,.2f} $",
                delta_color="off",
            )
            c4.caption(
                f"Realisiert: FTMO {realized_pnl_ftmo_eur:+,.2f} € | MFFU {realized_pnl_futures_usd:+,.2f} $  \n"
                f"Offen / Buch: FTMO {unrealized_pnl_ftmo_eur:+,.2f} € | MFFU {unrealized_pnl_futures_usd:+,.2f} $"
            )
    
        st.markdown("---")
        st.subheader("⚖️ RESONO Puffer-Parität")
    
        ftmo_accs = [fa for fa in prop_accs if fa["class"] in ["ftmo", "darwinex"]]
        apex_accs = [fa for fa in prop_accs if fa["class"] in ["apex", "eod_futures"]]
    
        if prop_accs:
            max_rows = max(len(ftmo_accs), len(apex_accs))
            y_labels = [f"Prop-Desk {i+1}" for i in range(max_rows)]
        
            fig = go.Figure()
        
            def get_zone_color(zone):
                if zone == "GREEN": return "#10B981"
                if zone == "YELLOW": return "#F59E0B"
                return "#EF4444"

            def _build_bar_hover(fa, bar_pct):
                if fa["class"] in ["apex", "eod_futures"]:
                    freeze_line = (
                        f"Trailing-DD: 🔒 Freeze (KO-Floor: {fa['ko_floor']:,.2f} {fa['currency']})"
                        if fa["is_frozen"]
                        else f"Trailing-DD: 🔓 Trailing (KO-Floor: {fa['ko_floor']:,.2f} {fa['currency']})"
                    )
                elif fa["class"] == "darwinex":
                    dwx_risk_str = f"{_safe_float(fa.get('fixed_risk_pct'), 0.50):.2f}".replace(".", ",")
                    freeze_line = f"Max-DD-Schwelle: 10 % (Konst. D-Score-Risiko: {dwx_risk_str} %)"
                else:
                    freeze_line = "Trailing-DD: 🔓 Trailing (Statisch)"
                daily_line = (
                    "Tageslimit: Kein Intraday-Limit"
                    if fa["class"] == "darwinex"
                    else f"Tagespuffer: {fa['daily_buffer']:,.2f} {fa['currency']}"
                )
                eff_line = (
                    f"D-Score-Puffer: {bar_pct:.1f} %"
                    if fa["class"] == "darwinex"
                    else f"Effektiv: {bar_pct:.1f} %"
                )
                frozen_surplus = max(0.0, fa["max_dd_buffer"] - fa["trail_dd"]) if fa["is_frozen"] else 0.0
                freeze_plus_line = (
                    f"<br>Freeze-Plus: +{frozen_surplus:,.2f} {fa['currency']}"
                    if (fa["is_frozen"] and frozen_surplus >= 1.0)
                    else ""
                )
                return (
                    f"<b>{fa['name']}</b>"
                    f"<br>{eff_line}"
                    f"{freeze_plus_line}"
                    f"<br>{daily_line}"
                    f"<br>Max DD Puffer: {fa['max_dd_buffer']:,.2f} {fa['currency']}"
                    f"<br>{freeze_line}"
                    f"<br>Zone: {fa['zone']}"
                )
            
            if ftmo_accs:
                x_ftmo_base, y_ftmo = [], []
                texts_ftmo_base, hovers_ftmo = [], []
                colors_ftmo = []
                for i, fa in enumerate(ftmo_accs):
                    bar_pct = min(100.0, max(0.0, fa["effective_ratio"] * 100.0))
                    live_equity = _safe_float(fa.get("equity"), 0.0)
                    curr_str = str(fa.get("currency", "")).strip()
                    equity_label = f"{live_equity:,.2f} {curr_str}".strip()
                    freeze_suffix = ""
                    if fa["is_frozen"]:
                        freeze_suffix = " · 🔒 Freeze"
                        frozen_surplus = max(0.0, fa["max_dd_buffer"] - fa["trail_dd"])
                        if frozen_surplus >= 1.0:
                            surplus_unit = f" {curr_str}" if curr_str else ""
                            freeze_suffix += f" (+{frozen_surplus:,.0f}{surplus_unit} Plus)"

                    x_ftmo_base.append(-bar_pct)
                    y_ftmo.append(y_labels[i])
                    texts_ftmo_base.append(f"{fa['name']} · {equity_label} · {bar_pct:.0f} %{freeze_suffix}")
                    hovers_ftmo.append(_build_bar_hover(fa, bar_pct))
                    colors_ftmo.append(get_zone_color(fa["zone"]))
                
                fig.add_trace(go.Bar(
                    x=x_ftmo_base, y=y_ftmo, orientation='h',
                    marker_color=colors_ftmo,
                    marker_line_color="#0B0F17",
                    marker_line_width=2.5,
                    text=texts_ftmo_base,
                    texttemplate="%{text}",
                    textposition="auto",
                    textfont=dict(color="#FFFFFF", size=13),
                    hovertext=hovers_ftmo,
                    hovertemplate="%{hovertext}<extra></extra>",
                    name="FTMO / Forex-Desks (Basis)"
                ))
            
            if apex_accs:
                x_apex_base, y_apex = [], []
                texts_apex_base, hovers_apex = [], []
                colors_apex = []
                for i, fa in enumerate(apex_accs):
                    bar_pct = min(100.0, max(0.0, fa["effective_ratio"] * 100.0))
                    live_equity = _safe_float(fa.get("equity"), 0.0)
                    curr_str = str(fa.get("currency", "")).strip()
                    equity_label = f"{live_equity:,.2f} {curr_str}".strip()
                    freeze_suffix = ""
                    if fa["is_frozen"]:
                        freeze_suffix = " · 🔒 Freeze"
                        frozen_surplus = max(0.0, fa["max_dd_buffer"] - fa["trail_dd"])
                        if frozen_surplus >= 1.0:
                            surplus_unit = f" {curr_str}" if curr_str else ""
                            freeze_suffix += f" (+{frozen_surplus:,.0f}{surplus_unit} Plus)"

                    x_apex_base.append(bar_pct)
                    y_apex.append(y_labels[i])
                    texts_apex_base.append(f"{fa['name']} · {equity_label} · {bar_pct:.0f} %{freeze_suffix}")
                    hovers_apex.append(_build_bar_hover(fa, bar_pct))
                    colors_apex.append(get_zone_color(fa["zone"]))
                
                fig.add_trace(go.Bar(
                    x=x_apex_base, y=y_apex, orientation='h',
                    marker_color=colors_apex,
                    marker_line_color="#0B0F17",
                    marker_line_width=2.5,
                    text=texts_apex_base,
                    texttemplate="%{text}",
                    textposition="auto",
                    textfont=dict(color="#FFFFFF", size=13),
                    hovertext=hovers_apex,
                    hovertemplate="%{hovertext}<extra></extra>",
                    name="Futures-Desks (Basis)"
                ))

            left_axis_title = "⬅️ FTMO & Darwinex / MT5 (Links)" if has_darwinex_acc else "⬅️ FTMO / Forex-Desks (Links)"
            
            fig.update_layout(
                barmode="relative",
                xaxis=dict(
                    range=[-108.0, 108.0],
                    tickvals=[-100, -60, -30, 0, 32, 60, 100],
                    ticktext=["100 %", "60 %", "30 %", "0 % (Freeze)", "32 %", "60 %", "100 %"],
                    zeroline=True, zerolinewidth=3, zerolinecolor="#F8FAFC",
                    gridcolor="rgba(255,255,255,0.05)"
                ),
                yaxis=dict(autorange="reversed", showticklabels=False),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="#0B0F17",
                font=dict(color="#E2E8F0"),
                height=max(180, 70 * max_rows + 100),
                margin=dict(l=10, r=10, t=45, b=30),
                showlegend=False,
                annotations=[
                    dict(x=-60, y=1.14, xref="x", yref="paper", text=left_axis_title, showarrow=False, font=dict(color="#E2E8F0", size=14)),
                    dict(x=60, y=1.14, xref="x", yref="paper", text="Futures-Desks (Rechts) ➡️", showarrow=False, font=dict(color="#E2E8F0", size=14))
                ]
            )
        
            fig.add_vline(x=-100, line_dash="dash", line_color="#FBBF24", opacity=0.45)
            fig.add_vline(x=-60, line_dash="dash", line_color="#F59E0B", opacity=0.5)
            fig.add_vline(x=-30, line_dash="dash", line_color="#EF4444", opacity=0.5)
            fig.add_vline(x=32, line_dash="dash", line_color="#EF4444", opacity=0.5)
            fig.add_vline(x=60, line_dash="dash", line_color="#F59E0B", opacity=0.5)
            fig.add_vline(x=100, line_dash="dash", line_color="#FBBF24", opacity=0.45)
        
            st.plotly_chart(fig, use_container_width=True, key="fleet_resono_butterfly_chart")
        else:
            if snapshot_mode == "FALLBACK":
                st.info("📡 Noch kein Live-Snapshot vom Netcup-Host vorhanden. Prop-Desks erscheinen automatisch nach dem ersten Telemetrie-Sync.")
            else:
                st.info("⚪ Keine Prop-Konten (FTMO / EOD-Futures) im aktuellen Netcup-Snapshot gemeldet.")

        st.markdown("---")
        _fleet_fx_ccys = {"EUR", "USD", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD"}
        _fleet_equiv_groups = (
            ("XAUUSD", "GOLD", "GC=F", "GC", "MGC", "MGC=F"),
            ("XTIUSD", "USOUSD", "WTI", "USOIL", "CL=F", "CL", "MCL", "MCL=F"),
            ("NDX", "US100", "NAS100", "USTEC", "NQ=F", "NQ", "MNQ", "MNQ=F"),
            ("M6E", "M6E=F", "6E=F", "6E"),
            ("MES", "MES=F", "ES=F", "ES"),
            ("MYM", "MYM=F", "YM=F", "YM"),
            ("M2K", "M2K=F", "RTY=F", "RTY"),
        )
        _fleet_yf_map = {
            "XAUUSD": "GC=F", "GOLD": "GC=F", "MGC": "GC=F", "MGC=F": "GC=F", "GC": "GC=F", "GC=F": "GC=F",
            "XTIUSD": "CL=F", "USOUSD": "CL=F", "WTI": "CL=F", "USOIL": "CL=F", "MCL": "CL=F", "MCL=F": "CL=F", "CL": "CL=F", "CL=F": "CL=F",
            "NDX": "NQ=F", "US100": "NQ=F", "NAS100": "NQ=F", "USTEC": "NQ=F", "MNQ": "NQ=F", "MNQ=F": "NQ=F", "NQ": "NQ=F", "NQ=F": "NQ=F",
            "M6E": "6E=F", "M6E=F": "6E=F", "6E": "6E=F", "6E=F": "6E=F",
            "MES": "ES=F", "MES=F": "ES=F", "ES": "ES=F", "ES=F": "ES=F",
            "MYM": "YM=F", "MYM=F": "YM=F", "YM": "YM=F", "YM=F": "YM=F",
            "M2K": "RTY=F", "M2K=F": "RTY=F", "RTY": "RTY=F", "RTY=F": "RTY=F",
        }

        def _fleet_symbol_candidates(raw_sym):
            s_u = str(raw_sym or "").strip().upper()
            if not s_u or s_u == "NAN":
                return []
            norm_s = _norm_fleet_symbol(s_u)
            base_clean = s_u.split()[0]
            for sfx in ("=X", "=F", ".PRO", ".RAW", ".CASH", ".P", "+"):
                if base_clean.endswith(sfx) and len(base_clean) > len(sfx):
                    base_clean = base_clean[:-len(sfx)]
            cands = []
            for c in (s_u, norm_s, base_clean):
                if c and c not in cands:
                    cands.append(c)
            for grp in _fleet_equiv_groups:
                if any(c in grp for c in cands):
                    for g in grp:
                        if g not in cands:
                            cands.append(g)
            if len(norm_s) == 6 and norm_s.isalpha() and norm_s[:3] in _fleet_fx_ccys and norm_s[3:6] in _fleet_fx_ccys:
                for fx_c in (norm_s, f"{norm_s}=X"):
                    if fx_c not in cands:
                        cands.append(fx_c)
            return cands

        def _to_yahoo_market_symbol(raw_sym):
            s_u = str(raw_sym or "").strip().upper()
            if not s_u or s_u == "NAN":
                return ""
            norm_s = _norm_fleet_symbol(s_u)
            base_clean = s_u.split()[0]
            for sfx in (".PRO", ".RAW", ".CASH", ".P", "+"):
                if base_clean.endswith(sfx) and len(base_clean) > len(sfx):
                    base_clean = base_clean[:-len(sfx)]
            for probe in (s_u, base_clean, norm_s):
                if probe in _fleet_yf_map:
                    return _fleet_yf_map[probe]
            if len(norm_s) == 6 and norm_s.isalpha() and norm_s[:3] in _fleet_fx_ccys and norm_s[3:6] in _fleet_fx_ccys:
                return f"{norm_s}=X"
            return s_u

        def _extract_tick_price_from_map(live_prices_map, raw_sym, pos_dir):
            if not isinstance(live_prices_map, dict) or not live_prices_map:
                return 0.0
            norm_map = {str(k).strip().upper(): v for k, v in live_prices_map.items() if k is not None and str(k).strip()}
            cands = _fleet_symbol_candidates(raw_sym)
            matched_entry = None
            for c in cands:
                if c in norm_map:
                    matched_entry = norm_map[c]
                    break
            if matched_entry is None:
                cand_set = set(cands)
                for k_u, v in norm_map.items():
                    if _norm_fleet_symbol(k_u) in cand_set:
                        matched_entry = v
                        break
            if matched_entry is None:
                return 0.0
            if isinstance(matched_entry, dict):
                if pos_dir == "Long":
                    fields = ("bid", "last", "price", "ask")
                elif pos_dir == "Short":
                    fields = ("ask", "last", "price", "bid")
                else:
                    fields = ("last", "price", "bid", "ask")
                return _first_valid_float(matched_entry, fields, 0.0, require_positive=True)
            val = _parse_optional_float(matched_entry)
            return val if (val is not None and val > 0.0) else 0.0

        def _format_fleet_price(val, raw_sym):
            f_val = _parse_optional_float(val)
            if f_val is None or f_val <= 0.0:
                return "n/a"
            norm_s = _norm_fleet_symbol(raw_sym)
            is_fx_6 = (len(norm_s) == 6 and norm_s.isalpha() and norm_s[:3] in _fleet_fx_ccys and norm_s[3:6] in _fleet_fx_ccys)
            if is_fx_6 and "JPY" in norm_s:
                return f"{f_val:.3f}"
            if is_fx_6 or norm_s in ("M6E", "6E"):
                return f"{f_val:.5f}"
            return f"{f_val:.2f}"

        # Zweistufige Live-Kurs-Kaskade für alle offenen Flotten-Positionen
        _root_live_prices = snapshot.get("live_prices") if isinstance(snapshot.get("live_prices"), dict) else {}
        _dwx_root_live_prices = (
            snapshot.get("darwinex", {}).get("live_prices")
            if isinstance(snapshot.get("darwinex"), dict) and isinstance(snapshot.get("darwinex", {}).get("live_prices"), dict)
            else {}
        )
        _missing_yf_syms = []
        _pending_fallback_txs = []
        for _aid_px, _tx_list_px in open_trades_fleet.items():
            _fa_px = fleet_accounts.get(_aid_px, {})
            _snap_d_px = _fa_px.get("snap_data") if isinstance(_fa_px.get("snap_data"), dict) else {}
            _acc_live_prices = _snap_d_px.get("live_prices") if isinstance(_snap_d_px.get("live_prices"), dict) else {}
            for _tx_px in _tx_list_px:
                _raw_s_px = str(_tx_px.get("symbol") or "").strip()
                _dir_px = _normalize_pos_dir(_tx_px.get("direction"))
                _px_found = _first_valid_float(
                    _tx_px,
                    ("live_price", "price_current", "current_price", "price", "market_price", "last_price"),
                    0.0,
                    require_positive=True
                )
                if _px_found <= 0.0 and _acc_live_prices:
                    _px_found = _extract_tick_price_from_map(_acc_live_prices, _raw_s_px, _dir_px)
                if _px_found <= 0.0 and _fa_px.get("class") == "darwinex" and _dwx_root_live_prices:
                    _px_found = _extract_tick_price_from_map(_dwx_root_live_prices, _raw_s_px, _dir_px)
                if _px_found <= 0.0 and _root_live_prices:
                    _px_found = _extract_tick_price_from_map(_root_live_prices, _raw_s_px, _dir_px)

                if _px_found > 0.0:
                    _tx_px["_resolved_live_price"] = _px_found
                else:
                    _yf_s = _to_yahoo_market_symbol(_raw_s_px)
                    if _yf_s:
                        if _yf_s not in _missing_yf_syms:
                            _missing_yf_syms.append(_yf_s)
                        _pending_fallback_txs.append((_tx_px, _yf_s))

        if _missing_yf_syms:
            _yf_price_map = {}
            try:
                _df_fleet_fb = fetch_market_data(_missing_yf_syms, "5d", "1d")
                if isinstance(_df_fleet_fb, pd.DataFrame) and not _df_fleet_fb.empty:
                    for _yf_s in _missing_yf_syms:
                        _close_ser = None
                        if isinstance(_df_fleet_fb.columns, pd.MultiIndex):
                            if _yf_s in _df_fleet_fb.columns.get_level_values(0):
                                _sub_df = _df_fleet_fb[_yf_s]
                                if isinstance(_sub_df, pd.DataFrame) and "Close" in _sub_df.columns:
                                    _close_ser = _sub_df["Close"].dropna()
                            elif _yf_s in _df_fleet_fb.columns.get_level_values(1):
                                _sub_df = _df_fleet_fb.xs(_yf_s, level=1, axis=1)
                                if isinstance(_sub_df, pd.DataFrame) and "Close" in _sub_df.columns:
                                    _close_ser = _sub_df["Close"].dropna()
                        elif len(_missing_yf_syms) == 1 and "Close" in _df_fleet_fb.columns:
                            _close_ser = _df_fleet_fb["Close"].dropna()
                        if _close_ser is not None and not _close_ser.empty:
                            _last_v = _parse_optional_float(_close_ser.iloc[-1])
                            if _last_v is not None and _last_v > 0.0:
                                _yf_price_map[_yf_s] = _last_v
            except Exception:
                pass
            for _tx_px, _yf_s in _pending_fallback_txs:
                _fb_v = _yf_price_map.get(_yf_s, 0.0)
                if _fb_v > 0.0:
                    _tx_px["_resolved_live_price"] = _fb_v

        c_det_l, c_det_r = st.columns(2)
    
        def render_account_expander(fa, open_txs):
            zone_icon = "🟢 Grün" if fa["zone"] == "GREEN" else ("🟡 Schonmodus" if fa["zone"] == "YELLOW" else ("🔴 Rot" if fa["zone"] == "RED" else "⚪ Privat"))
            broker_connected = bool(fa.get("broker_connected", False))
        
            if fa["snapshot_mode"] in ["LIVE", "STALE"] and not broker_connected:
                conn_icon = "🔌 Broker getrennt"
            elif fa["snapshot_mode"] == "LIVE" and broker_connected:
                conn_icon = "⚡ Live"
            elif fa["snapshot_mode"] == "STALE" and broker_connected:
                conn_icon = "⚠️ Nicht live"
            else:
                conn_icon = "📁 Fallback"
        
            is_dwx_exp = (fa["class"] == "darwinex")
            dwx_risk_str = f"{_safe_float(fa.get('fixed_risk_pct'), 0.50):.2f}".replace(".", ",")
            exp_name = fa["name"]
            if is_dwx_exp and "(autark)" not in str(exp_name).lower():
                exp_name = f"{exp_name} (Autark)"
            with st.expander(f"{exp_name} ({fa['broker_account_id'] or 'Keine ID'}) | {zone_icon} | {conn_icon}", expanded=False):
                st.markdown(f"**Modus:** `{fa['execution_mode']}` | **Whitelist:** `{', '.join(fa['tickers']) if fa['tickers'] else 'Keine'}`")
            
                is_eod_exp = (fa["class"] == "eod_futures" or is_dwx_exp or fa["daily_loss"] <= 0)
                bottleneck = fa['max_dd_buffer'] if is_eod_exp else min(fa['daily_buffer'], fa['max_dd_buffer'])
            
                mc1, mc2 = st.columns(2)
                if is_dwx_exp:
                    mc1.metric("Live-Equity", f"{fa['equity']:,.2f} {fa['currency']}", f"Balance: {fa['balance']:,.2f} {fa['currency']} | Start: {fa['start_cap']:,.2f} {fa['currency']}", delta_color="off")
                else:
                    mc1.metric("Live-Equity", f"{fa['equity']:,.2f} {fa['currency']}", f"Start: {fa['start_cap']:,.2f} {fa['currency']}", delta_color="off")
                mc2.metric("Aktiver Flaschenhals-Puffer", f"{bottleneck:,.2f} {fa['currency']}", f"Tages-PnL: {fa['daily_pnl']:+,.2f} {fa['currency']}", delta_color="off")
            
                mc3, mc4 = st.columns(2)
                if is_dwx_exp:
                    mc3.metric("Tages-Limit", "Kein Intraday-Limit", f"Konst. Risiko: {dwx_risk_str} % (D-Score)", delta_color="off")
                elif is_eod_exp:
                    mc3.metric("Tages-Puffer", "Kein Intraday-Limit", "EOD-Drawdown-Regel (0 $ Daily)", delta_color="off")
                else:
                    mc3.metric("Tages-Puffer", f"{fa['daily_buffer']:,.2f} {fa['currency']}", f"Limit: {fa['daily_loss']:,.2f} {fa['currency']}", delta_color="off")
                mc4.metric("Max-DD-Puffer", f"{fa['max_dd_buffer']:,.2f} {fa['currency']}", f"Limit: {fa['trail_dd']:,.2f} {fa['currency']}", delta_color="off")
                realized_acc_pnl = _safe_float(fa.get("realized_daily_pnl"), 0.0)
                unrealized_acc_pnl = _safe_float(fa.get("unrealized_pnl"), 0.0)
                st.caption(
                    f"📊 **Realisiert (Heute):** {realized_acc_pnl:+,.2f} {fa['currency']} | "
                    f"🔄 **Offen / Buch:** {unrealized_acc_pnl:+,.2f} {fa['currency']}"
                )
                if is_dwx_exp:
                    st.caption(
                        f"🎯 **D-Score-Profil:** Konst. Risiko {dwx_risk_str} % pro Trade | "
                        f"Max. 3 gleichzeitige Positionen | 6-Edge-Matrix: USDJPY, GBPUSD, EURUSD, XAUUSD, XTIUSD, NDX"
                    )
            
                if fa["class"] in ["apex", "eod_futures"]:
                    hwm = fa["high_watermark"]
                    lock_offset = (fa["start_cap"] * 0.001) if fa["class"] == "eod_futures" else 100.0
                    is_locked = bool(fa.get("is_frozen", False))
                    ko_floor = float(fa.get("ko_floor", 0.0))
                
                    lock_str = f"(🔒 Eingerastet +{lock_offset:,.0f} $)" if is_locked else "(🔓 Offen / Trailing)"
                    if fa["class"] == "eod_futures":
                        gear_raw = str(fa.get("risk_gear", "EVAL_TURBO")).upper()
                        acc_name_u = str(fa.get("name", "")).upper()
                        is_funded_gear = is_locked or gear_raw == "FUNDED_SHIELD" or "FUNDED" in acc_name_u or "PA" in acc_name_u
                        gear_disp = "FUNDED_SHIELD (0,25 %)" if is_funded_gear else "EVAL_TURBO (0,35 %)"
                        st.caption(f"📈 **High-Watermark:** {hwm:,.2f} {fa['currency']} | 🛡️ **KO-Floor:** {ko_floor:,.2f} {fa['currency']} {lock_str} | ⚙️ **Risiko-Gang:** {gear_disp}")
                    else:
                        st.caption(f"📈 **High-Watermark:** {hwm:,.2f} {fa['currency']} | 🛡️ **KO-Floor:** {ko_floor:,.2f} {fa['currency']} {lock_str}")
                
                if open_txs:
                    tx_data = []
                    for t in open_txs:
                        raw_sym_t = str(t.get("symbol") or "N/A").strip()
                        norm_dir_t = _normalize_pos_dir(t.get("direction"))
                        entry_p_t = _first_valid_float(t, ("entry_price", "price_open", "avg_price", "open_price"), 0.0, require_positive=True)
                        active_sl_t = _first_valid_float(t, ("current_sl", "sl_price", "sl", "stop_loss"), 0.0, require_positive=True)
                        init_sl_t = _first_valid_float(t, ("sl_price", "initial_sl_price", "initial_sl"), 0.0, require_positive=True)
                        if init_sl_t <= 0.0:
                            init_sl_t = active_sl_t
                        cur_px_t = _safe_float(t.get("_resolved_live_price"), 0.0)
                        if cur_px_t <= 0.0:
                            cur_px_t = _first_valid_float(t, ("live_price", "price_current", "current_price", "price", "market_price", "last_price"), 0.0, require_positive=True)

                        initial_risk_t = abs(entry_p_t - init_sl_t) if (entry_p_t > 0.0 and init_sl_t > 0.0) else 0.0
                        if cur_px_t > 0.0 and entry_p_t > 0.0 and initial_risk_t > 0.0 and norm_dir_t in ("Long", "Short"):
                            r_val_t = ((cur_px_t - entry_p_t) / initial_risk_t) if norm_dir_t == "Long" else ((entry_p_t - cur_px_t) / initial_risk_t)
                            if abs(r_val_t) < 0.005:
                                r_val_t = 0.0
                            r_str_t = f"{r_val_t:+.2f} R"
                        else:
                            r_str_t = "n/a"

                        risk_val = _safe_float(t.get("current_risk_eur", t.get("planned_risk_eur", 0.0)), 0.0)
                        tx_data.append({
                            "Symbol": raw_sym_t,
                            "Dir": t.get("direction"),
                            "Größe": t.get("position_size"),
                            "Entry": _format_fleet_price(entry_p_t, raw_sym_t),
                            "Kurs": _format_fleet_price(cur_px_t, raw_sym_t),
                            "SL": _format_fleet_price(active_sl_t, raw_sym_t),
                            "R-Wert": r_str_t,
                            "Risk (€)": f"{risk_val:.2f}"
                        })
                    st.dataframe(pd.DataFrame(tx_data), hide_index=True, use_container_width=True)
                else:
                    snap_open_cnt = int(fa.get("snap_open_count", 0) or 0)
                    if snap_open_cnt > 0:
                        pos_word = "offene Position" if snap_open_cnt == 1 else "offene Positionen"
                        if is_dwx_exp:
                            st.caption(f"⏳ {snap_open_cnt} aktive {pos_word} auf MT5 Darwinex — warte auf nächsten Journal-Sync")
                        else:
                            st.caption(f"⏳ {snap_open_cnt} aktive {pos_word} am Broker — warte auf nächsten Journal-Sync")
                    else:
                        st.caption("⚪ Konto flat (0 offene Positionen)")

        with c_det_l:
            st.markdown("### 🌍 FTMO & Darwinex (MT5-Desks)" if has_darwinex_acc else "### 🌍 FTMO / Forex-Desks")
            if not ftmo_accs:
                empty_left_caption = "Keine FTMO-/Darwinex-Konten im Snapshot." if has_darwinex_acc else "Keine FTMO-Konten im Snapshot."
                st.caption("Noch kein Live-Snapshot vom Netcup-Host." if snapshot_mode == "FALLBACK" else empty_left_caption)
            for fa in ftmo_accs:
                render_account_expander(fa, open_trades_fleet[fa["id"]])
            
        with c_det_r:
            st.markdown("### 🏎️ EOD-Futures-Desks (MFFU / Tradeify)")
            if not apex_accs:
                st.caption("Noch kein Live-Snapshot vom Netcup-Host." if snapshot_mode == "FALLBACK" else "Keine Futures-Konten im Snapshot.")
            for fa in apex_accs:
                render_account_expander(fa, open_trades_fleet[fa["id"]])

        st.markdown("---")
        with st.expander("📚 Netcup Kontohistorie (Prop-Desks)", expanded=False):
            nc_hist_dfs = []
            for nc_hist_fname in ("netcup_trade_journal.csv", "netcup_darwinex_trade_journal.csv"):
                nc_hist_path = get_user_file(nc_hist_fname)
                if os.path.exists(nc_hist_path):
                    try:
                        df_part = pd.read_csv(nc_hist_path, encoding="utf-8-sig")
                        if not df_part.empty:
                            nc_hist_dfs.append(df_part)
                    except Exception:
                        pass
            df_nc_raw = pd.concat(nc_hist_dfs, ignore_index=True) if nc_hist_dfs else pd.DataFrame()

            df_nc_closed = pd.DataFrame()
            if not df_nc_raw.empty and "status" in df_nc_raw.columns:
                df_nc_closed = df_nc_raw[df_nc_raw["status"].astype(str).str.upper() == "CLOSED"].copy()
                if not df_nc_closed.empty:
                    if "symbol" in df_nc_closed.columns:
                        df_nc_closed = df_nc_closed[~df_nc_closed["symbol"].astype(str).str.upper().isin(["CASH", "PAYOUT", "CHALLENGE_FEE"])]
                    if "setup_type" in df_nc_closed.columns:
                        df_nc_closed = df_nc_closed[~df_nc_closed["setup_type"].astype(str).str.upper().isin(["DEPOSIT", "WITHDRAWAL", "PAYOUT", "CHALLENGE_FEE"])]

            if df_nc_closed.empty:
                st.info("Noch keine abgeschlossenen Netcup-Prop-Trades synchronisiert.")
            else:
                for req_col in ["account_name", "entry_date", "exit_date", "symbol", "direction", "position_size", "exit_reason", "pnl_eur", "est_fees_eur", "r_multiple"]:
                    if req_col not in df_nc_closed.columns:
                        df_nc_closed[req_col] = 0.0 if req_col in ["pnl_eur", "est_fees_eur", "r_multiple", "position_size"] else ""

                df_nc_closed["account_name"] = df_nc_closed["account_name"].fillna("Unbekannt").astype(str)
                df_nc_closed["pnl_eur"] = pd.to_numeric(df_nc_closed["pnl_eur"], errors="coerce").fillna(0.0)
                df_nc_closed["est_fees_eur"] = pd.to_numeric(df_nc_closed["est_fees_eur"], errors="coerce").fillna(0.0)
                df_nc_closed["r_multiple"] = pd.to_numeric(df_nc_closed["r_multiple"], errors="coerce").fillna(0.0)

                nc_acc_opts = ["Alle Prop-Konten"] + sorted(df_nc_closed["account_name"].unique().tolist())
                sel_nc_acc = st.selectbox("Konto filtern:", nc_acc_opts, index=0, key="fleet_netcup_hist_filter")

                df_nc_view = df_nc_closed if sel_nc_acc == "Alle Prop-Konten" else df_nc_closed[df_nc_closed["account_name"] == sel_nc_acc].copy()

                def _parse_nc_exit_dt(val):
                    s = str(val).strip()
                    for dt_fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
                        try:
                            return datetime.datetime.strptime(s, dt_fmt)
                        except ValueError:
                            pass
                    try:
                        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
                    except Exception:
                        return datetime.datetime.min

                df_nc_view["_sort_dt"] = df_nc_view["exit_date"].apply(_parse_nc_exit_dt)
                df_nc_view = df_nc_view.sort_values(by="_sort_dt", ascending=False).drop(columns=["_sort_dt"])

                nc_total_pnl = float(df_nc_view["pnl_eur"].sum())
                nc_total_fees = float(df_nc_view["est_fees_eur"].sum())
                nc_trade_cnt = len(df_nc_view)
                nc_wins = int((df_nc_view["pnl_eur"] > 0).sum())
                nc_winrate = (nc_wins / nc_trade_cnt * 100.0) if nc_trade_cnt > 0 else 0.0

                c_nh1, c_nh2, c_nh3 = st.columns(3)
                c_nh1.metric("Realisierter Netto-PnL (€)", f"{nc_total_pnl:,.2f} €", f"Kalk. Gebühren: {nc_total_fees:,.2f} €", delta_color="off")
                c_nh2.metric("Abgeschlossene Trades", f"{nc_trade_cnt}")
                c_nh3.metric("Winrate (%)", f"{nc_winrate:.1f} %")

                df_nc_disp = df_nc_view[["account_name", "entry_date", "exit_date", "symbol", "direction", "position_size", "exit_reason", "pnl_eur", "est_fees_eur", "r_multiple"]].copy()
                df_nc_disp["pnl_eur"] = df_nc_disp["pnl_eur"].apply(lambda x: f"{x:.2f} €")
                df_nc_disp["est_fees_eur"] = df_nc_disp["est_fees_eur"].apply(lambda x: f"{x:.2f} €")
                df_nc_disp["r_multiple"] = df_nc_disp["r_multiple"].apply(lambda x: f"{x:.2f} R")
                df_nc_disp.rename(columns={
                    "account_name": "Konto",
                    "entry_date": "Entry",
                    "exit_date": "Exit",
                    "symbol": "Ticker",
                    "direction": "Richtung",
                    "position_size": "Größe",
                    "exit_reason": "Exit-Grund",
                    "pnl_eur": "Netto-PnL (€)",
                    "est_fees_eur": "Kalk. Gebühren (€)",
                    "r_multiple": "R-Multiple"
                }, inplace=True)

                st.dataframe(df_nc_disp, hide_index=True, use_container_width=True)
            
        private_accs = [fa for fa in fleet_accounts.values() if fa["class"] == "private"]
        if private_accs:
            st.markdown("---")
            st.markdown("### 👤 Private Depots & Swing-Konten")
            c_priv = st.columns(min(len(private_accs), 4))
            for i, fa in enumerate(private_accs):
                with c_priv[i % 4]:
                    txs = open_trades_fleet[fa["id"]]
                    r_eur = sum(_safe_float(t.get("current_risk_eur", t.get("planned_risk_eur", 0.0)), 0.0) for t in txs)
                    with st.container(border=True):
                        st.markdown(f"**{fa['name']}**")
                        st.caption(f"Kapital: {fa['equity']:,.2f} {fa['currency']} | Whitelist: {len(fa['tickers'])}")
                        st.metric("Offene Trades", len(txs), f"Risk: {r_eur:.2f} €", delta_color="off")
                        priv_realized_pnl = _safe_float(fa.get("realized_daily_pnl"), 0.0)
                        priv_unrealized_pnl = _safe_float(fa.get("unrealized_pnl"), 0.0)
                        st.caption(
                            f"Realisiert (Heute): {priv_realized_pnl:+,.2f} {fa['currency']} | "
                            f"Offen / Buch: {priv_unrealized_pnl:+,.2f} {fa['currency']}"
                        )

    _render_fleet_cockpit_fragment()
#endregion

#region DANGER ZONE
st.markdown("---")
_dz_feedback = st.session_state.pop("dz_feedback_msg", None)
if _dz_feedback:
    st.toast(_dz_feedback, icon="✅")

with st.expander("⚠️ Danger Zone (Werkseinstellungen)", expanded=bool(_dz_feedback)):
    if _dz_feedback:
        st.success(_dz_feedback)
    st.warning("Hier kannst du das gesamte Dashboard auf den Auslieferungszustand zurücksetzen. Alle Ticker, individuellen Einstellungen und Listen werden restlos gelöscht.")
    clean_slate_check = st.checkbox("⚠️ Ich bestätige: Mein persönliches Trade-Journal unwiderruflich auf Null zurücksetzen", key="clean_slate_confirm_check")
    with st.popover("🧹 V1.0.0 Clean Slate: Mein Trade-Journal leeren", disabled=not clean_slate_check, use_container_width=True):
        st.error("🚨 ACHTUNG: Dies tilgt sämtliche offenen und geschlossenen Trades in deinem persönlichen Konto restlos (deine Ticker-Listen und Einstellungen bleiben erhalten). Andere Benutzer bleiben unberührt!")
        if st.button("💥 Ja, mein Trade-Journal jetzt endgültig leeren", type="primary", use_container_width=True, key="btn_clean_slate_final"):
            cols = ['id', 'account_name', 'entry_date', 'exit_date', 'symbol', 'name', 'direction', 'signal_price', 'entry_price', 'currency', 'fx_rate', 'position_size', 'contract_type', 'point_value', 'base_currency', 'invest_eur', 'sl_price', 'current_sl', 'tp_price', 'planned_risk_eur', 'current_risk_eur', 'est_fees_eur', 'master_score', 'setup_type', 'mc_robustness', 'atr_days', 'exit_mode', 'status', 'exit_price', 'pnl_eur', 'pnl_pct', 'r_multiple', 'exit_reason', 'notes', 'strategy_version', 'execution_type']
            user_j_path = get_user_file("trade_journal.csv")
            os.makedirs(os.path.dirname(user_j_path), exist_ok=True)
            prev_count = 0
            if os.path.exists(user_j_path):
                try:
                    prev_count = len(pd.read_csv(user_j_path))
                except Exception:
                    prev_count = 0
            pd.DataFrame(columns=cols).to_csv(user_j_path, index=False)
            with open(get_user_file("alert_state.json"), "w", encoding="utf-8") as f:
                json.dump({}, f)
            st.session_state.pop("clean_slate_confirm_check", None)
            if prev_count > 0:
                st.session_state["dz_feedback_msg"] = f"🧹 Clean Slate ausgeführt: {prev_count} Einträge aus deinem persönlichen Trade-Journal wurden restlos gelöscht!"
            else:
                st.session_state["dz_feedback_msg"] = "ℹ️ Clean Slate ausgeführt: Dein Trade-Journal war bereits leer (0 Einträge) und wurde frisch initialisiert."
            st.rerun()

    danger_check = st.checkbox("⚠️ Ich möchte mein persönliches Dashboard unwiderruflich auf Werkseinstellungen zurücksetzen", key="danger_user_reset_check")
    with st.popover("🚨 Mein Konto auf Werkseinstellungen zurücksetzen", disabled=not danger_check, use_container_width=True):
        st.error("🚨 ACHTUNG: Dies setzt deine Ticker-Listen, Kontoeinstellungen und dein persönliches Trade-Journal auf den Auslieferungszustand zurück. Andere Benutzer bleiben unberührt!")
        if st.button("💥 Ja, mein Konto jetzt unwiderruflich zurücksetzen", type="primary", use_container_width=True, key="btn_user_factory_reset_final"):
            user_cfg_path = get_user_file("ticker_config.json")
            os.makedirs(os.path.dirname(user_cfg_path), exist_ok=True)
            default_config = {
                "global_settings": {"rsi_defensiv": 35.0, "rsi_aggressiv": 30.0, "rsi_sell_defensiv": 70.0, "rsi_sell_aggressiv": 80.0, "ema_trend_default": 200.0, "custom_sectors": [], "risk_mode": "Festes Euro-Risiko (€)", "account_size": 10000.0, "risk_eur": 100.0, "risk_pct": 1.0, "fixed_investment": 1000.0, "currency_view": "Duale Ansicht (Original & EUR)", "dynamic_risk_scaling": False, "fee_mode": "Keine Gebühren / Raw", "tax_jurisdiction": "DE"},
                "pro_mode_settings": {"ema200_killer": "Aktiv", "rsi_aktiv": "Aktiv", "bollinger_aktiv": "Aktiv", "macd_aktiv": "Aktiv", "volumen_aktiv": "Aktiv", "keltner_aktiv": "Aktiv", "plateau_aktiv": "Inaktiv"},
                "esg_blacklist": {"aktiv": False, "tickers": ["NESN.SW", "GLEN.L", "RHM.DE"]}, 
                "tab2_settings": {"tf": "1d", "rsi_buy": 30.0, "rsi_sell": 70.0},
                "tab3_settings": {"tf_futures": "1h", "tf_forex": "4h", "rsi_short_entry": 70.0, "rsi_long_entry": 30.0},
                "tickers": [], 
                "screener_tickers": [], 
                "prop_watchlist": [],
                "futures_tickers": [{"symbol": "NQ=F", "name": "Nasdaq 100"}],
                "lab_accounts": {
                    "default": {
                        "id": "default", "name": "Privatkonto (10k)", "account_size": 10000.0, "risk_pct": 1.0, 
                        "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Bitpanda Fusion (0.10% / 0.05%)", 
                        "min_score": 70, "years": 5, "tickers": [], "last_backtest": None, "tax_category": "private", "exit_profile": "private_alpha",
                        "broker_account_id": "", "execution_mode": "CO_PILOT"
                    },
                    "apex": {
                        "id": "apex", "name": "Apex 50k Demo", "account_size": 50000.0, "risk_pct": 1.0, 
                        "compounding": "inactive", "trailing_stop": "active", "broker_profile": "Apex / CME Futures (Insti-Rate)", 
                        "min_score": 60, "years": 2, "tickers": ["NQ=F"], "last_backtest": None, "tax_category": "prop_firm", "exit_profile": "apex_lock",
                        "broker_account_id": "", "execution_mode": "CO_PILOT"
                    },
                    "ftmo": {
                        "id": "ftmo", "name": "FTMO 50k Demo", "account_size": 50000.0, "risk_pct": 1.0, 
                        "compounding": "inactive", "trailing_stop": "active", "broker_profile": "FTMO / Forex (Raw Spread)", 
                        "min_score": 60, "years": 2, "tickers": ["USDJPY=X", "GBPUSD=X"], "last_backtest": None, "tax_category": "prop_firm", "exit_profile": "ftmo_swing",
                        "broker_account_id": "", "execution_mode": "CO_PILOT"
                    }
                },
                "scan_universes": {}
            }
            with open(user_cfg_path, "w", encoding="utf-8") as f:
                json.dump(default_config, f, indent=4)
                
            cols = ['id', 'account_name', 'entry_date', 'exit_date', 'symbol', 'name', 'direction', 'signal_price', 'entry_price', 'currency', 'fx_rate', 'position_size', 'contract_type', 'point_value', 'base_currency', 'invest_eur', 'sl_price', 'current_sl', 'tp_price', 'planned_risk_eur', 'current_risk_eur', 'est_fees_eur', 'master_score', 'setup_type', 'mc_robustness', 'atr_days', 'exit_mode', 'status', 'exit_price', 'pnl_eur', 'pnl_pct', 'r_multiple', 'exit_reason', 'notes', 'strategy_version', 'execution_type']
            pd.DataFrame(columns=cols).to_csv(get_user_file("trade_journal.csv"), index=False)
            
            with open(get_user_file("alert_state.json"), "w", encoding="utf-8") as f:
                json.dump({}, f)
                
            st.session_state.config = load_config()
            for transient_key in ["scanner_results", "watchlist_results", "futures_scan_results", "active_order_ticker", "active_futures_order", "scanner_favorite_tickers", "scanner_info_tickers", "watchlist_info_tickers", "futures_info_tickers", "active_lab_account", "transfer_candidates", "danger_user_reset_check", "clean_slate_confirm_check"]:
                st.session_state.pop(transient_key, None)
                
            st.session_state["dz_feedback_msg"] = "🔄 Werkseinstellungen wiederhergestellt: Deine persönlichen Konten, Ticker-Listen und dein Trade-Journal wurden auf den Auslieferungszustand zurückgesetzt!"
            st.rerun()
#endregion