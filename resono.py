from typing import Dict, Any

def evaluate_account_risk(account_dict: Dict[str, Any], signal_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Kernevaluierung des Account-Risikos (RESONO-Modul).
    Prüft Puffer, Kollisionen und setzt Phasen-Resonanz (Dreizonen-Modell) um.
    """
    import math
    account_id = account_dict.get('account_id', 'Unknown')
    account_type = str(account_dict.get('account_type', 'evaluation')).strip().lower()
    eod_keywords = ("eod_futures", "eod futures", "eod-futures", "mffu", "tradeify")
    eod_check_fields = (
        account_type,
        str(account_dict.get('broker_profile') or '').strip().lower(),
        str(account_dict.get('exit_profile') or '').strip().lower(),
        str(account_dict.get('name') or '').strip().lower(),
        str(account_id or '').strip().lower(),
    )
    is_eod_futures = any(kw in field for field in eod_check_fields for kw in eod_keywords)

    raw_account_size = None
    for size_key in ('account_size', 'initial_balance', 'start_cap'):
        if account_dict.get(size_key) is not None:
            raw_account_size = account_dict.get(size_key)
            break
    account_size = float(raw_account_size) if raw_account_size is not None else (100000.0 if is_eod_futures else 50000.0)
    current_balance = float(account_dict.get('current_balance', 0.0))
    high_watermark = float(account_dict.get('high_watermark', 0.0))
    
    raw_symbol = str(signal_dict.get('ticker', signal_dict.get('symbol', 'MNQ'))).strip().upper()
    cme_mapping = {
        "NQ=F": "MNQ", "NQ": "MNQ", "MNQ": "MNQ", "MNQ=F": "MNQ",
        "ES=F": "MES", "ES": "MES", "MES": "MES",
        "YM=F": "MYM", "YM": "MYM", "MYM": "MYM",
        "RTY=F": "M2K", "RTY": "M2K", "M2K": "M2K",
        "CL=F": "MCL", "CL": "MCL", "MCL": "MCL", "MCL=F": "MCL",
        "GC=F": "MGC", "GC": "MGC", "MGC": "MGC", "MGC=F": "MGC",
        "6E=F": "M6E", "6E": "M6E", "M6E": "M6E", "M6E=F": "M6E",
        "SI=F": "SIL", "SI": "SIL", "SIL": "SIL",
        "NG=F": "QG", "NG": "QG", "QG": "QG",
        "HG=F": "MHG", "HG": "MHG", "MHG": "MHG"
    }
    ticker = cme_mapping.get(raw_symbol, raw_symbol)
    symbol = ticker

    stop_distance = float(signal_dict.get('stop_distance_points', signal_dict.get('stop_loss_distance', 0.0)))
    point_value_defaults = {"MNQ": 2.0, "MGC": 10.0, "MCL": 100.0, "M6E": 12500.0}
    raw_point_value = signal_dict.get('point_value')
    point_value = float(raw_point_value) if raw_point_value is not None else point_value_defaults.get(ticker, 1.0)
    score = float(signal_dict.get('score', signal_dict.get('master_score', 0.0)))

    # VETO STUFE 1: Whitelist-Prüfung
    if is_eod_futures:
        allowed_futures = ["MNQ", "MGC", "MCL", "M6E", "NQ=F", "GC=F", "CL=F", "6E=F", "MNQ=F", "MGC=F", "MCL=F", "M6E=F"]
        if ticker not in allowed_futures and raw_symbol not in allowed_futures:
            return {
                "allowed": False, "max_contracts": 0, "zone": "RED",
                "status_code": "UNAUTHORIZED_PROP_ASSET",
                "ui_reason": f"Asset '{ticker}' ist nicht im EOD-Futures Master-Kader validiert.",
                'risk_buffer_usd': 0.0, 'ko_threshold_usd': 0.0, 'trade_risk_usd': 0.0,
                'ui_badge': '🔴 Gesperrt (Asset)'
            }
    else:
        allowed_futures = ["MNQ", "MCL", "NQ=F", "CL=F"]
        if ticker not in allowed_futures and raw_symbol not in allowed_futures:
            return {
                "allowed": False, "max_contracts": 0, "zone": "RED",
                "status_code": "UNAUTHORIZED_PROP_ASSET",
                "ui_reason": f"Asset '{ticker}' ist nicht im Apex Master-Kader validiert.",
                'risk_buffer_usd': 0.0, 'ko_threshold_usd': 0.0, 'trade_risk_usd': 0.0,
                'ui_badge': '🔴 Gesperrt (Asset)'
            }
        
    # VETO STUFE 2: Belegungs-Prüfung
    has_open_position = bool(account_dict.get('has_open_position', False))
    if is_eod_futures:
        raw_open_count = account_dict.get('open_positions_count')
        open_positions_count = int(raw_open_count) if raw_open_count is not None else (1 if has_open_position else 0)
        if open_positions_count >= 2:
            return {
                'allowed': False, 'max_contracts': 0, 'zone': 'RED',
                'status_code': 'VETO_OCCUPIED',
                'risk_buffer_usd': 0.0, 'ko_threshold_usd': 0.0, 'trade_risk_usd': 0.0,
                'ui_badge': '🔴 Gesperrt', 'ui_reason': 'Konto belegt: Maximal 2 offene Futures-Positionen gleichzeitig erlaubt.'
            }
        raw_open_symbols = account_dict.get('open_symbols')
        if raw_open_symbols:
            norm_open_symbols = set()
            for osym in raw_open_symbols:
                osym_u = str(osym).strip().upper()
                if osym_u:
                    norm_open_symbols.add(osym_u)
                    norm_open_symbols.add(cme_mapping.get(osym_u, osym_u))
            if ticker in norm_open_symbols or raw_symbol in norm_open_symbols:
                return {
                    'allowed': False, 'max_contracts': 0, 'zone': 'RED',
                    'status_code': 'VETO_OCCUPIED',
                    'risk_buffer_usd': 0.0, 'ko_threshold_usd': 0.0, 'trade_risk_usd': 0.0,
                    'ui_badge': '🔴 Gesperrt', 'ui_reason': f"Asset '{ticker}' bereits offen: Maximal 1 Position pro Asset erlaubt."
                }
    elif has_open_position:
        return {
            'allowed': False, 'max_contracts': 0, 'zone': 'RED',
            'status_code': 'VETO_OCCUPIED',
            'risk_buffer_usd': 0.0, 'ko_threshold_usd': 0.0, 'trade_risk_usd': 0.0,
            'ui_badge': '🔴 Gesperrt', 'ui_reason': 'Konto belegt: Maximal 1 offener Trade erlaubt'
        }
        
    # VETO STUFE 3: Parameter-Validierung
    if stop_distance <= 0.0 or point_value <= 0.0:
        return {
            'allowed': False, 'max_contracts': 0, 'zone': 'RED',
            'status_code': 'INVALID_SL_DISTANCE',
            'risk_buffer_usd': 0.0, 'ko_threshold_usd': 0.0, 'trade_risk_usd': 0.0,
            'ui_badge': '🔴 Fehler (SL/PV)', 'ui_reason': 'Stop-Distance oder Point-Value ungültig (<= 0).'
        }

    # VETO STUFE 4: Risikobudget & Zonen-Evaluation
    loss_per_contract = stop_distance * point_value
    
    raw_daily_limit = None
    for d_key in ('daily_loss_limit', 'daily_loss'):
        if account_dict.get(d_key) is not None:
            raw_daily_limit = account_dict.get(d_key)
            break
    daily_loss_limit = float(raw_daily_limit) if raw_daily_limit is not None else (0.0 if is_eod_futures else account_size * 0.025)

    max_dd_limit = None
    for dd_key in ('max_trailing_dd', 'trail_dd', 'max_dd_limit'):
        dd_val = account_dict.get(dd_key)
        if dd_val is not None and float(dd_val) > 0.0:
            max_dd_limit = float(dd_val)
            break
    if max_dd_limit is None:
        max_dd_limit = account_size * 0.03 if is_eod_futures else account_size * 0.05
    
    raw_ko_threshold = high_watermark - max_dd_limit
    if is_eod_futures:
        ko_freeze_floor = account_size + (account_size * 0.001)
        ko_threshold_usd = ko_freeze_floor if raw_ko_threshold >= ko_freeze_floor else raw_ko_threshold
    else:
        ko_threshold_usd = 50100.0 if raw_ko_threshold >= 50100.0 else raw_ko_threshold
    calculated_max_dd_buffer = max(0.0, current_balance - ko_threshold_usd)
    
    raw_max_dd_buffer = None
    for buf_key in ('max_dd_buffer', 'risk_buffer_usd', 'buffer_to_ko'):
        if account_dict.get(buf_key) is not None:
            raw_max_dd_buffer = account_dict.get(buf_key)
            break
    max_dd_buffer = float(raw_max_dd_buffer) if raw_max_dd_buffer is not None else calculated_max_dd_buffer

    raw_daily_buffer = account_dict.get('daily_buffer')
    daily_buffer = float(raw_daily_buffer) if raw_daily_buffer is not None else daily_loss_limit

    if is_eod_futures:
        if daily_loss_limit <= 0.0:
            effective_ratio = (max_dd_buffer / max_dd_limit) if max_dd_limit > 0 else 0.0
        else:
            effective_ratio = min(daily_buffer / daily_loss_limit, max_dd_buffer / max_dd_limit) if max_dd_limit > 0 else 0.0
    else:
        effective_ratio = min(daily_buffer / daily_loss_limit, max_dd_buffer / max_dd_limit) if daily_loss_limit > 0 and max_dd_limit > 0 else 0.0
    
    allowed = False
    status_code = ""
    zone_cap = 0
    ui_badge = ""
    ui_reason = ""

    if is_eod_futures:
        # Proportionale Gangschaltung: EVAL_TURBO vs. FUNDED_SHIELD
        explicit_gear = None
        for g_key in ('risk_gear', 'eod_gear', 'gear'):
            g_val = account_dict.get(g_key)
            if g_val is not None:
                g_norm = str(g_val).strip().upper()
                if g_norm in ('EVAL_TURBO', 'FUNDED_SHIELD'):
                    explicit_gear = g_norm
                    break

        if explicit_gear is not None:
            active_gear = explicit_gear
        else:
            acc_name_low = str(account_dict.get('name') or '').strip().lower()
            is_funded_flag = bool(account_dict.get('is_funded', False))
            has_funded_kw = any(kw in field for field in (account_type, acc_name_low) for kw in ('funded', 'pa', 'live'))
            if has_funded_kw or is_funded_flag or ko_threshold_usd >= ko_freeze_floor:
                active_gear = 'FUNDED_SHIELD'
            else:
                active_gear = 'EVAL_TURBO'

        raw_max_trade_risk = account_dict.get('max_trade_risk_usd')
        if raw_max_trade_risk is not None and float(raw_max_trade_risk) > 0.0:
            base_max_risk = float(raw_max_trade_risk)
        else:
            base_max_risk = account_size * 0.0035 if active_gear == 'EVAL_TURBO' else account_size * 0.0025

        max_contracts_cap = 15
        for cap_key in ('max_contracts_cap', 'max_contracts'):
            raw_cap = account_dict.get(cap_key)
            if raw_cap is not None and not isinstance(raw_cap, bool):
                try:
                    parsed_cap = float(raw_cap)
                    if math.isfinite(parsed_cap) and parsed_cap > 0.0:
                        max_contracts_cap = max(1, math.floor(parsed_cap))
                        break
                except (ValueError, TypeError):
                    pass

        if effective_ratio >= 0.60:
            allowed = True
            status_code = 'GREEN_FULL'
            zone_cap = max_contracts_cap
            max_trade_risk = base_max_risk
            ui_badge = f'🟢 Freigegeben ({zone_cap} {ticker})'
            ui_reason = f'Grüne Zone (Quote: {effective_ratio:.2f} | Gang: {active_gear}, Limit: {max_trade_risk:.2f} USD).'
        elif 0.32 <= effective_ratio < 0.60:
            allowed = True
            status_code = 'YELLOW_THROTTLED'
            zone_cap = min(1, max_contracts_cap)
            max_trade_risk = base_max_risk * 0.5
            ui_badge = f'🟡 Schonmodus ({zone_cap} {ticker})'
            ui_reason = f'Gelbe Zone (Quote: {effective_ratio:.2f} | Gang: {active_gear}, Limit: {max_trade_risk:.2f} USD). Defensiver Schonmodus.'
        else:
            allowed = False
            status_code = 'MUTED_RED_ZONE'
            zone_cap = 0
            max_trade_risk = base_max_risk * 0.5
            ui_badge = '🔴 Stummgeschaltet'
            ui_reason = f'Rote Zone (Quote: {effective_ratio:.2f} | Gang: {active_gear}).'

            # Ausnahme Sniper-Reha (EOD-Futures)
            if score >= 75.0:
                erlaubtes_risiko = min(0.20 * max_dd_buffer, base_max_risk * 0.5)
                if max_dd_buffer > 0 and round(loss_per_contract, 6) <= round(erlaubtes_risiko, 6):
                    allowed = True
                    status_code = 'SNIPER_REHAB'
                    zone_cap = min(1, max_contracts_cap)
                    max_trade_risk = erlaubtes_risiko
                    ui_badge = f'🎯 Sniper-Reha ({zone_cap} {ticker})'
                    ui_reason = f'Rote Zone Sniper (Gang: {active_gear}): Risiko {loss_per_contract:.2f} <= {erlaubtes_risiko:.2f}.'

        if allowed and round(loss_per_contract, 6) > round(max_trade_risk, 6):
            allowed = False
            zone_cap = 0
            status_code = 'SL_TOO_WIDE'
            ui_badge = '🔴 Gesperrt (SL)'
            ui_reason = f'Stop-Loss zu weit (Risiko {loss_per_contract:.2f} > Deckel {max_trade_risk:.2f} | Gang: {active_gear}).'

        risk_capped_qty = math.floor((max_trade_risk + 1e-9) / loss_per_contract) if loss_per_contract > 0 else 0
        max_contracts = min(zone_cap, risk_capped_qty) if allowed else 0
        if allowed and risk_capped_qty > max_contracts and max_contracts == max_contracts_cap:
            ui_reason += f' [Gedrosselt durch Micro-Kontrakt-Deckel: max. {max_contracts_cap} Kontrakte]'
    else:
        if effective_ratio >= 0.60:
            allowed = True
            status_code = 'GREEN_FULL'
            zone_cap = 2 if ticker == 'MCL' else 3
            ui_badge = f'🟢 Freigegeben ({zone_cap} {ticker})'
            ui_reason = f'Grüne Zone (Quote: {effective_ratio:.2f}).'
        elif 0.32 <= effective_ratio < 0.60:
            allowed = True
            status_code = 'YELLOW_THROTTLED'
            zone_cap = 1
            ui_badge = f'🟡 Schonmodus (1 {ticker})'
            ui_reason = f'Gelbe Zone (Quote: {effective_ratio:.2f}). Defensiver Schonmodus.'
        else:
            allowed = False
            status_code = 'MUTED_RED_ZONE'
            zone_cap = 0
            ui_badge = '🔴 Stummgeschaltet'
            ui_reason = f'Rote Zone (Quote: {effective_ratio:.2f}).'
            
            # Ausnahme Sniper-Reha
            if score >= 75.0:
                effective_buffer = max(0.0, min(daily_buffer, max_dd_buffer))
                erlaubtes_risiko = 0.20 * effective_buffer
                max_trade_risk_reha = daily_loss_limit * 0.10
                if loss_per_contract <= erlaubtes_risiko and loss_per_contract <= max_trade_risk_reha and effective_buffer > 0:
                    allowed = True
                    status_code = 'SNIPER_REHAB'
                    zone_cap = 1
                    ui_badge = f'🎯 Sniper-Reha (1 {ticker})'
                    ui_reason = f'Rote Zone Sniper: Risiko {loss_per_contract:.2f} <= {erlaubtes_risiko:.2f}.'

        # Mathematischer 10%-Risikodeckel
        max_trade_risk = daily_loss_limit * 0.10
        if loss_per_contract > max_trade_risk:
            allowed = False
            zone_cap = 0
            status_code = 'SL_TOO_WIDE'
            ui_badge = '🔴 Gesperrt (SL)'
            ui_reason = f'Stop-Loss zu weit (Risiko {loss_per_contract:.2f} > Deckel {max_trade_risk:.2f}).'
            
        risk_capped_qty = math.floor(max_trade_risk / loss_per_contract) if loss_per_contract > 0 else 0
        max_contracts = min(zone_cap, risk_capped_qty) if allowed else 0
    
    if max_contracts == 0 and allowed:
        allowed = False
        status_code = 'SL_TOO_WIDE'
        ui_badge = '🔴 Gesperrt (SL)'
        ui_reason = f'Risiko für 1 Kontrakt ({loss_per_contract:.2f}) übersteigt Limit ({max_trade_risk:.2f}).'
    elif allowed:
        # Dynamisches Poka-Yoke UI-Badge mit der freigegebenen Kontraktzahl
        if 'GREEN' in status_code:
            ui_badge = f'🟢 Freigegeben ({max_contracts} {symbol})'
        elif 'YELLOW' in status_code:
            ui_badge = f'🟡 Schonmodus ({max_contracts} {symbol})'
        elif status_code == 'SNIPER_REHAB':
            ui_badge = f'🎯 Sniper-Reha ({max_contracts} {symbol})'
            
        if max_contracts < zone_cap:
            ui_reason += f' [Gedrosselt durch Risikodeckel: {max_contracts} max]'

    return {
        'allowed': allowed,
        'status_code': status_code,
        'max_contracts': max_contracts,
        'risk_buffer_usd': round(max_dd_buffer, 2),
        'ko_threshold_usd': round(ko_threshold_usd, 2),
        'trade_risk_usd': round(loss_per_contract, 2),
        'ui_badge': ui_badge,
        'ui_reason': ui_reason
    }
def calculate_plateau_distance(symbol: str, master_score: float) -> float:
    """
    Berechnet die statistische Setup-Güte basierend auf den validierten Optimum-Korridoren.
    """
    if symbol == 'MNQ':
        opt_min, opt_max = 55.0, 60.0
    elif symbol == 'MCL':
        opt_min, opt_max = 65.0, 70.0
    elif symbol in ('MGC', 'M6E', 'GC=F', '6E=F'):
        opt_min, opt_max = 65.0, 75.0
    else:
        opt_min, opt_max = 0.0, 0.0

    if master_score < opt_min:
        return opt_min - master_score
    elif master_score > opt_max:
        return master_score - opt_max
    else:
        return 0.0


def evaluate_fleet(accounts_list: list, incoming_signals: list) -> dict:
    """
    Bewertet eine Flotte von Konten und löst Kollisionen bei zeitgleichen Signalen algorithmisch auf.
    """
    # Signale sortieren: Geringste Distanz zuerst, bei Gleichstand höchster Score
    sorted_signals = sorted(
        incoming_signals, 
        key=lambda sig: (
            calculate_plateau_distance(sig.get('symbol', ''), float(sig.get('master_score', 0.0))),
            -float(sig.get('master_score', 0.0))
        )
    )

    fleet_summary = {
        'total_accounts': len(accounts_list),
        'approved_accounts': 0,
        'throttled_accounts': 0,
        'muted_accounts': 0,
        'total_risk_usd': 0.0
    }
    
    allocations = []

    for acc in accounts_list:
        acc_id = acc.get('account_id', 'Unknown')
        
        # Veto-Check vorab für belegte Konten
        if acc.get('has_open_position', False):
            dummy_sig = sorted_signals[0] if sorted_signals else {'symbol': 'NONE', 'stop_distance_points': 0, 'point_value': 0}
            res = evaluate_account_risk(acc, dummy_sig)
            allocations.append({
                'account_id': acc_id,
                'allocated_symbol': None,
                'max_contracts': 0,
                'status_code': res['status_code'],
                'ui_badge': res['ui_badge'],
                'ui_reason': res['ui_reason']
            })
            fleet_summary['muted_accounts'] += 1
            continue

        allocated = False
        best_res = None

        for sig in sorted_signals:
            res = evaluate_account_risk(acc, sig)
            if best_res is None:
                best_res = res  # Fallback merken, falls kein Signal erlaubt ist
            
            if res['allowed']:
                allocations.append({
                    'account_id': acc_id,
                    'allocated_symbol': sig.get('symbol'),
                    'max_contracts': res['max_contracts'],
                    'status_code': res['status_code'],
                    'ui_badge': res['ui_badge'],
                    'ui_reason': res['ui_reason']
                })
                fleet_summary['total_risk_usd'] += res['trade_risk_usd'] * res['max_contracts']
                
                if res['status_code'] == 'GREEN_FULL':
                    fleet_summary['approved_accounts'] += 1
                else:
                    fleet_summary['throttled_accounts'] += 1
                
                allocated = True
                break
        
        # Fallback: Wenn kein Signal zugewiesen werden konnte (oder keins existiert)
        if not allocated:
            if best_res is not None:
                allocations.append({
                    'account_id': acc_id,
                    'allocated_symbol': None,
                    'max_contracts': 0,
                    'status_code': best_res['status_code'],
                    'ui_badge': best_res['ui_badge'],
                    'ui_reason': best_res['ui_reason']
                })
                fleet_summary['muted_accounts'] += 1
            else:
                # Edge Case: incoming_signals Liste war komplett leer
                allocations.append({
                    'account_id': acc_id,
                    'allocated_symbol': None,
                    'max_contracts': 0,
                    'status_code': 'NO_SIGNAL',
                    'ui_badge': '⚪ Kein Signal',
                    'ui_reason': 'Keine Signale zur Zuweisung übergeben.'
                })

    return {
        'fleet_summary': fleet_summary,
        'allocations': allocations
    }
def evaluate_ftmo_risk(account_dict: Dict[str, Any], signal_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Bewertet das Risiko und berechnet die Positionsgröße (Lots) für FTMO Forex-Swings
    basierend auf dem Flaschenhals-Prinzip (Minimum aus Tagespuffer und Max-DD-Puffer)
    inklusive Sniper-Rehabilitationsmodus in der Roten Zone.
    """
    import math
    raw_account_size = None
    for size_key in ("account_size", "initial_balance", "start_cap"):
        if account_dict.get(size_key) is not None:
            raw_account_size = account_dict.get(size_key)
            break
    if raw_account_size is not None:
        account_size = float(raw_account_size)
    elif account_dict.get("current_balance") is not None:
        account_size = float(account_dict.get("current_balance"))
    else:
        account_size = 100000.0
    current_balance = float(account_dict.get("current_balance", account_size))

    darwin_keywords = ("darwinex", "darwin")
    darwin_check_fields = (
        str(account_dict.get("account_type") or "").strip().lower(),
        str(account_dict.get("broker_profile") or "").strip().lower(),
        str(account_dict.get("exit_profile") or "").strip().lower(),
        str(account_dict.get("name") or "").strip().lower(),
        str(account_dict.get("account_id") or "").strip().lower(),
    )
    is_darwinex = any(kw in field for field in darwin_check_fields for kw in darwin_keywords)

    if is_darwinex:
        # Stufe 0 (Darwinex): Konto-Notbremse ohne Tageslimit und ohne Puffer-Halbierung
        raw_max_dd_pct = account_dict.get("max_drawdown_pct")
        max_drawdown_pct = float(raw_max_dd_pct) if raw_max_dd_pct is not None else 0.10
        if max_drawdown_pct > 1.0:
            max_drawdown_pct = max_drawdown_pct / 100.0
        effective_threshold_usd = account_size * (1.0 - max_drawdown_pct)
        effective_buffer = max(0.0, current_balance - effective_threshold_usd)

        if max_drawdown_pct > 0.0 and current_balance <= effective_threshold_usd:
            return {
                'allowed': False,
                'zone': 'RED',
                'status_code': 'MUTED_RED_ZONE',
                'max_lots': 0.0,
                'daily_buffer_usd': 0.0,
                'effective_buffer': round(effective_buffer, 2),
                'effective_threshold_usd': round(effective_threshold_usd, 2),
                'allocated_risk_usd': 0.0,
                'ui_badge': '🔴 Notbremse (DD)',
                'ui_reason': f'🚨 Darwinex Konto-Notbremse aktiv: Kontostand {current_balance:.2f} <= Schwelle {effective_threshold_usd:.2f} (Max-DD {max_drawdown_pct * 100.0:.1f}%).'
            }

        # Stufe 1 (Darwinex): Kanonische Symbol-Normalisierung & Whitelist
        darwin_symbol_map = {
            "EURUSD": "EURUSD", "EURUSD=X": "EURUSD",
            "GBPUSD": "GBPUSD", "GBPUSD=X": "GBPUSD",
            "USDJPY": "USDJPY", "USDJPY=X": "USDJPY",
            "XAUUSD": "XAUUSD", "GC=F": "XAUUSD", "MGC": "XAUUSD",
            "XTIUSD": "XTIUSD", "USOIL": "XTIUSD", "CL=F": "XTIUSD", "MCL": "XTIUSD",
            "NDX": "NDX", "US100": "NDX", "NQ=F": "NDX", "MNQ": "NDX",
            "NONE": "NONE", "NONE=X": "NONE",
        }

        def _normalize_darwin_symbol(sym_val: Any):
            raw_s = "".join(str(sym_val if sym_val is not None else "").split()).upper()
            if not raw_s:
                return None, ""
            cleaned = raw_s
            if cleaned not in darwin_symbol_map:
                changed = True
                while changed and cleaned not in darwin_symbol_map:
                    changed = False
                    for suffix in (".PRO", ".RAW", ".P", "+"):
                        if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
                            cleaned = cleaned[:-len(suffix)]
                            changed = True
                            break
                if cleaned not in darwin_symbol_map:
                    for suffix in ("M", "C"):
                        if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
                            candidate = cleaned[:-len(suffix)]
                            if candidate in darwin_symbol_map:
                                cleaned = candidate
                                break
            return darwin_symbol_map.get(cleaned), raw_s

        raw_sym_val = signal_dict.get("ticker")
        if raw_sym_val is None or str(raw_sym_val).strip() == "":
            raw_sym_val = signal_dict.get("symbol")
        canonical_symbol, raw_symbol = _normalize_darwin_symbol(raw_sym_val)
        if canonical_symbol is None:
            return {
                'allowed': False,
                'zone': 'RED',
                'status_code': 'UNAUTHORIZED_PROP_ASSET',
                'max_lots': 0.0,
                'daily_buffer_usd': round(effective_buffer, 2),
                'effective_buffer': round(effective_buffer, 2),
                'effective_threshold_usd': round(effective_threshold_usd, 2),
                'allocated_risk_usd': 0.0,
                'ui_badge': '🔴 Gesperrt (Asset)',
                'ui_reason': f"Asset '{raw_symbol}' ist nicht im Darwinex Master-Kader freigegeben."
            }

        # Stufe 2 (Darwinex): Dreistufiger Belegungs- & Klumpenrisiko-Guard
        open_canonical_symbols = set()
        raw_open_symbols = account_dict.get("open_symbols")
        if raw_open_symbols is not None and not isinstance(raw_open_symbols, (str, bytes, dict)):
            try:
                for osym in raw_open_symbols:
                    norm_s, raw_s = _normalize_darwin_symbol(osym)
                    if norm_s is not None:
                        if norm_s != "NONE":
                            open_canonical_symbols.add(norm_s)
                    elif raw_s and raw_s != "NONE":
                        open_canonical_symbols.add(raw_s)
            except TypeError:
                pass

        open_positions_list = []
        raw_open_positions = account_dict.get("open_positions")
        if raw_open_positions is not None and not isinstance(raw_open_positions, (str, bytes, dict)):
            try:
                for pos in raw_open_positions:
                    open_positions_list.append(pos)
                    if isinstance(pos, dict):
                        pos_sym_val = None
                        for skey in ("symbol", "ticker", "instrument"):
                            if pos.get(skey) is not None and str(pos.get(skey)).strip() != "":
                                pos_sym_val = pos.get(skey)
                                break
                        if pos_sym_val is not None:
                            norm_s, raw_s = _normalize_darwin_symbol(pos_sym_val)
                            if norm_s is not None:
                                if norm_s != "NONE":
                                    open_canonical_symbols.add(norm_s)
                            elif raw_s and raw_s != "NONE":
                                open_canonical_symbols.add(raw_s)
            except TypeError:
                pass

        # Stufe 2A: Same-Symbol-Sperre (VETO_DUPLICATE_SYMBOL)
        if canonical_symbol != "NONE" and canonical_symbol in open_canonical_symbols:
            return {
                'allowed': False,
                'zone': 'RED',
                'status_code': 'VETO_DUPLICATE_SYMBOL',
                'max_lots': 0.0,
                'daily_buffer_usd': round(effective_buffer, 2),
                'effective_buffer': round(effective_buffer, 2),
                'effective_threshold_usd': round(effective_threshold_usd, 2),
                'allocated_risk_usd': 0.0,
                'ui_badge': '🔴 Gesperrt (Duplikat)',
                'ui_reason': f"Asset '{canonical_symbol}' bereits offen: Maximal 1 Position pro Asset erlaubt."
            }

        # Stufe 2B: Globaler Portfolio-Deckel (VETO_OCCUPIED)
        raw_max_open = account_dict.get("max_open_positions")
        max_open_positions = max(1, int(raw_max_open)) if raw_max_open is not None else 3
        raw_open_count = account_dict.get("open_positions_count")
        explicit_open_count = max(0, int(raw_open_count)) if raw_open_count is not None else 0
        has_open_fallback = 1 if bool(account_dict.get("has_open_position", False)) else 0
        open_count = max(len(open_positions_list), len(open_canonical_symbols), explicit_open_count, has_open_fallback)
        if open_count >= max_open_positions:
            return {
                'allowed': False,
                'zone': 'RED',
                'status_code': 'VETO_OCCUPIED',
                'max_lots': 0.0,
                'daily_buffer_usd': round(effective_buffer, 2),
                'effective_buffer': round(effective_buffer, 2),
                'effective_threshold_usd': round(effective_threshold_usd, 2),
                'allocated_risk_usd': 0.0,
                'ui_badge': '🔴 Gesperrt (Limit)',
                'ui_reason': f'Konto belegt: Positionslimit erreicht ({open_count}/{max_open_positions} offene Positionen).'
            }

        # Stufe 2C: Richtungsgebundener USD-Cluster-Deckel (VETO_USD_CLUSTER)
        raw_max_usd_cluster = account_dict.get("max_usd_cluster")
        max_usd_cluster = max(1, int(raw_max_usd_cluster)) if raw_max_usd_cluster is not None else 2

        def _normalize_darwin_direction(entry: Dict[str, Any], allow_mt5_type: bool = False):
            raw_dir = entry.get("direction")
            if raw_dir is not None and str(raw_dir).strip() != "":
                d_str = str(raw_dir).strip().upper()
                if d_str in ("LONG", "BUY"):
                    return "LONG"
                if d_str in ("SHORT", "SELL"):
                    return "SHORT"
                return None
            if allow_mt5_type:
                raw_type = entry.get("type")
                if raw_type is not None and not isinstance(raw_type, bool):
                    try:
                        t_int = int(raw_type)
                        if t_int == 0:
                            return "LONG"
                        if t_int == 1:
                            return "SHORT"
                    except (ValueError, TypeError):
                        pass
            return None

        darwin_usd_buckets = {
            ("EURUSD", "LONG"): "ANTI_USD",
            ("GBPUSD", "LONG"): "ANTI_USD",
            ("XAUUSD", "LONG"): "ANTI_USD",
            ("USDJPY", "SHORT"): "ANTI_USD",
            ("EURUSD", "SHORT"): "PRO_USD",
            ("GBPUSD", "SHORT"): "PRO_USD",
            ("XAUUSD", "SHORT"): "PRO_USD",
            ("USDJPY", "LONG"): "PRO_USD",
        }
        signal_direction = _normalize_darwin_direction(signal_dict, allow_mt5_type=False)
        signal_bucket = darwin_usd_buckets.get((canonical_symbol, signal_direction))
        if signal_bucket in ("ANTI_USD", "PRO_USD"):
            usd_cluster_count = 0
            for pos in open_positions_list:
                if not isinstance(pos, dict):
                    continue
                pos_sym_val = None
                for skey in ("symbol", "ticker", "instrument"):
                    if pos.get(skey) is not None and str(pos.get(skey)).strip() != "":
                        pos_sym_val = pos.get(skey)
                        break
                if pos_sym_val is None:
                    continue
                pos_canonical, _ = _normalize_darwin_symbol(pos_sym_val)
                pos_dir = _normalize_darwin_direction(pos, allow_mt5_type=True)
                if darwin_usd_buckets.get((pos_canonical, pos_dir)) == signal_bucket:
                    usd_cluster_count += 1
            if usd_cluster_count >= max_usd_cluster:
                return {
                    'allowed': False,
                    'zone': 'RED',
                    'status_code': 'VETO_USD_CLUSTER',
                    'max_lots': 0.0,
                    'daily_buffer_usd': round(effective_buffer, 2),
                    'effective_buffer': round(effective_buffer, 2),
                    'effective_threshold_usd': round(effective_threshold_usd, 2),
                    'allocated_risk_usd': 0.0,
                    'ui_badge': '🔴 Gesperrt (USD-Cluster)',
                    'ui_reason': f'USD-Klumpenrisiko-Sperre ({signal_bucket}): Bereits {usd_cluster_count}/{max_usd_cluster} korrelierte Positionen aktiv.'
                }

        # Stufe 3 (Darwinex): Stop-Abstand-Auflösung (ohne FTMO-"/10000"-Division)
        raw_stop_dist = signal_dict.get("stop_distance_points")
        if raw_stop_dist is None:
            raw_stop_dist = signal_dict.get("stop_loss_distance")
        if raw_stop_dist is not None:
            stop_distance = float(raw_stop_dist)
        elif signal_dict.get("sl_pips") is not None:
            sl_pips_val = float(signal_dict.get("sl_pips"))
            if "JPY" in canonical_symbol:
                stop_distance = sl_pips_val * 0.01
            elif canonical_symbol in ("EURUSD", "GBPUSD"):
                stop_distance = sl_pips_val * 0.0001
            else:
                stop_distance = sl_pips_val
        else:
            stop_distance = 0.0

        if stop_distance <= 0.0:
            return {
                'allowed': False,
                'zone': 'RED',
                'status_code': 'INVALID_SL_DISTANCE',
                'max_lots': 0.0,
                'daily_buffer_usd': round(effective_buffer, 2),
                'effective_buffer': round(effective_buffer, 2),
                'effective_threshold_usd': round(effective_threshold_usd, 2),
                'allocated_risk_usd': 0.0,
                'ui_badge': '🔴 Fehler (SL)',
                'ui_reason': 'Stop-Distance ungültig (<= 0).'
            }

        # Stufe 4 (Darwinex): Konstantes Fix-Risiko-Sizing & Live-MT5-Kontraktwerte
        raw_fixed_risk = account_dict.get("fixed_risk_pct")
        fixed_risk_pct = float(raw_fixed_risk) if raw_fixed_risk is not None else 0.005
        if fixed_risk_pct > 0.05:
            fixed_risk_pct = fixed_risk_pct / 100.0
        allocated_risk_usd = account_size * fixed_risk_pct

        raw_fx_rate = signal_dict.get("fx_rate")
        fx_rate = float(raw_fx_rate) if raw_fx_rate is not None and float(raw_fx_rate) > 0.0 else 1.0

        raw_tick_val = signal_dict.get("trade_tick_value")
        raw_tick_size = signal_dict.get("trade_tick_size")
        tick_val = float(raw_tick_val) if raw_tick_val is not None else 0.0
        tick_size = float(raw_tick_size) if raw_tick_size is not None else 0.0

        if tick_val > 0.0 and tick_size > 0.0:
            risk_per_lot = (stop_distance / tick_size) * tick_val * fx_rate
        else:
            darwin_point_values = {
                "EURUSD": 100000.0,
                "GBPUSD": 100000.0,
                "USDJPY": 100000.0,
                "XAUUSD": 100.0,
                "XTIUSD": 100.0,
                "NDX": 1.0,
            }
            raw_pv = signal_dict.get("point_value")
            point_value = float(raw_pv) if raw_pv is not None else darwin_point_values.get(canonical_symbol, 0.0)
            if point_value <= 0.0:
                return {
                    'allowed': False,
                    'zone': 'RED',
                    'status_code': 'INVALID_SL_DISTANCE',
                    'max_lots': 0.0,
                    'daily_buffer_usd': round(effective_buffer, 2),
                    'effective_buffer': round(effective_buffer, 2),
                    'effective_threshold_usd': round(effective_threshold_usd, 2),
                    'allocated_risk_usd': 0.0,
                    'ui_badge': '🔴 Fehler (SL/PV)',
                    'ui_reason': 'Stop-Distance oder Point-Value ungültig (<= 0).'
                }
            risk_per_lot = stop_distance * point_value * fx_rate

        raw_vol_min = signal_dict.get("volume_min")
        volume_min = float(raw_vol_min) if raw_vol_min is not None and float(raw_vol_min) > 0.0 else 0.01
        raw_vol_step = signal_dict.get("volume_step")
        volume_step = float(raw_vol_step) if raw_vol_step is not None and float(raw_vol_step) > 0.0 else 0.01

        raw_volume = (allocated_risk_usd / risk_per_lot) if risk_per_lot > 0.0 else 0.0
        raw_lots = round(math.floor((raw_volume / volume_step) + 1e-9) * volume_step, 8) if raw_volume > 0.0 else 0.0

        raw_max_lots_cap = account_dict.get("max_lots_cap")
        if raw_max_lots_cap is not None and float(raw_max_lots_cap) > 0.0:
            unaligned_cap = float(raw_max_lots_cap)
        else:
            unaligned_cap = account_size / 15000.0
        max_lots_cap = max(volume_min, round(math.floor((unaligned_cap / volume_step) + 1e-9) * volume_step, 8))

        if raw_lots < volume_min:
            return {
                'allowed': False,
                'zone': 'RED',
                'status_code': 'SL_TOO_WIDE',
                'max_lots': 0.0,
                'daily_buffer_usd': round(effective_buffer, 2),
                'effective_buffer': round(effective_buffer, 2),
                'effective_threshold_usd': round(effective_threshold_usd, 2),
                'allocated_risk_usd': round(allocated_risk_usd, 2),
                'ui_badge': '🔴 Gesperrt (SL)',
                'ui_reason': f'Stop-Loss zu weit für Mindestvolumen ({volume_min:.2f} Lots | Fix-Risiko: {allocated_risk_usd:.2f} USD).'
            }

        ui_reason = f'Darwinex Fix-Risiko ({fixed_risk_pct * 100.0:.2f}% = {allocated_risk_usd:.2f} USD | {canonical_symbol} | Puffer: {effective_buffer:.2f} USD).'
        if raw_lots > max_lots_cap:
            max_lots = max_lots_cap
            ui_reason += f' [Gedrosselt durch proportionalen Hebeldeckel: max. {max_lots_cap:.2f} Lots]'
        else:
            max_lots = raw_lots

        return {
            'allowed': True,
            'zone': 'GREEN',
            'status_code': 'GREEN_FULL',
            'max_lots': max_lots,
            'daily_buffer_usd': round(effective_buffer, 2),
            'effective_buffer': round(effective_buffer, 2),
            'effective_threshold_usd': round(effective_threshold_usd, 2),
            'allocated_risk_usd': round(allocated_risk_usd, 2),
            'ui_badge': f'🟢 Freigegeben ({max_lots:.2f} Lots)',
            'ui_reason': ui_reason
        }
    
    raw_symbol = str(signal_dict.get("ticker", signal_dict.get("symbol", "EURUSD"))).strip().upper()
    if not raw_symbol.endswith("=X") and raw_symbol != "NONE":
        ticker = raw_symbol + "=X"
    else:
        ticker = raw_symbol
    symbol = ticker
        
    stop_distance = float(signal_dict.get('stop_distance_points', signal_dict.get('stop_loss_distance', signal_dict.get('sl_pips', 0.0))))
    if stop_distance > 10.0:
        stop_distance = stop_distance / 10000.0
        
    point_value = float(signal_dict.get('point_value', 100000.0))
    score = float(signal_dict.get("score", signal_dict.get("master_score", 0.0)))
    
    # Stufe 1: Whitelist-Prüfung
    allowed_forex = ["EURUSD=X", "GBPUSD=X", "USDJPY=X", "AUDUSD=X", "USDCAD=X", "USDCHF=X", "EURJPY=X", "NONE=X"]
    if ticker not in allowed_forex and symbol != "NONE":
        return {
            'allowed': False, 'zone': 'RED', 'status_code': 'UNAUTHORIZED_PROP_ASSET',
            'max_lots': 0.0, 'daily_buffer_usd': 0.0, 'effective_buffer': 0.0,
            'effective_threshold_usd': 0.0, 'allocated_risk_usd': 0.0,
            'ui_badge': '🔴 Gesperrt (Asset)', 'ui_reason': f"Asset '{ticker}' nicht freigegeben."
        }

    has_open_position = bool(account_dict.get("has_open_position", False))
    # Stufe 2: Belegungs-Prüfung
    if has_open_position:
        return {
            'allowed': False, 'zone': 'RED', 'status_code': 'VETO_OCCUPIED',
            'max_lots': 0.0, 'daily_buffer_usd': 0.0, 'effective_buffer': 0.0,
            'effective_threshold_usd': 0.0, 'allocated_risk_usd': 0.0,
            'ui_badge': '🔴 Gesperrt', 'ui_reason': 'Konto belegt: Maximal 1 offener Trade erlaubt.'
        }

    # Stufe 3: Parameter-Validierung
    if stop_distance <= 0.0 or point_value <= 0.0:
        return {
            'allowed': False, 'zone': 'RED', 'status_code': 'INVALID_SL_DISTANCE',
            'max_lots': 0.0, 'daily_buffer_usd': 0.0, 'effective_buffer': 0.0,
            'effective_threshold_usd': 0.0, 'allocated_risk_usd': 0.0,
            'ui_badge': '🔴 Fehler (SL/PV)', 'ui_reason': 'Stop-Distance oder Point-Value ungültig.'
        }

    daily_limit = float(account_dict.get("daily_loss_limit", account_size * 0.05))
    if "daily_buffer" in account_dict and account_dict.get("daily_buffer") is not None:
        daily_buffer = float(account_dict.get("daily_buffer", daily_limit))
    elif "day_start_balance" in account_dict:
        day_start = float(account_dict.get("day_start_balance", account_size))
        daily_buffer = max(0.0, current_balance - (day_start - daily_limit))
    else:
        daily_buffer = account_size * 0.05

    if "max_dd_buffer" in account_dict and account_dict.get("max_dd_buffer") is not None:
        max_dd_buffer = float(account_dict.get("max_dd_buffer"))
    else:
        max_loss_threshold = account_size * 0.90
        max_dd_buffer = max(0.0, current_balance - max_loss_threshold)

    # 1. FLASCHENHALS-PUFFER
    effective_buffer = max(0.0, min(daily_buffer, max_dd_buffer))
    effective_threshold_usd = current_balance - effective_buffer

    allowed = False
    zone = 'GREEN'
    status_code = ''
    allocated_risk_usd = 0.0
    ui_badge = ''
    ui_reason = ''

    # 3. DYNAMISCHE ZONEN & SNIPER-REHA (FOREX)
    if effective_buffer >= (daily_limit * 0.60):
        zone = 'GREEN'
        allowed = True
        status_code = 'GREEN_FULL'
        allocated_risk_usd = effective_buffer * 0.05
        ui_reason = f'Grüne Zone (Puffer: {effective_buffer:.2f} USD). 5.0% Risiko = {allocated_risk_usd:.2f} USD Budget.'
    elif (daily_limit * 0.30) <= effective_buffer < (daily_limit * 0.60):
        zone = 'YELLOW'
        allowed = True
        status_code = 'YELLOW_THROTTLED'
        allocated_risk_usd = effective_buffer * 0.025
        ui_reason = f'Gelbe Zone (Puffer: {effective_buffer:.2f} USD). 2.5% Risiko = {allocated_risk_usd:.2f} USD Budget.'
    else:
        zone = 'RED'
        if score >= 70.0 and effective_buffer >= 50.0:
            allowed = True
            status_code = 'SNIPER_REHAB'
            allocated_risk_usd = effective_buffer * 0.01  # Strikt 1.0%
            ui_reason = f'🎯 Sniper-Reha aktiv: Score {score} freigegeben. Budget: {allocated_risk_usd:.2f} USD.'
        else:
            allowed = False
            status_code = 'MUTED_RED_ZONE'
            allocated_risk_usd = 0.0
            ui_reason = '🚨 Notbremse aktiv: Puffer erschöpft oder Setup zu schwach für Reha.'

    # Universelle Obergrenze über alle Zonen
    allocated_risk_usd = min(allocated_risk_usd, daily_limit * 0.05)

    # Mikrolot-Sizing & math.floor
    risk_per_lot_usd = stop_distance * point_value
    raw_lots = math.floor((allocated_risk_usd / risk_per_lot_usd) * 100.0) / 100.0 if risk_per_lot_usd > 0 else 0.0
    
    # Proportionaler Hebeldeckel (max_lots_cap)
    raw_max_lots_cap = account_dict.get("max_lots_cap")
    if raw_max_lots_cap is not None and float(raw_max_lots_cap) > 0.0:
        max_lots_cap = max(0.01, math.floor(float(raw_max_lots_cap) * 100.0) / 100.0)
    else:
        max_lots_cap = max(0.01, math.floor((account_size / 15000.0) * 100.0) / 100.0)

    # Poka-Yoke Schutz gegen Lot-Aufrundung (nur aktiv wenn Trade grundsätzlich erlaubt)
    if allowed:
        if raw_lots < 0.01:
            allowed = False
            max_lots = 0.0
            status_code = 'SL_TOO_WIDE'
            ui_reason = 'Stop-Loss zu weit für Mikrolot-Minimum.'
        elif raw_lots > max_lots_cap:
            max_lots = max_lots_cap
            ui_reason += f' [Gedrosselt durch proportionalen Hebeldeckel: max. {max_lots_cap:.2f} Lots]'
        else:
            max_lots = raw_lots
    else:
        max_lots = 0.0

    if allowed:
        if status_code == 'GREEN_FULL':
            ui_badge = f'🟢 Freigegeben ({max_lots:.2f} Lots)'
        elif status_code == 'YELLOW_THROTTLED':
            ui_badge = f'🟡 Schonmodus ({max_lots:.2f} Lots)'
        elif status_code == 'SNIPER_REHAB':
            ui_badge = f'🎯 Sniper-Reha ({max_lots:.2f} Lots)'
    else:
        ui_badge = '🔴 Gesperrt (SL)' if status_code == 'SL_TOO_WIDE' else '🔴 Tages-Stopp'

    return {
        'allowed': allowed,
        'zone': zone,
        'status_code': status_code,
        'max_lots': max_lots,
        'daily_buffer_usd': round(effective_buffer, 2),
        'effective_buffer': round(effective_buffer, 2),
        'effective_threshold_usd': round(effective_threshold_usd, 2),
        'allocated_risk_usd': round(allocated_risk_usd, 2),
        'ui_badge': ui_badge,
        'ui_reason': ui_reason
    }

if __name__ == "__main__":
    import json
    
    print("=== RESONO TERMINAL-PRÜFSTAND ===\n")

    # Szenario 1: Frische Evaluation
    print("Szenario 1: Frische Evaluation (Erwartung: GRÜN, 3 Kontrakte)")
    acc1 = {'account_id': 'EVAL_1', 'account_type': 'evaluation', 'current_balance': 50000.0, 'high_watermark': 50000.0, 'has_open_position': False}
    sig1 = {'symbol': 'MNQ', 'stop_distance_points': 30, 'point_value': 2.0}
    print(json.dumps(evaluate_account_risk(acc1, sig1), indent=2, ensure_ascii=False), "\n")

    # Szenario 2: Angeschlagene Evaluation
    print("Szenario 2: Angeschlagene Evaluation (Erwartung: GRÜN, 2 MCL Kontrakte - exakt auf 1500 Grenze)")
    acc2 = {'account_id': 'EVAL_2', 'account_type': 'evaluation', 'current_balance': 49000.0, 'high_watermark': 50000.0, 'has_open_position': False}
    sig2 = {'symbol': 'MCL', 'stop_distance_points': 0.40, 'point_value': 100.0}
    print(json.dumps(evaluate_account_risk(acc2, sig2), indent=2, ensure_ascii=False), "\n")

    # Szenario 3: Schonmodus Evaluation
    print("Szenario 3: Schonmodus Evaluation (Erwartung: GELB, 1 Kontrakt)")
    acc3 = {'account_id': 'EVAL_3', 'account_type': 'evaluation', 'current_balance': 48600.0, 'high_watermark': 50000.0, 'has_open_position': False}
    sig3 = {'symbol': 'MNQ', 'stop_distance_points': 30, 'point_value': 2.0}
    print(json.dumps(evaluate_account_risk(acc3, sig3), indent=2, ensure_ascii=False), "\n")

    # Szenario 4a: Kritische Evaluation - Signal MCL
    print("Szenario 4a: Kritisch - MCL (Erwartung: ROT, Gesperrt)")
    acc4 = {'account_id': 'EVAL_4', 'account_type': 'evaluation', 'current_balance': 48000.0, 'high_watermark': 50000.0, 'has_open_position': False}
    sig4a = {'symbol': 'MCL', 'stop_distance_points': 0.40, 'point_value': 100.0}
    print(json.dumps(evaluate_account_risk(acc4, sig4a), indent=2, ensure_ascii=False), "\n")

    # Szenario 4b: Kritische Evaluation - Signal MNQ mit weitem Stop (55 Punkte = 110 USD)
    print("Szenario 4b: Kritisch - MNQ weiter Stop > 20% (Erwartung: ROT, Stummgeschaltet)")
    sig4b = {'symbol': 'MNQ', 'stop_distance_points': 55, 'point_value': 2.0}
    print(json.dumps(evaluate_account_risk(acc4, sig4b), indent=2, ensure_ascii=False), "\n")

    # Szenario 4c: Kritische Evaluation - Signal MNQ mit engem Sniper-Stop (15 Punkte = 30 USD)
    print("Szenario 4c: Kritisch - MNQ enger Stop <= 20% (Erwartung: ROT_SNIPER, 1 Kontrakt)")
    sig4c = {'symbol': 'MNQ', 'stop_distance_points': 15, 'point_value': 2.0}
    print(json.dumps(evaluate_account_risk(acc4, sig4c), indent=2, ensure_ascii=False), "\n")

    # Szenario 5: Reifes PA-Konto über Freeze-Schwelle
    print("Szenario 5: Reifes PA-Konto über Freeze (Erwartung: GRÜN, 2 Kontrakte)")
    acc5 = {'account_id': 'PA_1', 'account_type': 'funded_pa', 'current_balance': 54000.0, 'high_watermark': 54000.0, 'has_open_position': False}
    sig5 = {'symbol': 'MNQ', 'stop_distance_points': 30, 'point_value': 2.0}
    print(json.dumps(evaluate_account_risk(acc5, sig5), indent=2, ensure_ascii=False), "\n")
    print("=== FLOTTEN-STEUERUNG & KOLLISIONS-TEST ===\n")
    
    fleet_accounts = [
        {'account_id': 'Eval-A', 'account_type': 'evaluation', 'current_balance': 50000.0, 'high_watermark': 50000.0, 'has_open_position': False},
        {'account_id': 'Eval-B', 'account_type': 'evaluation', 'current_balance': 48800.0, 'high_watermark': 50000.0, 'has_open_position': False},
        {'account_id': 'Eval-C', 'account_type': 'evaluation', 'current_balance': 48000.0, 'high_watermark': 50000.0, 'has_open_position': False},
        {'account_id': 'PA-01', 'account_type': 'funded_pa', 'current_balance': 50500.0, 'high_watermark': 50500.0, 'has_open_position': True}
    ]
    
    fleet_signals = [
        {'symbol': 'MCL', 'master_score': 68.0, 'stop_distance_points': 0.40, 'point_value': 100.0},
        {'symbol': 'MNQ', 'master_score': 50.0, 'stop_distance_points': 15.0, 'point_value': 2.0}
    ]
    
    print("Flotten-Ergebnis (Erwartung: Eval-A -> 2 MCL, Eval-B -> 1 MCL, Eval-C -> 1 MNQ Sniper, PA-01 -> VETO)")
    print(json.dumps(evaluate_fleet(fleet_accounts, fleet_signals), indent=2, ensure_ascii=False), "\n")
    print("=== FTMO FOREX-RISIKOPRÜFUNG ===\n")
    
    # Szenario F1: Frisches FTMO 100k Konto
    print("Szenario F1: Frisches Konto (Erwartung: GRÜN, 0.71 Lots)")
    ftmo_acc1 = {'initial_balance': 100000.0, 'day_start_balance': 100000.0, 'current_balance': 100000.0, 'has_open_position': False}
    ftmo_sig1 = {'symbol': 'GBPUSD=X', 'sl_pips': 35.0, 'pip_value_per_standard_lot': 10.0}
    print(json.dumps(evaluate_ftmo_risk(ftmo_acc1, ftmo_sig1), indent=2, ensure_ascii=False), "\n")

    # Szenario F2: Angeschlagener Tag / Schonmodus
    print("Szenario F2: Angeschlagen (Erwartung: GELB, 0.14 Lots)")
    ftmo_acc2 = {'initial_balance': 100000.0, 'day_start_balance': 100000.0, 'current_balance': 97200.0, 'has_open_position': False}
    ftmo_sig2 = {'symbol': 'USDJPY=X', 'sl_pips': 40.0, 'pip_value_per_standard_lot': 10.0}
    print(json.dumps(evaluate_ftmo_risk(ftmo_acc2, ftmo_sig2), indent=2, ensure_ascii=False), "\n")

    # Szenario F3: Kritischer Tag / Rote Zone
    print("Szenario F3: Kritischer Tag (Erwartung: ROT_MUTED, 0.0 Lots)")
    ftmo_acc3 = {'initial_balance': 100000.0, 'day_start_balance': 100000.0, 'current_balance': 96100.0, 'has_open_position': False}
    ftmo_sig3 = {'symbol': 'EURUSD=X', 'sl_pips': 25.0, 'pip_value_per_standard_lot': 10.0}
    print(json.dumps(evaluate_ftmo_risk(ftmo_acc3, ftmo_sig3), indent=2, ensure_ascii=False), "\n")

    # Szenario F4: Proportionaler Hebeldeckel (Forex)
    ftmo_sig_tight = {'symbol': 'EURUSD=X', 'stop_distance_points': 0.00025}

    ftmo_f4_80k = {
        'start_cap': 80000.0, 'current_balance': 80324.79,
        'daily_buffer': 4000.0, 'max_dd_buffer': 8000.0, 'has_open_position': False
    }
    res_f4_80k = evaluate_ftmo_risk(ftmo_f4_80k, ftmo_sig_tight)
    assert res_f4_80k['allowed'] is True and res_f4_80k['max_lots'] == 5.33
    assert '5.33 Lots' in res_f4_80k['ui_reason']

    ftmo_f4_100k = {
        'account_size': 100000.0, 'day_start_balance': 100000.0,
        'current_balance': 100000.0, 'has_open_position': False
    }
    res_f4_100k = evaluate_ftmo_risk(ftmo_f4_100k, ftmo_sig_tight)
    assert res_f4_100k['allowed'] is True and res_f4_100k['max_lots'] == 6.66
    assert '6.66 Lots' in res_f4_100k['ui_reason']

    ftmo_f4_400k = {
        'account_size': 400000.0, 'day_start_balance': 400000.0,
        'current_balance': 400000.0, 'has_open_position': False
    }
    res_f4_400k = evaluate_ftmo_risk(ftmo_f4_400k, ftmo_sig_tight)
    assert res_f4_400k['allowed'] is True and res_f4_400k['max_lots'] == 26.66
    assert '26.66 Lots' in res_f4_400k['ui_reason']

    ftmo_f4_override = dict(ftmo_f4_100k, max_lots_cap=3.50)
    res_f4_override = evaluate_ftmo_risk(ftmo_f4_override, ftmo_sig_tight)
    assert res_f4_override['allowed'] is True and res_f4_override['max_lots'] == 3.50
    assert '3.50 Lots' in res_f4_override['ui_reason']

    res_f4_reg = evaluate_ftmo_risk(ftmo_f4_100k, {'symbol': 'EURUSD=X', 'sl_pips': 35.0})
    assert res_f4_reg['allowed'] is True and res_f4_reg['max_lots'] == 0.71
    assert 'Hebeldeckel' not in res_f4_reg['ui_reason']
    print("[PASS] Szenario F4: Proportionaler Hebeldeckel (80k -> 5.33 | 100k -> 6.66 | 400k -> 26.66 | Override -> 3.50 | Regression 35 Pips -> 0.71)\n")
    print("=== MFFU EOD-FUTURES PRÜFUNG (DYNAMISCH) ===\n")

    # EOD-1: Frisches 100k EOD Konto mit daily_loss_limit = 0.0 -> EVAL_TURBO ($350), GREEN_FULL
    eod_acc_100k = {
        'account_id': 'MFFU_100K_EVAL', 'account_type': 'eod_futures',
        'account_size': 100000.0, 'current_balance': 100000.0, 'high_watermark': 100000.0,
        'daily_loss_limit': 0.0, 'has_open_position': False
    }
    res_eod_1 = evaluate_account_risk(eod_acc_100k, {'symbol': 'MNQ', 'stop_distance_points': 50.0})
    assert res_eod_1['allowed'] is True and res_eod_1['status_code'] == 'GREEN_FULL'
    assert res_eod_1['max_contracts'] == 3 and res_eod_1['risk_buffer_usd'] == 3000.0
    assert 'EVAL_TURBO' in res_eod_1['ui_reason'] and '350.00' in res_eod_1['ui_reason']
    print("[PASS] EOD-1: 100k EVAL_TURBO (daily_loss=0.0, $350 Budget, 3 MNQ):", json.dumps(res_eod_1, ensure_ascii=False))

    # EOD-2: Dynamische Skalierung auf 50k EOD Konto (3% = $1.500 DD, EVAL_TURBO $175, FUNDED_SHIELD $125)
    eod_acc_50k_eval = {
        'account_id': 'MFFU_50K_EVAL', 'account_type': 'eod_futures',
        'account_size': 50000.0, 'current_balance': 50000.0, 'high_watermark': 50000.0,
        'has_open_position': False
    }
    res_50k_turbo = evaluate_account_risk(eod_acc_50k_eval, {'symbol': 'MGC', 'stop_distance_points': 17.5})
    assert res_50k_turbo['allowed'] is True and res_50k_turbo['risk_buffer_usd'] == 1500.0
    assert 'EVAL_TURBO' in res_50k_turbo['ui_reason'] and '175.00' in res_50k_turbo['ui_reason']

    eod_acc_50k_funded = dict(eod_acc_50k_eval, account_id='MFFU_50K_FUNDED', name='MFFU 50k Funded')
    res_50k_shield_ok = evaluate_account_risk(eod_acc_50k_funded, {'symbol': 'MNQ', 'stop_distance_points': 62.5})
    res_50k_shield_too_wide = evaluate_account_risk(eod_acc_50k_funded, {'symbol': 'MGC', 'stop_distance_points': 13.0})
    assert res_50k_shield_ok['allowed'] is True and 'FUNDED_SHIELD' in res_50k_shield_ok['ui_reason'] and '125.00' in res_50k_shield_ok['ui_reason']
    assert res_50k_shield_too_wide['allowed'] is False and res_50k_shield_too_wide['status_code'] == 'SL_TOO_WIDE'
    print("[PASS] EOD-2: 50k Skalierung ($1.500 DD | EVAL_TURBO $175 | FUNDED_SHIELD $125)")

    # EOD-3: Alle 4 Kader-Assets am exakten Stop-Deckel im FUNDED_SHIELD ($250) -> 0% SL_TOO_WIDE; MGC 26.0 -> SL_TOO_WIDE
    eod_acc_100k_funded = dict(eod_acc_100k, account_id='MFFU_100K_PA', name='MFFU 100k Funded')
    kader_cap_tests = [
        ('6E=F', 0.0160, 200.0),
        ('GC=F', 25.0, 250.0),
        ('CL=F', 2.50, 250.0),
        ('NQ=F', 62.5, 125.0),
    ]
    for k_sym, k_sl, exp_risk in kader_cap_tests:
        r_cap = evaluate_account_risk(eod_acc_100k_funded, {'symbol': k_sym, 'stop_distance_points': k_sl})
        assert r_cap['allowed'] is True and r_cap['status_code'] == 'GREEN_FULL', f"Failed at cap for {k_sym}: {r_cap}"
        assert r_cap['trade_risk_usd'] == exp_risk and r_cap['max_contracts'] >= 1
    r_mgc_over = evaluate_account_risk(eod_acc_100k_funded, {'symbol': 'MGC', 'stop_distance_points': 26.0})
    assert r_mgc_over['allowed'] is False and r_mgc_over['status_code'] == 'SL_TOO_WIDE'
    print("[PASS] EOD-3: 4er-Kader am exakten Stop-Deckel (M6E/MGC/MCL/MNQ) im FUNDED_SHIELD freigegeben, MGC 26.0 -> SL_TOO_WIDE")

    # EOD-4: Automatischer Gangwechsel auf FUNDED_SHIELD ($250) ab HWM 103.100,00 (KO-Floor 100.100,00)
    eod_acc_freeze = {
        'account_id': 'MFFU_100K_EVAL', 'account_type': 'eod_futures',
        'account_size': 100000.0, 'current_balance': 103100.0, 'high_watermark': 103100.0,
        'has_open_position': False
    }
    res_freeze = evaluate_account_risk(eod_acc_freeze, {'symbol': 'MGC', 'stop_distance_points': 25.0})
    assert res_freeze['allowed'] is True and res_freeze['ko_threshold_usd'] == 100100.0
    assert 'FUNDED_SHIELD' in res_freeze['ui_reason'] and '250.00' in res_freeze['ui_reason']
    res_freeze_over = evaluate_account_risk(eod_acc_freeze, {'symbol': 'MGC', 'stop_distance_points': 26.0})
    assert res_freeze_over['allowed'] is False and res_freeze_over['status_code'] == 'SL_TOO_WIDE'
    print("[PASS] EOD-4: Auto-Gangwechsel ab HWM 103.100 (KO-Floor 100.100) -> FUNDED_SHIELD ($250)")

    # EOD-5: Belegungs-Deckel (1 offen erlaubt, 2 offen -> VETO_OCCUPIED, gleiches Asset -> VETO_OCCUPIED, MES -> UNAUTHORIZED_PROP_ASSET)
    eod_1_open = dict(eod_acc_100k, has_open_position=True, open_positions_count=1, open_symbols=['MNQ'])
    res_1_open_ok = evaluate_account_risk(eod_1_open, {'symbol': 'M6E', 'stop_distance_points': 0.0120})
    res_1_open_same = evaluate_account_risk(eod_1_open, {'symbol': 'NQ=F', 'stop_distance_points': 40.0})
    eod_2_open = dict(eod_acc_100k, has_open_position=True, open_positions_count=2, open_symbols=['MNQ', 'MGC'])
    res_2_open = evaluate_account_risk(eod_2_open, {'symbol': 'MCL', 'stop_distance_points': 1.50})
    res_mes = evaluate_account_risk(eod_acc_100k, {'symbol': 'MES', 'stop_distance_points': 10.0, 'point_value': 5.0})
    assert res_1_open_ok['allowed'] is True
    assert res_1_open_same['allowed'] is False and res_1_open_same['status_code'] == 'VETO_OCCUPIED'
    assert res_2_open['allowed'] is False and res_2_open['status_code'] == 'VETO_OCCUPIED'
    assert res_mes['allowed'] is False and res_mes['status_code'] == 'UNAUTHORIZED_PROP_ASSET'
    print("[PASS] EOD-5: Belegungs-Deckel (max. 2 Futures, max. 1 pro Asset) & Whitelist (MES -> UNAUTHORIZED_PROP_ASSET)\n")

    # EOD-6: Micro-Kontrakt-Deckel (Standard 15, Override 10, Gelbe Zone bleibt 1)
    eod_sig_m6e_tight = {'symbol': 'M6E', 'stop_distance_points': 0.0008}
    res_eod6_default = evaluate_account_risk(eod_acc_100k, eod_sig_m6e_tight)
    assert res_eod6_default['allowed'] is True and res_eod6_default['status_code'] == 'GREEN_FULL'
    assert res_eod6_default['trade_risk_usd'] == 10.0 and res_eod6_default['max_contracts'] == 15
    assert 'Micro-Kontrakt-Deckel' in res_eod6_default['ui_reason'] and '15' in res_eod6_default['ui_reason']

    res_eod6_override = evaluate_account_risk(dict(eod_acc_100k, max_contracts_cap=10), eod_sig_m6e_tight)
    assert res_eod6_override['allowed'] is True and res_eod6_override['status_code'] == 'GREEN_FULL'
    assert res_eod6_override['max_contracts'] == 10
    assert 'Micro-Kontrakt-Deckel' in res_eod6_override['ui_reason'] and '10' in res_eod6_override['ui_reason']

    eod_acc_100k_yellow = dict(eod_acc_100k, current_balance=98500.0, high_watermark=100000.0)
    res_eod6_yellow = evaluate_account_risk(eod_acc_100k_yellow, eod_sig_m6e_tight)
    assert res_eod6_yellow['allowed'] is True and res_eod6_yellow['status_code'] == 'YELLOW_THROTTLED'
    assert res_eod6_yellow['max_contracts'] == 1
    assert 'Micro-Kontrakt-Deckel' not in res_eod6_yellow['ui_reason']
    print("[PASS] EOD-6: Micro-Kontrakt-Deckel (100k EVAL_TURBO M6E eng -> 15 statt 35 | Override -> 10 | Gelbe Zone -> 1)\n")
    print("=== DARWINEX PRÜFUNG (D-SCORE FIX-RISIKO & KLUMPENRISIKO-GUARD) ===\n")

    # D1: Konstantes Fix-Risiko für D-Score (100k Balance vs. 95.5k Drawdown -> identisch 500.0 USD & 2.5 Lots)
    dwx_acc_100k = {
        'account_id': 'DARWINEX_100K', 'account_type': 'darwinex',
        'account_size': 100000.0, 'current_balance': 100000.0,
        'fixed_risk_pct': 0.005, 'max_drawdown_pct': 0.10
    }
    dwx_acc_dd = dict(dwx_acc_100k, current_balance=95500.0)
    dwx_sig_eu = {'symbol': 'EURUSD', 'stop_distance_points': 0.0020, 'direction': 'LONG'}
    res_d1_fresh = evaluate_ftmo_risk(dwx_acc_100k, dwx_sig_eu)
    res_d1_dd = evaluate_ftmo_risk(dwx_acc_dd, dwx_sig_eu)
    assert res_d1_fresh['allowed'] is True and res_d1_fresh['status_code'] == 'GREEN_FULL'
    assert res_d1_fresh['allocated_risk_usd'] == 500.0 and res_d1_fresh['max_lots'] == 2.5
    assert res_d1_dd['allowed'] is True and res_d1_dd['status_code'] == 'GREEN_FULL'
    assert res_d1_dd['allocated_risk_usd'] == 500.0 and res_d1_dd['max_lots'] == 2.5

    # D2: CFD-Sizing über Live-Tickwerte & Schutz vor der "/10000"-Falle (XAUUSD & NDX)
    res_d2_xau = evaluate_ftmo_risk(
        dwx_acc_100k,
        {'symbol': 'XAUUSD', 'stop_distance_points': 12.5, 'trade_tick_size': 0.01, 'trade_tick_value': 1.0, 'direction': 'LONG'}
    )
    assert res_d2_xau['allowed'] is True and res_d2_xau['max_lots'] == 0.4

    res_d2_ndx_capped = evaluate_ftmo_risk(
        dwx_acc_100k,
        {'symbol': 'NDX', 'stop_distance_points': 50.0, 'trade_tick_size': 0.01, 'trade_tick_value': 0.01, 'volume_step': 0.1, 'direction': 'LONG'}
    )
    assert res_d2_ndx_capped['allowed'] is True and res_d2_ndx_capped['max_lots'] == 6.6
    res_d2_ndx_uncapped = evaluate_ftmo_risk(
        dict(dwx_acc_100k, max_lots_cap=20.0),
        {'symbol': 'NDX', 'stop_distance_points': 50.0, 'trade_tick_size': 0.01, 'trade_tick_value': 0.01, 'volume_step': 0.1, 'direction': 'LONG'}
    )
    assert res_d2_ndx_uncapped['allowed'] is True and res_d2_ndx_uncapped['max_lots'] == 10.0

    # D3: Same-Symbol-Sperre & Globaler 3-Positions-Deckel
    dwx_acc_2open = dict(dwx_acc_100k, open_positions=[
        {'symbol': 'EURUSD', 'direction': 'LONG'},
        {'symbol': 'XTIUSD', 'direction': 'LONG'},
    ])
    res_d3_dup = evaluate_ftmo_risk(dwx_acc_2open, {'symbol': 'EURUSD', 'stop_distance_points': 0.0020, 'direction': 'LONG'})
    res_d3_ok = evaluate_ftmo_risk(dwx_acc_2open, {'symbol': 'NDX', 'stop_distance_points': 50.0, 'direction': 'LONG'})
    assert res_d3_dup['allowed'] is False and res_d3_dup['status_code'] == 'VETO_DUPLICATE_SYMBOL'
    assert res_d3_ok['allowed'] is True

    dwx_acc_3open = dict(dwx_acc_100k, open_positions=[
        {'symbol': 'EURUSD', 'direction': 'LONG'},
        {'symbol': 'XTIUSD', 'direction': 'LONG'},
        {'symbol': 'NDX', 'direction': 'LONG'},
    ])
    res_d3_full = evaluate_ftmo_risk(dwx_acc_3open, {'symbol': 'GBPUSD', 'stop_distance_points': 0.0020, 'direction': 'LONG'})
    assert res_d3_full['allowed'] is False and res_d3_full['status_code'] == 'VETO_OCCUPIED'

    # D4: Richtungsgebundener USD-Cluster-Deckel (2x ANTI_USD offen: EURUSD LONG + XAUUSD LONG)
    dwx_acc_anti_usd = dict(dwx_acc_100k, open_positions=[
        {'symbol': 'EURUSD', 'direction': 'LONG'},
        {'symbol': 'XAUUSD', 'direction': 'LONG'},
    ])
    res_d4_gbp_long = evaluate_ftmo_risk(dwx_acc_anti_usd, {'symbol': 'GBPUSD', 'stop_distance_points': 0.0020, 'direction': 'LONG'})
    res_d4_jpy_short = evaluate_ftmo_risk(dwx_acc_anti_usd, {'symbol': 'USDJPY', 'stop_distance_points': 0.50, 'direction': 'SHORT'})
    assert res_d4_gbp_long['allowed'] is False and res_d4_gbp_long['status_code'] == 'VETO_USD_CLUSTER'
    assert res_d4_jpy_short['allowed'] is False and res_d4_jpy_short['status_code'] == 'VETO_USD_CLUSTER'

    res_d4_pro_usd_gbp = evaluate_ftmo_risk(dwx_acc_anti_usd, {'symbol': 'GBPUSD', 'stop_distance_points': 0.0020, 'direction': 'SHORT'})
    res_d4_pro_usd_eu_dup = evaluate_ftmo_risk(dwx_acc_anti_usd, {'symbol': 'EURUSD', 'stop_distance_points': 0.0020, 'direction': 'SHORT'})
    res_d4_xti_ok = evaluate_ftmo_risk(dwx_acc_anti_usd, {'symbol': 'XTIUSD', 'stop_distance_points': 2.0, 'direction': 'LONG'})
    assert res_d4_pro_usd_gbp['allowed'] is True
    assert res_d4_pro_usd_eu_dup['allowed'] is False and res_d4_pro_usd_eu_dup['status_code'] == 'VETO_DUPLICATE_SYMBOL'
    assert res_d4_xti_ok['allowed'] is True

    # D5: Konto-Notbremse bei -10% Gesamt-Drawdown & Whitelist
    dwx_acc_ko = dict(dwx_acc_100k, current_balance=90000.0, max_drawdown_pct=0.10)
    res_d5_ko = evaluate_ftmo_risk(dwx_acc_ko, {'symbol': 'EURUSD', 'stop_distance_points': 0.0020, 'direction': 'LONG'})
    res_d5_btc = evaluate_ftmo_risk(dwx_acc_100k, {'symbol': 'BTC-USD', 'stop_distance_points': 500.0, 'direction': 'LONG'})
    assert res_d5_ko['allowed'] is False and res_d5_ko['status_code'] == 'MUTED_RED_ZONE'
    assert res_d5_btc['allowed'] is False and res_d5_btc['status_code'] == 'UNAUTHORIZED_PROP_ASSET'
    print("[PASS] Darwinex D1-D5: Fix-Risiko (2.5 Lots), Live-Ticks (XAU 0.4 / NDX 6.6|10.0), Same-Symbol/3er-Deckel, USD-Cluster & -10%-Notbremse/Whitelist\n")